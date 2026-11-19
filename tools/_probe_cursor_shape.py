# -*- coding: utf-8 -*-
"""临时探针：真实鼠标移到悬浮窗各区域，读回系统当前光标句柄。

用法：python tools/_probe_cursor_shape.py
"""
from __future__ import annotations

import ctypes
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui

from app.floatlog import FloatingLog


class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong),
                ("flags", ctypes.c_ulong),
                ("hCursor", ctypes.c_void_p),
                ("hScreenPos", ctypes.c_void_p)]


def current_cursor():
    u = ctypes.WinDLL("user32", use_last_error=True)
    ci = CURSORINFO()
    ci.cbSize = ctypes.sizeof(CURSORINFO)
    if not u.GetCursorInfo(ctypes.byref(ci)):
        return 0
    return ci.hCursor or 0


CURSORS = {
    win32con.IDC_ARROW: "ARROW(普通箭头)",
    win32con.IDC_SIZEWE: "SIZEWE(左右)",
    win32con.IDC_SIZENS: "SIZENS(上下)",
    win32con.IDC_SIZENWSE: "SIZENWSE(斜向)",
    win32con.IDC_SIZENESW: "SIZENESW(斜向)",
}


def cursor_name():
    h = current_cursor()
    for k, v in CURSORS.items():
        try:
            if win32api.LoadCursor(0, k) == h:
                return v
        except Exception:
            pass
    return f"未知({h})"


def main():
    fl = FloatingLog("光标形状探针")
    fl.start()
    fl.push("测试日志", "info")
    fl.show()
    time.sleep(0.6)
    hwnd = fl.hwnd
    win32gui.SetWindowPos(hwnd, 0, 600, 300, fl.WIDTH, fl.HEIGHT,
                          win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
    time.sleep(0.4)
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    print(f"窗口 rect=({l},{t},{r},{b}) w={w} h={h}")

    points = [
        ("标题栏", l + w // 2, t + 10),
        ("正文区", l + w // 2, t + h // 2),
        ("左边缘", l + 2, t + h // 2),
        ("右边缘", l + w - 3, t + h // 2),
        ("下边缘", l + w // 2, t + h - 2),
        ("手柄", l + w - 6, t + h - 6),
        ("窗外", l - 60, t + h // 2),
    ]
    for name, x, y in points:
        win32api.SetCursorPos((int(x), int(y)))
        time.sleep(0.3)
        print(f"  {name:6s} @({x},{y}) -> {cursor_name()}")

    fl.close()
    time.sleep(0.3)


if __name__ == "__main__":
    main()
