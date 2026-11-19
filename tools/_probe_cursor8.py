# -*- coding: utf-8 -*-
"""决定性探针6：包装 RegisterClass，记录悬浮窗收到的每一条鼠标消息。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui

MSGNAMES = {
    0x0002: "WM_DESTROY", 0x0003: "WM_MOVE", 0x0005: "WM_SIZE",
    0x0007: "WM_SETFOCUS", 0x000A: "WM_SETCURSOR?", 0x0020: "WM_SETCURSOR",
    0x0021: "WM_MOUSEACTIVATE", 0x0210: "WM_MOUSEMOVE",
    0x0201: "WM_LBUTTONDOWN", 0x0202: "WM_LBUTTONUP",
    0x0203: "WM_LBUTTONDBLCLK", 0x0204: "WM_RBUTTONDOWN",
    0x0205: "WM_RBUTTONUP", 0x020A: "WM_MOUSEWHEEL",
    0x02A3: "WM_MOUSELEAVE", 0x0014: "WM_ERASEBKGND", 0x000F: "WM_PAINT",
    0x0084: "WM_NCHITTEST", 0x0024: "WM_GETMINMAXINFO",
    0x0001: "WM_CREATE",
}

RECORD = []
_orig_register = win32gui.RegisterClass


def patched_register(wc, _orig=None):
    d = dict(wc.lpfnWndProc)

    def wrap(fn, key):
        def inner(hwnd, msg, wparam, lparam):
            RECORD.append((key, msg, wparam, lparam))
            return fn(hwnd, msg, wparam, lparam)
        return inner

    wc.lpfnWndProc = {k: wrap(v, k) for k, v in d.items()}
    try:
        return _orig(wc)
    except Exception:
        raise
    finally:
        wc.lpfnWndProc = d


def main():
    win32gui.RegisterClass = lambda wc: patched_register(wc, _orig_register)

    from app.floatlog import FloatingLog
    fl = FloatingLog("消息记录探针")
    fl.start()
    fl.show()
    time.sleep(0.8)
    hwnd = fl.hwnd
    win32gui.SetWindowPos(hwnd, 0, 500, 300, 360, 200, win32con.SWP_NOZORDER)
    time.sleep(0.4)
    l, t, r, b = win32gui.GetWindowRect(hwnd)

    RECORD.clear()
    win32api.SetCursorPos((100, 100))
    time.sleep(0.3)
    RECORD.clear()
    win32api.SetCursorPos((l + 180, t + 100))
    time.sleep(0.6)
    print(f"--- 鼠标移到 ({l+180},{t+100}) ---")
    for key, msg, wp, lp in RECORD:
        name = MSGNAMES.get(msg, hex(msg))
        print(f"  注册键=0x{key & 0xFFFF:04X} 实际msg={name:18s} "
              f"wparam=0x{wp & 0xFFFFFFFF:08X} lparam=0x{lp & 0xFFFFFFFF:08X} "
              f"(LOWORD={win32api.LOWORD(lp) & 0xFFFF}, "
              f"HIWORD={win32api.HIWORD(lp) & 0xFFFF})")
    fl.close()


if __name__ == "__main__":
    main()
