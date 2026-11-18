# -*- coding: utf-8 -*-
"""原生界面窗口（WebView2 / pywebview）。

为什么不用 Edge --app：
  Edge/Chrome 的 --app 模式会复用系统浏览器的登录态，首次运行时弹出
  「正在同步你的浏览器数据」气泡，而且**会动到用户自己的浏览器环境**。
  这里改用 WebView2（Windows 自带的 Edge 内核运行时）单独起一个原生窗口：
    - 不启动任何浏览器进程，不碰用户的 Edge/Chrome 配置
    - 无地址栏、无同步气泡、无标签页，观感就是普通桌面程序
    - 用户数据目录落在程序自己的 .webview-data 下，删掉即重置

依赖：
  - WebView2 Runtime：Win10 1803+ / Win11 自带（或装过 Edge 就有）
  - .NET Framework：Win10/11 自带，用 netfx 模式不需要用户装 .NET
"""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

# pythonnet 必须走 .NET Framework（系统自带），不能走需要另装的 coreclr
os.environ.setdefault("PYTHONNET_RUNTIME", "netfx")

WINDOW_TITLE = "鸣潮自动兑换工具"


class NativeWindowError(RuntimeError):
    """原生窗口无法创建（缺 WebView2 运行时等）。"""


class NativeWindow:
    """封装一个原生 WebView2 窗口。

    pywebview 的事件循环必须在**主线程**跑，所以：
      - 主线程：调用 run()，内部进入 webview.start()
      - 其他线程：调用 show() / hide() / restore()（内部走 Invoke，跨线程安全）
    """

    def __init__(self, url: str, title: str = WINDOW_TITLE,
                 width: int = 1180, height: int = 800, data_dir: Path | None = None):
        self.url = url
        self.title = title
        self.width = width
        self.height = height
        self.data_dir = Path(data_dir) if data_dir else None
        self.window = None
        self._ready = threading.Event()
        self._loop_ready = threading.Event()
        self._closed = threading.Event()
        self._lock = threading.RLock()
        # 事件循环就绪前排队的 UI 任务
        self._pending: list = []
        # 供外部（托盘回调）查询的原生窗口句柄
        self.hwnd = 0
        # 用户点 × 时要做什么：'quit' 直接退出，'tray' 隐藏到托盘
        self.close_action = "quit"
        # 窗口被真正关闭时触发（给外部用来收尾）
        self.on_closed = None
        # 页面加载完成时触发（此时事件循环已就绪，可以安全调 show()）
        self.on_loaded = None

    # ------------------------------------------------------------ 内部
    def _resolve_data_dir(self) -> str:
        """WebView2 的用户数据目录：优先用程序目录下的 .webview-data。"""
        if self.data_dir:
            d = self.data_dir
        else:
            d = Path(sys.executable).resolve().parent / ".webview-data"
        try:
            d.mkdir(parents=True, exist_ok=True)
            return str(d)
        except Exception:
            import tempfile
            return tempfile.mkdtemp(prefix="wuwa_webview_")

    def _kill_stale_webview(self) -> int:
        """清掉占用本工具 WebView2 数据目录的残留进程。

        为什么必须清：WebView2 的用户数据目录同一时刻只能被**同一权限级别**
        的实例使用。上一轮程序如果被强杀 / 窗口被任务管理器结束，
        msedgewebview2.exe 会残留；下次以管理员身份启动时，它就会因为
        「目录被低权限实例占着」而打不开窗口 —— 表现就是双击程序毫无反应。
        实测踩过：清掉残留进程后，提权实例立刻就能正常开窗。

        只杀命令行里带【我们自己的数据目录】的那些进程，
        不会碰用户其它基于 WebView2 的软件。
        """
        storage = self._resolve_data_dir()
        try:
            import subprocess
            ps = (
                "$ErrorActionPreference='SilentlyContinue';"
                "$d='" + storage.replace("'", "''") + "';"
                "$t=Get-CimInstance Win32_Process -Filter \"Name='msedgewebview2.exe'\" "
                "| Where-Object { $_.CommandLine -like ('*'+$d+'*') };"
                "$n=($t | Measure-Object).Count;"
                "$t | ForEach-Object { Stop-Process -Id $_.ProcessId -Force };"
                "Write-Output $n"
            )
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                                  "-Command", ps],
                                 capture_output=True, timeout=25)
            n = int((out.stdout or b"0").decode(errors="ignore").strip() or 0)
            if n:
                print(f"已清理 {n} 个残留的 WebView2 进程（占用本程序数据目录）",
                      flush=True)
                time.sleep(0.6)
            return n
        except Exception:
            return 0

    # ------------------------------------------------------------ 生命周期
    def create(self) -> None:
        """创建窗口对象（必须在主线程调用）。"""
        import webview

        storage = self._resolve_data_dir()
        # 先清残留，避免「目录被上一轮的 WebView2 占着」导致开不出窗口
        self._kill_stale_webview()
        self.window = webview.create_window(
            self.title,
            self.url,
            width=self.width,
            height=self.height,
            min_size=(900, 600),
            text_select=False,
            frameless=False,
            easy_drag=False,
        )
        # 记录原生句柄，供「找窗口 / 置前」逻辑使用
        try:
            self.window.events.loaded += self._on_loaded
        except Exception:
            pass
        # 用户点 × 的行为
        try:
            self.window.events.closing += self._on_closing
            self.window.events.closed += self._on_closed_event
        except Exception:
            pass

    def _on_loaded(self) -> None:
        try:
            import win32gui
            self.hwnd = int(self.window.native.Handle)
            try:
                win32gui.SetWindowText(self.hwnd, self.title)
            except Exception:
                pass
        except Exception:
            pass
        self._ready.set()
        # 页面加载完 = WebView2 事件循环已经跑起来，此时才能安全调 show()
        self._loop_ready.set()
        # 把之前排队的 UI 任务执行掉
        self._drain_pending()
        cb = self.on_loaded
        if cb:
            try:
                cb()
            except Exception:
                pass

    def _on_closing(self) -> bool:
        """tray 模式：返回 False 表示"取消这次关闭"（pywebview 语义：
        回调里只要有返回值是 False，就认为要取消关闭）。

        这里必须用底层的 gui.hide()，不能用 window.hide()——
        后者带 _shown_call 装饰器，会阻塞等待 'shown' 事件。
        """
        if self.close_action == "tray":
            try:
                self.window.gui.hide(self.window.uid)
            except Exception:
                try:
                    self.window.hide()
                except Exception:
                    pass
            return False
        return True

    def _on_closed_event(self) -> None:
        self._closed.set()
        cb = self.on_closed
        if cb:
            try:
                cb()
            except Exception:
                pass

    def run(self) -> None:
        """进入事件循环（主线程，阻塞直到所有窗口关闭）。"""
        import webview
        try:
            webview.start(private_mode=False, storage_path=self._resolve_data_dir())
        finally:
            self._closed.set()

    def wait_ready(self, timeout: float = 15.0) -> bool:
        return self._ready.wait(timeout)

    def is_alive(self) -> bool:
        return not self._closed.is_set()

    # ------------------------------------------------------------ 窗口操作
    def call_on_ui(self, fn) -> None:
        """把 fn 排到 WebView2 主线程执行（跨线程安全）。

        pywebview 的 show()/hide() 必须跑在 WinForms 主线程上，
        直接从托盘线程调用会因为等待 'shown' 事件而阻塞。
        这里借 WinForms 的 Control.Invoke 实现「主线程调度」。
        """
        # 事件循环还没起来时先排队，等 loaded 之后再执行
        if not self._loop_ready.is_set():
            with self._lock:
                self._pending.append(fn)
            return
        self._invoke(fn)

    def _invoke(self, fn) -> None:
        try:
            import clr
            clr.AddReference("System.Windows.Forms")
            from System import Func, Type
            form = self.window.native
            form.Invoke(Func[Type](fn))
            return
        except Exception:
            # 退而求其次：直接在当前线程调（多数情况也能工作）
            try:
                fn()
            except Exception:
                pass

    def _drain_pending(self) -> None:
        """事件循环就绪后，把排队的任务执行掉。"""
        with self._lock:
            pending = list(self._pending)
            self._pending.clear()
        for fn in pending:
            self._invoke(fn)

    def show(self) -> bool:
        """显示/置前窗口（跨线程安全）。"""
        with self._lock:
            if self.window is None:
                return False
            self.call_on_ui(self._do_show)
            return True

    def _do_show(self) -> None:
        try:
            # 用底层 gui.show()，避开 window.show() 的 _shown_call 阻塞等待
            self.window.gui.show(self.window.uid)
        except Exception:
            try:
                self.window.show()
            except Exception:
                pass

    def hide(self) -> bool:
        with self._lock:
            if self.window is None:
                return False
            self.call_on_ui(self._do_hide)
            return True

    def _do_hide(self) -> None:
        try:
            self.window.gui.hide(self.window.uid)
        except Exception:
            try:
                self.window.hide()
            except Exception:
                pass

    def destroy(self) -> None:
        with self._lock:
            if self.window is None:
                return
            try:
                self.window.destroy()
            except Exception:
                pass
            self._closed.set()


def is_available() -> bool:
    """检查能否创建原生窗口（缺 pywebview / 缺 WebView2 运行时）。"""
    try:
        import webview  # noqa: F401
    except Exception:
        return False
    try:
        import clr  # noqa: F401
        clr.AddReference("System.Windows.Forms")
    except Exception:
        return False
    # WebView2 运行时是否装好
    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",
        )
        winreg.QueryValueEx(key, "pv")
        winreg.CloseKey(key)
        return True
    except Exception:
        pass
    # 注册表查不到就找安装目录
    import glob
    for pat in (
        r"C:\Program Files (x86)\Microsoft\EdgeWebView\Application\*\msedgewebview2.exe",
        r"C:\Program Files\Microsoft\EdgeWebView\Application\*\msedgewebview2.exe",
    ):
        if glob.glob(pat):
            return True
    return False
