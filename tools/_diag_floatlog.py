# -*- coding: utf-8 -*-
"""诊断悬浮窗渲染：DIB 内存是否被写入、DC 是否被 GC 销毁。"""
import ctypes
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import win32con
import win32gui
import win32ui

from app.floatlog import FloatingLog, user32, gdi32  # noqa: E402


def main():
    fl = FloatingLog()
    fl.start()
    print("hwnd", fl.hwnd)

    # --- 检查 1：DC 是否有效 ---
    print("DC handle:", fl._dib_dc)
    try:
        obj = gdi32.GetCurrentObject(fl._dib_dc, 4)  # OBJ_BITMAP
        print("DC 里的位图对象:", obj)
    except Exception as e:
        print("GetCurrentObject 失败:", e)

    # --- 检查 2：GDI 画完后 DIB 内存是否变化 ---
    arr = fl._dib_bits
    print("画之前 中心像素:", arr[100, 180])
    dc = win32ui.CreateDCFromHandle(fl._dib_dc)
    brush = win32ui.CreateBrush(win32con.BS_SOLID, 0x2A2118, 0)
    dc.SelectObject(brush)
    dc.FillRect((0, 0, fl.WIDTH, fl.HEIGHT), brush)
    print("画之后 中心像素:", arr[100, 180], "(期望 BGR=0x2A2118 -> [24,33,42])")

    # --- 检查 3：UpdateLayeredWindow 返回码 + GetLastError ---
    from app.floatlog import _POINT, _SIZE, ULW_ALPHA
    dst = user32.GetDC(0)
    size = _SIZE(fl.WIDTH, fl.HEIGHT)
    src = _POINT(0, 0)
    ok = user32.UpdateLayeredWindow(fl.hwnd, dst, None, ctypes.byref(size),
                                    fl._dib_dc, ctypes.byref(src), 0, ULW_ALPHA)
    print("UpdateLayeredWindow ->", ok, "GetLastError =", ctypes.get_last_error())
    user32.ReleaseDC(0, dst)

    # --- 检查 4：GC 之后再画一次 ---
    del dc
    import gc
    gc.collect()
    time.sleep(0.2)
    try:
        print("GC 后 DC 里的位图对象:",
              gdi32.GetCurrentObject(fl._dib_dc, 4))
    except Exception as e:
        print("GC 后 GetCurrentObject 失败:", e)
    fl.close()


if __name__ == "__main__":
    main()
