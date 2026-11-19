# -*- coding: utf-8 -*-
"""临时探针 2：用【真实鼠标事件】端到端验证悬浮窗交互。

为什么必须用真实鼠标：
  PostMessage(WM_LBUTTONDOWN) 直接投递客户区消息，绕过了 Windows 的
  命中测试分派。而标题栏命中测试返回 HTCAPTION，真实点击会走
  WM_NCLBUTTONDOWN / WM_NCLBUTTONDBLCLK / WM_NCRBUTTONUP（非客户区），
  所以「直接投递客户区消息」测出来的通过是假阳性。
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


def move(x, y):
    win32api.SetCursorPos((int(x), int(y)))
    time.sleep(0.05)


def click(x, y, right=False):
    move(x, y)
    down = win32con.MOUSEEVENTF_RIGHTDOWN if right else win32con.MOUSEEVENTF_LEFTDOWN
    up = win32con.MOUSEEVENTF_RIGHTUP if right else win32con.MOUSEEVENTF_LEFTUP
    win32api.mouse_event(down, 0, 0, 0, 0)
    time.sleep(0.05)
    win32api.mouse_event(up, 0, 0, 0, 0)
    time.sleep(0.15)


def double_click(x, y):
    move(x, y)
    for _ in range(2):
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.03)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        time.sleep(0.03)
    time.sleep(0.4)


def drag(x1, y1, x2, y2, steps=8):
    move(x1, y1)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.12)
    for i in range(1, steps + 1):
        move(x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps)
        time.sleep(0.04)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    time.sleep(0.35)


def wheel(x, y, clicks):
    move(x, y)
    win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, clicks * 120, 0)
    time.sleep(0.3)


def menu_visible():
    found = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "#32768":
            found.append(h)
    win32gui.EnumWindows(cb, None)
    return bool(found)


def main() -> int:
    fl = FloatingLog("真实鼠标探针")
    if not fl.start():
        print("启动失败")
        return 1
    for i in range(20):
        fl.push(f"历史日志第 {i + 1} 行", "info")
    fl.show()
    time.sleep(0.8)
    hwnd = fl.hwnd
    # 放到屏幕中间，方便测试
    win32gui.SetWindowPos(hwnd, 0, 600, 300, 0, 0,
                          win32con.SWP_NOSIZE | win32con.SWP_NOZORDER
                          | win32con.SWP_NOACTIVATE)
    time.sleep(0.4)

    try:
        l, t, w, h = rect_wh(hwnd)
        print(f"起始 rect={rect_wh(hwnd)}")

        print("\n[标题栏双击收起]")
        double_click(l + w // 2, t + 10)
        print(f"  collapsed={fl._collapsed}  高度={rect_wh(hwnd)[3]}")

        print("\n[标题栏拖动]")
        before = rect_wh(hwnd)
        drag(l + w // 2, t + 10, l + w // 2 - 120, t + 10 + 60)
        after = rect_wh(hwnd)
        print(f"  {before[:2]} -> {after[:2]}  位移=({after[0]-before[0]},{after[1]-before[1]})")

        print("\n[正文右键菜单]")
        l, t, w, h = rect_wh(hwnd)
        click(l + w // 2, t + h // 2, right=True)
        print(f"  菜单弹出={menu_visible()}")
        if menu_visible():
            win32gui.PostMessage(win32gui.GetForegroundWindow()
                                 if win32gui.GetForegroundWindow() else hwnd,
                                 win32con.WM_CANCELMODE, 0, 0)
        win32api.keybd_event(win32con.VK_ESCAPE, 0, 0, 0)
        win32api.keybd_event(win32con.VK_ESCAPE, 0, win32con.KEYEVENTF_KEYUP, 0)
        time.sleep(0.4)

        print("\n[右下角缩放]")
        before = rect_wh(hwnd)
        drag(before[0] + before[2] - 3, before[1] + before[3] - 3,
             before[0] + before[2] + 100, before[1] + before[3] + 80)
        after = rect_wh(hwnd)
        print(f"  {before[2:]} -> {after[2:]}")

        print("\n[正文滚轮]")
        fl._scroll = 0
        l, t, w, h = rect_wh(hwnd)
        click(l + w // 2, t + h // 2)          # 先点一下拿焦点
        wheel(l + w // 2, t + h // 2, 2)
        print(f"  上滚后 _scroll={fl._scroll}")
        wheel(l + w // 2, t + h // 2, -5)
        print(f"  下滚后 _scroll={fl._scroll}")
    finally:
        try:
            fl.close()
        except Exception:
            pass
        time.sleep(0.3)
    return 0


if __name__ == "__main__":
    sys.exit(main())
