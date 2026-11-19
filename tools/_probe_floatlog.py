# -*- coding: utf-8 -*-
"""临时探针：验证悬浮窗在【真实鼠标路径】上的行为。

背景：上轮自检是直接 PostMessage(WM_LBUTTONDOWN 等)，绕过了 WM_NCHITTEST。
但标题栏返回的是 HTCAPTION —— 真实鼠标点标题栏时，Windows 走的是
WM_NCLBUTTONDOWN / WM_NCLBUTTONDBLCLK（非客户区消息），
我们注册的 WM_LBUTTONDBLCLK 根本收不到，双击会被系统当成「最大化」。
本脚本用投递非客户区消息的方式复现这个问题。
"""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui

from app.floatlog import FloatingLog


def rect_wh(hwnd):
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    return l, t, r - l, b - t


def main() -> int:
    fl = FloatingLog("探针")
    if not fl.start():
        print("启动失败")
        return 1
    fl.show()
    time.sleep(0.6)
    hwnd = fl.hwnd
    try:
        l, t, w, h = rect_wh(hwnd)
        print(f"初始 rect={rect_wh(hwnd)}")

        # 1) 标题栏双击 —— 真实路径是 WM_NCLBUTTONDBLCLK(HTCAPTION)
        win32gui.PostMessage(hwnd, win32con.WM_NCLBUTTONDBLCLK,
                             win32con.HTCAPTION, (l + 40) | ((t + 10) << 16))
        time.sleep(0.6)
        print(f"发 WM_NCLBUTTONDBLCLK 后 rect={rect_wh(hwnd)}  "
              f"collapsed={fl._collapsed}")

        # 2) 标题栏右键 —— 真实路径是 WM_NCRBUTTONUP(HTCAPTION)
        win32gui.PostMessage(hwnd, win32con.WM_NCRBUTTONUP,
                             win32con.HTCAPTION, (l + 40) | ((t + 10) << 16))
        time.sleep(0.6)
        found = []

        def cb(h, _):
            if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "#32768":
                found.append(h)
        win32gui.EnumWindows(cb, None)
        print(f"标题栏右键是否弹菜单: {bool(found)}")

        # 3) 标题栏按下 —— 真实路径是 WM_NCLBUTTONDOWN(HTCAPTION)
        before = rect_wh(hwnd)
        win32gui.PostMessage(hwnd, win32con.WM_NCLBUTTONDOWN,
                             win32con.HTCAPTION, (l + 40) | ((t + 10) << 16))
        time.sleep(0.2)
        win32gui.PostMessage(hwnd, win32con.WM_NCLBUTTONUP,
                             win32con.HTCAPTION, (l + 40) | ((t + 10) << 16))
        time.sleep(0.3)
        print(f"发 WM_NCLBUTTONDOWN/UP 后 rect 变化: {before[:2]} -> {rect_wh(hwnd)[:2]}"
              f"  （没变=系统接管了拖动，我们的 WM_LBUTTONDOWN 分支没跑）")

        # 4) 边缘缩放 —— 真实路径是 WM_NCLBUTTONDOWN(HTBOTTOMRIGHT)
        before = rect_wh(hwnd)
        win32gui.PostMessage(hwnd, win32con.WM_NCLBUTTONDOWN,
                             win32con.HTBOTTOMRIGHT,
                             (before[0] + before[2] - 2) | ((before[1] + before[3] - 2) << 16))
        time.sleep(0.2)
        win32gui.PostMessage(hwnd, win32con.WM_NCLBUTTONUP,
                             win32con.HTBOTTOMRIGHT,
                             (before[0] + before[2] - 2) | ((before[1] + before[3] - 2) << 16))
        time.sleep(0.3)
        print(f"边缘缩放（真实非客户区路径）尺寸: {before[2:]} -> {rect_wh(hwnd)[2:]}")
        print(f"状态文件是否更新: "
              f"{os.path.exists(fl._state_path())}")
    finally:
        try:
            fl.close()
        except Exception:
            pass
        time.sleep(0.3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
