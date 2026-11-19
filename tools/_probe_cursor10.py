# -*- coding: utf-8 -*-
"""决定性探针10：
1) 用原生 ctypes WNDPROC 看 Windows 真实投递的 WM_SETCURSOR lParam；
2) 在 pywin32 的处理器里无条件 SetCursor(ARROW)，看可见光标是否真的变箭头。
"""
import ctypes
import os
import sys
import time
from ctypes import wintypes

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui

user32 = ctypes.windll.user32

WM_SETCURSOR = 0x0020
WM_NCHITTEST = 0x0084
WM_MOUSEMOVE = 0x0200
WM_DESTROY = 0x0002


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


NAMES = {
    win32con.IDC_ARROW: "ARROW",
    win32con.IDC_SIZEWE: "SIZEWE(左右)",
    win32con.IDC_SIZENS: "SIZENS(上下)",
    win32con.IDC_SIZENWSE: "SIZENWSE(斜)",
    win32con.IDC_SIZEALL: "SIZEALL(四向)",
    win32con.IDC_HAND: "HAND(手型)",
    win32con.IDC_IBEAM: "IBEAM",
}
H = {}
for _k, _n in NAMES.items():
    try:
        H[win32api.LoadCursor(0, _k)] = _n
    except Exception:
        pass


def nm(h):
    return H.get(h, f"raw:{h}")


# ---------------- 阶段1：原生 ctypes 窗口，看真实 lParam ----------------
RAW = []


def make_raw_window(x, y, w, h):
    WNDCLASS = ctypes.wintypes.WNDCLASS
    hinst = user32.GetModuleHandleW(None)

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == WM_SETCURSOR:
            RAW.append(("WM_SETCURSOR", wparam, lparam))
            lo = lparam & 0xFFFF
            hi = (lparam >> 16) & 0xFFFF
            print(f"  [原生] WM_SETCURSOR lparam=0x{lparam & 0xFFFFFFFF:08X} "
                  f"-> 屏幕坐标({lo},{hi})  wparam=0x{wparam & 0xFFFFFFFF:08X}")
            user32.SetCursor(user32.LoadCursorW(None, ctypes.c_wchar_p(32512)))
            return 1
        if msg == WM_NCHITTEST:
            return 1  # HTCLIENT
        if msg == WM_DESTROY:
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    WNDCLASSW = ctypes.wintypes.WNDCLASS
    wc = WNDCLASSW()
    wc.lpfnWndProc = ctypes.cast(wndproc, ctypes.WINFUNCTYPE(
        ctypes.c_longlong, wintypes.HWND, ctypes.c_uint,
        wintypes.WPARAM, wintypes.LPARAM))
    wc.hInstance = hinst
    wc.lpszClassName = "WuWaRawProbe"
    user32.RegisterClassW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(
        0x00080000 | 0x00000080,   # WS_EX_LAYERED | WS_EX_TOOLWINDOW
        "WuWaRawProbe", "原生探针", 0x80000000,   # WS_POPUP
        x, y, w, h, 0, 0, hinst, None)
    return hwnd


def phase1():
    print("=== 阶段1：原生 ctypes WNDPROC ===")
    hwnd = make_raw_window(500, 300, 360, 200)
    user32.SetLayeredWindowAttributes(hwnd, 0, 200, 2)
    user32.ShowWindow(hwnd, 5)  # SW_SHOWNOACTIVATE

    def pump(ms):
        end = time.time() + ms / 1000.0
        msg = wintypes.MSG()
        while time.time() < end:
            while user32.PeekMessageW(ctypes.byref(msg), 0, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            time.sleep(0.01)

    pump(400)
    win32api.SetCursorPos((100, 100))
    pump(200)
    win32api.SetCursorPos((680, 400))
    pump(600)
    print(f"  原生窗口上可见光标 = {nm(cur_cursor())}")
    user32.PostMessageW(hwnd, WM_DESTROY, 0, 0)
    pump(200)


# ---------------- 阶段2：pywin32 处理器里无条件 SetCursor(ARROW) ----------------
def phase2():
    print("\n=== 阶段2：pywin32 处理器无条件 SetCursor(ARROW) ===")
    from app.floatlog import FloatingLog
    seen = []

    class P(FloatingLog):
        def _on_setcursor(self, hwnd, msg, wparam, lparam):
            before = nm(cur_cursor())
            win32api.SetCursor(win32api.LoadCursor(0, win32con.IDC_ARROW))
            after = nm(cur_cursor())
            seen.append((before, after, nm(cur_cursor())))
            return 1

    p = P("pywin32 探针")
    p.start()
    p.show()
    time.sleep(0.8)
    hwnd = p.hwnd
    win32gui.SetWindowPos(hwnd, 0, 500, 300, 360, 200, win32con.SWP_NOZORDER)
    time.sleep(0.4)
    win32api.SetCursorPos((100, 100))
    time.sleep(0.3)
    print(f"  窗口外光标 = {nm(cur_cursor())}")
    win32api.SetCursorPos((680, 400))
    time.sleep(0.5)
    print(f"  移入后可见光标 = {nm(cur_cursor())}")
    for s in seen:
        print(f"    handler内: SetCursor前={s[0]} 后={s[1]}  现在={s[2]}")
    p.close()


if __name__ == "__main__":
    phase1()
    phase2()
