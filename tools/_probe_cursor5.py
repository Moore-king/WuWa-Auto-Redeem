# -*- coding: utf-8 -*-
"""决定性探针3：把 WM_SETCURSOR 里的每一个中间量都打出来。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui

from app.floatlog import FloatingLog

print("LOWORD(0x00FF00AA) =", hex(win32api.LOWORD(0x00FF00AA)),
      " 期望 0x00AA")
print("HIWORD(0x00FF00AA) =", hex(win32api.HIWORD(0x00FF00AA)),
      " 期望 0x00FF")


def main():
    class Probe(FloatingLog):
        def _on_setcursor(self, hwnd, msg, wparam, lparam):
            sx = win32api.LOWORD(lparam)
            sy = win32api.HIWORD(lparam)
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            cx, cy = sx - l, sy - t
            region = self._region_at(cx, cy)
            print(f"  lParam=0x{lparam & 0xFFFFFFFF:08X} sx={sx} sy={sy} | "
                  f"rect=({l},{t},{r},{b}) cx={cx} cy={cy} | "
                  f"self._w={self._width} self._h={self._height} "
                  f"collapsed={self._collapsed} -> region={region}")
            return 1

    p = Probe("探针5")
    p.start()
    p.show()
    time.sleep(0.8)
    hwnd = p.hwnd
    win32gui.SetWindowPos(hwnd, 0, 500, 300, 360, 200, win32con.SWP_NOZORDER)
    time.sleep(0.4)
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    print(f"最终 rect=({l},{t},{r},{b})  self._w={p._width} self._h={p._height}")
    print("--- 真实鼠标移动 ---")
    for label, (sx, sy) in [("正文中心", (l + 180, t + 100)),
                            ("标题栏", (l + 180, t + 8)),
                            ("右下角", (l + 356, t + 196))]:
        print(f"[{label}] 屏幕({sx},{sy})")
        win32api.SetCursorPos((100, 100))
        time.sleep(0.15)
        win32api.SetCursorPos((sx, sy))
        time.sleep(0.35)
    p.close()


if __name__ == "__main__":
    main()
