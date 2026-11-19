# -*- coding: utf-8 -*-
"""鸣潮自动兑换工具 - 应用入口（单窗口版）。

用 pythonw.exe 启动，无黑色控制台窗口：
  - 只有一个界面窗口（Edge/Chrome --app 模式）+ 系统托盘图标
  - 运行日志在界面里查看，启动信息写入 logs/app.log
  - 固定 Edge 用户目录 + 单实例锁，杜绝多开
  - 托盘「退出」彻底结束进程；「显示界面」复用已有窗口，绝不新建
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from ctypes import wintypes
from pathlib import Path

from app.paths import ROOT, app_root, is_frozen, res_root  # noqa: E402

ROOT = app_root()
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# pythonw.exe 没有控制台，stdout/stderr 为 None；重定向到日志文件，避免 print 报错
# app.log 带体积上限（默认 2MB），超了自动轮转成 app.log.1 / .2，不会无限长大
from app.logutil import RotatingLog  # noqa: E402

LOG_PATH = ROOT / "logs" / "app.log"
_log_fp = RotatingLog(LOG_PATH)
if sys.stdout is None:
    sys.stdout = _log_fp
if sys.stderr is None:
    sys.stderr = _log_fp

from app.config import config  # noqa: E402
from app.server import check_update, serve  # noqa: E402
from app.version import GITHUB_URL, VERSION_DISPLAY  # noqa: E402


# ---------------------------------------------------------------- 全局异常兜底
def _install_excepthooks() -> None:
    """把"没人接住"的异常写进 logs/app.log。

    为什么必须有：pythonw.exe 没有控制台，`sys.stderr` 是 None（下面虽然
    重定向到了日志文件，但**未捕获异常走的是 excepthook**，不会自动落盘）。
    以前主线程/子线程里漏掉的异常会让程序**悄无声息地停住或半死**
    ——用户只看到"点了没反应"，日志里什么都没有。

    现在统一记成：

        [2026-11-20 01:30:00] 未捕获异常（MainThread）:
        Traceback (most recent call last):
        ...

    主线程和子线程都装（`threading.excepthook` 是 3.8+ 才有，失败就跳过）。
    """

    def _write(exc_type, exc, tb, thread_name: str = "MainThread") -> None:
        try:
            from datetime import datetime
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            _log_fp.write(f"\n[{ts}] 未捕获异常（{thread_name}）:\n")
            traceback.print_exception(exc_type, exc, tb, file=_log_fp)
            _log_fp.flush()
        except Exception:
            pass

    def _main_hook(exc_type, exc, tb):
        _write(exc_type, exc, tb)
        # sys.stderr 已经被指到 _log_fp 时不要再让默认钩子写一遍（会重复）
        if sys.stderr is not _log_fp:
            try:
                sys.__excepthook__(exc_type, exc, tb)
            except Exception:
                pass

    sys.excepthook = _main_hook

    def _thread_hook(args):
        # 线程里 SystemExit 是正常退出，不算异常
        if args.exc_type is SystemExit:
            return
        name = getattr(getattr(args, "thread", None), "name", "线程")
        _write(args.exc_type, args.exc_value, args.exc_traceback, f"线程 {name}")

    try:
        threading.excepthook = _thread_hook
    except Exception:
        pass

    _log_fp.write(
        f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 全局异常钩子已安装，"
        f"未捕获异常将写入 {LOG_PATH}\n")
    _log_fp.flush()


_install_excepthooks()

# 全局退出信号：托盘回调用它通知主线程真正退出
EXIT_EVENT = threading.Event()
# 由 --app 启动的浏览器进程，退出时一并结束
_browser_procs: list = []
# 窗口标题关键字（= index.html 的 <title>）
WINDOW_TITLE = "鸣潮自动兑换工具"
# 固定浏览器用户目录：保证所有 --app 窗口归属同一实例，避免多开
PROFILE_DIR = ROOT / ".browser-profile"
# 窗口操作锁：防止并发调用导致重复开窗
_WINDOW_LOCK = threading.RLock()
_app_hwnd = None
# 界面窗口是否曾被成功打开过（用于判断"用户点了×关闭"）
_window_ever_opened = False
# 单实例互斥锁句柄（保持引用，防止被 GC 释放）
_MUTEX_HANDLE = None


# ---------------------------------------------------------------- 管理员提权
def _is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def _elevate_self() -> bool:
    """把自己以管理员身份重新拉起。返回 True 表示提权实例已启动。

    为什么 exe 必须自己提权：原来 .bat 负责弹 UAC，打包成 exe 之后没有
    .bat 了。而游戏通常是「以管理员身份运行」的，如果本进程不是管理员，
    Windows 的 UIPI 会拦掉后台截图和消息投递（表现为识别一直失败）。
    """
    try:
        exe = sys.executable
        params = subprocess.list2cmdline(sys.argv[1:])
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, params, str(ROOT), 1)
        return rc > 32
    except Exception:
        return False


def _ensure_admin() -> bool:
    """确保以管理员身份运行。

    返回 True = 可以继续；False = 已拉起提权实例，本实例应立即退出。
    源码运行（.bat）时 .bat 已经提过权，这里直接放行。
    """
    if not is_frozen():
        return True
    if _is_admin():
        return True
    print("需要管理员权限，正在请求提权…", flush=True)
    if _elevate_self():
        return False
    print("提权未获批准：后台截图和点击可能被 Windows 拦截", flush=True)
    return True


# ---------------------------------------------------------------- 单实例
def acquire_single_instance() -> bool:
    """成功获取锁返回 True；已有实例在运行返回 False。"""
    global _MUTEX_HANDLE
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        handle = k32.CreateMutexW(None, True, "Local\\WuWaAutoRedeem_SingleInstance")
        if not handle:
            return True
        if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return False
        _MUTEX_HANDLE = handle
        return True
    except Exception:
        return True  # 异常时放行，避免完全无法启动


def _ensure_defaults():
    """确保默认配置与数据文件存在。"""
    defaults = ROOT / "config.default.yaml"
    if not defaults.exists():
        # 打包成 exe 时，默认配置在包内（只读），复制一份到 exe 同级供用户改
        bundled = res_root() / "config.default.yaml"
        if bundled.exists():
            try:
                defaults.write_bytes(bundled.read_bytes())
            except Exception:
                pass
        else:
            content = """# 鸣潮自动兑换工具配置
redeem:
  server: cn
  delay_after_click: 0.45
  delay_after_input: 0.35
  per_code_timeout: 12
  interval_between_codes: 5.0
  daily_limit: 15
  scroll_down_steps: 6
  stop_on_failure: false
  recognition_threshold: 0.82
  confirm_frames: 2
  auto_claim_mail: true
window:
  title_keyword: 鸣潮
  foreground_when_running: false
  stop_hotkey: f10
ui:
  theme: dark
  port: 8759
  open_browser: true
  close_action: quit
  floating_log: true
"""
            defaults.write_text(content, encoding="utf-8")
    for rel in ("data/codes.json", "data/used_codes.json"):
        p = ROOT / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists():
            p.write_text("[]", encoding="utf-8")
    # 模板目录：打包成 exe 时，把内置模板释放到 exe 同级，
    # 这样用户可以直接替换成自己重新裁的图。
    tpl_dir = ROOT / "assets" / "templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    if not any(tpl_dir.glob("*.png")):
        bundled = res_root() / "assets" / "templates"
        if bundled.exists():
            try:
                for png in bundled.glob("*.png"):
                    shutil.copy2(str(png), str(tpl_dir / png.name))
            except Exception:
                pass


def _is_hwnd_alive(hwnd) -> bool:
    try:
        import win32gui
        return bool(hwnd and win32gui.IsWindow(hwnd))
    except Exception:
        return False


def _find_window_by_title(keyword: str):
    """按标题关键字查找可见窗口，返回 hwnd（找不到返回 None）。"""
    try:
        import win32gui
        found = []

        def cb(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if title and keyword in title:
                    found.append(hwnd)

        win32gui.EnumWindows(cb, None)
        return found[0] if found else None
    except Exception:
        return None


def _bring_to_front(hwnd) -> bool:
    """把已存在的窗口还原并置前。"""
    try:
        import win32gui
        import win32con
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            # Windows 焦点限制：退而求其次，短暂置顶再取消，把窗口顶上来
            try:
                win32gui.SetWindowPos(
                    hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
                    win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
                )
                win32gui.SetWindowPos(
                    hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
                    win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
                )
            except Exception:
                pass
        return True
    except Exception:
        return False


def _open_window(url: str, wait_for_hwnd: bool = True):
    """显示界面窗口。已存在则置前复用；不存在才新建。全程加锁防并发多开。"""
    global _app_hwnd, _window_ever_opened
    with _WINDOW_LOCK:
        # 1) 缓存的窗口仍存活 -> 直接置前
        if _is_hwnd_alive(_app_hwnd) and _bring_to_front(_app_hwnd):
            _window_ever_opened = True
            return
        # 2) 按标题查找已有窗口 -> 记住并置前
        existing = _find_window_by_title(WINDOW_TITLE)
        if existing:
            _app_hwnd = existing
            _window_ever_opened = True
            _bring_to_front(existing)
            return
        # 3) 确实没有窗口了，才新建；固定 user-data-dir 保证单实例复用
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        candidates = [
            (Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"), "--app"),
            (Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"), "--app"),
            (Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"), "--app"),
            (Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"), "--app"),
        ]
        for exe, flag in candidates:
            if exe.exists():
                try:
                    proc = subprocess.Popen([
                        str(exe),
                        f"{flag}={url}",
                        f"--user-data-dir={PROFILE_DIR}",
                        "--window-size=1180,760",
                        "--no-first-run",
                        "--no-default-browser-check",
                        # 关掉账号同步：否则 Edge 首次用这个独立 profile 时
                        # 会弹「正在你的所有设备上同步你的浏览器数据」气泡，
                        # 它是独立顶层窗口，还会抢焦点。
                        # --no-first-run 管不到同步引导，只有 --disable-sync 有效。
                        "--disable-sync",
                    ])
                    _browser_procs.append(proc)
                    break
                except Exception:
                    pass
        else:
            webbrowser.open(url)
            return
        # 4) 等待窗口真正出现，记录句柄；期间不再新建，避免"有概率多开"
        if wait_for_hwnd:
            for _ in range(30):
                time.sleep(0.15)
                h = _find_window_by_title(WINDOW_TITLE)
                if h:
                    _app_hwnd = h
                    _window_ever_opened = True
                    break


def _shutdown(reason: str = "退出"):
    """彻底关闭：浏览器窗口 -> 托盘图标 -> 控制台进程。"""
    for proc in _browser_procs:
        try:
            if proc.poll() is None:
                proc.terminate()
        except Exception:
            pass
    hwnd = _find_window_by_title(WINDOW_TITLE)
    if hwnd:
        try:
            import win32gui
            import win32con
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        except Exception:
            pass
    print(f"\n程序已{reason}", flush=True)
    os._exit(0)


def _make_tray_icon(url: str):
    """创建系统托盘图标：双击显示界面，右键菜单含显示/看日志/查更新/退出。"""
    try:
        import pystray
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 60, 60), fill=(79, 209, 197, 255))
        d.text((22, 18), "潮", fill=(6, 32, 42, 255))

        def show(icon, item):
            _open_window(url)

        def open_logs(icon, item):
            """打开 logs 目录：排查问题时让用户直接找到 app.log / 结果截图。"""
            try:
                os.startfile(str(ROOT / "logs"))  # noqa: S606 (Windows 专用)
            except Exception:
                try:
                    subprocess.Popen(["explorer", str(ROOT / "logs")])
                except Exception:
                    pass

        def check_update_clicked(icon, item):
            """检查更新：查 GitHub 最新 Release，结果用托盘气泡提示。"""
            def _work():
                r = check_update()
                if r.get("ok") and r.get("has_update"):
                    msg = f"发现新版本 {r.get('latest')}，当前 {r.get('current')}"
                elif r.get("ok"):
                    msg = f"已是最新版本 {r.get('current')}"
                else:
                    msg = r.get("message") or "检查更新失败"
                try:
                    icon.notify(msg, "鸣潮自动兑换工具")
                except Exception:
                    print(f"[托盘] {msg}", flush=True)
                # 有新版本就直接打开下载页，省一步
                if r.get("ok") and r.get("has_update") and r.get("url"):
                    try:
                        webbrowser.open(str(r["url"]))
                    except Exception:
                        pass
            threading.Thread(target=_work, daemon=True).start()

        def quit_app(icon, item):
            try:
                icon.stop()
            except Exception:
                pass
            EXIT_EVENT.set()

        menu = pystray.Menu(
            pystray.MenuItem("显示界面", show, default=True),
            pystray.MenuItem("打开日志目录", open_logs),
            pystray.MenuItem(f"检查更新（当前 {VERSION_DISPLAY}）", check_update_clicked),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出程序", quit_app),
        )
        return pystray.Icon("wuwa_redeem", img, "鸣潮自动兑换", menu)
    except Exception:
        return None


def _print_banner(url: str):
    lines = [
        "=" * 50,
        " 鸣潮自动兑换工具已启动",
        f" 访问地址: {url}",
        " 界面只有一个窗口；日志请在界面里查看",
        " 退出：右键托盘图标 -> 退出程序",
        "=" * 50,
    ]
    for line in lines:
        print(line, flush=True)


def main():
    # 先提权再抢单实例锁：否则提权实例会被锁挡住、提权失败
    if not _ensure_admin():
        return

    # 单实例：已有程序在运行
    if not acquire_single_instance():
        # 新进程没有托盘回调可用，用配置文件里的端口拼 URL
        tmp_port = int(config.get("ui.port", 8759))
        tmp_url = f"http://127.0.0.1:{tmp_port}/index.html"
        existing = _find_window_by_title(WINDOW_TITLE)
        if existing:
            _bring_to_front(existing)
        else:
            # 窗口被隐藏到托盘了（tray 模式）：重新打开界面，而不是什么都不做
            _open_window(tmp_url)
        return

    _ensure_defaults()
    config.load()
    port = int(config.get("ui.port", 8759))
    url = f"http://127.0.0.1:{port}/index.html"

    threading.Thread(target=serve, daemon=True).start()
    time.sleep(0.8)
    if config.get("ui.open_browser", True):
        _open_window(url)

    _print_banner(url)

    icon = _make_tray_icon(url)
    if icon is not None:
        threading.Thread(target=icon.run, daemon=True).start()

    # 主线程循环：响应退出信号 + 检测用户点了界面窗口的 × 关闭按钮
    action = str(config.get("ui.close_action", "quit")).lower()
    print(f"关闭窗口行为: {'直接退出程序' if action != 'tray' else '隐藏到托盘'}", flush=True)
    exit_reason = ""
    try:
        while not EXIT_EVENT.is_set():
            # 每次循环读配置，改设置后无需重启即可生效
            action = str(config.get("ui.close_action", "quit")).lower()
            # 检测界面窗口是否被用户关闭（句柄曾存在、如今失效）
            if action != "tray" and _window_ever_opened and not _is_hwnd_alive(_app_hwnd):
                print("检测到界面窗口已关闭，退出程序", flush=True)
                exit_reason = "（窗口关闭）"
                break
            EXIT_EVENT.wait(0.5)
    except KeyboardInterrupt:
        print("\n收到中断", flush=True)
    finally:
        try:
            if icon is not None:
                icon.stop()
        except Exception:
            pass
    _shutdown(exit_reason)


if __name__ == "__main__":
    main()
