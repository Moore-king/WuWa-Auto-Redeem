# -*- coding: utf-8 -*-
"""验证：右键菜单闪现即逝是不是因为 owner 窗口不是前台窗口。"""
from __future__ import annotations

import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui

out = open("logs/_ct.log", "w", encoding="utf-8")


def p(*a):
    out.write(" ".join(str(x) for x in a) + "\n")
    out.flush()


# 造一个最简单的窗口，只在右键时弹菜单
import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32")
user32.DefWindowProcW.restype = ctypes.c_longlong
user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                   ctypes.c_ulonglong, ctypes.c_longlong]

state = {"menu_shown": 0, "peak": 0}
stop = threading.Event()


def watcher():
    """高频轮询菜单窗口出现过的峰值。"""
    while not stop.is_set():
        n = 0

        def cb(h, _):
            if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "#32768":
                nonlocal n
                n += 1
        try:
            win32gui.EnumWindows(cb, None)
        except Exception:
            pass
        state["peak"] = max(state["peak"], n)
        time.sleep(0.005)


class WNDCLASS(ctypes.Structure):
    _fields_ = [("style", ctypes.c_uint), ("lpfnWndProc", ctypes.c_void_p),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                ("hInstance", ctypes.c_void_p), ("hIcon", ctypes.c_void_p),
                ("hCursor", ctypes.c_void_p), ("hbrBackground", ctypes.c_void_p),
                ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p)]


def proc(hwnd, msg, wparam, lparam):
    if msg == win32con.WM_RBUTTONUP:
        menu = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1001, "隐藏悬浮窗")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1002, "清空日志")
        try:
            cmd = win32gui.TrackPopupMenu(
                menu,
                win32con.TPM_LEFTALIGN | win32con.TPM_RIGHTBUTTON
                | win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY,
                100, 100, 0, hwnd, None)
            state["menu_shown"] += 1
            p("  TrackPopupMenu 返回:", cmd)
        finally:
            win32gui.DestroyMenu(menu)
    return user32.DefWindowProcW(hwnd, msg, wparam, lparam)


wc = WNDCLASS()
_wproc = ctypes.CFUNCTYPE(ctypes.c_longlong, ctypes.c_void_p, ctypes.c_uint,
                           ctypes.c_ulonglong, ctypes.c_longlong)(proc)
wc.lpfnWndProc = ctypes.cast(_wproc, ctypes.c_void_p).value
wc.lpszClassName = "MenuProbeCls"
wc.hInstance = win32api.GetModuleHandle(None)
user32.RegisterClassW(ctypes.byref(wc))
hwnd = user32.CreateWindowExW(0, "MenuProbeCls", "mp", 0x00CF0000,
                              400, 300, 360, 200, 0, 0, wc.hInstance, None)
win32gui.ShowWindow(hwnd, 5)
time.sleep(0.5)

threading.Thread(target=watcher, daemon=True).start()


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


# 场景 1：窗口是前台
p("=== 场景 1：探针窗口是前台 ===")
win32gui.SetForegroundWindow(hwnd)
time.sleep(0.5)
state["peak"] = 0
right_click(600, 350)
time.sleep(0.8)
p("  菜单峰值窗口数:", state["peak"], " TrackPopupMenu 调用次数:", state["menu_shown"])
esc()

# 场景 2：别的窗口在前台
p("")
p("=== 场景 2：记事本在前台 ===")
import subprocess
proc_np = subprocess.Popen(["notepad.exe"])
time.sleep(1.8)
found = []


def cb(h, _):
    if win32gui.IsWindowVisible(h) and "Notepad" in win32gui.GetClassName(h):
        found.append(h)


win32gui.EnumWindows(cb, None)
if found:
    win32gui.SetForegroundWindow(found[0])
time.sleep(0.6)
p("  fg ==", win32gui.GetForegroundWindow(), "探针窗口:", hwnd,
  " 探针是前台吗:", win32gui.GetForegroundWindow() == hwnd)
state["peak"] = 0
right_click(600, 350)
time.sleep(0.8)
p("  菜单峰值窗口数:", state["peak"], " TrackPopupMenu 调用次数:", state["menu_shown"])
esc()

p("")
p("=== 场景 3：记事本在前台 + 弹菜单前 SetForegroundWindow(owner) ===")
if found:
    win32gui.SetForegroundWindow(found[0])
time.sleep(0.5)
try:
    win32gui.SetForegroundWindow(hwnd)
except Exception as e:
    p("  SetForegroundWindow 失败:", e)
time.sleep(0.4)
p("  探针是前台吗:", win32gui.GetForegroundWindow() == hwnd)
state["peak"] = 0
right_click(600, 350)
time.sleep(0.8)
p("  菜单峰值窗口数:", state["peak"], " TrackPopupMenu 调用次数:", state["menu_shown"])
esc()

stop.set()
try:
    proc_np.terminate()
except Exception:
    pass
out.close()
