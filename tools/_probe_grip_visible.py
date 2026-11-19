# -*- coding: utf-8 -*-
"""临时探针：截取悬浮窗右下角，验证缩放手柄（三条 45° 斜线）真的画出来了。

用法：python tools/_probe_grip_visible.py
"""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32con
import win32gui
import win32ui

from app.floatlog import FloatingLog, ACCENT_COLOR, HINT_COLOR, BORDER_COLOR


def grab(hwnd, path):
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    hdc = win32gui.GetWindowDC(hwnd)
    src = win32ui.CreateDCFromHandle(hdc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, w, h)
    mem.SelectObject(bmp)
    # PW_RENDERFULLCONTENT = 2（pywin32 没有封装 PrintWindow，用 ctypes）
    import ctypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    ok = u.PrintWindow(ctypes.c_void_p(hwnd & 0xFFFFFFFFFFFFFFFF),
                       ctypes.c_void_p(mem.GetSafeHdc()), 2)
    info = bmp.GetInfo()
    bits = bmp.GetBitmapBits(True)
    win32gui.DeleteObject(bmp.GetHandle())
    mem.DeleteDC()
    src.DeleteDC()
    win32gui.ReleaseDC(hwnd, hdc)
    return ok, w, h, info["bmWidth"], bits


def main():
    fl = FloatingLog("手柄可见性探针")
    fl.start()
    for i in range(6):
        fl.push(f"日志 {i}", "info")
    fl.show()
    time.sleep(0.6)
    hwnd = fl.hwnd
    win32gui.SetWindowPos(hwnd, 0, 500, 250, fl.WIDTH, fl.HEIGHT,
                          win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
    time.sleep(0.5)
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    ok, w, h, bw, bits = grab(hwnd, None)
    print(f"PrintWindow={ok} w={w} h={h} bmWidth={bw}")

    # 找右下角 30x30 区域里有没有「提示色/高亮色」像素
    stride = bw * 4
    hits = []
    for y in range(max(0, h - 30), h):
        row = y * stride
        for x in range(max(0, w - 30), w):
            i = row + x * 4
            px = bits[i] | (bits[i + 1] << 8) | (bits[i + 2] << 16)
            if px in (ACCENT_COLOR, HINT_COLOR):
                hits.append((x, y, hex(px)))
    print(f"右下角 30x30 内命中斜线色像素 {len(hits)} 个")
    for h_ in hits[:20]:
        print("   ", h_)

    # 存图目视
    try:
        from PIL import Image
        img = Image.frombuffer("RGB", (bw, h), bits, "raw", "BGRX", 0, 1)
        os.makedirs("logs", exist_ok=True)
        img.save("logs/_probe_grip_visible.png")
        img.crop((max(0, w - 40), max(0, h - 40), w, h)).resize(
            (320, 320), Image.NEAREST).save("logs/_probe_grip_zoom.png")
        print("已保存 logs/_probe_grip_visible.png / _probe_grip_zoom.png")
    except Exception as e:
        print("存图失败:", e)

    # ---- 悬停高亮：把鼠标移到手柄上，等重绘后再截一次 ----
    import win32api
    print("\n--- 悬停高亮 ---")
    win32api.SetCursorPos((int(l + w - 6), int(t + h - 6)))
    time.sleep(0.6)
    print("hover 字段 =", repr(getattr(fl, "_hover", "")))
    # 悬停状态变了才重绘，再强制刷一次确保画面是最新的
    fl._invalidate()
    time.sleep(0.5)
    ok2, w2, h2, bw2, bits2 = grab(hwnd, None)
    try:
        from PIL import Image
        img2 = Image.frombuffer("RGB", (bw2, h2), bits2, "raw", "BGRX", 0, 1)
        img2.crop((max(0, w2 - 40), max(0, h2 - 40), w2, h2)).resize(
            (320, 320), Image.NEAREST).save("logs/_probe_grip_hover.png")
        print("已保存 logs/_probe_grip_hover.png")
    except Exception as e:
        print("存图失败:", e)

    fl.close()
    time.sleep(0.3)


if __name__ == "__main__":
    main()
