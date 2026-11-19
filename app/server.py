# -*- coding: utf-8 -*-
"""本地 HTTP 服务：API + 静态 GUI 托管。

前端通过轮询 /api/state 获取状态与日志（简单可靠，无额外依赖）。
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from collections import deque
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Deque, Dict
from urllib.parse import parse_qs, urlparse

from .config import config
from .codes import codebook
from .core import LogLevel, Redeemer, snapshot
from .daily import daily_limiter
from .blocked import blocked_state

try:  # 悬浮日志窗依赖 pywin32，缺了就降级（不影响主功能）
    from .floatlog import FloatingLog
except Exception:  # pragma: no cover
    FloatingLog = None

ROOT = Path(__file__).resolve().parent.parent
GUI_DIR = ROOT / "app" / "gui"
CAPTURE_DIR = ROOT / "assets" / "templates"

MAX_LOG = 400


class AppState:
    def __init__(self):
        self.lock = threading.RLock()
        self.logs: Deque[Dict[str, str]] = deque(maxlen=MAX_LOG)
        self._seq = 0
        # 四个统计框的【唯一数据源】。
        # 不再从日志或 codebook.pending 现算——那会导致兑换完/取消后"待兑换"还挂着数字。
        self.session = {"success": 0, "failed": 0, "skipped": 0, "pending": 0}
        self.redeemer = Redeemer(log=self.push_log, on_result=self.on_result,
                                  on_daily_limit=self.on_daily_limit,
                                  on_blocked=self.on_blocked_reached)
        self._worker: threading.Thread | None = None
        # 悬浮日志窗（阶段二）：与网页日志同源，游戏在前台也能看到进度
        self._float = None
        self._float_ok = FloatingLog is not None
        # 真后台能力诊断缓存（5 秒 TTL，避免每次轮询都抓一次图）
        self._cap_diag: dict | None = None
        # 撞墙状态（服务器限流）：常驻到次日 04:00 自动解除。
        # 13:30 那版这里没初始化，但 log_snapshot() 已经在读这三个属性，
        # 导致 /api/state 直接抛 AttributeError、界面拿不到状态。
        self.blocked = False
        self.blocked_remaining = 0
        self.blocked_at = ""
        self.blocked_reset_at = ""
        self._load_blocked_state()

    def _load_blocked_state(self) -> None:
        """启动时把上次残留的撞墙状态读回来（过了 04:00 会自动清除）。"""
        try:
            data = blocked_state.current()
        except Exception:
            return
        if not data:
            return
        self.blocked = True
        self.blocked_remaining = int(data.get("remaining") or 0)
        self.blocked_at = str(data.get("blocked_at") or "")
        self.blocked_reset_at = str(data.get("reset_at") or "")

    # ---------- 批次统计（供界面四个框显示） ----------
    def begin_batch(self, n: int) -> None:
        """粘贴一批码时调用：待兑换=n，其余归零。"""
        with self.lock:
            self.session = {
                "success": 0, "failed": 0, "skipped": 0,
                "pending": max(0, int(n or 0)),
            }

    def on_result(self, outcome: str) -> None:
        """每出现一个兑换结果：对应计数 +1，待兑换 -1。"""
        if outcome not in ("success", "failed", "skipped"):
            return
        with self.lock:
            self.session[outcome] = self.session.get(outcome, 0) + 1
            self.session["pending"] = max(0, self.session["pending"] - 1)

    def finish_batch(self) -> None:
        """兑换完成或中途取消：待兑换必须归零，不留下悬空数字。"""
        with self.lock:
            self.session["pending"] = 0

    def on_daily_limit(self, used: int, limit: int) -> None:
        """达到每日兑换上限时回调（界面高亮提示）。"""
        with self.lock:
            self.session["daily_used"] = used
            self.session["daily_limit"] = limit

    def on_blocked_reached(self, remaining: int = 0) -> None:
        """撞到游戏限流时回调。

        剩余未兑码必须**如实保留在待兑换库里**（不 mark_used），
        同时把状态持久化，常驻到次日 04:00 自动解除。
        """
        remaining = max(0, int(remaining or 0))
        try:
            data = blocked_state.mark_blocked(remaining)
        except Exception:
            data = {}
        with self.lock:
            self.blocked = True
            self.blocked_remaining = remaining
            self.blocked_at = str(data.get("blocked_at") or "")
            self.blocked_reset_at = str(data.get("reset_at") or "")
            # 待兑换数如实反映库里还剩多少（不归零）
            self.session["pending"] = remaining

    def reset_stats(self) -> None:
        """清空日志 / 新批次 / 程序重启：四个框全部归零。"""
        with self.lock:
            self.session = {"success": 0, "failed": 0, "skipped": 0, "pending": 0}
        if self._float is not None:
            try:
                self._float.clear()
            except Exception:
                pass

    def push_log(self, text: str, level: str = LogLevel.INFO) -> None:
        with self.lock:
            self._seq += 1
            self.logs.append({
                "id": str(self._seq),
                "time": __import__("datetime").datetime.now().strftime("%H:%M:%S"),
                "level": level,
                "text": text,
            })
        self._float_push(text, level)

    # ---------- 悬浮日志窗 ----------
    def _float_push(self, text: str, level: str = "info") -> None:
        if not self._float_ok or self._float is None:
            return
        try:
            self._float.push(text, level)
        except Exception:
            self._float_ok = False

    def _ensure_float(self):
        """拿到（必要时创建）悬浮窗实例，失败返回 None。"""
        if not self._float_ok or FloatingLog is None:
            return None
        if self._float is None:
            try:
                self._float = FloatingLog()
                if not self._float.start():
                    self._float_ok = False
                    return None
                self._float.clear()
            except Exception:
                self._float_ok = False
                return None
        return self._float

    def _float_show(self, force: bool = False) -> None:
        """任务开始时弹出悬浮窗（force=True 时忽略配置强制显示）。"""
        if not self._float_ok or FloatingLog is None:
            return
        if not force and not bool(config.get("ui.floating_log", True)):
            return
        try:
            fl = self._ensure_float()
            if fl is None:
                return
            fl.show()
        except Exception:
            self._float_ok = False

    def _float_hide(self) -> None:
        if self._float is None:
            return
        try:
            self._float.hide()
        except Exception:
            pass

    def float_toggle(self) -> bool:
        """手动显示/隐藏悬浮窗（界面上的开关）。返回切换后的可见状态。"""
        if not self._float_ok or FloatingLog is None:
            return False
        try:
            fl = self._ensure_float()
            if fl is None:
                return False
            if fl.visible:
                fl.hide()
            else:
                fl.show()
            return fl.visible
        except Exception:
            self._float_ok = False
            return False

    def _capture_diag(self) -> dict:
        """采集「真后台能力」诊断：权限、窗口、能否抓到干净画面。

        这是最关键的健康指标：之前「截图截到工具自己」的根因就是
        游戏以管理员运行、工具不是，导致 PrintWindow 被 UIPI 拦掉，
        程序却静默回退到抓屏，抓到了压在前面的界面。
        现在这个诊断直接告诉用户「能不能用」。
        """
        now = time.time()
        if self._cap_diag and now - self._cap_diag["ts"] < 5.0:
            return self._cap_diag
        info: dict = {"ts": now}
        try:
            from . import winctrl
            kw = str(config.get("window.title_keyword", "鸣潮"))
            win = winctrl.find_window(kw)
            info["elevated"] = winctrl.is_elevated()
            info["game_found"] = win is not None
            info["game_elevated"] = None
            info["method"] = "none"
            info["reason"] = ""
            info["ok"] = False
            if win is None:
                info["reason"] = f"未找到标题含「{kw}」的游戏窗口"
            elif winctrl.is_minimized(win.hwnd):
                info["reason"] = "游戏窗口已最小化"
            else:
                info["game_elevated"] = winctrl.is_process_elevated(
                    winctrl._pid_of(win.hwnd))
                img = winctrl.capture_window(win.hwnd)
                info["method"] = getattr(winctrl, "LAST_CAPTURE_METHOD", "none")
                info["reason"] = getattr(winctrl, "LAST_CAPTURE_REASON", "")
                info["ok"] = img is not None
                if img is not None:
                    info["size"] = f"{img.shape[1]}x{img.shape[0]}"
        except Exception as e:
            info["reason"] = f"诊断异常：{e}"
        self._cap_diag = info
        return info

    def log_snapshot(self, since: int = 0) -> Dict[str, Any]:
        limit = int(config.get("redeem.daily_limit", 15) or 0)
        with self.lock:
            items = [x for x in self.logs if int(x["id"]) > since]
            return {
                "state": self.redeemer.state.value,
                "running": self.redeemer.is_running(),
                "logs": items,
                "stats": {k: self.session[k] for k in ("success", "failed", "skipped")},
                "pending": self.session["pending"],
                # 每日额度：跨程序重启保留，每提交一次兑换 +1（成功失败都算）
                # ⚠️ 按**服务器日**统计（[04:00, 次日04:00)），不是自然日 ——
                #    游戏服务器每天 04:00 重置「今日尝试次数」。
                "daily_used": daily_limiter.count(),
                "daily_limit": limit,
                "daily_remaining": daily_limiter.remaining(limit),
                "daily_day": daily_limiter.today(),
                "daily_reset_at": daily_limiter.reset_at().isoformat(
                    timespec="seconds"),
                # 撞到游戏限流（今日尝试次数用完）→ 界面显示醒目提示条
                "blocked": self.blocked,
                "blocked_remaining": self.blocked_remaining,
                "interval": float(config.get("redeem.interval_between_codes", 5.0) or 5.0),
                "background": bool(config.get("window.background_mode", False)),
                "input_method": "post",
                "float_visible": bool(self._float.visible) if self._float else False,
                "float_available": self._float_ok,
                # 真后台能力诊断：能否抓到干净的游戏画面
                "capture": self._capture_diag(),
                "last_id": self._seq,
                # 版本号：侧边栏和「关于」区块都从这里取（唯一来源 app/version.py）
                "version": VERSION_DISPLAY,
            }

    def version_info(self) -> Dict[str, Any]:
        """版本 / 作者 / 联系方式 —— 给界面「关于」区块用。"""
        return {
            "version": VERSION_DISPLAY,
            "version_number": VERSION,
            "name": APP_NAME,
            "subtitle": APP_SUBTITLE,
            "author": AUTHOR,
            "copyright": f"© 版权所有 {COPYRIGHT_YEAR}, {AUTHOR}",
            "qq": CONTACT_QQ,
            "github_url": GITHUB_URL,
            "github_user": GITHUB_USER,
        }

    def start(self) -> bool:
        if self.redeemer.is_running():
            return False
        if self.session["pending"] == 0:
            # 兼容直接调 /api/start 的情况：按当前待兑换数初始化
            n = len(codebook.pending(
                server=str(config.get("redeem.server", "cn")), skip_used=True))
            self.begin_batch(n)
        self._float_show()
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()
        return True

    def _run(self):
        try:
            server = str(config.get("redeem.server", "cn"))
            self.redeemer.run(server=server)
        except Exception:
            self.push_log(f"任务线程异常:\n{traceback.format_exc()}", LogLevel.ERROR)
        finally:
            self.finish_batch()
            self._float_hide()

    def stop(self) -> None:
        self.finish_batch()  # 取消后待兑换立刻归零
        self.redeemer.stop()


state = AppState()


class APIHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(GUI_DIR), **kwargs)

    def log_message(self, fmt, *args):
        pass  # 静默访问日志

    def end_headers(self):
        # 关键：HTML/CSS/JS 一律不缓存。以前改了 app.js 但页面仍显示旧模板清单，
        # 就是 Edge 用了磁盘缓存。这里统一禁缓存，改完代码重启程序即可生效。
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    # ---------- GET ----------
    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        # /static/* 映射到模板目录（用于预览截图/模板图）
        if path.startswith("/static/"):
            fname = path[len("/static/"):]
            # 先找可写目录（截图落盘处），再找只读的打包内置模板目录
            fpath = None
            for base in (CAPTURE_DIR, TEMPLATE_DIR):
                cand = base / fname
                if cand.exists() and cand.is_file():
                    fpath = cand
                    break
            if fpath is not None:
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(fpath.stat().st_size))
                self.end_headers()
                self.wfile.write(fpath.read_bytes())
            else:
                self.send_error(404)
            return
        if path == "/api/state":
            qs = parse_qs(parsed.query)
            since = int(qs.get("since", ["0"])[0])
            self._json(state.log_snapshot(since))
            return
        if path == "/api/config":
            self._json(config.all())
            return
        if path == "/api/version":
            # 版本 / 作者 / 联系方式：界面「关于」区块用
            self._json(state.version_info())
            return
        if path == "/api/codes":
            self._json({
                "codes": codebook.all(),
                "used": codebook.used_all(),
                # 带结果的已用记录（界面按结果着色用）
                "used_records": codebook.used_records(),
                # 待兑换库：还没兑换成功、也没过期的码（不限服务器）
                "pending": codebook.pending_all(),
                # 码库合并视图：每个码带 status，供「待兑换库」卡片渲染
                "library": codebook.library_view(),
            })
            return
        if path == "/api/screenshot":
            p = CAPTURE_DIR / "_preview.png"
            detail: dict = {}
            ok = snapshot(p, detail)
            resp = {"ok": ok, "url": "/static/_preview.png" if ok else None}
            resp.update(detail)
            self._json(resp)
            return
        return super().do_GET()

    # ---------- POST ----------
    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            body = {}

        try:
            if path == "/api/start":
                started = state.start()
                self._json({"ok": started, "message": "任务已启动" if started else "任务已在运行"})
            elif path == "/api/stop":
                state.stop()
                self._json({"ok": True, "message": "已发送停止指令"})
            elif path == "/api/stats/reset":
                # 「清空显示」：日志显示与四个统计框一起归零
                state.reset_stats()
                self._json({"ok": True})
            elif path == "/api/floatlog":
                # 手动显示/隐藏悬浮日志窗，以及面板上的其它操作
                action = str(body.get("action", "toggle"))
                if action == "hide":
                    state._float_hide()
                    visible = False
                elif action == "show":
                    state._float_show(force=True)
                    visible = bool(state._float.visible) if state._float else False
                elif action == "toggle":
                    visible = state.float_toggle()
                else:
                    # reset_size / topmost / through —— 需要实例存在
                    fl = state._ensure_float()
                    if fl is None:
                        self._json({"ok": False, "available": False,
                                    "error": "悬浮窗不可用"})
                        return
                    if action == "reset_size":
                        fl.reset_size()
                    elif action == "topmost":
                        on = body.get("on")
                        fl.set_topmost((not fl._topmost) if on is None
                                       else bool(on))
                    elif action == "through":
                        on = body.get("on")
                        fl.set_click_through((not fl._click_through)
                                             if on is None else bool(on))
                    visible = bool(fl.visible)
                self._json({"ok": True, "visible": visible,
                            "available": state._float_ok})
            elif path == "/api/config":
                config.update_many(body)
                self._json({"ok": True, "config": config.all()})
            elif path == "/api/codes/add":
                n = codebook.add_many(
                    body.get("codes", []),
                    body.get("server", "cn"),
                    body.get("expires_at"),
                )
                self._json({"ok": True, "added": n})
            elif path == "/api/codes/redeem-now":
                # 一步式：粘贴的码并入码库并立即启动兑换（原子，避免多次请求竞态）
                # 请求格式：{ codes: ["码1","码2",...], expires_at: "YYYY-MM-DD" 或 null }
                #   codes      —— 已经由前端按 空白/逗号/分号 拆分好的一批兑换码
                #                 **可以为空** —— 空表示「直接兑换待兑换库里已有的码」
                #                 （比如今天撞墙了、明天继续兑剩下的）
                #   expires_at —— 可选；填了则对【本批新码】统一设同一个截止时间
                # ⚠️ 用 merge 而不是 replace：撞墙后剩下的码要留在库里等明天继续，
                #    粘贴新码不能把它们冲掉（用户硬性要求：剩余码必须保留）。
                codes = body.get("codes", [])
                date_val = body.get("expires_at")
                expires_at = f"{date_val}T23:59:59+08:00" if date_val else None
                server = str(config.get("redeem.server", "cn"))
                if state.redeemer.is_running():
                    self._json({"ok": False, "message": "任务已在运行，请先停止"})
                    return
                n = codebook.merge(codes, server, expires_at)
                # 库里真正「还没出结果」的码（不含已过期的）
                pending_now = [c for c in codebook.library_view()
                               if c.get("status", "pending") == "pending"]
                if not pending_now:
                    if n == 0:
                        self._json({"ok": False,
                                    "message": "没有可兑换的码：请粘贴兑换码，"
                                               "或先往待兑换库里加码"})
                        return
                    self._json({"ok": False, "message": "没有可兑换的码"})
                    return
                # 新批次：统计框先整体归零，待兑换 = 库里实际待兑换的总数
                total = len(pending_now)
                state.begin_batch(total)
                started = state.start()
                msg = ("已开始兑换" if started else "任务已在运行") + f"（待兑换 {total} 个码）"
                self._json({"ok": started, "message": msg, "count": total,
                            "added": n})
            elif path == "/api/codes/remove":
                self._json({"ok": codebook.remove(body.get("code", "")), "codes": codebook.all()})
            elif path == "/api/codes/clear":
                codebook.clear()
                self._json({"ok": True})
            elif path == "/api/codes/clear_used":
                codebook.clear_used()
                self._json({"ok": True, "used": codebook.used_all()})
            elif path == "/api/blocked/dismiss":
                # 用户手动忽略限流提示（万一模板误判还想继续试）。
                # 只清提示，**不清每日额度计数** —— 服务器那边的限制还在。
                with state.lock:
                    state.blocked = False
                    state.blocked_remaining = 0
                    state.blocked_at = ""
                    state.blocked_reset_at = ""
                blocked_state.clear()
                self._json({"ok": True})
            elif path == "/api/capture":
                name = body.get("name", "shot")
                name = "".join(c for c in name if c.isalnum() or c in "_-")
                p = CAPTURE_DIR / f"{name}.png"
                detail: dict = {}
                ok = snapshot(p, detail)
                self._json({"ok": ok, "name": p.name, **detail})
            else:
                self._json({"ok": False, "error": "unknown endpoint"}, 404)
        except Exception as e:
            self._json({"ok": False, "error": str(e)}, 500)

    def _json(self, obj: Any, code: int = 200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve():
    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    # 清理历史遗留：早期版本把已兑换成功的码留在 codes.json 里，
    # 导致「待兑换库」列出一堆早就处理过的码。启动时清一次。
    try:
        n = codebook.purge_processed()
        if n:
            state.push_log(
                f"已清理待兑换库中 {n} 个历史遗留的已处理兑换码", LogLevel.INFO)
    except Exception:
        pass
    try:
        import ctypes
        if ctypes.windll.shell32.IsUserAnAdmin() == 0:
            state.push_log(
                "权限提示：当前程序不是管理员权限。若鸣潮是管理员运行，Windows 会拦截后台截图和点击。"
                "请关闭程序后重新以管理员身份运行（exe 会自动弹 UAC 提权；若被拒绝，"
                "可右键「启动工具.bat」→ 以管理员身份运行）。",
                LogLevel.WARN,
            )
    except Exception:
        pass
    port = int(config.get("ui.port", 8759))
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), APIHandler)
    except OSError as e:
        # 关键：端口被占（残留进程/重复实例）时必须弹窗明说，
        # 否则界面窗口打开却连不上后端，用户只会看到"一切照旧有 bug"。
        msg = (
            f"启动失败：端口 {port} 已被占用（{e}）。\n\n"
            "多半是有一个没退干净的旧程序占着端口。\n"
            "请打开任务管理器，结束所有 python.exe / pythonw.exe 进程，\n"
            "然后重新双击「启动工具.bat」。"
        )
        print(f"[FATAL] {msg}", flush=True)
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, msg, "鸣潮自动兑换工具 - 启动失败", 0x30)
        except Exception:
            pass
        import os
        os._exit(1)
    state.push_log(f"服务已启动: http://127.0.0.1:{port}", LogLevel.OK)
    state.push_log("请确认游戏已打开并登录角色（联觉等级≥2），进入游戏内任意界面。", LogLevel.INFO)
    httpd.serve_forever()


if __name__ == "__main__":
    serve()
