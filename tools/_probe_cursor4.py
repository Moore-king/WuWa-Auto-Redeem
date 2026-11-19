# -*- coding: utf-8 -*-
"""决定性探针2：WM_SETCURSOR 处理器内部 SetCursor 前后的真实光标。"""
import ctypes
import os
import sys
import time
from ctypes import wintypes

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui
import win32ui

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


def main():
    log = []

    class Probe(FloatingLog):
        def _on_setcursor(self, hwnd, msg, wparam, lparam):
            sx = win32api.LOWORD(lparam)
            sy = win32api.HIWORD(lparam)
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            region = self._region_at(sx - l, sy - t)
            before = nm(cur_cursor())
            cur = {
                "grip": win32con.IDC_SIZENWSE,
                "edge_l": win32con.IDC_SIZEWE,
                "edge_r": win32con.IDC_SIZEWE,
                "edge_b": win32con.IDC_SIZENS,
                "title": win32con.IDC_ARROW,
                "body": win32con.IDC_ARROW,
            }.get(region, win32con.IDC_ARROW)
            win32api.SetCursor(win32api.LoadCursor(0, cur))
            after = nm(cur_cursor())
            log.append((region, before, after, nm(win32api.LoadCursor(0, cur))))
            return 1

    p = Probe("探针4")
    p.start()
    p.show()
    time.sleep(0.8)
    hwnd = p.hwnd
    win32gui.SetWindowPos(hwnd, 0, 500, 300, 360, 200,
                          win32con.SWP_NOZORDER)
    time.sleep(0.4)
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t

    win32api.SetCursorPos((100, 100))
    time.sleep(0.3)
    print(f"窗口外光标 = {nm(cur_cursor())}")

    for label, (sx, sy) in [("正文中心", (l + w // 2, t + h // 2)),
                            ("标题栏", (l + w // 2, t + 8)),
                            ("右下角", (l + w - 4, t + h - 4))]:
        log.clear()
        win32api.SetCursorPos((sx, sy))
        time.sleep(0.4)
        print(f"--- {label} 屏幕({sx},{sy}) ---")
        print(f"    移入后立刻读到: {nm(cur_cursor())}")
        for entry in log:
            print(f"    WM_SETCURSOR: region={entry[0]}  SetCursor前={entry[1]} "
                  f"SetCursor后={entry[2]} 目标={entry[3]}")
        time.sleep(0.5)
        print(f"    0.5 秒后再读: {nm(cur_cursor())}")

    p.close()


if __name__ == "__main__":
    main()
