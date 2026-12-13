# -*- coding: utf-8 -*-
"""本地 HTTP 服务：API + 静态 GUI 托管。

前端通过 /api/events 的 SSE 长连接接收日志与统计（v0.6.0 起替代 1 秒轮询，
空闲零流量）；/api/state 保留为不支持 EventSource 时的兜底轮询。
"""
from __future__ import annotations

import json
import os
import re
import select
import socket
import subprocess
import logging
import threading
import time
import traceback
from collections import deque
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Deque, Dict
from urllib.parse import parse_qs, unquote, urlparse

from .config import BAD_VALUES as _BAD_CONFIG_VALUES
from .config import config
from .codes import codebook
from .core import LogLevel, Redeemer, snapshot
from .daily import daily_limiter
from .blocked import blocked_state

try:  # 悬浮日志窗依赖 pywin32，缺了就降级（不影响主功能）
    from .floatlog import FloatingLog
except Exception:  # pragma: no cover
    FloatingLog = None

from .core import _LazyDir
from .paths import ROOT, capture_out_dir, gui_dir, templates_dir, is_frozen
from .version import (
    APP_NAME, APP_SUBTITLE, AUTHOR, CONTACT_QQ, COPYRIGHT_YEAR,
    GITHUB_REPO, GITHUB_URL, GITHUB_USER, LICENSE_NAME, VERSION, VERSION_DISPLAY,
)

GUI_DIR = gui_dir()
CAPTURE_DIR = capture_out_dir()    # 可写：截图落盘
TEMPLATE_DIR = _LazyDir()          # 只读：模板（可能是打包内置的那份）

MAX_LOG = 400


class AppState:
    def __init__(self):
        self.lock = threading.RLock()
        self.logs: Deque[Dict[str, str]] = deque(maxlen=MAX_LOG)
        self._seq = 0
        # 四个统计框的【唯一数据源】。
        # 不再从日志或 codebook.pending 现算——那会导致兑换完/取消后"待兑换"还挂着数字。
        # abnormal = 本批「没拿到游戏结果」的码数（技术问题：没提交成功/结果没认出来），
        # 它**不进**「失败」框——失败专指游戏判定码无效/已过期。
        self.session = {"success": 0, "failed": 0, "skipped": 0, "pending": 0,
                        "abnormal": 0}
        # 撞到游戏限流（今日尝试次数用完）时的状态，界面要显示醒目提示条。
        # remaining = 保留在待兑换库里的码数
        # blocked_at / reset_at —— 状态**持久化**在 data/blocked_state.json，
        # 重启软件后红条依然在，直到服务器时间次日 04:00 自动解除。
        self.blocked = False
        self.blocked_remaining = 0
        self.blocked_at = ""
        self.blocked_reset_at = ""
        self.redeemer = Redeemer(log=self.push_log, on_result=self.on_result,
                                  on_daily_limit=self.on_daily_limit,
                                  on_blocked=self.on_blocked,
                                  on_abnormal=self.on_abnormal)
        self._worker: threading.Thread | None = None
        # 悬浮日志窗（阶段二）：与网页日志同源，游戏在前台也能看到进度
        self._float = None
        self._float_ok = FloatingLog is not None
        # 启动时把上次撞墙的状态读回来（进程重启不丢红条）
        self._load_blocked()

    # ---------- 撞墙状态（持久化） ----------
    def _load_blocked(self) -> None:
        """从磁盘恢复撞墙状态。

        blocked_state.current() 会在过了服务器 04:00 日切点后自动返回 None
        并清掉文件 —— 所以重启后如果已经过了 04:00，红条不会回来。
        """
        with self.lock:
            st = blocked_state.current()
            if not st:
                self.blocked = False
                self.blocked_remaining = 0
                self.blocked_at = ""
                self.blocked_reset_at = ""
                return
            self.blocked = True
            self.blocked_at = str(st.get("blocked_at") or "")
            self.blocked_reset_at = str(st.get("reset_at") or "")
            self.blocked_remaining = self._pending_count(
                int(st.get("remaining") or 0))
            self.push_log(
                f"检测到上次撞到游戏限流（{self.blocked_at}），"
                f"服务器时间 {self.blocked_reset_at[:16].replace('T', ' ')} 后自动恢复兑换",
                LogLevel.WARN)

    def _pending_count(self, fallback: int = 0) -> int:
        """待兑换库里还剩多少个码（优先按码库实算，存的值只作兜底）。"""
        try:
            n = len(codebook.pending(
                server=str(config.get("redeem.server", "cn")), skip_used=True,
                account=_acc_id()))
            return n if n > 0 else max(0, int(fallback or 0))
        except Exception:
            return max(0, int(fallback or 0))

    # ---------- 批次统计（供界面四个框显示） ----------
    def begin_batch(self, n: int) -> None:
        """粘贴一批码时调用：待兑换=n，其余归零。

        注意：**不清撞墙状态**。撞墙是服务器侧的每日限制，
        换一批码照样撞；红条要一直挂到次日 04:00 才自动消失。
        """
        with self.lock:
            self.session = {
                "success": 0, "failed": 0, "skipped": 0, "abnormal": 0,
                "pending": max(0, int(n or 0)),
            }

    def on_result(self, outcome: str) -> None:
        """每出现一个兑换结果：对应计数 +1，待兑换 -1。"""
        if outcome not in ("success", "failed", "skipped"):
            return
        with self.lock:
            self.session[outcome] = self.session.get(outcome, 0) + 1
            self.session["pending"] = max(0, self.session["pending"] - 1)

    def on_abnormal(self, outcome: str) -> None:
        """技术性失败 / 结果未知：只记账，**不减少待兑换、不算失败**。

        码还留在待兑换库里（下次会再试），所以 pending 不动；
        单独一个 abnormal 计数，界面用小字提示「N 个码没拿到结果」。
        """
        with self.lock:
            self.session["abnormal"] = self.session.get("abnormal", 0) + 1

    def finish_batch(self) -> None:
        """兑换完成或中途取消：待兑换必须归零，不留下悬空数字。

        例外：**撞到限流暂停**时不能归零 —— 剩余的码确实还留在待兑换库里，
        待兑换数应该如实显示，否则用户以为码丢了。
        """
        with self.lock:
            if not self.blocked:
                self.session["pending"] = 0

    def on_daily_limit(self, used: int, limit: int) -> None:
        """达到每日兑换上限时回调（界面高亮提示）。"""
        with self.lock:
            self.session["daily_used"] = used
            self.session["daily_limit"] = limit

    def on_blocked(self, remaining: int) -> None:
        """撞到游戏限流：任务暂停，剩余码保留在待兑换库。

        这里**落盘**：进程退出后重启，红条依然在，直到次日 04:00。
        """
        with self.lock:
            st = blocked_state.mark_blocked(remaining)
            self.blocked = True
            self.blocked_remaining = self._pending_count(remaining)
            self.blocked_at = str(st.get("blocked_at") or "")
            self.blocked_reset_at = str(st.get("reset_at") or "")

    def reset_stats(self) -> None:
        """清空日志 / 新批次 / 程序重启：四个框全部归零。"""
        with self.lock:
            self.session = {"success": 0, "failed": 0, "skipped": 0, "pending": 0,
                            "abnormal": 0}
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
        """显示悬浮窗。

        force=True  = 手动打开（界面按钮），一定生效；
        force=False = 任务开始时自动打开，受设置 `ui.floatlog_auto_show` 控制。
        """
        if not self._float_ok or FloatingLog is None:
            return
        if not force and not bool(config.get("ui.floatlog_auto_show", True)):
            return
        try:
            fl = self._ensure_float()
            if fl is None:
                return
            fl.show()
        except Exception:
            self._float_ok = False

    def _float_hide(self, force: bool = False) -> None:
        if self._float is None:
            return
        # v0.7.0：停止后是否自动隐藏可配；force=True（手动关/程序退出）永远生效
        if not force and not bool(config.get("ui.floatlog_auto_hide", True)):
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

    def log_snapshot(self, since: int = 0) -> Dict[str, Any]:
        limit = config.get_int("redeem.daily_limit", 0) or 0
        # 配置里填错的值（例如 daily_limit: 十次）会被 Config._coerce 记进
        # BAD_VALUES。这里取走并推进界面日志 —— 否则「填错一个字 →
        # 界面数字和日志全卡住不动」这件事，用户永远查不出原因，
        # 只会以为软件坏了。必须放在拿锁之前（push_log 自己会拿锁）。
        while _BAD_CONFIG_VALUES:
            self.push_log(_BAD_CONFIG_VALUES.pop(0), LogLevel.WARN)
        # 每次读状态都刷新一次撞墙状态：过了服务器 04:00 日切点就自动解除。
        with self.lock:
            if self.blocked:
                st = blocked_state.current()
                if not st:
                    self.blocked = False
                    self.blocked_remaining = 0
                    self.blocked_at = ""
                    self.blocked_reset_at = ""
                else:
                    self.blocked_reset_at = str(st.get("reset_at") or "")
                    self.blocked_remaining = self._pending_count(
                        int(st.get("remaining") or 0))
            items = [x for x in self.logs if int(x["id"]) > since]
            return {
                "state": self.redeemer.state.value,
                # 用 is_busy（含 STOPPING）：停止中也要让界面显示忙、按钮禁用，
                # 否则用户能再点一次「立即兑换」而起第二个线程。
                "running": self.redeemer.is_busy(),
                "logs": items,
                "stats": {k: self.session[k] for k in ("success", "failed", "skipped")},
                "pending": self.session["pending"],
                # 本批没拿到游戏结果的码数（技术问题，**不算失败**）
                "abnormal": self.session.get("abnormal", 0),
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
                "blocked_at": self.blocked_at,
                "blocked_reset_at": self.blocked_reset_at,
                "interval": config.get_float("redeem.interval_between_codes", 5.0) or 5.0,
                "float_visible": bool(self._float.visible) if self._float else False,
                "float_available": self._float_ok,
                # 悬浮窗详细状态（位置/大小/置顶/穿透/收起），供网页右侧说明面板显示
                "float_info": (self._float.info() if self._float else {
                    "visible": False, "topmost": True, "click_through": False,
                    "collapsed": False,
                    "pos": {"x": 0, "y": 0, "w": 0, "h": 0},
                }),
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
            "copyright": f"© {COPYRIGHT_YEAR} {AUTHOR} · {LICENSE_NAME}",
            "license": LICENSE_NAME,
            "qq": CONTACT_QQ,
            "github_url": GITHUB_URL,
            "github_user": GITHUB_USER,
        }

    def start(self) -> bool:
        # 互斥要覆盖 STOPPING：点了停止后线程还要收尾（关弹窗、领奖最多十几秒），
        # 这期间再启动就会出现两个线程同时抢剪贴板、同时点游戏弹窗。
        # 另外还要看上一个 worker 线程是否真的退出了（状态可能被旧线程写回 IDLE）。
        if self.redeemer.is_busy() or (
                self._worker is not None and self._worker.is_alive()):
            return False
        if self.session["pending"] == 0:
            # 兼容直接调 /api/start 的情况：按当前待兑换数初始化
            n = len(codebook.pending(
                server=str(config.get("redeem.server", "cn")), skip_used=True,
                account=_acc_id()))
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


# ---------------------------------------------------------------- 日志目录
def open_logs_dir() -> tuple:
    """用资源管理器打开 logs 目录，返回 (ok, message)。

    为什么单独做一个接口：`logs/` 里除了 `app.log`（启动信息+崩溃堆栈）还有
    `result_<兑换码>.png`（每次兑换的结果截图，事后核对用）。让用户自己一层层
    点进程序目录去找太麻烦，界面上给个按钮直接跳过去。

    优先 `os.startfile`（走系统默认关联，最稳）；失败再退回 `explorer`。
    """
    d = ROOT / "logs"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return False, f"日志目录无法创建：{e}"
    try:
        os.startfile(str(d))  # type: ignore[attr-defined]
        return True, str(d)
    except Exception:
        pass
    try:
        subprocess.Popen(["explorer", str(d)])
        return True, str(d)
    except Exception as e:
        return False, f"打开日志目录失败：{e}"


# ---------------------------------------------------------------- 检查更新
def _ver_tuple(text: str) -> tuple:
    """"v0.6.0" / "0.6" → (0, 6, 0)，用于比较大小。解析不出的段按 0 算。

    不再截断到前 3 段：以前 `v0.11.1.1` 和 `0.11.1` 会被判成相等，
    第四段的新版本就漏报了。补齐到 4 段再比。
    """
    nums = []
    for part in str(text or "").lstrip("vV").replace("-", ".").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        nums.append(int(digits) if digits else 0)
    while len(nums) < 4:
        nums.append(0)
    return tuple(nums[:4])


def check_update() -> Dict[str, Any]:
    """查 GitHub 最新 Release，和本地版本比较。

    返回 {ok, current, latest, has_update, url, message}。
    网络不通 / 仓库还没发 Release 时 ok=False，message 是给人看的一句话
    —— 界面和托盘直接显示它，不要把异常抛给调用方。
    """
    import urllib.request

    current = VERSION
    api = f"https://api.github.com/repos/{GITHUB_USER}/{GITHUB_REPO}/releases/latest"
    try:
        req = urllib.request.Request(api, headers={
            "User-Agent": "WuWaAutoRedeem",
            "Accept": "application/vnd.github+json",
        })
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as e:
        return {
            "ok": False,
            "current": current,
            "latest": None,
            "has_update": False,
            "url": GITHUB_URL,
            "message": "暂时查不到更新（GitHub 仓库可能还没发布 Release，或网络不通）",
            "error": str(e)[:120],
        }

    # 下面这段以前在 try 之外：代理/门户返回 JSON 数组或字符串时
    # data.get 会抛 AttributeError 逃出 check_update，而 do_GET 又没有兜底，
    # 连接直接被重置 —— 界面只会显示「检查更新失败：服务无响应」。
    try:
        if not isinstance(data, dict):
            raise ValueError("GitHub 返回的不是对象")
        tag = str(data.get("tag_name") or "").strip().lstrip("vV")
        url = str(data.get("html_url") or GITHUB_URL)
    except Exception as e:
        return {
            "ok": False,
            "current": current,
            "latest": None,
            "has_update": False,
            "url": GITHUB_URL,
            "message": "GitHub 返回的数据格式异常，稍后再试",
            "error": str(e)[:120],
        }
    if not tag:
        return {
            "ok": False,
            "current": current,
            "latest": None,
            "has_update": False,
            "url": GITHUB_URL,
            "message": "最新 Release 没有版本号，无法比较",
        }
    # 预发布版（rc/beta/alpha）不当作「有更新」推送，否则正式版用户会被
    # 提示去下测试版。
    if re.search(r"[-+](rc|beta|alpha|preview|dev)\d*$", tag, re.I):
        return {
            "ok": True,
            "current": current,
            "latest": f"v{tag}",
            "has_update": False,
            "url": url,
            "message": f"最新是测试版 v{tag}，当前 v{current} 已是正式版",
        }
    has = _ver_tuple(tag) > _ver_tuple(current)
    return {
        "ok": True,
        "current": current,
        "latest": f"v{tag}",
        "has_update": has,
        "url": url,
        "message": (f"发现新版本 v{tag}（当前 v{current}）" if has
                    else f"已是最新版本 v{current}"),
    }



# ---- 软件内自动更新（v0.11.8）：后台下载 + 用户确认后换文件重启 --------------

_shutdown_hook = None  # main.py 注册：正常退出收尾（任务/浏览器/托盘）

_update_job: Dict[str, Any] = {"state": "idle"}
_update_lock = threading.Lock()


def _update_job_snapshot() -> Dict[str, Any]:
    with _update_lock:
        return dict(_update_job)


logger = logging.getLogger("wuwaa.server")

_startup_check: Dict[str, Any] = {"done": False}


def _auto_check_once() -> None:
    """服务启动后自动检查一次更新（用户要求：有新版弹窗指引，无新版也提示）。"""
    global _startup_check
    try:
        from .updater import latest_release
        info = latest_release()
        current = VERSION
        has = bool(info and info.get("version") and info["version"] != current)
        _startup_check = {"done": True, "has_update": has, "latest": (info or {}).get("version") or "",
                          "current": current, "notes": (info or {}).get("notes") or []}
        logger.info("startup update check: current=%s latest=%s has_update=%s",
                    current, _startup_check["latest"], has)
    except Exception as exc:
        _startup_check = {"done": True, "has_update": False, "error": str(exc)}
        logger.warning("startup update check failed: %s", exc)


def _update_start(body: dict | None = None) -> Dict[str, Any]:
    """启动后台下载。已在下载/已就绪时直接返回当前状态。body 可带 {"source": "cnb"} 等。"""
    global _update_job
    with _update_lock:
        job = dict(_update_job)
    if job.get("state") in ("downloading", "ready"):
        return {"ok": True, **job}
    if not is_frozen() and os.environ.get("WUWA_UPDATE_SOURCE") is None:
        # 源码开发机默认不启用软件内更新（防止把工作树切坏），可用
        # WUWA_UPDATE_SOURCE=allow 强制放开做联调。
        return {"ok": False, "message": "开发环境不启用软件内更新（用 git 更新）"}

    chosen = (body or {}).get("source") or ""
    if chosen not in ("", "github", "cnb", "atomgit"):
        chosen = ""

    def worker():
        global _update_job
        try:
            from .updater import latest_release, start_update
            info = latest_release()
            if not info:
                raise RuntimeError("暂时查不到更新（网络不通或还没有发布）")
            if _ver_tuple(info["version"]) <= _ver_tuple(VERSION):
                with _update_lock:
                    _update_job = {"state": "idle", "message": f"已是最新版本 v{VERSION}"}
                return
            with _update_lock:
                _update_job = {"state": "downloading", "latest": f"v{info['version']}",
                               "got": 0, "total": (info["assets"] and next(iter(info["assets"].values())) or {}).get("size", 0)}
            def progress(got, total):
                with _update_lock:
                    if _update_job.get("state") == "downloading":
                        _update_job["got"], _update_job["total"] = got, total
            helper = start_update(info, progress=progress, source=chosen)
            with _update_lock:
                _update_job = {"state": "ready", "latest": f"v{info['version']}",
                               "helper": str(helper),
                               "message": f"v{info['version']} 已下载，确认后程序将退出并自动更新重启"}
        except Exception as e:
            with _update_lock:
                _update_job = {"state": "error", "message": f"更新失败：{e}"}

    threading.Thread(target=worker, daemon=True).start()
    with _update_lock:
        return {"ok": True, **dict(_update_job)}


def _update_apply() -> Dict[str, Any]:
    with _update_lock:
        job = dict(_update_job)
    if job.get("state") != "ready":
        return {"ok": False, "message": "还没有下载好的更新"}
    from .updater import spawn_helper
    helper = Path(job["helper"])
    if not helper.is_file():
        with _update_lock:
            _update_job = {"state": "error", "message": "换文件脚本丢失，请重新检查更新"}
        return {"ok": False, "message": "换文件脚本丢失，请重新检查更新"}
    spawn_helper(helper)
    # 回包给界面后再走正常退出流程（_shutdown 会收尾任务/浏览器并退出进程，
    # 分离的换文件脚本等本进程退出后接管）
    def _exit_soon():
        time.sleep(1.0)
        hook = globals().get("_shutdown_hook")
        if callable(hook):
            hook("已退出（自动更新接管中）")
        else:  # 没有注册钩子（理论上不会走到）：至少停掉任务再退
            try:
                state.stop()
            except Exception:
                pass
            os._exit(0)
    threading.Thread(target=_exit_soon, daemon=True).start()
    return {"ok": True, "message": "程序即将退出并自动更新重启"}

# 数值配置项的合法范围（闭区间）。以前 /api/config 完全不校验，
# 设置页把输入框清空会得到 Number("")=0：ui.port=0 会让服务绑随机端口
# 而 main.py 仍用 0 拼 URL，界面直接打不开；NaN 更会让 serve() 线程静默死掉。
_NUM_RANGES: Dict[str, tuple] = {
    "ui.port": (1, 65535),
    "redeem.delay_after_click": (0.0, 30.0),
    "redeem.delay_after_input": (0.0, 30.0),
    "redeem.per_code_timeout": (1.0, 300.0),
    "redeem.interval_between_codes": (0.0, 600.0),
    "redeem.daily_limit": (0, 9999),
    "redeem.scroll_down_steps": (0, 60),
    "redeem.recognition_threshold": (0.0, 1.0),
    "redeem.confirm_frames": (1, 10),
    "redeem.claim_wait_timeout": (0.0, 300.0),
    "redeem.claim_settle_delay": (0.0, 120.0),
    "storage.keep_result_shots": (0, 100000),
}

# 枚举项的合法取值
_ENUMS: Dict[str, tuple] = {
    "redeem.server": ("cn", "global"),
    "ui.theme": ("light", "dark"),
    "ui.close_action": ("quit", "tray"),
}


def _sanitize_config(body: Dict[str, Any]):
    """校验并规整设置页提交的键值。

    返回 (ok, message, applied)。只接受 DEFAULTS 里已知的键，
    未知键直接丢弃（避免把垃圾写进 config.yaml 触发注释丢失）。
    """
    from .config import DEFAULTS as _DEF

    applied: Dict[str, Any] = {}
    for key, raw in (body or {}).items():
        # 只认已知键
        node: Any = _DEF
        ok_key = True
        for part in str(key).split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                ok_key = False
                break
        if not ok_key:
            continue

        # 布尔
        if isinstance(node, bool):
            applied[key] = bool(raw)
            continue
        # 数值：先做类型与范围校验
        if isinstance(node, (int, float)) and not isinstance(node, bool):
            try:
                val = float(raw)
            except (TypeError, ValueError):
                return False, f"{key} 不是有效数字", {}
            if val != val or val in (float("inf"), float("-inf")):
                return False, f"{key} 不是有效数字", {}
            lo, hi = _NUM_RANGES.get(key, (None, None))
            if lo is not None and not (lo <= val <= hi):
                return False, f"{key} 必须在 {lo} ~ {hi} 之间", {}
            applied[key] = int(val) if isinstance(node, int) else val
            continue
        # 枚举
        if key in _ENUMS:
            sval = str(raw)
            if sval not in _ENUMS[key]:
                return False, f"{key} 取值无效", {}
            applied[key] = sval
            continue
        # 字符串
        applied[key] = str(raw)

    return True, "", applied


def _acc_id() -> str:
    """当前账号 id（只用于「已用/待兑换」的按账号过滤，失败返回空串）。"""
    try:
        from .accounts import accounts
        return str(accounts.current_account().get("id") or "")
    except Exception:
        return ""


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

    # ---------- SSE：状态实时推送 ----------
    def _chunk(self, data: bytes) -> None:
        """写一个 HTTP chunked 分片（浏览器按到达顺序解析）。"""
        self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
        self.wfile.flush()

    def _events(self, since: int) -> None:
        """GET /api/events：一条长连接，状态一变就推（v0.6.0 替代 1 秒轮询）。

        细节：
          - `since` = 客户端已有的最后一个日志 id，只补发比它新的日志；
          - 快照内容没变就不发（空闲时几乎零流量），每 15 秒发一个注释帧保活；
          - 单连接最长 1 小时，到点主动断开，浏览器 EventSource 会自动重连；
          - 用户关掉界面 → 写入抛 BrokenPipe → 退出循环，线程回收。
        """
        self.protocol_version = "HTTP/1.1"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        self.close_connection = True
        last_payload = ""
        last_ping = time.time()
        deadline = time.time() + 3600
        try:
            while time.time() < deadline:
                # 客户端（界面窗口）已经关掉了？空闲时我们不写数据，
                # 光靠 BrokenPipe 发现不了，会白占一个线程到 1 小时后。
                # 所以每轮 peek 一下 socket：可读且读到 b"" = 对端已关闭。
                try:
                    ready, _, _ = select.select([self.connection], [], [], 0)
                    if ready and not self.connection.recv(1, socket.MSG_PEEK):
                        break
                except Exception:
                    break
                snap = state.log_snapshot(since)
                since = int(snap.get("last_id") or since)
                payload = json.dumps(snap, ensure_ascii=False)
                if payload != last_payload:
                    last_payload = payload
                    self._chunk(f"data: {payload}\n\n".encode("utf-8"))
                if time.time() - last_ping > 15:
                    last_ping = time.time()
                    self._chunk(b": ping\n\n")
                time.sleep(0.4)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception:
            pass

    # ---------- GET ----------
    def _serve_index(self) -> None:
        """返回界面首页，并把 config 里的主题预先写进 <html data-theme>。

        为什么不让前端自己设：前端脚本在 body 末尾才执行，首屏已经用默认色
        渲染过一帧，选了浅色的人每次启动会先黑一下再变白。服务端注入之后
        第一帧就是对的。顺带让 ui.theme 真的生效 —— 它以前是个谁都没读取的
        配置项，改 config.yaml 完全没用。
        """
        try:
            html = (GUI_DIR / "index.html").read_text(encoding="utf-8")
        except OSError:
            self.send_error(404)
            return
        theme = "dark" if str(config.get("ui.theme", "light")).strip().lower() == "dark" else "light"
        # index.html 里静态写着 data-theme="light"（直接双击打开文件时的兜底），
        # 这里统一覆盖成 config.yaml 里的值。用正则而不是精确匹配整行 ——
        # 以前是 replace('<html lang="zh-CN">', ...)，只要有人给 <html> 多加一个
        # 属性（或者改了 lang），替换就静默失配，界面永远退回深色且毫无报错。
        html, n = re.subn(r'(<html[^>]*\sdata-theme=")[^"]*(")',
                          lambda m: f"{m.group(1)}{theme}{m.group(2)}", html, count=1)
        if not n:   # 连 data-theme 都没有（模板被改坏了）：直接补进去
            html = re.sub(r"<html\b([^>]*)>",
                          lambda m: f'<html{m.group(1)} data-theme="{theme}">', html, count=1)
        data = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        # 整体兜底：以前 do_GET 全程没有 try/except，任何一个分支抛异常
        # （比如更新检查拿到非预期的 JSON 结构）都会让连接被重置，
        # 界面只能显示「服务无响应」，根本猜不到是哪条接口坏了。
        try:
            self._do_GET()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            try:
                self._json({"ok": False, "message": "服务端处理请求时出错"},
                           code=500)
            except Exception:
                pass

    def _do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        # 首页单独处理：要按配置注入主题（见 _serve_index 的说明）
        if path in ("/", "/index.html"):
            self._serve_index()
            return
        # /static/* 映射到模板目录（用于预览截图/模板图）
        if path.startswith("/static/"):
            fname = unquote(path[len("/static/"):])
            # 只允许本目录下的 .png 文件。这里映射的是模板图/截图预览，
            # 不接受子路径或 ..，否则本地服务能被读走项目里的任意文件
            # （config.yaml、data/*.json 等）。虽然只监听 127.0.0.1，
            # 但同机任何网页都能发请求，仍要拦住。
            safe = (bool(fname) and fname.endswith(".png")
                    and "/" not in fname and "\\" not in fname
                    and ".." not in fname and Path(fname).name == fname)
            fpath = None
            if safe:
                for base in (CAPTURE_DIR, TEMPLATE_DIR):
                    try:
                        cand = (base / fname).resolve()
                        cand.relative_to(base.resolve())
                    except (ValueError, OSError):
                        continue
                    if cand.is_file():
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
        if path == "/api/events":
            qs = parse_qs(parsed.query)
            try:
                since = int(qs.get("since", ["0"])[0])
            except (TypeError, ValueError):
                since = 0
            self._events(since)
            return
        if path == "/api/update/check":
            # 「检查更新」按钮 / 托盘菜单共用
            self._json(check_update())
            return
        if path == "/api/update/status":
            # 软件内自动更新：后台下载任务的进度/结果
            self._json(_update_job_snapshot())
            return
        if path == "/api/state":
            qs = parse_qs(parsed.query)
            try:
                since = int(qs.get("since", ["0"])[0])
            except (TypeError, ValueError):
                since = 0
            self._json(state.log_snapshot(since))
            return
        if path == "/api/config":
            self._json(config.all())
            return
        if path == "/api/version":
            # 版本 / 作者 / 联系方式：界面「关于」区块用；附带启动自动检查结果
            payload = dict(state.version_info())
            # 始终带完整状态（含 done:false 的进行中）——v0.11.13 曾在未完成时
            # 返回 None，GUI 的轮询分支（sc && !sc.done）进不去，提示永不出现
            payload["startup_check"] = dict(_startup_check)
            self._json(payload)
            return
        if path == "/api/accounts":
            from .accounts import accounts as _acc
            self._json(_acc.snapshot())
            return
        if path == "/api/codes":
            self._json({
                "codes": codebook.all(),
                "used": codebook.used_all(_acc_id()),
                # 带结果的已用记录（界面按结果着色用）
                "used_records": codebook.used_records(),
                # 待兑换库：还没兑换成功、也没过期的码（不限服务器）
                "pending": codebook.pending_all(account=_acc_id()),
                # 码库合并视图：每个码带 status，供「待兑换库」卡片渲染
                "library": codebook.library_view(account=_acc_id()),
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
    def _same_origin(self) -> bool:
        """校验请求确实来自本机界面，而不是别的网页。

        为什么必须做：/api/codes/clear、/api/stop、/api/daily/reset 这些接口
        **不需要请求体**，浏览器里一个跨站 <form method=post> 就能触发
        （简单请求不触发 CORS 预检），等于任何网页都能清空用户的码库。
        """
        host = str(self.headers.get("Host") or "")
        # Host 必须精确等于本机回环地址（可带端口）。
        # 以前用 startswith 判断，「127.0.0.1.evil.com」这类 DNS rebinding
        # 域名也能混过第一道门（后面 Origin / Sec-Fetch-Site 校验仍会拦住，
        # 但第一道门就该关严）。"[::1]:8759" 去掉端口与方括号后是 "::1"。
        host_name = host.rsplit(":", 1)[0].strip("[]").lower() if host else ""
        if host_name not in ("127.0.0.1", "localhost", "::1"):
            return False
        origin = str(self.headers.get("Origin") or "")
        if origin:
            # 带 Origin 时必须与 Host 同源
            try:
                o = urlparse(origin)
                if o.hostname not in ("127.0.0.1", "localhost", "::1"):
                    return False
                if o.port is not None and f":{o.port}" not in host:
                    return False
            except Exception:
                return False
        # 现代浏览器跨站请求会带 Sec-Fetch-Site，直接据此拒绝
        site = str(self.headers.get("Sec-Fetch-Site") or "").lower()
        if site and site not in ("same-origin", "none"):
            return False
        return True

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        if not self._same_origin():
            self._json({"ok": False, "message": "拒绝跨站请求"}, status=403)
            return
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except (TypeError, ValueError):
            length = 0
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            body = {}
        if not isinstance(body, dict):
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
            elif path == "/api/daily/reset":
                # 「今日次数」手动重置：只清本地的尝试计数
                # （data/daily_usage.json 里当前服务器日的记录）。
                # ⚠️ 服务器那边的限流不受影响——这个按钮用于纠正本地
                #    计数错了 / 想主动撞一次墙确认的情况。
                day = daily_limiter.today()
                daily_limiter.reset()
                state.push_log(
                    f"已手动重置「今日次数」（服务器日 {day} 的计数已清零）。"
                    "注意：游戏服务器那边的限流状态不受此影响。", LogLevel.WARN)
                self._json({"ok": True, "daily_used": daily_limiter.count(),
                            "daily_limit": config.get_int("redeem.daily_limit", 0) or 0})
            elif path == "/api/update/start":
                # 软件内自动更新：后台线程下载并准备，界面轮询 /api/update/status
                self._json(_update_start(body))
                return
            elif path == "/api/update/apply":
                # 用户确认后：执行换文件脚本并按正常退出流程收尾重启
                self._json(_update_apply())
                return
            elif path == "/api/window/foreground":
                # 「切到鸣潮窗口」按钮：把游戏窗口切到前台，方便观察。
                # 只动窗口焦点，不影响后台流程（截图/点击仍走窗口消息）。
                from . import winctrl
                kw = str(config.get("window.title_keyword", "鸣潮"))
                win = winctrl.find_window(kw)
                if win is None:
                    self._json({"ok": False,
                                "message": f"未找到标题含「{kw}」的游戏窗口，请确认游戏已启动"})
                    return
                if winctrl.is_minimized(win.hwnd):
                    # 先还原再切前台，最小化窗口 SetForegroundWindow 会被拒绝
                    import win32gui, win32con
                    try:
                        win32gui.ShowWindow(win.hwnd, win32con.SW_RESTORE)
                    except Exception:
                        pass
                if winctrl.set_foreground(win.hwnd):
                    self._json({"ok": True, "message": f"已切换到：{win.title}"})
                else:
                    self._json({"ok": False, "message": "切换前台未确认成功（可手动点一下游戏窗口）"})
            elif path == "/api/window/theme":
                # 让系统标题栏跟随页面主题（Edge --app 的标题栏由 Windows 画，
                # 默认跟系统走；软件切浅色而系统是深色时，顶上会挂一条黑条）
                # 必须用 find_own_window：find_window 会排除工具自身窗口，
                # 而且 APP_NAME 不是窗口标题的子串，用它永远找不到（见 winctrl）。
                theme = str(body.get("theme", "dark"))
                try:
                    from . import winctrl
                    w = winctrl.find_own_window(APP_SUBTITLE)
                    ok = winctrl.set_dark_title_bar(w.hwnd, theme != "light") if w else False
                except Exception:
                    ok = False
                self._json({"ok": ok})
            elif path == "/api/logs/open":
                # 「运行日志」卡片右上角「日志目录」按钮：直接打开 logs 文件夹
                ok, msg = open_logs_dir()
                self._json({"ok": ok, "message": msg})
            elif path == "/api/floatlog":
                # 手动显示/隐藏悬浮日志窗，以及面板上的其它操作
                action = str(body.get("action", "toggle"))
                if action == "hide":
                    state._float_hide(force=True)   # 手动隐藏永远生效，不看配置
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
                ok, msg, applied = _sanitize_config(body)
                if not ok:
                    self._json({"ok": False, "message": msg}, code=400)
                    return
                config.update_many(applied)
                self._json({"ok": True, "config": config.all()})
            elif path == "/api/config/reset":
                # 一键恢复默认值：只重置前端指定的 key（设置页里那些），
                # 不动窗口/托盘等用户没在界面上改过的参数
                from .config import DEFAULTS as _DEF
                keys = body.get("keys") or []
                if isinstance(keys, str):
                    keys = [keys]
                keys = [k for k in keys if isinstance(k, str) and k]
                reset = {}
                for key in keys:
                    node = _DEF
                    ok = True
                    for part in str(key).split("."):
                        if isinstance(node, dict) and part in node:
                            node = node[part]
                        else:
                            ok = False
                            break
                    if ok:
                        reset[str(key)] = node
                if reset:
                    config.update_many(reset)
                self._json({"ok": bool(reset), "reset": list(reset.keys()),
                            "config": config.all()})
            elif path == "/api/accounts":
                # 账号增删切换。account 只是"已用记录的标签"，程序不切游戏登录态。
                from .accounts import accounts as _acc
                act = str(body.get("action") or "")
                snap = _acc.snapshot()
                snap.pop("ok", None)
                if act == "add":
                    acc = _acc.add(body.get("name", ""), body.get("server", "国服"),
                                   body.get("uid", ""), body.get("note", ""))
                    snap = _acc.snapshot()
                    snap.pop("ok", None)
                    self._json({"ok": True, "account": acc, **snap})
                elif act == "switch":
                    if state.redeemer.is_running():
                        self._json({"ok": False, "message": "任务运行中，先停止再切账号"})
                        return
                    target = str(body.get("id") or "")
                    ok = _acc.switch(target)
                    if ok:
                        # 每个账号一份码库：切号后待兑换库换成那个号自己的
                        try:
                            codebook.switch_account(target)
                        except Exception:
                            pass
                    snap = _acc.snapshot()
                    snap.pop("ok", None)
                    self._json({"ok": ok, **snap})
                elif act == "update":
                    ok = _acc.update(str(body.get("id") or ""), name=body.get("name"),
                                     server=body.get("server"), uid=body.get("uid"),
                                     note=body.get("note"))
                    self._json({"ok": ok})
                elif act == "delete":
                    if state.redeemer.is_running():
                        self._json({"ok": False, "message": "任务运行中，先停止再删除账号"})
                        return
                    target = str(body.get("id") or "")
                    ok, msg = _acc.remove(target)
                    removed = 0
                    if ok:
                        # 连锅端：这个账号的已用记录 + 码库一起清掉
                        try:
                            removed = codebook.purge_account(target)
                        except Exception:
                            removed = 0
                        # 删的要是当前账号，码库得跟着切到新的当前账号，
                        # 否则界面还挂在一个已经不存在的账号上
                        try:
                            codebook.switch_account(_acc.current)
                        except Exception:
                            pass
                    snap = _acc.snapshot()
                    snap.pop("ok", None)
                    self._json({"ok": ok, "message": msg, "removed_records": removed, **snap})
                else:
                    self._json({"ok": False, "message": "未知操作"})
                return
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
                pending_now = [c for c in codebook.library_view(account=_acc_id())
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
                # 只清当前账号：「已用兑换码」页是按账号过滤的，
                # 清全部会让 A 号点一下把 B 号的记录也删掉。
                codebook.clear_used(_acc_id())
                self._json({"ok": True, "used": codebook.used_all(_acc_id())})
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
        try:
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            # 客户端提前断开（刷新页面/关窗口）不算错误，否则日志会被刷屏
            pass


def serve():
    CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    # 启动即后台自动检查一次更新（v0.11.12）：结果在 /api/version 的
    # startup_check 字段里，界面开屏读取后弹提示（有新版给一键更新入口）。
    threading.Thread(target=_auto_check_once, daemon=True).start()
    # 清理历史遗留：早期版本把已兑换成功的码留在码库里，
    # 导致「待兑换库」列出一堆早就处理过的码。启动时清一次。
    # 显式传当前账号 id —— purge_processed 必须按账号过滤，
    # 否则会拿别的账号的已用记录把本账号刚粘贴的码删掉。
    try:
        n = codebook.purge_processed(_acc_id())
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
                "请关掉本程序再重新启动：exe 双击会自动弹 UAC 提权（选「是」）；"
                "源码运行则右键「启动工具.bat」→ 以管理员身份运行。",
                LogLevel.WARN,
            )
    except Exception:
        pass
    port = config.get_int("ui.port", 8759)
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", port), APIHandler)
    except OSError as e:
        # 关键：端口被占（残留进程/重复实例）时必须弹窗明说，
        # 否则界面窗口打开却连不上后端，用户只会看到"一切照旧有 bug"。
        msg = (
            f"启动失败：端口 {port} 已被占用（{e}）。\n\n"
            "多半是有一个没退干净的旧程序占着端口。\n"
            "请打开任务管理器，结束所有「WuWa Auto Redeem.exe」/ python.exe / pythonw.exe 进程，\n"
            "然后重新启动本程序。"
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
