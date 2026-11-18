# -*- coding: utf-8 -*-
"""悬浮窗交互回归测试：拖拽 / 缩放 / 滚轮 / 右键菜单 / 命中分区。

不依赖真实鼠标注入（沙箱会拦 SetCursorPos / SendInput），
改为直接向窗口投递真实结构的消息 —— Windows 照常走窗口过程，
处理器逻辑与真实用户操作完全一致。

跑法：python tools/verify_floatlog.py
退出码 0 = 全部通过。
"""
from __future__ import annotations

import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32con
import win32gui

from app.floatlog import FloatingLog


def mk(x, y):
    """把坐标打包成 lParam（低 16 位 x，高 16 位 y）。"""
    return (x & 0xFFFF) | ((y & 0xFFFF) << 16)


def signed_wparam(delta):
    """把滚轮 delta 打包成 wparam（高 16 位），并保证是合法的有符号 32 位 int。

    (-120 & 0xFFFF) << 16 == 0xFF880000 == 4287102976 > int32 上限，
    直接传给 pywin32 会溢出，必须转回有符号。
    """
    v = (delta & 0xFFFF) << 16
    if v >= 0x80000000:
        v -= 0x100000000
    return v


def rect_wh(hwnd):
    """GetWindowRect 返回 (left, top, right, bottom)，这里转成 (l, t, w, h)。"""
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    return l, t, r - l, b - t


def double_click(hwnd, x, y):
    """真实双击序列：DOWN, UP, DOWN, DBLCLK, UP。

    孤立投递 WM_LBUTTONDBLCLK 不会被 Windows 识别 ——
    它靠的是连续点击计数。
    """
    for msg, wp in ((win32con.WM_LBUTTONDOWN, 1), (win32con.WM_LBUTTONUP, 0),
                    (win32con.WM_LBUTTONDOWN, 1)):
        win32gui.PostMessage(hwnd, msg, wp, mk(x, y))
        time.sleep(0.04)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDBLCLK, 1, mk(x, y))
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, mk(x, y))


def main() -> int:
    checks: list[tuple[str, bool]] = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"  [{'OK ' if cond else 'FAIL'}] {name}")

    fl = FloatingLog("悬浮窗交互自检")
    if not fl.start():
        print("  [FAIL] 悬浮窗启动失败")
        return 1
    for i in range(14):
        fl.push(f"历史日志第 {i + 1} 行", "info")
    fl.show()
    time.sleep(0.8)
    hwnd = fl.hwnd

    try:
        # ---------- 1. 命中分区 ----------
        print("\n[1] 命中测试分区")
        l, t, w, h = rect_wh(hwnd)
        mid_y = t + h // 2
        for name, sx, sy, expect in (
            ("标题栏 -> 拖动", l + w // 2, t + 10, win32con.HTCAPTION),
            ("右下角 -> 缩放", l + w - 4, t + h - 4, win32con.HTBOTTOMRIGHT),
            ("左边缘 -> 缩放", l + 2, mid_y, win32con.HTLEFT),
            ("右边缘 -> 缩放", l + w - 3, mid_y, win32con.HTRIGHT),
            ("正文 -> 常规", l + w // 2, mid_y, win32con.HTCLIENT),
        ):
            got = fl._on_nchittest(hwnd, 0, 0, mk(sx, sy))
            check(f"{name} (期望{expect} 实得{got})", got == expect)

        # ---------- 2. 拖拽 ----------
        print("\n[2] 拖拽移动")
        before = rect_wh(hwnd)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, 1, mk(w // 2, 10))
        time.sleep(0.15)
        for i in range(1, 6):
            win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 1,
                                 mk(w // 2 - i * 12, 10 + i * 6))
            time.sleep(0.05)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, mk(30, 40))
        time.sleep(0.4)
        after = rect_wh(hwnd)
        check(f"窗口位置改变 {before[:2]} -> {after[:2]}",
              before[:2] != after[:2])
        check("拖拽后仍在屏幕内", 0 <= after[0] <= 1920 and 0 <= after[1] <= 1080)

        # ---------- 3. 缩放 ----------
        print("\n[3] 拖动缩放")
        before = rect_wh(hwnd)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, 1,
                             mk(before[2] - 3, before[3] - 3))
        time.sleep(0.15)
        for i in range(1, 6):
            win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 1,
                                 mk(before[2] - 3 + i * 12, before[3] - 3 + i * 12))
            time.sleep(0.05)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0,
                             mk(before[2] + 60, before[3] + 60))
        time.sleep(0.4)
        after = rect_wh(hwnd)
        check(f"窗口尺寸改变 {before[2:]} -> {after[2:]}",
              before[2:] != after[2:])
        check("尺寸不小于最小值", after[2] >= 280 and after[3] >= 120)

        # ---------- 4. 滚轮 ----------
        print("\n[4] 滚轮翻历史")
        fl._scroll = 0
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEWHEEL, (120 << 16), 0)
        time.sleep(0.3)
        check(f"上滚后 _scroll={fl._scroll} > 0", fl._scroll > 0)
        for _ in range(12):
            win32gui.PostMessage(hwnd, win32con.WM_MOUSEWHEEL,
                                 signed_wparam(-120), 0)
            time.sleep(0.04)
        time.sleep(0.3)
        check(f"下滚回到底部 _scroll={fl._scroll}", fl._scroll == 0)
        check("滚动偏移不超过上限", fl._scroll <= fl._max_scroll)

        # ---------- 5. 右键菜单 ----------
        print("\n[5] 右键菜单")
        seen = threading.Event()

        def watch_menu():
            for _ in range(50):
                found = []

                def cb(h, _):
                    if win32gui.IsWindowVisible(h) and \
                            win32gui.GetClassName(h) == "#32768":
                        found.append(h)
                win32gui.EnumWindows(cb, None)
                if found:
                    seen.set()
                    return
                time.sleep(0.1)

        th = threading.Thread(target=watch_menu, daemon=True)
        th.start()
        time.sleep(0.3)
        win32gui.PostMessage(hwnd, win32con.WM_RBUTTONUP, 0, 0)
        th.join(6)
        check("右键弹出菜单", seen.is_set())

        # ---------- 6. 双击收起 ----------
        print("\n[6] 标题栏双击收起/展开")
        before = rect_wh(hwnd)
        double_click(hwnd, before[2] // 2, 10)
        time.sleep(0.7)
        after = rect_wh(hwnd)
        check(f"双击后收起 {before[3]} -> {after[3]}", after[3] != before[3])
        double_click(hwnd, after[2] // 2, 10)
        time.sleep(0.7)
        again = rect_wh(hwnd)
        check(f"再双击展开 -> {again[3]}", again[3] != after[3])
        check("展开后高度恢复正常", again[3] >= 120)

    finally:
        try:
            fl.close()
        except Exception:
            pass
        time.sleep(0.4)

    passed = sum(1 for _, v in checks if v)
    print(f"\n{'=' * 56}")
    print(f"悬浮窗交互自检：{passed}/{len(checks)} 通过")
    print("=" * 56)
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
