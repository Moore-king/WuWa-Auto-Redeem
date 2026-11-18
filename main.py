# -*- coding: utf-8 -*-
"""鸣潮自动兑换工具 - 应用入口（原生窗口版）。

用 pythonw.exe 启动，无黑色控制台窗口：
  - 只有一个**原生界面窗口**（WebView2）+ 系统托盘图标
  - 运行日志在界面里查看，启动信息写入 logs/app.log
  - 单实例锁，杜绝多开
  - 托盘「退出」彻底结束进程；「显示界面」复用已有窗口，绝不新建

界面为什么不用 Edge/Chrome 的 --app 模式：
  --app 会复用系统浏览器的登录态，首次运行弹「正在同步你的浏览器数据」气泡，
  而且会动到用户自己的浏览器环境。改用 WebView2 起独立原生窗口：
  不启动浏览器进程、不碰用户浏览器配置、没有气泡和地址栏。
  详见 app/nativewin.py。
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

from app.paths import ROOT, app_root, is_frozen, res_root  # noqa: E402

ROOT = app_root()
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# pythonw.exe 没有控制台，stdout/stderr 为 None；重定向到日志文件，避免 print 报错
(ROOT / "logs").mkdir(parents=True, exist_ok=True)
_log_fp = open(ROOT / "logs" / "app.log", "a", encoding="utf-8", buffering=1)
if sys.stdout is None:
    sys.stdout = _log_fp
if sys.stderr is None:
    sys.stderr = _log_fp

from app.config import config  # noqa: E402
from app.nativewin import NativeWindow, is_available as native_available  # noqa: E402
from app.server import serve    # noqa: E402

# 全局退出信号：托盘回调用它通知主线程真正退出
EXIT_EVENT = threading.Event()
# 窗口标题关键字（= index.html 的 <title>）
WINDOW_TITLE = "鸣潮自动兑换工具"
# 原生窗口对象（WebView2）
_native_win: "NativeWindow | None" = None
# 窗口操作锁：防止并发调用导致重复开窗
_WINDOW_LOCK = threading.RLock()
# 「请创建窗口」信号（托盘/其他线程 -> 主线程）
_WINDOW_REQUEST = threading.Event()
# 「请显示窗口」信号（托盘/其他线程 -> 主线程）
_WINDOW_SHOW = threading.Event()
_app_hwnd = None
# 界面窗口是否曾被成功打开过（用于判断"用户点了×关闭"）
_window_ever_opened = False
# 单实例互斥锁句柄（保持引用，防止被 GC 释放）
_MUTEX_HANDLE = None
# 跨进程「请显示窗口」命名事件：第二个实例靠它唤醒已运行的实例
_SHOW_EVENT_NAME = "Local\\WuWaAutoRedeem_ShowWindow"
_show_event_handle = None


# ---------------------------------------------------------------- 管理员提权
def _is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def _elevate_self() -> bool:
    """把自己以管理员身份重新拉起。返回 True 表示提权实例已启动。

    为什么必须提权：游戏通常以「管理员身份运行」，如果本进程不是管理员，
    Windows 的 UIPI 会拦掉后台截图（PrintWindow）和消息投递（PostMessage），
    表现为识别一直失败 —— 而且最坑的是它会回退到「抓屏」，
    抓到本工具自己的界面，模板匹配拿错误画面乱判。

    exe：直接用自身路径提权。
    源码：用同一支 pythonw.exe 重新拉起 main.py，避免弹出黑色控制台。
    """
    try:
        if is_frozen():
            exe = sys.executable
            params = subprocess.list2cmdline(sys.argv[1:])
        else:
            # 源码：优先用 pythonw.exe（没有控制台窗口），
            # 且必须显式带上 main.py 路径——ShellExecute 不会自动带脚本名。
            exe = sys.executable
            cand = Path(exe).with_name("pythonw.exe")
            if cand.exists():
                exe = str(cand)
            script = str(Path(__file__).resolve())
            params = subprocess.list2cmdline([script] + sys.argv[1:])
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, params, str(ROOT), 1)
        return rc > 32
    except Exception:
        return False


def _ensure_admin() -> bool:
    """确保以管理员身份运行。

    返回 True = 可以继续；False = 已拉起提权实例，本实例应立即退出。

    源码模式和 exe 行为保持一致：都会自动提权。
    调试时可用 `python main.py --no-elevate` 跳过提权。
    """
    if "--no-elevate" in sys.argv:
        print("已指定 --no-elevate：跳过提权（后台截图可能失败）", flush=True)
        return True
    if _is_admin():
        return True
    print("需要管理员权限，正在请求提权…", flush=True)
    if _elevate_self():
        return False
    print("提权未获批准：后台截图和点击会被 Windows 拦截", flush=True)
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
  use_clipboard: true
  auto_claim_mail: true
window:
  title_keyword: 鸣潮
  capture_backend: mss
  activate_before_start: true
  background_mode: true
  input_method: post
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


def _create_show_event():
    """创建跨进程「显示窗口」命名事件（手动重置）。"""
    global _show_event_handle
    try:
        import win32event
        _show_event_handle = win32event.CreateEvent(
            None, True, False, _SHOW_EVENT_NAME)
        return _show_event_handle
    except Exception:
        return None


def _signal_show_window():
    """通知已运行的实例显示窗口（跨进程）。"""
    try:
        import win32event
        h = win32event.OpenEvent(
            win32event.EVENT_MODIFY_STATE, False, _SHOW_EVENT_NAME)
        win32event.SetEvent(h)
        win32event.CloseHandle(h)
        return True
    except Exception:
        return False


def _watch_show_event(win):
    """后台线程：等「显示窗口」信号，把窗口叫回来。"""
    import win32event
    while not EXIT_EVENT.is_set():
        try:
            if _show_event_handle:
                # 最多等 0.5 秒，可被 EXIT_EVENT 打断
                wait_ms = 500
                result = win32event.WaitForSingleObject(
                    _show_event_handle, wait_ms)
                if result == win32event.WAIT_OBJECT_0:
                    win32event.ResetEvent(_show_event_handle)
                    try:
                        win.show()
                    except Exception:
                        pass
        except Exception:
            time.sleep(0.5)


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
    """显示界面窗口。已存在则置前复用；不存在才新建。

    注意：pywebview 的 show() 会阻塞等待 'shown' 事件，**只能在主线程
    事件循环跑起来之后**调用，所以这里不能直接调 native_win.show()，
    而是发信号让主线程去处理。
    """
    global _app_hwnd, _window_ever_opened, _native_win
    with _WINDOW_LOCK:
        # 1) 原生窗口已建好 -> 置前（由 call_on_ui 调度到主线程，不阻塞）
        if _native_win is not None and _native_win.is_alive():
            _window_ever_opened = True
            _native_win.show()
            return True
        # 2) 按标题查找已有窗口（兜底：比如窗口刚被创建还没拿到句柄）
        existing = _find_window_by_title(WINDOW_TITLE)
        if existing:
            _app_hwnd = existing
            _window_ever_opened = True
            _bring_to_front(existing)
            return True
        # 3) 还没建窗口 -> 跨进程通知已运行的实例
        if _signal_show_window():
            return True
        _WINDOW_REQUEST.set()
        return False


def _create_native_window(url: str) -> bool:
    """在主线程创建原生窗口（WebView2）。返回是否成功。"""
    global _native_win, _app_hwnd, _window_ever_opened
    with _WINDOW_LOCK:
        if _native_win is not None and _native_win.is_alive():
            return True
        try:
            win = NativeWindow(url, WINDOW_TITLE, data_dir=ROOT / ".webview-data")
            win.create()
            _native_win = win
            _window_ever_opened = True
            return True
        except Exception as e:
            print(f"原生窗口创建失败：{e}", flush=True)
            return False


def _shutdown(reason: str = "退出"):
    """彻底关闭：原生窗口 -> 托盘图标 -> 控制台进程。"""
    if _native_win is not None:
        try:
            _native_win.destroy()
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
    """创建系统托盘图标：双击显示界面，右键菜单含显示/退出。"""
    try:
        import pystray
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((4, 4, 60, 60), fill=(79, 209, 197, 255))
        d.text((22, 18), "潮", fill=(6, 32, 42, 255))

        def show(icon, item):
            _open_window(url)

        def quit_app(icon, item):
            try:
                icon.stop()
            except Exception:
                pass
            EXIT_EVENT.set()
            # 主线程阻塞在 WebView2 事件循环里，必须销毁窗口才能让循环返回
            if _native_win is not None:
                try:
                    _native_win.destroy()
                except Exception:
                    pass

        menu = pystray.Menu(
            pystray.MenuItem("显示界面", show, default=True),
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
        # 首选：跨进程信号，让已运行的实例自己把窗口叫回来（窗口可能藏在托盘）
        if _signal_show_window():
            print("已通知正在运行的实例显示界面", flush=True)
            return
        # 退路：直接找窗口置前
        existing = _find_window_by_title(WINDOW_TITLE)
        if existing:
            _bring_to_front(existing)
        else:
            _open_window(tmp_url)
        return

    _ensure_defaults()
    config.load()
    port = int(config.get("ui.port", 8759))
    url = f"http://127.0.0.1:{port}/index.html"

    threading.Thread(target=serve, daemon=True).start()
    time.sleep(0.8)

    _print_banner(url)

    icon = _make_tray_icon(url)
    if icon is not None:
        threading.Thread(target=icon.run, daemon=True).start()

    action = str(config.get("ui.close_action", "quit")).lower()
    print(f"关闭窗口行为: {'直接退出程序' if action != 'tray' else '隐藏到托盘'}", flush=True)

    # ---- 原生窗口（WebView2）必须在主线程创建并跑事件循环 ----
    if not native_available():
        print("未检测到 WebView2 运行时，无法创建原生界面窗口。", flush=True)
        print("请安装 Microsoft Edge WebView2 Runtime 后重试："
              "https://developer.microsoft.com/microsoft-edge/webview2/", flush=True)
        _shutdown("（缺少 WebView2 运行时）")
        return

    global _native_win
    win = NativeWindow(url, WINDOW_TITLE, data_dir=ROOT / ".webview-data")
    win.close_action = action
    try:
        win.create()
    except Exception as e:
        print(f"原生窗口创建失败：{e}", flush=True)
        _shutdown("（窗口创建失败）")
        return
    _native_win = win
    _window_ever_opened = True

    # 跨进程「显示窗口」监听：第二个实例点了图标会触发
    _create_show_event()
    threading.Thread(target=_watch_show_event, args=(win,), daemon=True).start()

    # 用户点 × ：tray 模式被 closing 事件拦下改为隐藏；quit 模式直接收尾
    def _on_closed():
        if action != "tray":
            EXIT_EVENT.set()

    win.on_closed = _on_closed

    # 托盘「显示界面」：事件循环起来后，把窗口置前
    def _on_loaded():
        try:
            if _WINDOW_SHOW.is_set():
                _WINDOW_SHOW.clear()
                win.show()
        except Exception:
            pass

    win.on_loaded = _on_loaded

    # 主线程：进入 WebView2 事件循环（阻塞，直到窗口真正关闭）
    # 托盘「退出程序」会调 _shutdown -> destroy 窗口 -> 这里返回
    exit_reason = ""
    try:
        win.run()
    except KeyboardInterrupt:
        exit_reason = "（收到中断）"
    except Exception as e:
        exit_reason = f"（界面异常：{e}）"

    # 窗口关闭后：tray 模式说明是「隐藏」，程序继续驻留托盘
    if action == "tray" and win.is_alive():
        print("界面已隐藏到托盘，程序继续运行", flush=True)
        try:
            while not EXIT_EVENT.is_set():
                EXIT_EVENT.wait(0.5)
        except KeyboardInterrupt:
            pass
    else:
        exit_reason = exit_reason or "（窗口关闭）"

    try:
        if icon is not None:
            icon.stop()
    except Exception:
        pass
    _shutdown(exit_reason)


if __name__ == "__main__":
    main()
