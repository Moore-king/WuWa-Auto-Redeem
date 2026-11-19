# -*- coding: utf-8 -*-
"""临时探针：检查系统光标在各位置的真实形状（含窗口外），确认是否环境问题。"""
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
        win32con.IDC_WAIT: "WAIT",
    }
    handles = {}
    for k, n in names.items():
        try:
            handles[win32api.LoadCursor(0, k)] = n
        except Exception:
            pass

    print("--- 悬浮窗存在前，屏幕各处光标 ---")
    for name, sx, sy in [("左上", 10, 10), ("正中", 960, 540),
                         ("右下", 1900, 1000), ("中下", 960, 900)]:
        win32api.SetCursorPos((sx, sy))
        time.sleep(0.25)
        print(f"  {name}: {handles.get(cur_cursor(), '?')}")

    fl = FloatingLog("光标探针2")
    fl.start()
    fl.show()
    time.sleep(0.6)
    hwnd = fl.hwnd
    win32gui.SetWindowPos(hwnd, 0, 500, 300, 0, 0,
                          win32con.SWP_NOSIZE | win32con.SWP_NOZORDER)
    time.sleep(0.4)
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t

    print("--- 悬浮窗内 ---")
    for name, sx, sy in [("正文中心", l + w // 2, t + h // 2),
                         ("标题栏", l + w // 2, t + 8),
                         ("右下角", l + w - 4, t + h - 4)]:
        win32api.SetCursorPos((sx, sy))
        time.sleep(0.25)
        print(f"  {name}: {handles.get(cur_cursor(), '?')}")

    # 直接调 SetCursor 看能不能改
    print("--- 手工 SetCursor(ARROW) 后 ---")
    win32api.SetCursor(win32api.LoadCursor(0, win32con.IDC_ARROW))
    time.sleep(0.2)
    print(f"  {handles.get(cur_cursor(), '?')}")

    # 手动触发一次 WM_SETCURSOR
    print("--- 手动 PostMessage(WM_SETCURSOR) 后 ---")
    lp = win32api.MAKELONG(l + w // 2, t + h // 2)
    win32gui.PostMessage(hwnd, win32con.WM_SETCURSOR, 1, lp)
    time.sleep(0.3)
    print(f"  {handles.get(cur_cursor(), '?')}")

    fl.close()


if __name__ == "__main__":
    main()
