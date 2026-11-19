# -*- coding: utf-8 -*-
"""决定性探针4：打印窗口收到的所有鼠标消息的 (msg, wparam, lparam)。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui
import win32ui

MSGNAMES = {
    0x0001: "WM_CREATE", 0x0002: "WM_DESTROY", 0x0003: "WM_MOVE",
    0x0005: "WM_SIZE", 0x0007: "WM_SETFOCUS", 0x0020: "WM_SETCURSOR",
    0x0021: "WM_MOUSEACTIVATE", 0x0210: "WM_MOUSEMOVE",
    0x0201: "WM_LBUTTONDOWN", 0x0202: "WM_LBUTTONUP",
    0x0203: "WM_LBUTTONDBLCLK", 0x0204: "WM_RBUTTONDOWN",
    0x0205: "WM_RBUTTONUP", 0x020A: "WM_MOUSEWHEEL",
    0x02A3: "WM_MOUSELEAVE", 0x0014: "WM_ERASEBKGND", 0x000F: "WM_PAINT",
    0x0024: "WM_GETMINMAXINFO", 0x0005: "WM_SIZE",
}


def main():
    log = []

    def mk(name):
        def h(hwnd, msg, wparam, lparam):
            log.append((msg, wparam, lparam))
            if msg == win32con.WM_PAINT:
                try:
                    hdc = win32gui.GetDC(hwnd)
                    mdc = win32ui.CreateDCFromHandle(hdc)
                    memdc = mdc.CreateCompatibleDC()
                    bmp = win32ui.CreateBitmap()
                    bmp.CreateCompatibleBitmap(mdc, 360, 200)
                    memdc.SelectObject(bmp)
                    memdc.FillRect((0, 0, 360, 200),
                                   win32ui.CreateBrush(win32con.BS_SOLID, 0x2A2118, 0))
                    mdc.BitBlt((0, 0), (360, 200), memdc, (0, 0), win32con.SRCCOPY)
                    memdc.DeleteDC()
                    win32gui.DeleteObject(bmp.GetHandle())
                    win32gui.ReleaseDC(hwnd, hdc)
                except Exception:
                    pass
            return 0
        return h

    hinst = win32api.GetModuleHandle(None)
    wc = win32gui.WNDCLASS()
    wc.style = win32con.CS_DBLCLKS
    wc.lpfnWndProc = {
        win32con.WM_PAINT: mk("paint"),
        win32con.WM_ERASEBKGND: mk("erase"),
        win32con.WM_SETCURSOR: mk("setcursor"),
        win32con.WM_MOUSEMOVE: mk("mousemove"),
        win32con.WM_LBUTTONDOWN: mk("lbd"),
        win32con.WM_LBUTTONUP: mk("lbu"),
        win32con.WM_MOUSEACTIVATE: mk("mouseact"),
        win32con.WM_DESTROY: mk("destroy"),
    }
    wc.hInstance = hinst
    wc.hCursor = win32api.LoadCursor(0, win32con.IDC_ARROW)
    wc.hbrBackground = 0
    wc.lpszClassName = "WuWaProbeMsg"
    try:
        win32gui.RegisterClass(wc)
    except Exception as e:
        print("register:", e)
    hwnd = win32gui.CreateWindowEx(
        win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_TOPMOST,
        "WuWaProbeMsg", "消息探针", win32con.WS_POPUP,
        500, 300, 360, 200, 0, 0, hinst, None)
    win32gui.SetLayeredWindowAttributes(hwnd, 0, 235, win32con.LWA_ALPHA)
    win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
    time.sleep(0.5)

    log.clear()
    print("--- 鼠标移入 (680,400) ---")
    win32api.SetCursorPos((100, 100))
    time.sleep(0.2)
    win32api.SetCursorPos((680, 400))
    time.sleep(0.5)
    for msg, wp, lp in log:
        name = MSGNAMES.get(msg, hex(msg))
        sx = win32api.LOWORD(lp) & 0xFFFF
        sy = win32api.HIWORD(lp) & 0xFFFF
        print(f"  msg={name:18s} wparam=0x{wp & 0xFFFFFFFF:08X} "
              f"lparam=0x{lp & 0xFFFFFFFF:08X}  (LOWORD={sx}, HIWORD={sy})")

    win32gui.PostMessage(hwnd, win32con.WM_DESTROY, 0, 0)
    time.sleep(0.3)


if __name__ == "__main__":
    main()
