# -*- coding: utf-8 -*-
"""验证假设：右键弹菜单时，WM_MOUSELEAVE 触发「焦点归还」把菜单顶掉。

监控序列：
  rbutton -> mouseleave -> restore_foreground -> 菜单消失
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

out = open("logs/_ct.log", "w", encoding="utf-8")


def p(*a):
    out.write(" ".join(str(x) for x in a) + "\n")
    out.flush()


seq = []

_orig_leave = FloatingLog._on_mouseleave
_orig_restore = FloatingLog._restore_foreground
_orig_rbutton = FloatingLog._on_rbutton


def spy_leave(self, hwnd, msg, wparam, lparam):
    seq.append("MOUSELEAVE")
    return _orig_leave(self, hwnd, msg, wparam, lparam)


def spy_restore(self):
    seq.append("RESTORE_FG->%s" % win32gui.GetForegroundWindow())
    return _orig_restore(self)


def spy_rbutton(self, hwnd, msg, wparam, lparam):
    seq.append("RBUTTONUP")
    r = _orig_rbutton(self, hwnd, msg, wparam, lparam)
    seq.append("RBUTTONUP_DONE")
    return r


FloatingLog._on_mouseleave = spy_leave
FloatingLog._restore_foreground = spy_restore
FloatingLog._on_rbutton = spy_rbutton

fl = FloatingLog("probe2")
fl.start()
for i in range(20):
    fl.push("line %d" % i, "info")
fl.show()
time.sleep(0.8)
h = fl.hwnd
win32gui.SetWindowPos(h, 0, 500, 250, 0, 0,
                      win32con.SWP_NOSIZE | win32con.SWP_NOZORDER)
time.sleep(0.4)

l, t, r, b = win32gui.GetWindowRect(h)
cx, cy = l + (r - l) // 2, t + (b - t) // 2

# 造一个「游戏」前台窗口
import subprocess
proc_np = subprocess.Popen(["notepad.exe"])
time.sleep(1.8)
found = []


def cb(h, _):
    if win32gui.IsWindowVisible(h) and "Notepad" in win32gui.GetClassName(h):
        found.append(h)


win32gui.EnumWindows(cb, None)
other = found[0] if found else 0
if other:
    win32gui.SetForegroundWindow(other)
time.sleep(0.8)
p("notepad(游戏) =", other, " 当前 fg =", win32gui.GetForegroundWindow())
p("浮窗记录的 _prev_foreground =", fl._prev_foreground)
p("")

# 悬停到浮窗上（这会注册 leave 跟踪），然后右键
win32api.SetCursorPos((cx, cy))
time.sleep(0.3)
seq.clear()
p("--- 右键按下 ---")
win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
time.sleep(0.08)
win32api.mouse_event(win32con.MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
time.sleep(1.2)
p("消息序列:", seq)
p("结束后 fg =", win32gui.GetForegroundWindow(), "(notepad=", other, ")")


def menu_now():
    n = []

    def cb2(hh, _):
        if win32gui.IsWindowVisible(hh) and win32gui.GetClassName(hh) == "#32768":
            n.append(hh)
    win32gui.EnumWindows(cb2, None)
    return len(n)


p("菜单窗口数:", menu_now())
try:
    proc_np.terminate()
except Exception:
    pass
fl.close()
out.close()
