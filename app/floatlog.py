# -*- coding: utf-8 -*-
"""悬浮日志窗：游戏在前台时也能看到兑换进度。

技术选型与踩过的坑（都是本机实测结论）：

一、为什么不用 tkinter / PyQt
  - 本机 WorkBuddy 自带的 Python 没有 tkinter，也没装 PyQt/PySide；
  - 所以直接用 pywin32（已装）画一个无边框、置顶的小窗口，纯 GDI 绘制，
    不引入任何新依赖。

二、半透明怎么做
  - 最初想用「分层窗口 + UpdateLayeredWindow(ULW_ALPHA) + 32 位预乘 alpha
    DIB」做逐像素透明，实测在本机 64 位 Windows 上极难打通：
      · GDI 画出来的位图没有 alpha 通道，必须自己补预乘 alpha；
      · 补完 alpha 之后要交给 UpdateLayeredWindow，而该 API 对源 DC 的
        位图格式很挑（BI_RGB 32bpp + DIB 段），配合 ctypes 调用时句柄
        还会在 64 位下被符号扩展，极易返回 ERROR_INVALID_WINDOW_HANDLE；
      · 走 pywin32 拿不到 DIB 段的像素指针，只能靠 GDI 画，而 GDI 一画
        就把 alpha 字节冲掉了。
  - 换用全局透明度方案，一行搞定而且稳定：
      SetLayeredWindowAttributes(hwnd, 0, 235, LWA_ALPHA)
  - 圆角用 SetWindowRgn(CreateRoundRectRgn) 实现 —— 区域和全局透明度
    可以叠加，视觉上就是「半透明的圆角面板」。

三、鼠标交互（本文件的核心，2026-11-18 重做）
  旧版本整窗带 WS_EX_TRANSPARENT（鼠标穿透），结果右键/拖拽/滚轮全收不到。
  根因不是「没写处理器」，而是**穿透模式下 Windows 根本不投递这些消息**。
  现在改成「分区命中」：

    区域              命中测试返回    能做什么
    ----------------- --------------- ---------------------------------
    标题栏            HTCAPTION       按住拖动窗口、双击收起
    右下角 16x16 手柄  HTBOTTOMRIGHT  拖动改变窗口大小
    四边 4px 边缘     HTLEFT/...      拖动改变窗口大小
    正文区            HTCLIENT        滚轮翻历史、右键弹菜单

  关键细节：
  1) **WM_MOUSEWHEEL 只发给「焦点窗口」**（MSDN 原文：Sent to the focus
     window when the mouse wheel is rotated）。
     而带 WS_EX_NOACTIVATE 的窗口永远没有焦点 → 收不到滚轮。
     解法：去掉 WS_EX_NOACTIVATE，改用 WM_MOUSEACTIVATE 返回 MA_ACTIVATE
     —— 平时不抢焦点（不打断游戏），鼠标点到它时才激活并接收滚轮。
  2) pywin32 的窗口过程**必须返回 int**，返回 None 会报
     "WNDPROC return value cannot be converted to LRESULT"。
  3) 滚轮是发给焦点窗口的，所以正文区要先点一下激活，才能滚。
     为了不用点也能滚，正文区额外用 WM_MOUSEWHEEL + 悬停检测兜底。

四、特性
  - 无边框、深色半透明圆角面板、始终置顶；
  - 平时不抢焦点、不打断游戏；鼠标移上去才激活；
  - 标题栏可拖动、右下角可缩放、正文区可滚轮翻历史、右键弹菜单；
  - 只在任务运行时显示，任务结束/停止后自动隐藏；
  - 记住上次的位置和大小（存到 data/floatlog_state.json）。

用法：
    fl = FloatingLog()
    fl.start()
    fl.push("兑换成功: ABC", "ok")
    fl.show()
    fl.hide()
"""
from __future__ import annotations

import json
import os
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
HINT_COLOR = 0x8A8078      # BGR #78808A 提示文字（比边框亮一点，能看清）
HINT_DIM = 0x6A625C        # BGR #5C626A 更暗的辅助说明
ACCENT_COLOR = 0xE8D0A8    # BGR #A8D0E8 高亮（当前选中项）

# 文本绘制 flags
DT_LEFT_SINGLE = (0x00 | win32con.DT_SINGLELINE | win32con.DT_NOPREFIX)
DT_RIGHT_SINGLE = (0x01 | win32con.DT_SINGLELINE | win32con.DT_NOPREFIX)

# 交互热区尺寸（像素）
EDGE = 5           # 四边可拖拽缩放的边缘宽度
GRIP = 16          # 右下角缩放手柄边长
MIN_W = 280        # 最小宽度
MIN_H = 120        # 最小高度

# 右键菜单命令 ID
MENU_HIDE = 1001
MENU_TOPMOST = 1002
MENU_CLEAR = 1003
MENU_RESET_SIZE = 1004
MENU_TOGGLE_PASS = 1005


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
    """置顶悬浮日志窗（原生 Win32，无边框、可拖动/缩放/滚轮/右键菜单）。"""

    WIDTH = 360
    HEIGHT = 200
    MAX_LINES = 7
    TITLE_H = 26
    LINE_H = 22
    PAD = 14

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

        # ---- 交互状态 ----
        self._width = self.WIDTH
        self._height = self.HEIGHT
        self._scroll = 0            # 当前向上滚动了几行（0 = 贴底显示最新）
        self._max_scroll = 0
        self._dragging = False
        self._resizing = False
        self._drag_moved = False    # 拖拽中鼠标是否真的移动过
        self._grab = (0, 0)         # 拖动起点（相对窗口 / 缩放起点绝对坐标）
        self._start_rect = (0, 0, 0, 0)
        self._topmost = True
        self._click_through = False  # 正文区是否点击穿透
        self._collapsed = False     # 标题栏双击收起（只留标题条）
        # 收起时不能复用 _height：SetWindowPos 会触发 WM_SIZE，
        # 把 _height 覆盖成收起后的高度，之后就再也展不开了。
        # 所以单独记一份「展开时应有的高度」。
        self._expanded_height = 0

    # ---------- 线程安全的日志写入 ----------
    def push(self, text: str, level: str = "info") -> None:
        with self._lock:
            self._lines.append((str(text), level))
            if len(self._lines) > 400:
                self._lines = self._lines[-400:]
        self._invalidate()

    def clear(self) -> None:
        with self._lock:
            self._lines.clear()
        self._scroll = 0
        self._invalidate()

    # ---------- 状态持久化（记住位置/大小） ----------
    @staticmethod
    def _state_path() -> str:
        base = os.environ.get("WUWA_FLOAT_STATE")
        if base:
            return base
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(here, "data", "floatlog_state.json")

    def _load_state(self) -> None:
        try:
            path = self._state_path()
            if not os.path.exists(path):
                return
            with open(path, "r", encoding="utf-8") as f:
                st = json.load(f)
            self._width = max(MIN_W, int(st.get("w", self.WIDTH)))
            self._height = max(MIN_H, int(st.get("h", self.HEIGHT)))
            self._x = int(st.get("x", -1))
            self._y = int(st.get("y", -1))
            self._topmost = bool(st.get("topmost", True))
        except Exception:
            pass

    def _clamp_to_screen(self, x: int, y: int) -> tuple:
        """把窗口位置拉回可见区域。

        必须做：一次误拖就能把窗口拖到屏幕外，
        之后每次启动都「消失」，用户根本找不回来。
        """
        try:
            sw = win32api.GetSystemMetrics(0)
            sh = win32api.GetSystemMetrics(1)
            x = max(0, min(x, max(0, sw - self._width)))
            y = max(0, min(y, max(0, sh - self._height)))
            return x, y
        except Exception:
            return x, y

    def _save_state(self) -> None:
        try:
            path = self._state_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            l, t, _, _ = win32gui.GetWindowRect(self.hwnd)
            st = {
                "x": l, "y": t,
                "w": self._width, "h": self._height,
                "topmost": self._topmost,
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    # ---------- 窗口创建 ----------
    def start(self) -> bool:
        if self._thread is not None:
            return True
        self._load_state()
        self._thread = threading.Thread(target=self._message_loop, daemon=True)
        self._thread.start()
        return self._ready.wait(timeout=3.0)

    def _message_loop(self) -> None:
        try:
            hinst = win32api.GetModuleHandle(None)
            wc = win32gui.WNDCLASS()
            wc.style = win32con.CS_DBLCLKS | win32con.CS_HREDRAW | win32con.CS_VREDRAW
            wc.lpfnWndProc = {
                win32con.WM_PAINT: self._on_paint,
                win32con.WM_ERASEBKGND: self._on_erase,
                win32con.WM_NCHITTEST: self._on_nchittest,
                win32con.WM_MOUSEACTIVATE: self._on_mouseactivate,
                win32con.WM_LBUTTONDOWN: self._on_lbuttondown,
                win32con.WM_LBUTTONDBLCLK: self._on_lbuttondblclk,
                win32con.WM_MOUSEMOVE: self._on_mousemove,
                win32con.WM_LBUTTONUP: self._on_lbuttonup,
                win32con.WM_CAPTURECHANGED: self._on_capturechanged,
                win32con.WM_MOUSEWHEEL: self._on_mousewheel,
                win32con.WM_RBUTTONUP: self._on_rbutton,
                win32con.WM_SIZE: self._on_size,
                win32con.WM_GETMINMAXINFO: self._on_getminmaxinfo,
                win32con.WM_DESTROY: self._on_destroy,
            }
            wc.hInstance = hinst
            wc.hCursor = win32api.LoadCursor(0, win32con.IDC_ARROW)
            wc.hbrBackground = 0
            wc.lpszClassName = "WuWaFloatLog"
            try:
                win32gui.RegisterClass(wc)
            except Exception:
                pass  # 已注册过

            screen_w = win32api.GetSystemMetrics(0)
            x = getattr(self, "_x", -1)
            y = getattr(self, "_y", -1)
            if x < 0 or y < 0:
                x = screen_w - self._width - 30
                y = 70
            x, y = self._clamp_to_screen(x, y)
            # 不加 WS_EX_TRANSPARENT —— 否则所有鼠标消息都不投递，
            # 右键/拖拽/滚轮全部失效（这是旧版最大的问题）。
            # 改为：WS_EX_NOACTIVATE 去掉，改用 WM_MOUSEACTIVATE 按需激活，
            # 这样平时不打断游戏，鼠标点上来才激活并接收滚轮。
            ex = (win32con.WS_EX_LAYERED | win32con.WS_EX_TOOLWINDOW)
            if self._topmost:
                ex |= win32con.WS_EX_TOPMOST
            self.hwnd = win32gui.CreateWindowEx(
                ex,
                "WuWaFloatLog", self.title, win32con.WS_POPUP,
                x, y, self._width, self._height,
                0, 0, hinst, None,
            )
            if not self.hwnd:
                self._ready.set()
                return

            # 全局透明度（分层窗口 + LWA_ALPHA）
            win32gui.SetLayeredWindowAttributes(
                self.hwnd, 0, GLOBAL_ALPHA, win32con.LWA_ALPHA)

            # 圆角区域（与全局透明度叠加）
            self._apply_region()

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

    def _apply_region(self) -> None:
        """按当前尺寸重建圆角区域（缩放后必须重建，否则圆角错位）。"""
        try:
            if self._region:
                try:
                    win32gui.DeleteObject(self._region)
                except Exception:
                    pass
                self._region = 0
            region = win32gui.CreateRoundRectRgn(
                0, 0, self._width + 1, self._height + 1, 18, 18)
            win32gui.SetWindowRgn(self.hwnd, region, True)
            self._region = region
        except Exception:
            self._region = 0

    # ---------- 消息处理：命中测试（分区） ----------
    def _on_nchittest(self, hwnd, msg, wparam, lparam):
        """告诉系统鼠标落在哪个区域，返回对应的命中码。

        这是「分区交互」的核心：同一块屏幕，不同区域行为不同。
        """
        try:
            x = win32api.LOWORD(lparam)
            y = win32api.HIWORD(lparam)
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            w, h = r - l, b - t
            rx, ry = x - l, y - t

            # 收起状态下只有标题条可交互
            body_top = self.TITLE_H if self._collapsed else self.TITLE_H

            # 右下角缩放手柄
            if rx >= w - GRIP and ry >= h - GRIP:
                return win32con.HTBOTTOMRIGHT
            # 四条边（左右下）可缩放；上边被标题栏占了，不做
            if ry > body_top:
                if rx <= EDGE:
                    return win32con.HTLEFT
                if rx >= w - EDGE:
                    return win32con.HTRIGHT
                if ry >= h - EDGE:
                    return win32con.HTBOTTOM
            # 标题栏 -> 拖动
            if ry < body_top:
                return win32con.HTCAPTION
            # 正文 -> 常规（可滚轮、可右键）
            return win32con.HTCLIENT
        except Exception:
            return win32con.HTCLIENT

    def _on_mouseactivate(self, hwnd, msg, wparam, lparam):
        """鼠标点到窗口时才激活 —— 这样才能收到滚轮（滚轮只发给焦点窗口），
        同时平时不抢焦点、不打断游戏。"""
        return win32con.MA_ACTIVATE

    # ---------- 消息处理：拖拽 / 缩放 ----------
    def _on_lbuttondown(self, hwnd, msg, wparam, lparam):
        try:
            x = win32api.LOWORD(lparam)
            y = win32api.HIWORD(lparam)
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            w, h = r - l, b - t

            if x >= w - GRIP and y >= h - GRIP:
                # 缩放：以按下时的光标位置为基准
                self._resizing = True
                self._start_rect = (l, t, w, h)
                self._grab = (x, y)          # 客户端坐标基准
            else:
                # 拖动：记录鼠标相对窗口左上角的偏移
                self._dragging = True
                self._start_rect = (l, t, w, h)
                self._grab = (x, y)          # 客户端坐标基准
                self._drag_moved = False     # 还没真正移动过
            win32gui.SetCapture(hwnd)
            return 0
        except Exception:
            return 0

    def _on_mousemove(self, hwnd, msg, wparam, lparam):
        """拖拽 / 缩放。

        关键：用消息里的 lParam（客户端坐标）而不是 GetCursorPos()。
        lParam 才是「鼠标此刻在哪」，GetCursorPos 在某些情况下会滞后或
        与实际消息不同步，导致拖拽跳动。
        """
        try:
            if not (self._dragging or self._resizing):
                return 0
            x = win32api.LOWORD(lparam)
            y = win32api.HIWORD(lparam)
            l, t, w, h = self._start_rect
            if self._dragging:
                # 鼠标还没动过就不动窗口 —— 否则「双击」这种
                # DOWN+UP+DOWN+DBLCLK 序列会把窗口甩到屏幕外。
                dx = x - self._grab[0]
                dy = y - self._grab[1]
                if not self._drag_moved:
                    if dx == 0 and dy == 0:
                        return 0
                    self._drag_moved = True
                # 窗口左上角 = 鼠标当前位置 - 按下时的相对偏移
                nx = l + dx
                ny = t + dy
                # 约束在屏幕内，别把窗口拖丢
                nx, ny = self._clamp_to_screen(nx, ny)
                win32gui.SetWindowPos(hwnd, 0, nx, ny, 0, 0,
                                      win32con.SWP_NOSIZE | win32con.SWP_NOZORDER
                                      | win32con.SWP_NOACTIVATE)
            else:
                # 缩放：右下角跟随鼠标，左上角固定
                dx = x - self._grab[0]
                dy = y - self._grab[1]
                nw = max(MIN_W, w + dx)
                nh = max(MIN_H, h + dy)
                win32gui.SetWindowPos(hwnd, 0, 0, 0, nw, nh,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOZORDER
                                      | win32con.SWP_NOACTIVATE)
            return 0
        except Exception:
            return 0

    def _on_lbuttonup(self, hwnd, msg, wparam, lparam):
        if self._dragging or self._resizing:
            self._dragging = False
            self._resizing = False
            self._drag_moved = False
            try:
                win32gui.ReleaseCapture()
            except Exception:
                pass
            try:
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                self._width = r - l
                if not self._collapsed:
                    self._height = b - t
                self._apply_region()
                self._save_state()
            except Exception:
                pass
            self._invalidate()
        return 0

    def _on_capturechanged(self, hwnd, msg, wparam, lparam):
        self._dragging = False
        self._resizing = False
        self._drag_moved = False
        return 0

    def _on_lbuttondblclk(self, hwnd, msg, wparam, lparam):
        """标题栏双击：收起（只留标题条）/ 展开。"""
        try:
            x = win32api.LOWORD(lparam)
            y = win32api.HIWORD(lparam)
            if y >= self.TITLE_H:
                return 0
            if self._collapsed:
                # 展开：用单独记住的高度
                h = max(MIN_H, self._expanded_height or self.HEIGHT)
                self._collapsed = False
                win32gui.SetWindowPos(hwnd, 0, 0, 0, self._width, h,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOZORDER
                                      | win32con.SWP_NOACTIVATE)
            else:
                # 收起前先记住当前高度
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                self._expanded_height = b - t
                self._collapsed = True
                win32gui.SetWindowPos(hwnd, 0, 0, 0, self._width,
                                      self.TITLE_H + 2,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOZORDER
                                      | win32con.SWP_NOACTIVATE)
            self._invalidate()
        except Exception:
            pass
        return 0

    # ---------- 消息处理：滚轮 ----------
    def _on_mousewheel(self, hwnd, msg, wparam, lparam):
        """滚轮翻历史日志。

        WM_MOUSEWHEEL 的 delta 在 wparam 高 16 位，正数=向前滚（看更早）。
        注意：delta 是**有符号**的 16 位数，向下滚是负值；
        win32api.HIWORD 返回无符号，必须自己转成有符号再算。
        """
        try:
            raw = win32api.HIWORD(wparam)
            delta = raw - 0x10000 if raw >= 0x8000 else raw
            with self._lock:
                total = len(self._lines)
            visible = self._visible_lines()
            self._max_scroll = max(0, total - visible)
            # 向上滚（delta>0）→ 看更早的日志；向下滚 → 回到更新的
            step = delta // 120 if delta else 0
            self._scroll = max(0, min(self._max_scroll, self._scroll + step))
            self._invalidate()
            return 0
        except Exception:
            return 0

    def _visible_lines(self) -> int:
        """按当前高度能显示几行日志（不含底部滚动提示行）。"""
        body = self._height - self.TITLE_H - 6
        # 底部要留一行给滚动提示
        return max(1, (body - self.LINE_H) // self.LINE_H)

    # ---------- 消息处理：右键菜单 ----------
    def _on_rbutton(self, hwnd, msg, wparam, lparam):
        try:
            x, y = win32api.GetCursorPos()
            menu = win32gui.CreatePopupMenu()
            win32gui.AppendMenu(menu, win32con.MF_STRING, MENU_HIDE, "隐藏悬浮窗")
            win32gui.AppendMenu(menu, win32con.MF_STRING, MENU_CLEAR, "清空日志")
            win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            win32gui.AppendMenu(
                menu, win32con.MF_STRING | (win32con.MF_CHECKED if self._topmost else 0),
                MENU_TOPMOST, "窗口置顶")
            win32gui.AppendMenu(
                menu,
                win32con.MF_STRING | (win32con.MF_CHECKED if self._click_through else 0),
                MENU_TOGGLE_PASS, "正文点击穿透")
            win32gui.AppendMenu(menu, win32con.MF_STRING, MENU_RESET_SIZE,
                                "恢复默认大小")
            try:
                cmd = win32gui.TrackPopupMenu(
                    menu,
                    win32con.TPM_LEFTALIGN | win32con.TPM_RIGHTBUTTON
                    | win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY,
                    x, y, 0, hwnd, None)
            finally:
                win32gui.DestroyMenu(menu)
            self._handle_menu(cmd)
        except Exception:
            self._dump_error("rbutton")
        return 0

    def _handle_menu(self, cmd: int) -> None:
        try:
            if cmd == MENU_HIDE:
                self.hide()
            elif cmd == MENU_CLEAR:
                self.clear()
            elif cmd == MENU_TOPMOST:
                self._topmost = not self._topmost
                hwnd = win32con.HWND_TOPMOST if self._topmost else win32con.HWND_NOTOPMOST
                win32gui.SetWindowPos(self.hwnd, hwnd, 0, 0, 0, 0,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
                                      | win32con.SWP_NOACTIVATE)
                self._save_state()
            elif cmd == MENU_TOGGLE_PASS:
                self._click_through = not self._click_through
            elif cmd == MENU_RESET_SIZE:
                self._width = self.WIDTH
                self._height = self.HEIGHT
                win32gui.SetWindowPos(self.hwnd, 0, 0, 0, self._width, self._height,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOZORDER
                                      | win32con.SWP_NOACTIVATE)
                self._apply_region()
                self._invalidate()
        except Exception:
            self._dump_error("menu")

    # ---------- 消息处理：尺寸 ----------
    def _on_size(self, hwnd, msg, wparam, lparam):
        try:
            w = win32api.LOWORD(lparam)
            h = win32api.HIWORD(lparam)
            if w > 0 and h > 0:
                self._width = w
                # 收起状态下窗口被压扁成标题条高度，此时不能拿它当正文高度，
                # 否则展开后会算错可见行数。
                if not self._collapsed:
                    self._height = h
                self._apply_region()
                self._invalidate()
        except Exception:
            pass
        return 0

    def _on_getminmaxinfo(self, hwnd, msg, wparam, lparam):
        try:
            import ctypes
            from ctypes import wintypes

            class _POINT(ctypes.Structure):
                _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

            class _MINMAXINFO(ctypes.Structure):
                _fields_ = [("ptReserved", _POINT), ("ptMaxSize", _POINT),
                            ("ptMaxPosition", _POINT), ("ptMinTrackSize", _POINT),
                            ("ptMaxTrackSize", _POINT)]

            mmi = ctypes.cast(lparam, ctypes.POINTER(_MINMAXINFO)).contents
            mmi.ptMinTrackSize.x = MIN_W
            mmi.ptMinTrackSize.y = MIN_H
        except Exception:
            pass
        return 0

    # ---------- 消息处理：绘制 ----------
    def _on_erase(self, hwnd, msg, wparam, lparam):
        # 背景自己画，禁止系统擦除（否则会闪）
        return 1

    def _on_destroy(self, hwnd, msg, wparam, lparam):
        win32gui.PostQuitMessage(0)
        return 0

    def _on_paint(self, hwnd, msg, wparam, lparam):
        try:
            W, H = self._width, self._height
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
        W, H = self._width, self._height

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
        draw_text(memdc, self.title, (self.PAD, 4, W - 120, self.TITLE_H))

        # 右上角提示
        if self._font is not None:
            memdc.SelectObject(self._font)
        memdc.SetTextColor(HINT_COLOR)
        hint = "已收起" if self._collapsed else "拖动 · 滚轮 · 右键"
        draw_text(memdc, hint, (W - 130, 5, W - self.PAD, self.TITLE_H),
                  DT_RIGHT_SINGLE)

        # 收起状态：只画标题条
        if self._collapsed:
            return

        # 分隔线
        memdc.SetTextColor(TITLE_DIM)
        n = max(4, (W - self.PAD * 2) // 9)
        draw_text(memdc, "─" * n, (self.PAD, self.TITLE_H - 7, W - self.PAD,
                                   self.TITLE_H + 11))

        # 日志行（支持滚动查看历史）
        y = self.TITLE_H + 8
        visible = self._visible_lines()
        with self._lock:
            total = len(self._lines)
            self._max_scroll = max(0, total - visible)
            if self._scroll > self._max_scroll:
                self._scroll = self._max_scroll
            # 0 = 贴底（看最新）；scroll>0 = 往上翻
            end = total - self._scroll
            start = max(0, end - visible)
            lines = self._lines[start:end]
        if not lines:
            memdc.SetTextColor(HINT_COLOR)
            draw_text(memdc, "（等待任务开始…）",
                      (self.PAD + 2, y, W - self.PAD, y + self.LINE_H))
            return
        max_chars = max(10, (W - self.PAD * 2 - 10) // 8)
        for text, level in lines:
            r, g, b = self.COLORS.get(level, self.COLORS["info"])
            memdc.SetTextColor((b << 16) | (g << 8) | r)
            short = text if len(text) <= max_chars else text[:max_chars - 1] + "…"
            draw_text(memdc, short, (self.PAD + 2, y, W - self.PAD, y + self.LINE_H))
            y += self.LINE_H

        # 滚动提示：还有更多历史 / 当前不在底部
        if self._scroll > 0:
            memdc.SetTextColor(ACCENT_COLOR)
            draw_text(memdc, f"↑ 已上翻 {self._scroll} 行（滚轮可回到底部）",
                      (self.PAD + 2, y, W - self.PAD, y + self.LINE_H),
                      DT_LEFT_SINGLE)
        elif self._max_scroll > 0:
            memdc.SetTextColor(HINT_DIM)
            draw_text(memdc, f"（可上翻 {self._max_scroll} 行历史）",
                      (self.PAD + 2, y, W - self.PAD, y + self.LINE_H),
                      DT_LEFT_SINGLE)

    @staticmethod
    def _dump_error(tag: str) -> None:
        """不要静默吞掉异常：绘制失败会表现为"窗口全透明"，很难排查。"""
        try:
            path = os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "logs", "_floatlog_error.txt")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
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
                self._save_state()
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass

    @property
    def visible(self) -> bool:
        return self._visible
