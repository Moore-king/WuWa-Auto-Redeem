# -*- coding: utf-8 -*-
"""临时探针：直接在内存 DC 上跑 _draw_grip，数一数真画出几条斜线。"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32con
import win32gui
import win32ui

from app.floatlog import FloatingLog, ACCENT_COLOR, HINT_COLOR


def count_grip(fl, hover):
    hdc = win32gui.GetDC(0)
    src = win32ui.CreateDCFromHandle(hdc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, 400, 260)
    mem.SelectObject(bmp)
    # 刷成背景色（模拟真实绘制时的底）
    mem.FillSolidRect((0, 0, 400, 260), 0x241A18)
    old_hover = getattr(fl, "_hover", "")
    fl._hover = "grip" if hover else ""
    fl._draw_grip(mem, 400, 260)
    info = bmp.GetInfo()
    bits = bmp.GetBitmapBits(True)
    stride = info["bmWidth"] * 4
    hits = []
    for y in range(260 - 40, 260):
        for x in range(400 - 40, 400):
            i = y * stride + x * 4
            b, g, r = bits[i], bits[i + 1], bits[i + 2]
            # GDI 32bpp 是 BGRA 排列 -> 还原成 RGB 十六进制
            rgb = (r << 16) | (g << 8) | b
            if rgb in (ACCENT_COLOR, HINT_COLOR):
                hits.append((x, y, hex(rgb)))
    win32gui.DeleteObject(bmp.GetHandle())
    mem.DeleteDC()
    src.DeleteDC()
    win32gui.ReleaseDC(0, hdc)
    fl._hover = old_hover
    return hits


def main():
    fl = FloatingLog("手柄绘制探针")
    for hover in (False, True):
        hits = count_grip(fl, hover)
        colors = {}
        for _, _, px in hits:
            colors[px] = colors.get(px, 0) + 1
        print(f"hover={hover}: 命中 {len(hits)} 像素, 颜色分布 {colors}")


if __name__ == "__main__":
    main()
