# -*- coding: utf-8 -*-
"""临时探针：查悬浮窗各区域实际落到哪个系统光标。"""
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
    fl = FloatingLog("光标探针")
    fl.start()
    fl.show()
    time.sleep(0.6)
    hwnd = fl.hwnd
    win32gui.SetWindowPos(hwnd, 0, 500, 300, 0, 0,
                          win32con.SWP_NOSIZE | win32con.SWP_NOZORDER)
    time.sleep(0.4)
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    print(f"窗口 rect=({l},{t},{r},{b})  self._width={fl._width} "
          f"self._height={fl._height}")

    names = {
        win32con.IDC_ARROW: "ARROW",
        win32con.IDC_SIZEWE: "SIZEWE(左右)",
        win32con.IDC_SIZENS: "SIZENS(上下)",
        win32con.IDC_SIZENWSE: "SIZENWSE(斜)",
        win32con.IDC_SIZEALL: "SIZEALL(四向)",
        win32con.IDC_HAND: "HAND(手型)",
    }
    handles = {}
    for k, n in names.items():
        try:
            handles[win32api.LoadCursor(0, k)] = n
        except Exception:
            pass

    pts = [
        ("正文中心", l + w // 2, t + h // 2),
        ("标题栏中", l + w // 2, t + 8),
        ("标题栏左", l + 20, t + 8),
        ("左边缘", l + 2, t + h // 2),
        ("右边缘", l + w - 3, t + h // 2),
        ("下边缘", l + w // 2, t + h - 2),
        ("右下角手柄", l + w - 4, t + h - 4),
    ]
    for name, sx, sy in pts:
        win32api.SetCursorPos((sx, sy))
        time.sleep(0.25)
        reg = fl._region_at(sx - l, sy - t)
        got = handles.get(cur_cursor(), "?")
        print(f"{name:12s} 屏幕({sx},{sy}) 客户区({sx-l},{sy-t}) "
              f"region={reg:8s} 实际光标={got}")

    fl.close()


if __name__ == "__main__":
    main()
