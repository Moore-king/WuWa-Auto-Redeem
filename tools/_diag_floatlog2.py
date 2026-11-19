# -*- coding: utf-8 -*-
"""定位 UpdateLayeredWindow 失败原因（打印 Win32 错误码 + 句柄值）。"""
import ctypes
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ctypes import wintypes

import win32con
import win32gui
import win32ui

from app.floatlog import (FloatingLog, _POINT, _SIZE, ULW_ALPHA, _h32,  # noqa: E402
                           gdi32, user32)

kernel32 = ctypes.windll.kernel32
kernel32.GetLastError.restype = wintypes.DWORD


def err():
    return kernel32.GetLastError()


def main():
    fl = FloatingLog()
    fl.start()
    fl.show()
    time.sleep(0.3)

    print("hwnd      =", fl.hwnd, hex(fl.hwnd & 0xFFFFFFFF))
    print("_dib_dc   =", fl._dib_dc, hex(fl._dib_dc & 0xFFFFFFFF))
    print("_dib_hbm  =", fl._dib_hbm, hex(fl._dib_hbm & 0xFFFFFFFF))
    print("screen_dc =", fl._screen_dc, hex(fl._screen_dc & 0xFFFFFFFF))

    # 画点东西
    fl.push("测试一行", "info")
    time.sleep(0.3)

    # 手动画一次并调用
    dc = win32ui.CreateDCFromHandle(fl._dib_dc)
    fl._draw_content(dc)

    arr = fl._dib_bits
    fl._apply_alpha(arr)
    print("像素样本:", arr[100, 180], " alpha 中心:", arr[100, 180, 3])

    variants = []

    # 变体 A：screen DC + pptDst=NULL
    dst = _h32(user32.GetDC(0))
    size = _SIZE(fl.WIDTH, fl.HEIGHT)
    src = _POINT(0, 0)
    ok = user32.UpdateLayeredWindow(fl.hwnd, dst, None, ctypes.byref(size),
                                    fl._dib_dc, ctypes.byref(src), 0, ULW_ALPHA)
    variants.append(("screen DC, pptDst=NULL", ok, err()))

    # 变体 B：pptDst = 窗口实际位置
    left, top, right, bottom = win32gui.GetWindowRect(fl.hwnd)
    pt = _POINT(left, top)
    ok = user32.UpdateLayeredWindow(fl.hwnd, dst, ctypes.byref(pt),
                                    ctypes.byref(size),
                                    fl._dib_dc, ctypes.byref(src), 0, ULW_ALPHA)
    variants.append(("screen DC, pptDst=位置", ok, err()))

    # 变体 C：hdcDst = GetDC(hwnd)
    hdcw = _h32(user32.GetDC(fl.hwnd))
    ok = user32.UpdateLayeredWindow(fl.hwnd, hdcw, None, ctypes.byref(size),
                                    fl._dib_dc, ctypes.byref(src), 0, ULW_ALPHA)
    variants.append(("窗口 DC, pptDst=NULL", ok, err()))

    # 变体 D：不带 ULW_ALPHA（用正常方式画）
    ok = user32.UpdateLayeredWindow(fl.hwnd, dst, None, ctypes.byref(size),
                                    fl._dib_dc, ctypes.byref(src), 0, 0)
    variants.append(("无 ULW_ALPHA", ok, err()))

    for name, ok, e in variants:
        print(f"{name:28s} -> ok={ok}  err={e}")

    # 窗口状态
    print("IsWindowVisible:", win32gui.IsWindowVisible(fl.hwnd))
    print("exstyle:", hex(win32gui.GetWindowLong(fl.hwnd, -20)))
    fl.close()


if __name__ == "__main__":
    main()
