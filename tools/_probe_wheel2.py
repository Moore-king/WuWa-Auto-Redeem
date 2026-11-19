# -*- coding: utf-8 -*-
"""技术探针 4：滚轮投递路径的决定性实验。

已确认的事实：
  - WM_MOUSEWHEEL 只发给「焦点窗口」（MSDN 明确），不发给光标下的窗口；
  - 所以悬浮窗若不抢焦点，就永远收不到滚轮。

要分辨三种可能，设计对照实验：
  A. 窗口主动成为前台窗口（SetForegroundWindow），滚轮能否到达？
     -> 若能，说明 mouse_event 本身有效，问题只在焦点路由
  B. 不抢前台，只 SetCapture，滚轮能否到达？
     -> 捕获窗口会收到滚轮
  C. 什么都不做（现状），滚轮到达数

同时测：mouse_event 到底有没有被沙箱吞掉。
验证完即删。
"""
import ctypes
import ctypes.wintypes as wt
import threading
import time

import win32api
import win32con
import win32gui
import win32ui

RESULTS = []


def log(*a):
    s = " ".join(str(x) for x in a)
    RESULTS.append(s)
    print(s, flush=True)


class P:
    W, H = 360, 200

    def __init__(self, noactivate=True):
        self.noactivate = noactivate
        self.hwnd = 0
        self.ready = threading.Event()
        self.hits = 0

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()
        self.ready.wait(3)

    def loop(self):
        hinst = win32api.GetModuleHandle(None)
        wc = win32gui.WNDCLASS()
        wc.style = win32con.CS_HREDRAW | win32con.CS_VREDRAW
        wc.lpfnWndProc = {
            win32con.WM_MOUSEWHEEL: self.on_wheel,
            win32con.WM_PAINT: self.on_paint,
            win32con.WM_ERASEBKGND: lambda h, m, w, l: 1,
            win32con.WM_DESTROY: lambda h, m, w, l: win32gui.PostQuitMessage(0),
        }
        wc.hInstance = hinst
        wc.hCursor = win32api.LoadCursor(0, win32con.IDC_ARROW)
        wc.hbrBackground = 0
        wc.lpszClassName = "WuWaWheelP4"
        try:
            win32gui.RegisterClass(wc)
        except Exception:
            pass
        ex = win32con.WS_EX_LAYERED | win32con.WS_EX_TOPMOST \
            | win32con.WS_EX_TOOLWINDOW
        if self.noactivate:
            ex |= win32con.WS_EX_NOACTIVATE
        cx, cy = win32api.GetCursorPos()
        self.hwnd = win32gui.CreateWindowEx(
            ex, "WuWaWheelP4", "探针4", win32con.WS_POPUP,
            cx - 180, cy - 100, self.W, self.H, 0, 0, hinst, None)
        win32gui.SetLayeredWindowAttributes(self.hwnd, 0, 235, win32con.LWA_ALPHA)
        self.font = win32ui.CreateFont({"height": -15, "weight": 700,
                                         "charset": 134,
                                         "name": "Microsoft YaHei UI"})
        self.brush = win32ui.CreateBrush(win32con.BS_SOLID, 0x2A2118, 0)
        self.ready.set()
        win32gui.PumpMessages()

    def on_wheel(self, hwnd, msg, wparam, lparam):
        self.hits += 1
        log("   ★ 收到 WM_MOUSEWHEEL, 累计=", self.hits)
        return 0

    def on_paint(self, hwnd, msg, wparam, lparam):
        try:
            W, H = self.W, self.H
            hdc = win32gui.GetDC(hwnd)
            mdc = win32ui.CreateDCFromHandle(hdc)
            memdc = mdc.CreateCompatibleDC()
            bmp = win32ui.CreateBitmap()
            bmp.CreateCompatibleBitmap(mdc, W, H)
            memdc.SelectObject(bmp)
            memdc.SelectObject(self.brush)
            memdc.FillRect((0, 0, W, H), self.brush)
            memdc.SetBkMode(win32con.TRANSPARENT)
            memdc.SelectObject(self.font)
            memdc.SetTextColor(0xE8E2DA)
            win32gui.DrawTextW(memdc.GetSafeHdc(),
                               f"hits={self.hits} fg={win32gui.GetForegroundWindow()}",
                               44, (14, 4, W - 14, 40), 0)
            mdc.BitBlt((0, 0), (W, H), memdc, (0, 0), win32con.SRCCOPY)
            memdc.DeleteDC()
            win32gui.DeleteObject(bmp.GetHandle())
            win32gui.ReleaseDC(hwnd, hdc)
        except Exception:
            pass
        return 0


def send_wheel(n=3):
    for _ in range(n):
        win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, 120, 0)
        time.sleep(0.2)


def run(tag, noactivate, foreground=False, capture=False):
    p = P(noactivate=noactivate)
    p.start()
    log("---- %s ----" % tag)
    fg_before = win32gui.GetForegroundWindow()
    log("   当前前台窗口 hwnd=", fg_before, "标题=",
        win32gui.GetWindowText(fg_before)[:40])
    if foreground:
        try:
            win32gui.SetForegroundWindow(p.hwnd)
            time.sleep(0.4)
            log("   SetForegroundWindow 后前台 hwnd=",
                win32gui.GetForegroundWindow())
        except Exception as e:
            log("   SetForegroundWindow 失败:", e)
    if capture:
        win32gui.SetCapture(p.hwnd)
        log("   已 SetCapture")
    time.sleep(0.3)
    send_wheel()
    time.sleep(0.8)
    if capture:
        try:
            win32gui.ReleaseCapture()
        except Exception:
            pass
    log("   >> 命中数 =", p.hits)
    try:
        win32gui.PostMessage(p.hwnd, win32con.WM_CLOSE, 0, 0)
    except Exception:
        pass
    time.sleep(0.3)
    return p.hits


if __name__ == "__main__":
    r_c = run("C. 现状（不抢前台、不捕获）", True)
    r_f = run("A. 主动抢前台 + NOACTIVATE", True, foreground=True)
    r_f2 = run("A2. 主动抢前台 + 允许激活", False, foreground=True)
    r_cap = run("B. SetCapture（不抢前台）", True, capture=True)
    log("==== 结论 ====")
    log("C 不抢前台不捕获 :", r_c)
    log("A 抢前台+NOACT  :", r_f)
    log("A2 抢前台+可激活 :", r_f2)
    log("B 仅捕获        :", r_cap)
    log("mouse_event 是否被沙箱吞掉:",
        "未被吞（至少有一组收到）" if max(r_c, r_f, r_f2, r_cap) else "★被吞掉")
