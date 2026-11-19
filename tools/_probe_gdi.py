# -*- coding: utf-8 -*-
"""临时探针：
1) 原生 ctypes 窗口收到的 WM_SETCURSOR lParam 是否正常（对照 pywin32 的乱值）；
2) 用 ctypes gdi32 在内存 DC 上画三条斜线（做缩放手柄）是否可行。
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
import win32ui

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

WM_SETCURSOR = 0x0020
WM_NCHITTEST = 0x0084
WM_DESTROY = 0x0002


class WNDCLASS(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.c_uint),
        ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


def phase1():
    print("=== 阶段1：原生 WNDPROC 的 WM_SETCURSOR lParam ===")
    hinst = user32.GetModuleHandleW(None)
    seen = []

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND, ctypes.c_uint,
                                  wintypes.WPARAM, wintypes.LPARAM)

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == WM_SETCURSOR:
            lo = lparam & 0xFFFF
            hi = (lparam >> 16) & 0xFFFF
            seen.append((wparam, lparam))
            print(f"  [原生] WM_SETCURSOR wparam=0x{wparam & 0xFFFFFFFF:08X} "
                  f"lparam=0x{lparam & 0xFFFFFFFF:08X} -> 屏幕({lo},{hi})")
            return 1
        if msg == WM_NCHITTEST:
            return 1
        if msg == WM_DESTROY:
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    wc = WNDCLASS()
    wc.lpfnWndProc = ctypes.cast(wndproc, WNDPROC)
    wc.hInstance = hinst
    wc.lpszClassName = "WuWaRawProbe2"
    user32.RegisterClassW(ctypes.byref(wc))
    hwnd = user32.CreateWindowExW(
        0x00080000 | 0x00000080, "WuWaRawProbe2", "原生", 0x80000000,
        500, 300, 360, 200, 0, 0, hinst, None)
    user32.SetLayeredWindowAttributes(hwnd, 0, 200, 2)
    user32.ShowWindow(hwnd, 5)

    def pump(ms):
        end = time.time() + ms / 1000.0
        m = wintypes.MSG()
        while time.time() < end:
            while user32.PeekMessageW(ctypes.byref(m), 0, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(m))
                user32.DispatchMessageW(ctypes.byref(m))
            time.sleep(0.01)

    pump(400)
    win32api.SetCursorPos((100, 100))
    pump(200)
    win32api.SetCursorPos((680, 400))
    pump(600)
    user32.PostMessageW(hwnd, WM_DESTROY, 0, 0)
    pump(200)


def phase2():
    print("\n=== 阶段2：ctypes gdi32 画三条斜线 ===")
    hdc = win32gui.GetDC(0)
    mdc = win32ui.CreateDCFromHandle(hdc)
    memdc = mdc.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(mdc, 200, 100)
    memdc.SelectObject(bmp)
    brush = win32ui.CreateBrush(win32con.BS_SOLID, 0x2A2118, 0)
    memdc.FillRect((0, 0, 200, 100), brush)

    pen = gdi32.CreatePen(1, 0x00E8D0A8, 0)   # PS_SOLID, BGR
    old = memdc.SelectObject(pen)
    h = memdc.GetSafeHdc()
    for i in range(3):
        gdi32.MoveToEx(h, 170 - i * 7, 96, None)
        gdi32.LineTo(h, 196, 70 + i * 7)
    memdc.SelectObject(old)
    gdi32.DeleteObject(pen)

    mdc.BitBlt((0, 0), (200, 100), memdc, (0, 0), win32con.SRCCOPY)
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "logs", "_probe_grip.png")
    bmp.SaveBitmapFile(memdc, out)
    print(f"  已保存 {out}")
    memdc.DeleteDC()
    win32gui.DeleteObject(bmp.GetHandle())
    win32gui.ReleaseDC(0, hdc)


if __name__ == "__main__":
    phase1()
    phase2()
