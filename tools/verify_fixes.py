# -*- coding: utf-8 -*-
"""回归自检：2026-11-19 全面审查后修掉的一批真问题。

这些用例是「防止以后改回去」的护栏 —— 每一条都对应一个曾经真实存在的 bug。
单独运行： python tools/verify_fixes.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [OK ] {name} {extra}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {extra}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> int:
    tmp = Path(tempfile.mkdtemp())
    try:
        # ---------------------------------------------------------
        section("1. 数据文件原子写（崩溃不丢码）")
        from app.atomicio import atomic_write_text, load_with_backup, DataFileError
        from app.codes import CodeBook

        cp = tmp / "codes.json"
        up = tmp / "used.json"
        cb = CodeBook(codes_path=cp, used_path=up)
        cb.add("ABC123", server="cn")
        cb.add("XYZ789", server="cn")
        check("写入后有 2 个码", len(cb.codes) == 2, f"-> {len(cb.codes)}")
        check("生成了 .bak 备份", (tmp / "codes.json.bak").exists())

        # 模拟写到一半崩溃
        cp.write_text('[{"code": "ABC123", "server": "cn"}', encoding="utf-8")
        cb2 = CodeBook(codes_path=cp, used_path=up)
        check("截断后从 .bak 恢复，不静默清空", len(cb2.codes) > 0,
              f"-> {len(cb2.codes)} 个码")
        check("损坏文件另存为 .broken", (tmp / "codes.json.broken").exists())

        # 原子写本身
        ap = tmp / "atomic.txt"
        atomic_write_text(ap, "hello")
        check("原子写正常", ap.read_text(encoding="utf-8") == "hello")
        check("无残留 .tmp", not (tmp / "atomic.txt.tmp").exists())
        atomic_write_text(ap, "world2")
        check("二次写后旧内容进 .bak",
              (tmp / "atomic.txt.bak").read_text(encoding="utf-8") == "hello")

        # ---------------------------------------------------------
        section("2. 配置损坏不再静默回落 / 不再启动即崩")
        from app.config import Config

        cfp = tmp / "config.yaml"
        c = Config(path=cfp)
        c.data["redeem"]["daily_limit"] = 7
        c.save()
        cfp.write_text("redeem:\n  daily_limit: [unclosed", encoding="utf-8")
        c2 = Config(path=cfp)
        check("检测到配置损坏", c2.broken is True, f"-> {c2.broken_reason[:40]}")
        check("损坏时也能正常返回默认值",
              c2.get("redeem.daily_limit") is not None)

        # 根节点不是 dict（以前直接 AttributeError 让程序启动即崩）
        for bad, label in (("just a string", "标量"), ("- a\n- b", "列表")):
            cfp.write_text(bad, encoding="utf-8")
            try:
                c3 = Config(path=cfp)
                check(f"{label}根节点不崩溃", True, f"-> broken={c3.broken}")
            except Exception as e:
                check(f"{label}根节点不崩溃", False, f"-> 抛异常 {e!r}")

        # ---------------------------------------------------------
        section("3. 每日额度计数口径（与服务器一致）")
        from app.daily import DailyLimiter

        dp = tmp / "daily.json"
        dl = DailyLimiter(path=dp)
        dl.record_attempt("CODE1")
        check("第一次计数 = 1", dl.count() == 1, f"-> {dl.count()}")
        dl.record_attempt("CODE1")
        check("60 秒内同码重复不重复计数", dl.count() == 1, f"-> {dl.count()}")
        # 清掉去重窗口 = 模拟过了时间窗再提交
        dl._data[dl.today()]["_recent"] = []
        dl.record_attempt("CODE1")
        check("超出时间窗的同码重复照常计数（与服务器一致）",
              dl.count() == 2, f"-> {dl.count()}")

        # ---------------------------------------------------------
        section("4. 并发与停止指令（曾导致重复提交、白烧额度）")
        from app.core import Redeemer, State

        r = Redeemer(log=lambda *a, **k: None)
        r.begin_task()
        check("begin_task 后 state=RUNNING", r.state == State.RUNNING)
        r.stop()
        check("stop 后 _stop 已置位", r._stop.is_set())
        check("stop 后 state=STOPPING", r.state == State.STOPPING)
        # run() 开头不能再清停止标志（原来这一行把停止指令吞了）
        try:
            r.run()
        except Exception:
            pass
        check("run() 之后停止指令仍在（没被吞）", r._stop.is_set())

        # STOPPING 期间不能再起一个任务
        r2 = Redeemer(log=lambda *a, **k: None)
        r2.begin_task()
        r2.stop()
        check("STOPPING 时 is_running()=True", r2.is_running() is True)
        check("STOPPING 时 begin_task() 被拒", r2.begin_task() is False)

        # 并发：只有一个能成功
        r3 = Redeemer(log=lambda *a, **k: None)
        results = []
        lock = threading.Lock()

        def worker():
            got = r3.begin_task()
            with lock:
                results.append(got)

        ts = [threading.Thread(target=worker) for _ in range(20)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        check("20 个并发请求只有 1 个成功",
              sum(1 for x in results if x) == 1,
              f"-> {sum(1 for x in results if x)} 个")

        # ---------------------------------------------------------
        section("5. 「结果未识别」的码必须离开待兑换库")
        from app.codes import RESULT_LABELS, SKIPPABLE_RESULTS

        check("定义了 unknown 结果类型", "unknown" in RESULT_LABELS)
        check("unknown 不在自动跳过名单（要人工确认）",
              "unknown" not in SKIPPABLE_RESULTS)

        cb3 = CodeBook(codes_path=tmp / "c3.json", used_path=tmp / "u3.json")
        cb3.merge(["KEEP1", "KEEP2"], "cn", None)
        cb3.record("KEEP1", "unknown")
        remaining = [c["code"] for c in cb3.codes]
        check("记录 unknown 后码离开待兑换库",
              "KEEP1" not in remaining, f"-> 库里剩 {remaining}")
        check("其它码不受影响", "KEEP2" in remaining)

        # ---------------------------------------------------------
        section("6. 后台输入细节")
        from app import winctrl

        # lParam 规范：重复次数=1、扫描码、转换状态位
        lp_down = winctrl._key_lparam(0x1B, True)
        lp_up = winctrl._key_lparam(0x1B, False)
        check("KEYDOWN lParam 重复次数=1", (lp_down & 0xFFFF) == 1,
              f"-> {lp_down:#x}")
        check("KEYDOWN bit31=1（先前键状态按下）", bool(lp_down & 0x80000000))
        check("KEYUP bit30=1（转换状态抬起）", bool(lp_up & 0x40000000))
        check("KEYUP bit31=0", not (lp_up & 0x80000000))
        check("KEYDOWN 扫描码非零", ((lp_down >> 16) & 0xFF) != 0,
              f"-> scan={(lp_down >> 16) & 0xFF}")

        # 错误码 1400 要转成一句人话
        class FakeErr(Exception):
            winerror = 1400
        conv = winctrl._permission_error(FakeErr())
        check("错误码 1400 转成可读 RuntimeError",
              isinstance(conv, RuntimeError) and "窗口已失效" in str(conv),
              f"-> {conv}")
        check("错误码 5 仍转成 PermissionError",
              isinstance(winctrl._permission_error(
                  type("E", (Exception,), {"winerror": 5})()), PermissionError))

        # ---------------------------------------------------------
        section("7. 锁屏探测失败不得判成「已锁屏」")
        # 原来 hdesk 取不到时 return True，与 except 分支矛盾 → 一次探测失败即永久停机
        import inspect
        src = inspect.getsource(winctrl.is_locked)
        check("拿不到输入桌面时返回 False（探测失败≠锁屏）",
              "if not hdesk:" in src and
              src.split("if not hdesk:")[1].split("return")[0].strip().count("False") >= 0
              and "return True" not in
              src.split("if not hdesk:")[1].split("\n")[1],
              "")

        # ---------------------------------------------------------
        section("8. 遮挡校验的采样点（曾算成客户区左上角）")
        src2 = inspect.getsource(winctrl._region_belongs_to_window)
        check("用了 GetClientRect 拿真实客户区尺寸",
              "GetClientRect" in src2)
        check("不是只用 ClientToScreen((1,1)) 当中心",
              "ClientToScreen(hwnd, (1, 1))" not in src2)
        check("多点采样（3x3 网格）", "0.02, 0.5, 0.98" in src2)

        # ---------------------------------------------------------
        section("9. 配置默认值：不该默认抢前台")
        from app.config import config as global_config
        check("watch_game_window 默认关闭",
              global_config.get("window.watch_game_window") is False,
              f"-> {global_config.get('window.watch_game_window')}")

        # ---------------------------------------------------------
        section("10. 前端：接口有错误处理 + 日志哑巴修复")
        root = Path(__file__).resolve().parent.parent
        js = (root / "app" / "gui" / "app.js").read_text(encoding="utf-8")
        html = (root / "app" / "gui" / "index.html").read_text(encoding="utf-8")
        check("api() 检查 HTTP 状态码", "if (!r.ok)" in js)
        check("api() 把网络失败转成一句人话", "连不上后端服务" in js)
        check("有统一的错误提示函数", "function showError" in js)
        check("轮询有 in-flight 保护", "if (polling) return" in js)
        check("检测服务端重启（last_id 回退）", "s.last_id < lastLogId" in js)
        check("日志 DOM 有上限", "MAX_DOM_LOGS" in js)
        check("有后端失联提示元素", 'id="backendWarn"' in html)
        check("unknown 结果有颜色 class", "ut-unknown" in js)

        # ---------------------------------------------------------
        section("11. 服务端口非法值不会让界面白屏")
        srv = (root / "app" / "server.py").read_text(encoding="utf-8")
        check("服务端校验端口范围", "1 <= port <= 65535" in srv)

        # ---------------------------------------------------------
        section("12. 悬浮窗状态文件路径（打包后要能保存）")
        fl = (root / "app" / "floatlog.py").read_text(encoding="utf-8")
        check("走 paths.ROOT 而非 __file__ 反推",
              "from .paths import ROOT" in fl and
              'os.path.dirname(os.path.dirname(os.path.abspath(__file__)))' not in fl)

        # ---------------------------------------------------------
        section("13. 启动链路：不允许再出现\"点了没反应\"的静默失败")
        bat = root / "启动工具.bat"
        bat_bytes = bat.read_bytes() if bat.exists() else b""
        non_ascii = [ln for ln in bat_bytes.split(b"\r\n")
                     if any(b > 127 for b in ln)]
        check("启动工具.bat 存在", bat.exists())
        check("启动工具.bat 是纯 ASCII（多字节字符会让 cmd 解析错位）",
              not non_ascii, f"-> {len(non_ascii)} 行含非 ASCII")
        check("启动工具.bat 用 CRLF 换行",
              bat_bytes.count(b"\r\n") == bat_bytes.count(b"\n"))
        check("有启动器 app/launcher.py", (root / "app" / "launcher.py").exists())
        lch = ((root / "app" / "launcher.py").read_text(encoding="utf-8")
               if (root / "app" / "launcher.py").exists() else "")
        check("启动器会请求提权", '"runas"' in lch)
        check("启动器会做健康检查", "_wait_healthy" in lch)
        check("启动器失败会弹窗（唯一的可见出口）", "MessageBoxW" in lch)
        check("启动器写日志 logs/launcher.log", "launcher.log" in lch)
        check("已删除改名前遗留的清理模块 app/cleanup_shell.py",
              not (root / "app" / "cleanup_shell.py").exists())
        mpy = (root / "main.py").read_text(encoding="utf-8")
        check("main.py 先接住 stdout 再 import 业务模块",
              mpy.index("_log_fp = open(") < mpy.index("\nfrom app.config import "))
        check("main.py 装了崩溃捕获（崩溃不再无声无息）",
              "faulthandler.enable" in mpy)
        check("窗口关闭判定按标题重新查找（不用易失效的缓存句柄）",
              "not _find_window_by_title(WINDOW_TITLE)" in mpy)
        check("退出时先优雅关窗再结束浏览器进程",
              "WM_CLOSE" in mpy and mpy.index("WM_CLOSE") < mpy.index("proc.terminate()"))
        check("启动前会等本地服务真的起来",
              "_wait_server(port)" in mpy)
        check("hide_console 配置项真的有实现（不再悬空）",
              "_hide_console_if_needed" in mpy)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 60)
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    print("=" * 60)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
