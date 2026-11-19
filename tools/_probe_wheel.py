# -*- coding: utf-8 -*-
"""临时探针：验证 mouse_event 的 WHEEL 事件到底能不能送达窗口。"""
from __future__ import annotations

import ctypes
import sys
import time

sys.path.insert(0, "C:/Users/wds/Desktop/wwautocode")

import win32api
import win32con
import win32gui

out = open("C:/Users/wds/Desktop/wwautocode/logs/_ct.log", "w", encoding="utf-8")


def p(*a):
    out.write(" ".join(str(x) for x in a) + "\n")
    out.flush()


user32 = ctypes.WinDLL("user32")
user32.DefWindowProcW.restype = ctypes.c_longlong
user32.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                  ctypes.c_ulonglong, ctypes.c_longlong]

WNDPROC = ctypes.CFUNCTYPE(ctypes.c_longlong, ctypes.c_void_p, ctypes.c_uint,
                            ctypes.c_ulonglong, ctypes.c_longlong)


class WNDCLASS(ctypes.Structure):
    _fields_ = [
        ("style", ctypes.c_uint), ("lpfnWndProc", ctypes.c_void_p),
        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
        ("hInstance", ctypes.c_void_p), ("hIcon", ctypes.c_void_p),
        ("hCursor", ctypes.c_void_p), ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p),
    ]


received = []


def proc(hwnd, msg, w, l):
    if msg == 0x020A:  # WM_MOUSEWHEEL
        received.append(win32api.HIWORD(w))
    return user32.DefWindowProcW(hwnd, msg, w, l)


cb = WNDPROC(proc)
wc = WNDCLASS()
wc.lpfnWndProc = ctypes.cast(cb, ctypes.c_void_p).value
wc.lpszClassName = "WheelTestCls"
wc.hInstance = win32api.GetModuleHandle(None)
user32.RegisterClassW(ctypes.byref(wc))
user32.CreateWindowExW.restype = ctypes.c_void_p
user32.CreateWindowExW.argtypes = [ctypes.c_ulong, ctypes.c_wchar_p,
                                   ctypes.c_wchar_p, ctypes.c_ulong,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                   ctypes.c_void_p, ctypes.c_void_p]
hwnd = user32.CreateWindowExW(0, "WheelTestCls", "w", 0x00CF0000,
                              100, 100, 400, 300, 0, 0,
                              ctypes.c_void_p(wc.hInstance), None)
p("hwnd=", hwnd)
win32gui.ShowWindow(hwnd, 5)
time.sleep(0.5)
win32api.SetCursorPos((300, 200))
time.sleep(0.1)
win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
time.sleep(0.05)
win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
time.sleep(0.3)
p("fg==hwnd?", win32gui.GetForegroundWindow() == hwnd)

for sign, name in ((120, "up"), (-120, "down")):
    dw = sign & 0xFFFFFFFF
    dw = dw - 0x100000000 if dw >= 0x80000000 else dw
    win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, dw, 0)
    time.sleep(0.35)
    p(name, "-> received:", list(received))

p("total mouse_event:", len(received))

# ---- 改用 SendInput（真实驱动路径） ----
INPUT_MOUSE = 0
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long),
                ("mouseData", ctypes.c_ulong), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]


class _I(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("padding", ctypes.c_byte * 40)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", ctypes.c_ulong), ("u", _I)]


def send_wheel(delta):
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.mi = MOUSEINPUT(0, 0, ctypes.c_ulong(delta & 0xFFFFFFFF),
                        MOUSEEVENTF_WHEEL, 0, None)
    n = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    return n


user32.SendInput.restype = ctypes.c_uint
user32.SendInput.argtypes = [ctypes.c_uint, ctypes.c_void_p, ctypes.c_int]
received.clear()
p("--- SendInput ---")
for sign, name in ((120, "up"), (-120, "down"), (240, "up2")):
    n = send_wheel(sign)
    time.sleep(0.35)
    p(name, "sent=", n, "-> received:", list(received))

p("total SendInput:", len(received))
out.close()
