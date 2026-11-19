# -*- coding: utf-8 -*-
"""决定性探针9：包住实例方法，记录每条鼠标消息的 (msg, wparam, lparam)。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui

from app.floatlog import FloatingLog

RECORD = []


def wrap_instance(obj, name):
    orig = getattr(obj, name)

    def inner(hwnd, msg, wparam, lparam):
        RECORD.append((name, msg, wparam, lparam))
        return orig(hwnd, msg, wparam, lparam)
    setattr(obj, name, inner)


def main():
    fl = FloatingLog("消息身份探针")
    for n in ("_on_paint", "_on_erase", "_on_nchittest", "_on_setcursor",
              "_on_mouseactivate", "_on_lbuttondown", "_on_lbuttonup",
              "_on_mousemove", "_on_mousewheel", "_on_mouseleave",
              "_on_rbutton", "_on_size"):
        wrap_instance(fl, n)

    fl.start()
    fl.show()
    time.sleep(0.8)
    hwnd = fl.hwnd
    win32gui.SetWindowPos(hwnd, 0, 500, 300, 360, 200, win32con.SWP_NOZORDER)
    time.sleep(0.4)
    l, t, r, b = win32gui.GetWindowRect(hwnd)

    win32api.SetCursorPos((100, 100))
    time.sleep(0.3)
    RECORD.clear()
    win32api.SetCursorPos((l + 180, t + 100))
    time.sleep(0.7)
    print(f"--- 鼠标移到 ({l+180},{t+100}) 客户区(180,100) ---")
    for name, msg, wp, lp in RECORD:
        print(f"  {name:18s} msg=0x{msg:04X} wparam=0x{wp & 0xFFFFFFFF:08X} "
              f"lparam=0x{lp & 0xFFFFFFFF:08X} "
              f"(LO={win32api.LOWORD(lp) & 0xFFFF}, HI={win32api.HIWORD(lp) & 0xFFFF})")

    print("\n--- GetCursorPos 在窗口线程里的值 ---")
    cur = win32api.GetCursorPos()
    print("  主线程 GetCursorPos:", cur)

    fl.close()


if __name__ == "__main__":
    main()
