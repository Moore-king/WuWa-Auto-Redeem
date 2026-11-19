# -*- coding: utf-8 -*-
"""诊断：正文区右键菜单为什么有时弹不出来。"""
from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui

from app.floatlog import FloatingLog

out = open("logs/_ct.log", "w", encoding="utf-8")


def p(*a):
    out.write(" ".join(str(x) for x in a) + "\n")
    out.flush()


def menu_visible():
    found = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "#32768":
            found.append(h)
    win32gui.EnumWindows(cb, None)
    return len(found)


calls = []
_orig_rbutton = FloatingLog._on_rbutton


def spy(self, hwnd, msg, wparam, lparam):
    calls.append("rbutton")
    return _orig_rbutton(self, hwnd, msg, wparam, lparam)


FloatingLog._on_rbutton = spy

_orig_err = FloatingLog._dump_error


def spy_err(tag):
    calls.append("ERR:" + tag)
    import traceback
    out.write(traceback.format_exc())
    out.flush()


FloatingLog._dump_error = staticmethod(spy_err)

fl = FloatingLog("probe")
fl.start()
for i in range(20):
    fl.push("line %d" % i, "info")
fl.show()
time.sleep(0.8)
h = fl.hwnd
win32gui.SetWindowPos(h, 0, 500, 250, 0, 0,
                      win32con.SWP_NOSIZE | win32con.SWP_NOZORDER)
time.sleep(0.4)


def right_click(x, y):
    win32api.SetCursorPos((int(x), int(y)))
    time.sleep(0.15)
    win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
    time.sleep(0.06)
    win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)


def esc():
    win32api.keybd_event(win32con.VK_ESCAPE, 0, 0, 0)
    win32api.keybd_event(win32con.VK_ESCAPE, 0, win32con.KEYEVENTF_KEYUP, 0)
    time.sleep(0.4)


l, t, r, b = win32gui.GetWindowRect(h)
cx, cy = l + (r - l) // 2, t + (b - t) // 2

p("=== 场景 A：悬浮窗自己是前台 ===")
p("fg == hwnd ?", win32gui.GetForegroundWindow() == h)
calls.clear()
right_click(cx, cy)
time.sleep(0.15)
p("  调用序列:", calls, " 菜单窗口数:", menu_visible())
time.sleep(0.5)
p("  0.5s 后菜单窗口数:", menu_visible())
esc()

p("")
p("=== 场景 B：别的窗口在前台（模拟游戏） ===")
# 拿记事当前台
import subprocess
proc = subprocess.Popen(["notepad.exe"])
time.sleep(1.8)
found = []


def cb(h, _):
    if win32gui.IsWindowVisible(h) and "Notepad" in win32gui.GetClassName(h):
        found.append(h)


win32gui.EnumWindows(cb, None)
other = found[0] if found else 0
if other:
    win32gui.SetForegroundWindow(other)
time.sleep(0.6)
p("fg ==", win32gui.GetForegroundWindow(), "notepad =", other,
  " 是前台吗:", win32gui.GetForegroundWindow() == other)
calls.clear()
right_click(cx, cy)
time.sleep(0.15)
p("  调用序列:", calls, " 菜单窗口数:", menu_visible())
time.sleep(0.5)
p("  0.5s 后菜单窗口数:", menu_visible())
esc()

p("")
p("=== 场景 C：先 SetForegroundWindow 再右键 ===")
calls.clear()
try:
    win32gui.SetForegroundWindow(h)
except Exception as e:
    p("SetForegroundWindow 失败:", e)
time.sleep(0.3)
p("fg == hwnd ?", win32gui.GetForegroundWindow() == h)
right_click(cx, cy)
time.sleep(0.15)
p("  调用序列:", calls, " 菜单窗口数:", menu_visible())
time.sleep(0.5)
p("  0.5s 后菜单窗口数:", menu_visible())
esc()

try:
    proc.terminate()
except Exception:
    pass
fl.close()
out.close()
