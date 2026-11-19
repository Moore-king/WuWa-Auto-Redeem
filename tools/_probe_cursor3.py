# -*- coding: utf-8 -*-
"""决定性探针：真实鼠标移动时，WM_SETCURSOR / WM_MOUSEMOVE 有没有送到悬浮窗。"""
import ctypes
import os
import sys
import time
from ctypes import wintypes

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui

from app.floatlog import FloatingLog

user32 = ctypes.windll.user32


class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD),
                ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HANDLE),
                ("hotSpot", wintypes.POINT)]


def cur_cursor():
    ci = CURSORINFO()
    ci.cbSize = ctypes.sizeof(CURSORINFO)
    user32.GetCursorInfo(ctypes.byref(ci))
    return ci.hCursor


def main():
    names = {
        win32con.IDC_ARROW: "ARROW",
        win32con.IDC_SIZEWE: "SIZEWE(左右)",
        win32con.IDC_SIZENS: "SIZENS(上下)",
        win32con.IDC_SIZENWSE: "SIZENWSE(斜)",
        win32con.IDC_SIZEALL: "SIZEALL(四向)",
        win32con.IDC_HAND: "HAND(手型)",
        win32con.IDC_IBEAM: "IBEAM",
    }
    handles = {}
    for k, n in names.items():
        try:
            handles[win32api.LoadCursor(0, k)] = n
        except Exception:
            pass

    fl = FloatingLog("光标探针3")
    fl.start()
    fl.show()
    time.sleep(0.6)
    hwnd = fl.hwnd

    hits = []
    orig_setcursor = fl._on_setcursor

    def traced_setcursor(hwnd_, msg, wparam, lparam):
        hits.append(("WM_SETCURSOR", win32api.LOWORD(lparam), win32api.HIWORD(lparam)))
        return orig_setcursor(hwnd_, msg, wparam, lparam)

    fl._on_setcursor = traced_setcursor
    # 重新注册（pywin32 的 dict 是启动时取的，需要重建窗口过程）
    # 这里改为直接包装类方法不行，改用子类覆盖 _message_loop 的注册 —— 太重，
    # 退而求其次：在 _on_mousemove 里也打点，通过给类打补丁。

    win32gui.SetWindowPos(hwnd, 0, 500, 300, 0, 0,
                          win32con.SWP_NOSIZE | win32con.SWP_NOZORDER)
    time.sleep(0.4)
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t

    # 用子类重新创建一个窗口，窗口过程里能抓到所有消息
    seen = []
    real_proc = {}

    class Probe(FloatingLog):
        def _message_loop(self):
            import win32api as _wa
            hinst = _wa.GetModuleHandle(None)
            wc = win32gui.WNDCLASS()
            wc.style = win32con.CS_DBLCLKS
            wc.lpfnWndProc = {
                win32con.WM_PAINT: self._on_paint,
                win32con.WM_ERASEBKGND: self._on_erase,
                win32con.WM_NCHITTEST: self._on_nchittest,
                win32con.WM_SETCURSOR: self._on_setcursor,
                win32con.WM_MOUSEACTIVATE: self._on_mouseactivate,
                win32con.WM_LBUTTONDOWN: self._on_lbuttondown,
                win32con.WM_LBUTTONDBLCLK: self._on_lbuttondown,
                win32con.WM_MOUSEMOVE: self._on_mousemove,
                win32con.WM_LBUTTONUP: self._on_lbuttonup,
                win32con.WM_MOUSEWHEEL: self._on_mousewheel,
                win32con.WM_MOUSELEAVE: self._on_mouseleave,
                win32con.WM_RBUTTONUP: self._on_rbutton,
                win32con.WM_SIZE: self._on_size,
                win32con.WM_DESTROY: self._on_destroy,
            }
            wc.hInstance = hinst
            wc.hCursor = win32api.LoadCursor(0, win32con.IDC_ARROW)
            wc.hbrBackground = 0
            wc.lpszClassName = "WuWaProbe"
            try:
                win32gui.RegisterClass(wc)
            except Exception:
                pass
            self.hwnd = win32gui.CreateWindowEx(
                win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_TOPMOST,
                "WuWaProbe", self.title, win32con.WS_POPUP,
                500, 300, 360, 200, 0, 0, hinst, None)
            win32gui.SetLayeredWindowAttributes(self.hwnd, 0, 235, win32con.LWA_ALPHA)
            self._apply_region()
            self._font = win32ui.CreateFont({
                "height": -15, "weight": 400, "charset": 134, "name": "Microsoft YaHei UI"})
            self._font_bold = self._font
            self._brush = win32ui.CreateBrush(win32con.BS_SOLID, 0x2A2118, 0)
            self._border_brush = win32ui.CreateBrush(win32con.BS_SOLID, 0x6E5A48, 0)
            self._ready.set()
            win32gui.PumpMessages()

    import win32ui
    p = Probe("探针窗口")
    p.start()
    p.show()
    time.sleep(0.8)
    ph = p.hwnd
    print("probe hwnd", ph, "rect", win32gui.GetWindowRect(ph))

    l, t, r, b = win32gui.GetWindowRect(ph)
    w, h = r - l, b - t

    print("--- 真实鼠标移入悬浮窗 ---")
    win32api.SetCursorPos((100, 100))
    time.sleep(0.2)
    win32api.SetCursorPos((l + w // 2, t + h // 2))
    time.sleep(0.4)
    print(f"  窗口中心光标 = {handles.get(cur_cursor(), '?')}")
    print(f"  region = {p._region_at(w // 2, h // 2)}")

    win32api.SetCursorPos((l + w // 2, t + 8))
    time.sleep(0.4)
    print(f"  标题栏光标 = {handles.get(cur_cursor(), '?')}")

    win32api.SetCursorPos((l + w - 4, t + h - 4))
    time.sleep(0.4)
    print(f"  右下角光标 = {handles.get(cur_cursor(), '?')}")

    p.close()
    fl.close()


if __name__ == "__main__":
    main()
