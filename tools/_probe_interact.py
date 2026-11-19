# -*- coding: utf-8 -*-
"""技术探针：验证「分区命中」方案在 Win32 上可行。

要验证 5 件事：
  1. 去掉 WS_EX_TRANSPARENT 后，窗口能收到 WM_MOUSEWHEEL（滚轮）
  2. WM_NCHITTEST 返回 HTCAPTION 时，系统自带拖拽可用
  3. 返回 HTBOTTOMRIGHT 时，系统自带缩放可用
  4. 正文区返回 HTCLIENT 后，左键能否"穿透"到下层窗口（手动转发）
  5. 右键菜单（TrackPopupMenu）能弹出并拿到命令

这是探针，不是最终实现。验证完即删。
"""
import threading
import time

import win32api
import win32con
import win32gui
import win32ui

LOG = []


def log(tag, *a):
    s = " ".join(str(x) for x in a)
    LOG.append(f"[{tag}] {s}")
    print(f"[{tag}] {s}", flush=True)


class Probe:
    W, H = 360, 200
    TITLE_H = 26

    def __init__(self):
        self.hwnd = 0
        self.ready = threading.Event()
        self.scroll = 0
        self.menu_cmd = -1

    def start(self):
        t = threading.Thread(target=self.loop, daemon=True)
        t.start()
        self.ready.wait(3)

    def loop(self):
        hinst = win32api.GetModuleHandle(None)
        wc = win32gui.WNDCLASS()
        wc.style = win32con.CS_DBLCLKS | win32con.CS_HREDRAW | win32con.CS_VREDRAW
        wc.lpfnWndProc = {
            win32con.WM_NCHITTEST: self.on_nchittest,
            win32con.WM_MOUSEWHEEL: self.on_wheel,
            win32con.WM_RBUTTONUP: self.on_rbutton,
            win32con.WM_PAINT: self.on_paint,
            win32con.WM_ERASEBKGND: lambda h, m, w, l: 1,
            win32con.WM_DESTROY: lambda h, m, w, l: win32gui.PostQuitMessage(0),
        }
        wc.hInstance = hinst
        wc.hCursor = win32api.LoadCursor(0, win32con.IDC_ARROW)
        wc.hbrBackground = 0
        wc.lpszClassName = "WuWaProbeX"
        try:
            win32gui.RegisterClass(wc)
        except Exception:
            pass

        x = 100
        y = 100
        # 注意：没有 WS_EX_TRANSPARENT
        self.hwnd = win32gui.CreateWindowEx(
            win32con.WS_EX_LAYERED | win32con.WS_EX_TOPMOST
            | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE,
            "WuWaProbeX", "探针窗口", win32con.WS_POPUP,
            x, y, self.W, self.H, 0, 0, hinst, None)
        win32gui.SetLayeredWindowAttributes(self.hwnd, 0, 235, win32con.LWA_ALPHA)
        try:
            reg = win32gui.CreateRoundRectRgn(0, 0, self.W + 1, self.H + 1, 18, 18)
            win32gui.SetWindowRgn(self.hwnd, reg, True)
        except Exception as e:
            log("region", "失败", e)
        self.font = win32ui.CreateFont({
            "height": -15, "weight": 700, "charset": 134,
            "name": "Microsoft YaHei UI"})
        self.brush = win32ui.CreateBrush(win32con.BS_SOLID, 0x2A2118, 0)
        self.ready.set()
        win32gui.PumpMessages()

    # ---------- 1) 分区命中 ----------
    def on_nchittest(self, hwnd, msg, wparam, lparam):
        x = win32api.LOWORD(lparam)
        y = win32api.HIWORD(lparam)
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        w, hgt = r - l, b - t
        # 坐标是屏幕坐标，转成窗口内相对位置
        rel_x = x - l
        rel_y = y - t

        # 右下角手柄 -> 缩放
        if rel_x >= w - 18 and rel_y >= hgt - 18:
            log("hittest", "右下角 -> HTBOTTOMRIGHT(缩放)")
            return win32con.HTBOTTOMRIGHT
        # 标题栏 -> 拖拽
        if rel_y < self.TITLE_H:
            log("hittest", "标题栏 -> HTCAPTION(拖拽)")
            return win32con.HTCAPTION
        # 正文 -> 常规
        log("hittest", "正文 -> HTCLIENT")
        return win32con.HTCLIENT

    # ---------- 2) 滚轮 ----------
    def on_wheel(self, hwnd, msg, wparam, lparam):
        delta = win32api.HIWORD(wparam)
        delta = delta - 0x10000 if delta >= 0x8000 else delta
        self.scroll += delta
        log("wheel", "收到 WM_MOUSEWHEEL delta=", delta, "累计 scroll=", self.scroll)
        self.invalidate()
        return 0

    # ---------- 3) 右键菜单 ----------
    def on_rbutton(self, hwnd, msg, wparam, lparam):
        x, y = win32gui.GetCursorPos()
        menu = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1001, "隐藏悬浮窗")
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1002, "测试项B")
        try:
            cmd = win32gui.TrackPopupMenu(
                menu, win32con.TPM_LEFTALIGN | win32con.TPM_RIGHTBUTTON
                | win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY,
                x, y, 0, hwnd, None)
        finally:
            win32gui.DestroyMenu(menu)
        self.menu_cmd = cmd
        log("menu", "TrackPopupMenu 返回 cmd=", cmd)
        return 0

    # ---------- 绘制 ----------
    def invalidate(self):
        try:
            win32gui.InvalidateRect(self.hwnd, None, False)
            win32gui.UpdateWindow(self.hwnd)
        except Exception:
            pass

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
            win32gui.DrawTextW(memdc.GetSafeHdc(), f"探针 scroll={self.scroll}",
                               20, (14, 4, W - 14, self.TITLE_H), 0)
            win32gui.DrawTextW(memdc.GetSafeHdc(), "正文区（可滚轮）",
                               10, (16, 40, W - 14, 70), 0)
            mdc.BitBlt((0, 0), (W, H), memdc, (0, 0), win32con.SRCCOPY)
            memdc.DeleteDC()
            win32gui.DeleteObject(bmp.GetHandle())
            win32gui.ReleaseDC(hwnd, hdc)
        except Exception as e:
            log("paint", "失败", e)
        return 0


if __name__ == "__main__":
    p = Probe()
    p.start()
    log("init", "窗口已创建 hwnd=", p.hwnd)
    print("PROBE_READY", flush=True)

    # 后台自动测试：直接发消息验证接收能力
    def auto_test():
        time.sleep(1.5)
        log("test", "--- 发送 WM_MOUSEWHEEL ---")
        win32gui.PostMessage(p.hwnd, win32con.WM_MOUSEWHEEL,
                             (120 << 16), 0)
        time.sleep(0.8)
        log("test", "--- 发送 WM_RBUTTONUP（会弹菜单，可能阻塞）---")
        # 用 PostMessage 异步，避免阻塞测试线程
        win32gui.PostMessage(p.hwnd, win32con.WM_RBUTTONUP, 0, 0)
        time.sleep(1.0)
        log("test", "scroll 累计 =", p.scroll, "| menu_cmd =", p.menu_cmd)
        log("test", "PROBE_RESULT", "wheel_ok=", p.scroll != 0)

    threading.Thread(target=auto_test, daemon=True).start()
    time.sleep(6)
    log("done", "scroll=", p.scroll, "menu_cmd=", p.menu_cmd)
    try:
        win32gui.PostMessage(p.hwnd, win32con.WM_CLOSE, 0, 0)
    except Exception:
        pass
    time.sleep(0.5)
    print("PROBE_SUMMARY", LOG, flush=True)
