# -*- coding: utf-8 -*-
"""悬浮日志窗：游戏在前台时也能看到兑换进度。

为什么不用 tkinter / PyQt：
  - 本机 WorkBuddy 自带的 Python 没有 tkinter，也没装 PyQt/PySide；
  - 所以这里直接用 pywin32（已装）画一个**无边框、始终置顶、点击穿透**
    的小窗口，纯 GDI 绘制，不引入任何新依赖。

半透明怎么做的（踩过的坑）：
  - 最初想用「分层窗口 + UpdateLayeredWindow(ULW_ALPHA) + 32 位预乘 alpha
    DIB」做逐像素透明，实测在本机 64 位 Windows 上极难打通：
      · GDI 画出来的位图没有 alpha 通道，必须自己补预乘 alpha；
      · 补完 alpha 之后要交给 UpdateLayeredWindow，而该 API 对源 DC 的
        位图格式很挑（BI_RGB 32bpp + DIB 段），配合 ctypes 调用时句柄
        还会在 64 位下被符号扩展，极易返回 ERROR_INVALID_WINDOW_HANDLE；
      · 走 pywin32 拿不到 DIB 段的像素指针，只能靠 GDI 画，而 GDI 一画
        就把 alpha 字节冲掉了。
  - 换用**全局透明度**方案，一行搞定而且稳定：
      SetLayeredWindowAttributes(hwnd, 0, 235, LWA_ALPHA)
    整个窗口统一 235/255 的不透明度；
  - 圆角用 SetWindowRgn(CreateRoundRectRgn) 实现 —— 区域和全局透明度
    可以叠加，视觉上就是「半透明的圆角面板」。

特性：
  - 无边框、深色半透明圆角面板、始终置顶；
  - 鼠标点击**穿透到下层窗口**，完全不打断你操作游戏；
  - 不抢焦点（NOACTIVATE）；
  - 只在任务运行时显示，任务结束/停止后自动隐藏；
  - 右键悬浮窗可手动收起。

用法：
    fl = FloatingLog()
    fl.start()
    fl.push("兑换成功: ABC", "ok")
    fl.show()
    fl.hide()
"""
from __future__ import annotations

import threading
import traceback
from typing import List, Tuple

import win32api
import win32con
import win32gui
import win32ui

# 全局不透明度（0~255）
GLOBAL_ALPHA = 235

# 面板底色 / 边框色（COLORREF = 0x00BBGGRR）
BG_COLOR = 0x2A2118        # BGR #18212A 深蓝灰
BORDER_COLOR = 0x6E5A48    # BGR #485A6E
TITLE_COLOR = 0xE8E2DA     # BGR #DAE2E8
TITLE_DIM = 0x4A4238       # BGR #38424A
HINT_COLOR = 0x5A5248      # BGR #48525A

# 文本绘制 flags
DT_LEFT_SINGLE = (0x00 | win32con.DT_SINGLELINE | win32con.DT_NOPREFIX)
DT_RIGHT_SINGLE = (0x01 | win32con.DT_SINGLELINE | win32con.DT_NOPREFIX)


def draw_text(dc, text: str, rect, flags: int = DT_LEFT_SINGLE) -> int:
    """用 **Unicode** 接口画文本。

    两个坑：
    1) PyCDC.DrawText 走的是 ANSI 版 DrawTextA，中文会变成乱码，
       所以这里统一改用 win32gui.DrawTextW；
    2) pywin32 的 DrawTextW 签名是
       DrawTextW(hdc, text, cchText, rect, uFormat) —— 第 3 个参数是
       **字符个数**，不是 flags。填 0 什么都不画，填大了会照着长度
       继续读缓冲区后面的乱码，所以必须传 len(text)。
    """
    try:
        return win32gui.DrawTextW(dc.GetSafeHdc(), text, len(text), rect,
                                  flags)[0]
    except Exception:
        return 0


class FloatingLog:
    """置顶悬浮日志窗（原生 Win32，无边框、可穿透点击）。"""

    WIDTH = 360
    HEIGHT = 200
    MAX_LINES = 7
    TITLE_H = 26
    LINE_H = 22

    COLORS = {
        "info": (0xE8, 0xD4, 0xC8),   # BGR 浅米白
        "ok": (0xA8, 0xE0, 0x66),     # BGR 绿色
        "warn": (0x4A, 0xC5, 0xF5),   # BGR 橙色
        "error": (0x88, 0x88, 0xF8),  # BGR 红色
    }

    def __init__(self, title: str = "鸣潮兑换 · 运行日志"):
        self.title = title
        self.hwnd = 0
        self._lines: List[Tuple[str, str]] = []
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._visible = False
        self._font = None
        self._font_bold = None
        self._brush = None
        self._border_brush = None
        self._region = 0

    # ---------- 线程安全的日志写入 ----------
    def push(self, text: str, level: str = "info") -> None:
        with self._lock:
            self._lines.append((str(text), level))
            if len(self._lines) > 80:
                self._lines = self._lines[-80:]
        self._invalidate()

    def clear(self) -> None:
        with self._lock:
            self._lines.clear()
        self._invalidate()

    # ---------- 窗口创建 ----------
    def start(self) -> bool:
        if self._thread is not None:
            return True
        self._thread = threading.Thread(target=self._message_loop, daemon=True)
        self._thread.start()
        return self._ready.wait(timeout=3.0)

    def _message_loop(self) -> None:
        try:
            hinst = win32api.GetModuleHandle(None)
            wc = win32gui.WNDCLASS()
            wc.style = win32con.CS_DBLCLKS | win32con.CS_HREDRAW | win32con.CS_VREDRAW
            wc.lpfnWndProc = {win32con.WM_PAINT: self._on_paint,
                              win32con.WM_ERASEBKGND: self._on_erase,
                              win32con.WM_RBUTTONUP: self._on_rbutton,
                              win32con.WM_DESTROY: self._on_destroy}
            wc.hInstance = hinst
            wc.hCursor = win32api.LoadCursor(0, win32con.IDC_ARROW)
            wc.hbrBackground = 0
            wc.lpszClassName = "WuWaFloatLog"
            try:
                win32gui.RegisterClass(wc)
            except Exception:
                pass  # 已注册过

            screen_w = win32api.GetSystemMetrics(0)
            x = screen_w - self.WIDTH - 30
            y = 70
            self.hwnd = win32gui.CreateWindowEx(
                win32con.WS_EX_LAYERED | win32con.WS_EX_TOPMOST
                | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE
                | win32con.WS_EX_TRANSPARENT,
                "WuWaFloatLog", self.title, win32con.WS_POPUP,
                x, y, self.WIDTH, self.HEIGHT,
                0, 0, hinst, None,
            )
            if not self.hwnd:
                self._ready.set()
                return

            # 全局透明度（分层窗口 + LWA_ALPHA）
            win32gui.SetLayeredWindowAttributes(
                self.hwnd, 0, GLOBAL_ALPHA, win32con.LWA_ALPHA)

            # 圆角区域（与全局透明度叠加）
            try:
                region = win32gui.CreateRoundRectRgn(
                    0, 0, self.WIDTH + 1, self.HEIGHT + 1, 18, 18)
                win32gui.SetWindowRgn(self.hwnd, region, True)
                self._region = region
            except Exception:
                self._region = 0

            # 字体：必须用 win32ui.CreateFont(dict) 返回 PyCFont，
            # 它才能被 SelectObject 选中（原始 GDI 句柄不行）。
            self._font = win32ui.CreateFont({
                "height": -15, "width": 0, "escapement": 0, "orientation": 0,
                "weight": 400, "italic": False, "underline": False,
                "strike out": False, "charset": 134,
                "out precision": 0, "clip precision": 0, "quality": 0,
                "pitch and family": 0, "name": "Microsoft YaHei UI",
            })
            self._font_bold = win32ui.CreateFont({
                "height": -15, "width": 0, "escapement": 0, "orientation": 0,
                "weight": 700, "italic": False, "underline": False,
                "strike out": False, "charset": 134,
                "out precision": 0, "clip precision": 0, "quality": 0,
                "pitch and family": 0, "name": "Microsoft YaHei UI",
            })
            self._brush = win32ui.CreateBrush(win32con.BS_SOLID, BG_COLOR, 0)
            self._border_brush = win32ui.CreateBrush(
                win32con.BS_SOLID, BORDER_COLOR, 0)

            self._ready.set()
            win32gui.PumpMessages()
        except Exception:
            self._dump_error("message_loop")
            self._ready.set()

    # ---------- 消息处理 ----------
    def _on_erase(self, hwnd, msg, wparam, lparam):
        # 背景自己画，禁止系统擦除（否则会闪）
        return 1

    def _on_rbutton(self, hwnd, msg, wparam, lparam):
        self.hide()
        return 0

    def _on_destroy(self, hwnd, msg, wparam, lparam):
        win32gui.PostQuitMessage(0)
        return 0

    def _on_paint(self, hwnd, msg, wparam, lparam):
        try:
            W, H = self.WIDTH, self.HEIGHT
            hdc = win32gui.GetDC(hwnd)
            mdc = win32ui.CreateDCFromHandle(hdc)
            # 双缓冲，避免闪烁
            memdc = mdc.CreateCompatibleDC()
            bmp = win32ui.CreateBitmap()
            bmp.CreateCompatibleBitmap(mdc, W, H)
            memdc.SelectObject(bmp)
            self._draw_content(memdc)
            # 从内存 DC 拷到窗口 DC
            mdc.BitBlt((0, 0), (W, H), memdc, (0, 0), win32con.SRCCOPY)
            memdc.DeleteDC()
            win32gui.DeleteObject(bmp.GetHandle())
            win32gui.ReleaseDC(hwnd, hdc)
        except Exception:
            self._dump_error("paint")
        return 0

    def _draw_content(self, memdc) -> None:
        """在内存 DC 上画出面板与文字。"""
        W, H = self.WIDTH, self.HEIGHT

        # 底
        memdc.SelectObject(self._brush)
        memdc.FillRect((0, 0, W, H), self._brush)

        # 边框
        memdc.SelectObject(self._border_brush)
        memdc.FrameRect((0, 0, W - 1, H - 1), self._border_brush)

        memdc.SetBkMode(win32con.TRANSPARENT)

        # 标题
        if self._font_bold is not None:
            memdc.SelectObject(self._font_bold)
        memdc.SetTextColor(TITLE_COLOR)
        draw_text(memdc, self.title, (14, 4, W - 78, self.TITLE_H))

        # 右上角提示
        if self._font is not None:
            memdc.SelectObject(self._font)
        memdc.SetTextColor(HINT_COLOR)
        draw_text(memdc, "右键隐藏", (W - 74, 5, W - 12, self.TITLE_H),
                  DT_RIGHT_SINGLE)

        # 分隔线
        memdc.SetTextColor(TITLE_DIM)
        draw_text(memdc, "─" * 42, (14, self.TITLE_H - 7, W - 14,
                                    self.TITLE_H + 11))

        # 日志行
        y = self.TITLE_H + 8
        with self._lock:
            lines = self._lines[-self.MAX_LINES:]
        if not lines:
            memdc.SetTextColor(HINT_COLOR)
            draw_text(memdc, "（等待任务开始…）", (16, y, W - 14, y + self.LINE_H))
            return
        for text, level in lines:
            r, g, b = self.COLORS.get(level, self.COLORS["info"])
            memdc.SetTextColor((b << 16) | (g << 8) | r)
            short = text if len(text) <= 42 else text[:41] + "…"
            draw_text(memdc, short, (16, y, W - 14, y + self.LINE_H))
            y += self.LINE_H

    @staticmethod
    def _dump_error(tag: str) -> None:
        """不要静默吞掉异常：绘制失败会表现为"窗口全透明"，很难排查。"""
        try:
            with open("logs/_floatlog_error.txt", "a", encoding="utf-8") as f:
                f.write(f"--- {tag} ---\n{traceback.format_exc()}\n")
        except Exception:
            pass

    def _invalidate(self) -> None:
        if self.hwnd:
            try:
                win32gui.InvalidateRect(self.hwnd, None, False)
                win32gui.UpdateWindow(self.hwnd)
            except Exception:
                pass

    # ---------- 显示 / 隐藏 ----------
    def show(self) -> None:
        if not self.hwnd:
            if not self.start():
                return
        try:
            win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE)
            self._visible = True
            self._invalidate()
        except Exception:
            self._dump_error("show")

    def hide(self) -> None:
        if self.hwnd:
            try:
                win32gui.ShowWindow(self.hwnd, win32con.SW_HIDE)
                self._visible = False
            except Exception:
                pass

    def close(self) -> None:
        if self.hwnd:
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass

    @property
    def visible(self) -> bool:
        return self._visible
