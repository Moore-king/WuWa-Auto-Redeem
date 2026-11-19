# -*- coding: utf-8 -*-
"""技术探针 2：验证「系统自带拖拽/缩放」在无边框窗口上是否生效。

关键问题：
  - WM_NCHITTEST 返回 HTCAPTION 后，系统是否会自动处理 WM_NCLBUTTONDOWN 完成拖拽？
    （答案取决于窗口样式有没有 WS_CAPTION/WS_THICKFRAME）
  - 想让系统自带缩放生效，通常需要 WS_THICKFRAME + WM_NCCALCSIZE 处理。

本探针对比 3 种方案：
  A. 纯 WS_POPUP + HTCAPTION        -> 看能否拖
  B. WS_POPUP|WS_THICKFRAME + NCCALCSIZE -> 期望能缩
  C. 完全自己实现拖拽/缩放（WM_LBUTTONDOWN + WM_MOUSEMOVE + ReleaseCapture）

验证完即删。
"""
import ctypes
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


class DragProbe:
    """方案 C：完全自己实现拖拽 + 缩放。不依赖任何系统样式魔法。"""

    W, H = 360, 200
    TITLE_H = 26
    GRIP = 18

    def __init__(self):
        self.hwnd = 0
        self.ready = threading.Event()
        self.dragging = False
        self.resizing = False
        self.grab_off = (0, 0)
        self.start_rect = None
        self.moves = 0

    def start(self):
        threading.Thread(target=self.loop, daemon=True).start()
        self.ready.wait(3)

    def loop(self):
        hinst = win32api.GetModuleHandle(None)
        wc = win32gui.WNDCLASS()
        wc.style = win32con.CS_DBLCLKS | win32con.CS_HREDRAW | win32con.CS_VREDRAW
        wc.lpfnWndProc = {
            win32con.WM_NCHITTEST: self.on_nchittest,
            win32con.WM_LBUTTONDOWN: self.on_lbdown,
            win32con.WM_MOUSEMOVE: self.on_mmove,
            win32con.WM_LBUTTONUP: self.on_lbup,
            win32con.WM_CAPTURECHANGED: self.on_capture_changed,
            win32con.WM_PAINT: self.on_paint,
            win32con.WM_ERASEBKGND: lambda h, m, w, l: 1,
            win32con.WM_DESTROY: lambda h, m, w, l: win32gui.PostQuitMessage(0),
        }
        wc.hInstance = hinst
        wc.hCursor = win32api.LoadCursor(0, win32con.IDC_ARROW)
        wc.hbrBackground = 0
        wc.lpszClassName = "WuWaDragProbe"
        try:
            win32gui.RegisterClass(wc)
        except Exception:
            pass
        self.hwnd = win32gui.CreateWindowEx(
            win32con.WS_EX_LAYERED | win32con.WS_EX_TOPMOST
            | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE,
            "WuWaDragProbe", "拖拽探针", win32con.WS_POPUP,
            200, 200, self.W, self.H, 0, 0, hinst, None)
        win32gui.SetLayeredWindowAttributes(self.hwnd, 0, 235, win32con.LWA_ALPHA)
        reg = win32gui.CreateRoundRectRgn(0, 0, self.W + 1, self.H + 1, 18, 18)
        win32gui.SetWindowRgn(self.hwnd, reg, True)
        self.font = win32ui.CreateFont({"height": -15, "weight": 700,
                                         "charset": 134,
                                         "name": "Microsoft YaHei UI"})
        self.brush = win32ui.CreateBrush(win32con.BS_SOLID, 0x2A2118, 0)
        self.ready.set()
        win32gui.PumpMessages()

    # 命中测试：告诉系统「哪里能拖、哪里能缩」
    def on_nchittest(self, hwnd, msg, wparam, lparam):
        x, y = win32api.LOWORD(lparam), win32api.HIWORD(lparam)
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        rx, ry = x - l, y - t
        w, hgt = r - l, b - t
        if rx >= w - self.GRIP and ry >= hgt - self.GRIP:
            return win32con.HTBOTTOMRIGHT
        if ry < self.TITLE_H:
            return win32con.HTCAPTION
        return win32con.HTCLIENT

    def on_lbdown(self, hwnd, msg, wparam, lparam):
        x, y = win32api.LOWORD(lparam), win32api.HIWORD(lparam)
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        w, hgt = r - l, b - t
        cx, cy = win32api.GetCursorPos()
        if x >= w - self.GRIP and y >= hgt - self.GRIP:
            self.resizing = True
            self.start_rect = (l, t, w, hgt)
            self.grab_off = (cx, cy)
            win32gui.SetCapture(hwnd)
            log("drag", "开始缩放")
        else:
            self.dragging = True
            self.start_rect = (l, t, w, hgt)
            self.grab_off = (cx - l, cy - t)
            win32gui.SetCapture(hwnd)
            log("drag", "开始移动")
        return 0

    def on_mmove(self, hwnd, msg, wparam, lparam):
        if not (self.dragging or self.resizing):
            return 0
        cx, cy = win32api.GetCursorPos()
        l, t, w, hgt = self.start_rect
        self.moves += 1
        if self.dragging:
            nx = cx - self.grab_off[0]
            ny = cy - self.grab_off[1]
            win32gui.SetWindowPos(hwnd, 0, nx, ny, 0, 0,
                                  win32con.SWP_NOSIZE | win32con.SWP_NOZORDER
                                  | win32con.SWP_NOACTIVATE)
        else:
            dx = cx - self.grab_off[0]
            dy = cy - self.grab_off[1]
            nw = max(240, w + dx)
            nh = max(120, hgt + dy)
            win32gui.SetWindowPos(hwnd, 0, 0, 0, nw, nh,
                                  win32con.SWP_NOMOVE | win32con.SWP_NOZORDER
                                  | win32con.SWP_NOACTIVATE)
        return 0

    def on_lbup(self, hwnd, msg, wparam, lparam):
        if self.dragging or self.resizing:
            self.dragging = False
            self.resizing = False
            try:
                win32gui.ReleaseCapture()
            except Exception:
                pass
            l, t, w, hgt = win32gui.GetWindowRect(hwnd)
            log("drag", "结束，最终 rect=", (l, t, w, hgt))
        return 0

    def on_capture_changed(self, hwnd, msg, wparam, lparam):
        self.dragging = False
        self.resizing = False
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
            l, t, w, hgt = win32gui.GetWindowRect(hwnd)
            win32gui.DrawTextW(memdc.GetSafeHdc(),
                               f"拖拽探针 rect=({l},{t},{w},{hgt})",
                               40, (14, 4, W - 14, self.TITLE_H), 0)
            win32gui.DrawTextW(memdc.GetSafeHdc(), "拖我 / 拖右下角",
                               14, (16, 40, W - 14, 70), 0)
            mdc.BitBlt((0, 0), (W, H), memdc, (0, 0), win32con.SRCCOPY)
            memdc.DeleteDC()
            win32gui.DeleteObject(bmp.GetHandle())
            win32gui.ReleaseDC(hwnd, hdc)
        except Exception as e:
            log("paint", "失败", e)
        return 0


if __name__ == "__main__":
    p = DragProbe()
    p.start()
    log("init", "hwnd=", p.hwnd, "初始 rect=",
        win32gui.GetWindowRect(p.hwnd))

    def mk(x, y, w=0, h=0):
        return (x & 0xFFFF) | ((y & 0xFFFF) << 16)

    def auto_test():
        time.sleep(1.0)
        l, t, w, hgt = win32gui.GetWindowRect(p.hwnd)

        # --- 测试1：标题栏拖拽 ---
        log("test", "=== 拖拽测试：按下标题栏 -> 移动 -> 抬起 ===")
        win32gui.PostMessage(p.hwnd, win32con.WM_LBUTTONDOWN, 1, mk(100, 12))
        time.sleep(0.3)
        for i in range(5):
            win32gui.PostMessage(p.hwnd, win32con.WM_MOUSEMOVE, 1,
                                 mk(100 + (i + 1) * 20, 12))
            time.sleep(0.1)
        win32gui.PostMessage(p.hwnd, win32con.WM_LBUTTONUP, 0, mk(200, 12))
        time.sleep(0.5)
        l2, t2, w2, h2 = win32gui.GetWindowRect(p.hwnd)
        log("test", "拖拽后 rect=", (l2, t2, w2, h2),
            "位移=", (l2 - l, t2 - t))

        # --- 测试2：右下角缩放 ---
        log("test", "=== 缩放测试：按下右下角 -> 移动 -> 抬起 ===")
        win32gui.PostMessage(p.hwnd, win32con.WM_LBUTTONDOWN, 1,
                             mk(w2 - 5, h2 - 5))
        time.sleep(0.3)
        for i in range(5):
            win32gui.PostMessage(p.hwnd, win32con.WM_MOUSEMOVE, 1,
                                 mk(w2 - 5 + (i + 1) * 15, h2 - 5 + (i + 1) * 15))
            time.sleep(0.1)
        win32gui.PostMessage(p.hwnd, win32con.WM_LBUTTONUP, 0,
                             mk(w2 + 75, h2 + 75))
        time.sleep(0.5)
        l3, t3, w3, h3 = win32gui.GetWindowRect(p.hwnd)
        log("test", "缩放后 rect=", (l3, t3, w3, h3),
            "尺寸变化=", (w3 - w2, h3 - h2))

        log("test", "PROBE2_RESULT moves=", p.moves)
        log("test", "DRAG_OK=", (l2 != l or t2 != t),
            "RESIZE_OK=", (w3 != w2 or h3 != h2))

    threading.Thread(target=auto_test, daemon=True).start()
    time.sleep(6)
    log("done")
    try:
        win32gui.PostMessage(p.hwnd, win32con.WM_CLOSE, 0, 0)
    except Exception:
        pass
    time.sleep(0.4)
