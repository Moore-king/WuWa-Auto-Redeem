# -*- coding: utf-8 -*-
"""悬浮日志窗：游戏在前台时也能看到兑换进度。

技术选型与踩过的坑（都是本机实测结论）：

一、为什么不用 tkinter / PyQt
  - 开发环境的 Python 未自带 tkinter，也没有 PyQt/PySide；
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

三、鼠标交互（本文件的核心，2026-11-18 重做两次）

  【第一版的问题】整窗带 WS_EX_TRANSPARENT（鼠标穿透），右键/拖拽/滚轮全收不到。
  根因不是「没写处理器」，而是**穿透模式下 Windows 根本不投递这些消息**。

  【第二版的问题（假阳性）】改成「分区命中」：标题栏返回 HTCAPTION、边缘返回
  HTBOTTOMRIGHT 等。**这是错的** —— 一旦命中测试返回非客户区码，Windows 就改走
  **非客户区消息**（WM_NCLBUTTONDOWN / WM_NCLBUTTONDBLCLK / WM_NCRBUTTONUP），
  而我们注册的处理器全在**客户区消息**（WM_LBUTTONDOWN / WM_LBUTTONDBLCLK /
  WM_RBUTTONUP）上，于是：
      · 双击标题栏 -> 收到的是 WM_NCLBUTTONDBLCLK -> 我们的处理器根本不执行
      · 右键标题栏 -> 收到的是 WM_NCRBUTTONUP -> 右键菜单在标题栏不弹
      · 拖右下角   -> 收到的是 WM_NCLBUTTONDOWN -> 我们的缩放逻辑根本不执行
  而上一版自检用 PostMessage 直接投递客户区消息，**绕过了 Windows 的命中测试
  分派**，所以测出来「全部通过」，实际用真鼠标一测：缩放和双击完全失效。
  教训：交互必须用**真实鼠标事件**（SetCursorPos + mouse_event）验证，
  PostMessage 只能验证处理器逻辑，验证不了「消息能不能到」。

  【现在的做法】命中测试**一律返回 HTCLIENT**，所有交互自己处理，
  消息永远走客户区通道，行为可预期、可测试：

    区域              能做什么
    ----------------- ------------------------------------------------
    标题栏            按住拖动窗口、双击收起/展开
    右下角 16x16 手柄  拖动改变窗口大小（宽高同时）
    右边缘 / 下边缘     只改宽 / 只改高
    正文区            滚轮翻历史、右键弹菜单
    悬停各区          光标形状跟着变（↖/↔/↕/移动箭头）

  另有「鼠标穿透」开关（右键菜单 / 网页面板都能切）：开启后整窗对鼠标透明，
  点击直接落到游戏上；因为窗口不再接收鼠标，**关闭穿透要靠网页面板的按钮**。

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
  - 标题栏可拖动、右下角/边缘可缩放、正文区可滚轮翻历史、右键弹菜单；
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

# 状态/错误日志必须写进「可写根目录」（源码=项目根，打包后=exe 同级）。
# 不能用 __file__ 推：打包后 __file__ 在 _internal 里，悬浮窗位置会写进
# 程序包内部 —— 用户看不到、手动更新换目录时也会丢。
from .paths import ROOT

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
# 滚动条（右侧竖条）：轨道淡到"知道有条"即可，滑块用强调色的暗一档
SCROLL_TRACK = 0x3E362C    # BGR #2C363E
SCROLL_THUMB = 0xA88E6C    # BGR #6C8EA8，比轨道明显、但不抢文字

# 文本绘制 flags
DT_LEFT_SINGLE = (0x00 | win32con.DT_SINGLELINE | win32con.DT_NOPREFIX)
DT_RIGHT_SINGLE = (0x01 | win32con.DT_SINGLELINE | win32con.DT_NOPREFIX)

# 交互热区尺寸（像素）
EDGE = 5           # 四边可拖拽缩放的边缘宽度
GRIP = 20          # 右下角缩放手柄边长（命中区，要比画出来的图形大一点才好抓）
MIN_W = 280        # 最小宽度
MIN_H = 120        # 最小高度

# 窗口圆角半径。
# 不能太大 —— 圆角会把窗口**最角落的像素切掉**，那里已经不是窗口了，
# 鼠标点在右下角会直接穿过去落到下面的窗口上，右下角手柄就永远抓不到。
# 半径 10 时，(w-3, h-3) 仍在窗口内，手柄可抓。
CORNER = 10

# 右键菜单命令 ID
MENU_HIDE = 1001
MENU_TOPMOST = 1002
MENU_CLEAR = 1003
MENU_RESET_SIZE = 1004
MENU_TOGGLE_PASS = 1005

GWL_EXSTYLE = -20


def _set_ex_style(hwnd: int, mask: int, on: bool) -> bool:
    """改窗口扩展样式（加/减 mask 里的位）。

    **不能用 win32gui.SetWindowLong** —— 它走的是 32 位的 SetWindowLongW，
    在 64 位进程里改扩展样式会直接**让进程崩溃**（不是抛异常，是硬崩）。
    必须用 SetWindowLongPtrW，参数类型要显式声明成 64 位指针。

    返回是否改成功。
    """
    try:
        import ctypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        fn = user32.SetWindowLongPtrW
        fn.restype = ctypes.c_ssize_t
        fn.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        get = user32.GetWindowLongPtrW
        get.restype = ctypes.c_ssize_t
        get.argtypes = [ctypes.c_void_p, ctypes.c_int]

        h = ctypes.c_void_p(hwnd & 0xFFFFFFFFFFFFFFFF)
        cur = get(h, GWL_EXSTYLE)
        new = (cur | mask) if on else (cur & ~mask)
        if new == cur:
            return True
        fn(h, GWL_EXSTYLE, new)
        return True
    except Exception:
        return False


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
        self._wheel_accum = 0.0     # 滚轮 delta 累积（换算成整行用）
        self._dragging = False
        self._resizing = False
        self._drag_moved = False    # 拖拽中鼠标是否真的移动过
        self._resize_mode = ""      # grip / edge_l / edge_r / edge_b
        self._grab = (0, 0)         # 按下时：光标相对窗口左上角的偏移
        self._start_rect = (0, 0, 0, 0)
        self._topmost = True
        self._click_through = False  # 整窗点击穿透（鼠标直接落到游戏上）
        self._collapsed = False     # 标题栏双击收起（只留标题条）
        self._prev_foreground = 0   # 激活悬浮窗之前的前台窗口（要还回去）
        self._menu_open = False     # 右键菜单是否正在弹出（期间禁止归还焦点）
        self._hover = ""            # 鼠标当前悬停的区域（用于高亮手柄）
        # 画手柄用的两支常驻画笔（普通 / 悬停高亮）
        self._pen_grip = None
        self._pen_grip_hover = None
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
        return str(ROOT / "data" / "floatlog_state.json")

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
            # 先写临时文件再 replace：直接 open(path,"w") 写到一半被杀进程，
            # json 会被截断，下次启动 _load_state 读失败就回默认位置 ——
            # 用户拖好的浮窗位置凭空没了。与 codes/daily/blocked 同一套做法。
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(st, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except Exception:
            pass

    # ---------- 窗口创建 ----------
    def start(self) -> bool:
        if self._thread is not None:
            return bool(self.hwnd)
        self._load_state()
        self._ready.clear()
        self._thread = threading.Thread(target=self._message_loop, daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        # 必须校验 hwnd：窗口创建失败时 _message_loop 也会 set() _ready，
        # 以前这里直接返回 True，调用方以为窗口开好了，接着对 hwnd=0 调
        # ShowWindow 抛异常，只写进错误日志，界面却显示「已打开」。
        if not self.hwnd:
            self._thread = None
            return False
        return True

    def _message_loop(self) -> None:
        try:
            hinst = win32api.GetModuleHandle(None)
            wc = win32gui.WNDCLASS()
            wc.style = win32con.CS_DBLCLKS | win32con.CS_HREDRAW | win32con.CS_VREDRAW
            wc.lpfnWndProc = {
                win32con.WM_PAINT: self._on_paint,
                win32con.WM_ERASEBKGND: self._on_erase,
                win32con.WM_NCHITTEST: self._on_nchittest,
                win32con.WM_SETCURSOR: self._on_setcursor,
                win32con.WM_MOUSEACTIVATE: self._on_mouseactivate,
                win32con.WM_LBUTTONDOWN: self._on_lbuttondown,
                win32con.WM_LBUTTONDBLCLK: self._on_lbuttondblclk,
                win32con.WM_MOUSEMOVE: self._on_mousemove,
                win32con.WM_LBUTTONUP: self._on_lbuttonup,
                win32con.WM_CAPTURECHANGED: self._on_capturechanged,
                win32con.WM_MOUSEWHEEL: self._on_mousewheel,
                win32con.WM_MOUSELEAVE: self._on_mouseleave,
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
            # 注意：SetWindowRgn 成功后 region 的所有权就归系统了，
            # 这里**不能**再 DeleteObject 旧的 —— 那是在释放系统持有的 GDI 对象，
            # 拖拽缩放时高频触发，迟早把无关对象删掉导致崩溃。
            # 正确做法是只把引用清零，让系统自己回收上一次那个 region。
            self._region = 0
            region = win32gui.CreateRoundRectRgn(
                0, 0, self._width + 1, self._height + 1, CORNER, CORNER)
            win32gui.SetWindowRgn(self.hwnd, region, True)
            self._region = region
        except Exception:
            self._region = 0

    # ---------- 消息处理：命中测试（分区） ----------
    def _region_at(self, cx: int, cy: int) -> str:
        """按**客户区坐标**判断鼠标落在哪个区域。

        返回值：title / body / grip / edge_l / edge_r / edge_b
        收起状态下只保留标题栏可交互。
        """
        w, h = self._width, self._height
        if self._collapsed:
            return "title" if cy < self.TITLE_H else "body"
        # 右下角缩放手柄
        if cx >= w - GRIP and cy >= h - GRIP:
            return "grip"
        # 四条边（右侧/下侧/左侧）可缩放
        if cy >= h - EDGE:
            return "edge_b"
        if cx >= w - EDGE:
            return "edge_r"
        if cx <= EDGE:
            return "edge_l"
        # 标题栏 -> 拖动
        if cy < self.TITLE_H:
            return "title"
        return "body"

    def _on_nchittest(self, hwnd, msg, wparam, lparam):
        """命中测试：**一律返回 HTCLIENT**。

        为什么不返回 HTCAPTION / HTBOTTOMRIGHT：
        一旦返回非客户区码，Windows 会把鼠标消息改走**非客户区通道**
        （WM_NCLBUTTONDOWN / WM_NCLBUTTONDBLCLK / WM_NCRBUTTONUP），
        而我们的处理器全部注册在客户区消息上，消息根本到不了 ——
        表现就是「双击没反应、右键不弹菜单、拖不动边框」。

        返回 HTCLIENT 后，所有鼠标消息都走客户区通道，
        拖动/缩放/双击/右键全部由我们自己实现，行为可预期、可测试。
        """
        return win32con.HTCLIENT

    def _on_setcursor(self, hwnd, msg, wparam, lparam):
        """按所在区域切换鼠标指针形状，给用户「哪里能拖」的视觉提示。

        坑（实测，本机 Win11 + pywin32）：**WM_SETCURSOR 的 lParam 不可信**。
        本机投递过来的 lParam 恒为 0x02000001（用原生 ctypes 窗口过程复现，
        同样的垃圾值），根本不是鼠标坐标。早期版本用
        `win32api.LOWORD(lparam)` 换算落点 → 换算出来的坐标永远是「下边缘」
        → 鼠标一移进悬浮窗就被强制成上下箭头（用户实测：正文区也是箭头）。
        正确做法：**用 GetCursorPos() 取真实光标位置**。
        """
        try:
            sx, sy = win32api.GetCursorPos()
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            region = self._region_at(sx - l, sy - t)
            cur = {
                "grip": win32con.IDC_SIZENWSE,
                "edge_l": win32con.IDC_SIZEWE,
                "edge_r": win32con.IDC_SIZEWE,
                "edge_b": win32con.IDC_SIZENS,
                "title": win32con.IDC_ARROW,
                "body": win32con.IDC_ARROW,
            }.get(region, win32con.IDC_ARROW)
            win32api.SetCursor(win32api.LoadCursor(0, cur))
            return 1
        except Exception:
            return 0

    def _on_mouseactivate(self, hwnd, msg, wparam, lparam):
        """点击时才激活 —— 滚轮只发给**焦点窗口**，不激活就收不到。

        但要分区域：
          · 标题栏 -> MA_NOACTIVATE，拖动窗口时**不抢游戏焦点**
          · 正文区 -> MA_ACTIVATE，点一下才能用滚轮翻历史

        激活前先记住原来的前台窗口（游戏），鼠标移走后要还回去，
        否则游戏的键盘输入会一直打到悬浮窗上。
        """
        try:
            cx, cy = win32api.GetCursorPos()
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            region = self._region_at(cx - l, cy - t)
        except Exception:
            region = "body"
        if region == "title":
            return win32con.MA_NOACTIVATE
        self._remember_foreground()
        return win32con.MA_ACTIVATE

    def _on_setfocus(self, hwnd, msg, wparam, lparam):
        """拿到键盘焦点。

        只有「前台窗口」不够 —— WM_MOUSEWHEEL 发给的是**键盘焦点窗口**。
        悬浮窗是 WS_POPUP 且带 WS_EX_TOOLWINDOW，激活后**不一定**自动
        拿到键盘焦点（实测 GetFocus() 仍然是别的窗口），滚轮就还是收不到。
        所以这里显式 SetFocus 一次。
        """
        return 0

    def _focus_self(self) -> None:
        """把键盘焦点明确拿到本窗口（滚轮需要）。"""
        try:
            if not self.hwnd:
                return
            win32gui.SetForegroundWindow(self.hwnd)
            win32gui.SetFocus(self.hwnd)
        except Exception:
            pass

    # ---------- 消息处理：拖拽 / 缩放 ----------
    def _on_lbuttondown(self, hwnd, msg, wparam, lparam):
        """按下：根据落点区域决定是「拖动窗口」还是「改变大小」。

        记录的是**屏幕坐标下的锚点**（光标相对窗口边的偏移），
        移动时用光标的绝对屏幕位置反算目标矩形 —— 这样不会累积误差，
        也不会因为窗口被 SetWindowPos 移动过而漂移。
        """
        try:
            x = win32api.LOWORD(lparam)
            y = win32api.HIWORD(lparam)
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            w, h = r - l, b - t
            region = self._region_at(x, y)

            self._start_rect = (l, t, r, b)     # (左, 上, 右, 下)
            # 光标相对窗口左上角的偏移（客户区坐标 == 窗口坐标，无边框）
            self._grab = (x, y)

            if region == "title":
                self._dragging = True
                self._drag_moved = False
                self._resize_mode = ""
            elif region in ("grip", "edge_l", "edge_r", "edge_b"):
                self._resizing = True
                self._resize_mode = region
            else:
                # 正文区：不拖动，只让窗口获得焦点（用于滚轮）
                self._dragging = False
                self._resizing = False
                self._resize_mode = ""
                return 0
            win32gui.SetCapture(hwnd)
            return 0
        except Exception:
            return 0

    def _on_mousemove(self, hwnd, msg, wparam, lparam):
        """拖拽 / 缩放。

        用光标的**绝对屏幕位置**反算目标矩形：
          · 拖动 -> 左上角 = 光标 - 按下时的相对偏移（窗口跟手）
          · 缩放 -> 被拖的那条边跟着光标走，对面的边固定不动
        不用 lParam 增量累加 —— 窗口本身在动，累加会漂移。
        """
        try:
            if not (self._dragging or self._resizing):
                # 鼠标在窗口内移动 -> 顺便注册「鼠标离开」通知，
                # 并记下当前前台窗口（此刻悬浮窗还没被激活，
                # 记到的就是游戏/浏览器，等下要还回去）
                self._watch_leave()
                self._remember_foreground()
                # 记下悬停区域：手柄要靠它高亮
                self._update_hover(hwnd)
                return 0
            l, t, r, b = self._start_rect
            w0, h0 = r - l, b - t
            gx, gy = self._grab
            try:
                px, py = win32api.GetCursorPos()
            except Exception:
                x = win32api.LOWORD(lparam)
                y = win32api.HIWORD(lparam)
                px, py = l + x, t + y

            if self._dragging:
                if not self._drag_moved:
                    if px == l + gx and py == t + gy:
                        return 0
                    self._drag_moved = True
                nx = px - gx
                ny = py - gy
                nx, ny = self._clamp_to_screen(nx, ny)
                win32gui.SetWindowPos(hwnd, 0, nx, ny, 0, 0,
                                      win32con.SWP_NOSIZE | win32con.SWP_NOZORDER
                                      | win32con.SWP_NOACTIVATE)
            else:
                mode = self._resize_mode
                if mode == "grip":
                    nw = max(MIN_W, w0 - (r - px))
                    nh = max(MIN_H, h0 - (b - py))
                    win32gui.SetWindowPos(hwnd, 0, l, t, nw, nh,
                                          win32con.SWP_NOZORDER
                                          | win32con.SWP_NOACTIVATE)
                elif mode == "edge_r":
                    nw = max(MIN_W, w0 + (px - r))
                    win32gui.SetWindowPos(hwnd, 0, l, t, nw, h0,
                                          win32con.SWP_NOZORDER
                                          | win32con.SWP_NOACTIVATE)
                elif mode == "edge_l":
                    nw = max(MIN_W, w0 + (l - px))
                    nx = l + (w0 - nw)
                    win32gui.SetWindowPos(hwnd, 0, nx, t, nw, h0,
                                          win32con.SWP_NOZORDER
                                          | win32con.SWP_NOACTIVATE)
                elif mode == "edge_b":
                    nh = max(MIN_H, h0 + (py - b))
                    win32gui.SetWindowPos(hwnd, 0, l, t, w0, nh,
                                          win32con.SWP_NOZORDER
                                          | win32con.SWP_NOACTIVATE)
            return 0
        except Exception:
            return 0

    def _on_lbuttonup(self, hwnd, msg, wparam, lparam):
        if self._dragging or self._resizing:
            self._dragging = False
            self._resizing = False
            self._drag_moved = False
            self._resize_mode = ""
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
        self._resize_mode = ""
        return 0

    def _on_lbuttondblclk(self, hwnd, msg, wparam, lparam):
        """标题栏双击：收起（只留标题条）/ 展开。

        注意：命中测试返回 HTCLIENT 之后，Windows 才会把双击
        作为 WM_LBUTTONDBLCLK 送到客户区 —— 之前返回 HTCAPTION 时
        它走的是 WM_NCLBUTTONDBLCLK，这个处理器根本收不到。
        """
        try:
            x = win32api.LOWORD(lparam)
            y = win32api.HIWORD(lparam)
            if self._region_at(x, y) != "title":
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
    @staticmethod
    def _wheel_delta(wparam) -> int:
        """从 WM_MOUSEWHEEL 的 wParam 里取出**有符号**滚动增量。

        ⚠️ v0.7.0 修掉的 bug（用户实测：「只能往上滚，不能往下滚」）：
        wParam 高 16 位是 delta，向下滚时 delta 为负，最高位因此是 1。
        pywin32 把 wParam 当**无符号 32 位**传进来（-120 格 →
        0xFF880000 = 4287102976），而 `win32api.HIWORD()` 的入参是 C long，
        装不下 > 2^31-1 的值 → 直接抛 OverflowError。
        旧代码外层一个大 `except Exception: return 0` 把它吞了，
        于是**下滚完全没反应，日志里一个字都不留**（上滚正常，特别迷惑）。

        这里纯用 Python 位运算，正负两种传入（真实滚轮 / PostMessage）
        都能算对，也不依赖 pywin32 的 C 层转换。
        """
        word = (int(wparam) >> 16) & 0xFFFF
        return word - 0x10000 if word >= 0x8000 else word

    def _on_mousewheel(self, hwnd, msg, wparam, lparam):
        """滚轮翻历史日志。

        两个坑：
        1) 滚轮 delta 在 wparam 高 16 位且**有符号**，见 `_wheel_delta()`；
        2) WM_MOUSEWHEEL 只发给**焦点窗口**（MSDN 原文：Sent to the focus
           window when the mouse wheel is rotated）。游戏在前台占着焦点时，
           滚轮会被游戏吃掉 —— 所以正文区点击时必须能激活本窗口
           （见 _on_mouseactivate），并且鼠标移出后要把焦点还给游戏
           （见 _on_mouseleave）。

        delta 一般是 120 的整数倍（WHEEL_DELTA），但高精度鼠标可能给
        更小的值，所以用累积器换算成整行，避免丢掉小数格。
        """
        try:
            delta = self._wheel_delta(wparam)
        except Exception:
            return 0
        if not delta:
            return 0
        try:
            with self._lock:
                total = len(self._lines)
            visible = self._visible_lines()
            self._max_scroll = max(0, total - visible)
            # 方向翻转时丢掉上一方向的零头：否则"先上滚半格再下滚"
            # 要多吃一格才反应，手感像卡住。
            if self._wheel_accum and (self._wheel_accum > 0) != (delta > 0):
                self._wheel_accum = 0.0
            self._wheel_accum += delta
            step = int(self._wheel_accum / 120.0)
            if step:
                self._wheel_accum -= step * 120
                # 向上滚（delta>0）→ 看更早的日志；向下滚 → 回到更新的
                self._scroll = max(0, min(self._max_scroll, self._scroll + step))
            self._invalidate()
        except Exception:
            pass
        return 0

    def _visible_lines(self) -> int:
        """按当前高度能显示几行日志（不含底部滚动提示行）。"""
        body = self._height - self.TITLE_H - 6
        # 底部要留一行给滚动提示
        return max(1, (body - self.LINE_H) // self.LINE_H)

    # ---------- 消息处理：焦点归还 ----------
    def _watch_leave(self) -> None:
        """注册 WM_MOUSELEAVE：鼠标移出窗口时通知我们。

        为什么必须要这个通知：
        没有 SetCapture 时，鼠标一旦移出窗口就**收不到 WM_MOUSEMOVE**，
        于是「鼠标已经离开悬浮窗」这件事我们永远不知道，
        焦点就一直卡在悬浮窗上 —— 游戏的键盘输入全废。

        TrackMouseEvent 是 Win32 标准的「鼠标离开」通知机制。
        """
        try:
            import ctypes
            from ctypes import wintypes

            class _TRACKMOUSEEVENT(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD),
                    ("hwndTrack", wintypes.HWND),
                    ("dwHoverTime", wintypes.DWORD),
                ]

            tme = _TRACKMOUSEEVENT()
            tme.cbSize = ctypes.sizeof(_TRACKMOUSEEVENT)
            tme.dwFlags = 0x00000002          # TME_LEAVE
            tme.hwndTrack = self.hwnd
            tme.dwHoverTime = 0
            ctypes.windll.user32.TrackMouseEvent(ctypes.byref(tme))
        except Exception:
            pass

    def _update_hover(self, hwnd) -> None:
        """更新「鼠标悬停在哪个区域」，变化时重绘（手柄高亮用）。"""
        try:
            sx, sy = win32api.GetCursorPos()
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            region = self._region_at(sx - l, sy - t)
            if region != self._hover:
                self._hover = region
                self._invalidate()
        except Exception:
            pass

    def _on_mouseleave(self, hwnd, msg, wparam, lparam):
        """鼠标移出窗口 -> 把前台还给之前的窗口（游戏）。

        悬浮窗为了收滚轮需要焦点，但绝不能一直占着游戏的焦点，
        否则玩家按键盘游戏里没反应。移开鼠标即归还。

        坑：右键弹菜单时**不能**在这里归还焦点。
        TrackPopupMenu 内部会跑一个模态消息循环，弹出的菜单窗口
        会立刻让我们的窗口收到 WM_MOUSELEAVE —— 要是这时把前台
        切走，刚弹出来的菜单会**当场消失**（用户表现为：右键菜单
        一闪就没，有时要试好几次才出得来）。
        所以菜单打开期间（_menu_open）一律不归还，等菜单关掉再说。
        """
        try:
            if getattr(self, "_menu_open", False):
                return 0
            self._restore_foreground()
        except Exception:
            pass
        return 0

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
                MENU_TOGGLE_PASS, "点击穿透（点到游戏上）")
            win32gui.AppendMenu(menu, win32con.MF_STRING, MENU_RESET_SIZE,
                                "恢复默认大小")
            # 菜单弹出期间锁住「焦点归还」：
            # TrackPopupMenu 跑模态循环时会派发 WM_MOUSELEAVE，
            # 那时归还焦点会让刚弹出的菜单立刻消失（见 _on_mouseleave 注释）。
            self._menu_open = True
            try:
                cmd = win32gui.TrackPopupMenu(
                    menu,
                    win32con.TPM_LEFTALIGN | win32con.TPM_RIGHTBUTTON
                    | win32con.TPM_RETURNCMD | win32con.TPM_NONOTIFY,
                    x, y, 0, hwnd, None)
            finally:
                self._menu_open = False
                win32gui.DestroyMenu(menu)
            self._handle_menu(cmd)
            # 菜单关掉后，如果焦点还留在悬浮窗上（用户点了别处菜单项），
            # 这时才把焦点还给游戏，避免键盘输入卡在悬浮窗里。
            try:
                self._restore_foreground()
            except Exception:
                pass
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
                self.set_topmost(not self._topmost)
            elif cmd == MENU_TOGGLE_PASS:
                self.set_click_through(not self._click_through)
            elif cmd == MENU_RESET_SIZE:
                self.reset_size()
        except Exception:
            self._dump_error("menu")

    # ---------- 面板可调用的公开操作 ----------
    def reset_size(self) -> None:
        """恢复默认大小（网页面板上的按钮和右键菜单共用）。"""
        try:
            self._width = self.WIDTH
            self._height = self.HEIGHT
            self._expanded_height = self.HEIGHT
            if self._collapsed:
                self._collapsed = False
            if self.hwnd:
                win32gui.SetWindowPos(self.hwnd, 0, 0, 0, self._width,
                                      self._height,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOZORDER
                                      | win32con.SWP_NOACTIVATE)
            self._apply_region()
            self._save_state()
            self._invalidate()
        except Exception:
            self._dump_error("reset_size")

    def set_topmost(self, on: bool) -> None:
        """切换「窗口置顶」。"""
        try:
            self._topmost = bool(on)
            if self.hwnd:
                hwnd = win32con.HWND_TOPMOST if self._topmost \
                    else win32con.HWND_NOTOPMOST
                win32gui.SetWindowPos(self.hwnd, hwnd, 0, 0, 0, 0,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
                                      | win32con.SWP_NOACTIVATE)
            self._save_state()
        except Exception:
            self._dump_error("topmost")

    # ---------- 点击穿透 ----------
    def set_click_through(self, on: bool) -> None:
        """整窗对鼠标透明：鼠标点在悬浮窗上会**直接落到游戏窗口**。

        实现用 WS_EX_TRANSPARENT 扩展样式 —— 这是 Win32 里唯一
        「整窗点击穿透」的标准做法（UpdateLayeredWindow 的逐像素 alpha
        本机打不通，见文件头说明）。

        代价：开启后悬浮窗收不到任何鼠标消息，
        所以**没法再用右键菜单关掉它**，必须靠网页面板上的按钮关闭。
        """
        self._click_through = bool(on)
        if not self.hwnd:
            return
        try:
            _set_ex_style(self.hwnd, win32con.WS_EX_TRANSPARENT,
                          self._click_through)
            # 改扩展样式后必须刷一次框架，否则不生效
            win32gui.SetWindowPos(self.hwnd, 0, 0, 0, 0, 0,
                                  win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
                                  | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
                                  | win32con.SWP_FRAMECHANGED)
        except Exception:
            self._dump_error("click_through")
        self._invalidate()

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
        # 必须走 BeginPaint/EndPaint：直接 GetDC 画完不校验更新区域的话，
        # Windows 会认为这块区域还是「脏」的，于是无限重发 WM_PAINT ——
        # 表现为只要悬浮窗开着 CPU 就飙到单核 100%，而且每帧新建一套位图+DC。
        hdc = None
        mdc = None
        memdc = None
        bmp = None
        try:
            W, H = self._width, self._height
            # 双缓冲，避免闪烁
            hdc, ps = win32gui.BeginPaint(hwnd)
            mdc = win32ui.CreateDCFromHandle(hdc)
            memdc = mdc.CreateCompatibleDC()
            bmp = win32ui.CreateBitmap()
            bmp.CreateCompatibleBitmap(mdc, W, H)
            memdc.SelectObject(bmp)
            self._draw_content(memdc)
            # 从内存 DC 拷到窗口 DC
            mdc.BitBlt((0, 0), (W, H), memdc, (0, 0), win32con.SRCCOPY)
        except Exception:
            self._dump_error("paint")
        finally:
            # 异常路径也要释放，否则绘制持续失败时每帧泄漏一套 GDI 对象，
            # 句柄耗尽后整个进程都画不出东西。
            # 位图交给 PyCBitmap 自己析构（它内部已持有所有权），
            # 这里不能再 DeleteObject，否则同一句柄会被删两次。
            try:
                if bmp is not None:
                    bmp.DeleteObject()
            except Exception:
                pass
            try:
                if memdc is not None:
                    memdc.DeleteDC()
            except Exception:
                pass
            try:
                if mdc is not None:
                    mdc.DeleteDC()
            except Exception:
                pass
            try:
                win32gui.EndPaint(hwnd, ps)
            except Exception:
                pass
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
        if self._collapsed:
            hint = "双击展开"
        elif self._click_through:
            hint = "已穿透"
        else:
            hint = "拖动 · 滚轮 · 右键"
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
        max_chars = max(10, (W - self.PAD * 2 - 16) // 8)
        for text, level in lines:
            r, g, b = self.COLORS.get(level, self.COLORS["info"])
            memdc.SetTextColor((b << 16) | (g << 8) | r)
            short = text if len(text) <= max_chars else text[:max_chars - 1] + "…"
            draw_text(memdc, short, (self.PAD + 2, y, W - self.PAD - 8, y + self.LINE_H))
            y += self.LINE_H

        # 右侧滚动条：光看"已上翻 N 行"的数字变化没有位置感，
        # 滑块会跟着上下走，一眼就知道自己翻到哪儿了（v0.7.3）。
        self._draw_scrollbar(memdc, W, H, visible, total)

        # 滚动提示：还有更多历史 / 当前不在底部
        if self._scroll > 0:
            memdc.SetTextColor(ACCENT_COLOR)
            # 带上总数，数字每次变小才看得出"在往底部走"
            draw_text(memdc, f"↑ 已上翻 {self._scroll}/{self._max_scroll} 行 · 滚轮↓回底",
                      (self.PAD + 2, y, W - self.PAD - 8, y + self.LINE_H),
                      DT_LEFT_SINGLE)
        elif self._max_scroll > 0:
            memdc.SetTextColor(HINT_DIM)
            draw_text(memdc, f"（上方还有 {self._max_scroll} 行历史 · 滚轮↑查看）",
                      (self.PAD + 2, y, W - self.PAD - 8, y + self.LINE_H),
                      DT_LEFT_SINGLE)

        # 右下角缩放手柄：三条 45° 斜线（Windows 窗口的通用视觉语言）
        #
        # 早期版本用 "◢" 字符画，雅黑字体里没有这个字形 → 屏幕上什么都不剩，
        # 用户根本不知道右下角能拖（实测截图里确实看不到手柄）。
        # 现在改用 GDI 画真实斜线，鼠标移上去还会高亮。
        self._draw_grip(memdc, W, H)

    def _draw_scrollbar(self, memdc, W: int, H: int, visible: int, total: int) -> None:
        """正文区右侧画一条滚动条（轨道 + 滑块）。

        为什么加：提示语里只有一个"已上翻 35 行"的数字，往下滚时数字变小，
        但看不出"我在整段历史的什么位置"。有了滑块，位置感一目了然，
        也不会再出现"只有数字在变，句子一动不动"的怪异感。

        坐标：贴右边缘内侧 4~7px；底部留 22px 给右下角缩放手柄，避免重叠。
        """
        if self._max_scroll <= 0 or total <= visible:
            return
        top = self.TITLE_H + 8
        bottom = H - 22
        track_h = bottom - top
        if track_h < 16:
            return
        x0, x1 = W - 7, W - 4
        memdc.FillSolidRect((x0, top, x1, bottom), SCROLL_TRACK)
        thumb_h = max(14, int(track_h * visible / max(1, total)))
        thumb_h = min(thumb_h, track_h)
        # _scroll=0 贴底 → 滑块在最下；_scroll=max → 在最上
        pos = (self._max_scroll - self._scroll) / max(1, self._max_scroll)
        thumb_top = top + int((track_h - thumb_h) * pos)
        memdc.FillSolidRect((x0, thumb_top, x1, thumb_top + thumb_h), SCROLL_THUMB)

    def _draw_grip(self, memdc, W: int, H: int) -> None:
        """画右下角的缩放手柄（三条 45° 斜线）。

        为什么不用 "◢" 字符：Microsoft YaHei UI 里没有这个字形，
        画出来是空白 —— 用户实测「手柄在哪？根本看不见」。
        GDI 的 MoveTo/LineTo 是真画线，任何字体都一定有。

        位置要避开窗口圆角（CORNER=10 会把最角落的像素切掉），
        所以整体往里收，保证三条线完整可见、也能被鼠标抓到。

        线宽 2px：1px 的斜线在 100% 缩放下太细，截图里几乎分辨不出来
        （实测：1px 时要放大 8 倍才认得出那是手柄）。
        悬停时换成高亮色 + 稍微加长，让用户一眼知道「这里能拖」。

        画笔是**常驻复用**的，不要每次重绘都新建：
        早先每次 CreatePen 都不显式删除，靠 GC 回收 —— 句柄堆积到上限后
        CreatePen 直接失败（win32ui.error: CreatePenIndirect call failed），
        结果就是手柄**整个画不出来**。两个常驻笔只占两个 GDI 句柄，
        窗口关闭时再释放。
        """
        try:
            hover = getattr(self, "_hover", "") == "grip"
            pen = self._grip_pen(hover)
            if pen is None:
                return
            old = memdc.SelectObject(pen)
            try:
                step = 6 if hover else 5
                length = 6 if hover else 5
                for i in range(3):
                    x1 = W - 10 - i * step
                    y1 = H - 9
                    memdc.MoveTo((x1, y1))
                    memdc.LineTo((x1 + length, y1 - length))
            finally:
                memdc.SelectObject(old)
        except Exception:
            self._dump_error("draw_grip")

    def _grip_pen(self, hover: bool):
        """取（并缓存）画手柄用的画笔。失败返回 None。"""
        attr = "_pen_grip_hover" if hover else "_pen_grip"
        pen = getattr(self, attr, None)
        if pen is not None:
            return pen
        try:
            pen = win32ui.CreatePen(win32con.PS_SOLID, 2,
                                    ACCENT_COLOR if hover else HINT_COLOR)
        except Exception:
            self._dump_error("grip_pen")
            return None
        setattr(self, attr, pen)
        return pen

    @staticmethod
    def _dump_error(tag: str) -> None:
        """不要静默吞掉异常：绘制失败会表现为"窗口全透明"，很难排查。"""
        try:
            path = str(ROOT / "logs" / "_floatlog_error.txt")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"--- {tag} ---\n{traceback.format_exc()}\n")
        except Exception:
            pass

    def _invalidate(self) -> None:
        # 只 InvalidateRect，**不要** UpdateWindow：push() 是从兑换线程/F10 热键
        # 线程调进来的，UpdateWindow 会跨线程同步等待 UI 线程画完；UI 线程一旦
        # 卡在右键菜单或绘制异常上，兑换线程和热键线程会一起被拖死 ——
        # 表现为「任务卡住而且停不下来」。InvalidateRect 是异步的，安全。
        if self.hwnd:
            try:
                win32gui.InvalidateRect(self.hwnd, None, False)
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
            # 记下显示时的前台窗口（那时悬浮窗还不是前台，记到的
            # 就是游戏/浏览器），等下抢了焦点要还回去
            self._remember_foreground()
            self._watch_leave()
            self._invalidate()
        except Exception:
            self._dump_error("show")

    def hide(self) -> None:
        if self.hwnd:
            try:
                win32gui.ShowWindow(self.hwnd, win32con.SW_HIDE)
                self._visible = False
                # 隐藏时把前台还给之前的窗口，别让焦点卡在悬浮窗上
                self._restore_foreground()
            except Exception:
                pass

    # ---------- 焦点管理 ----------
    def _remember_foreground(self) -> None:
        """记下当前前台窗口，等下要把焦点还回去。

        坑：WM_MOUSEACTIVATE 是在**鼠标按下**时发出的，那时 Windows
        **已经把悬浮窗设成前台窗口**了 —— 在那里取 GetForegroundWindow()
        拿到的就是自己，记了个寂寞（实测 prev_foreground 一直是 0）。

        可靠的做法：在**鼠标真正按下之前**（WM_MOUSEMOVE 阶段，
        此时悬浮窗还不是前台）就把前台窗口记下来。
        """
        try:
            if not self.hwnd:
                return
            fg = win32gui.GetForegroundWindow()
            if fg and fg != self.hwnd:
                self._prev_foreground = fg
        except Exception:
            pass

    def _restore_foreground(self) -> None:
        """把前台还给原来的窗口（游戏 / 浏览器）。

        正文区被点击时为了收滚轮会激活悬浮窗（MA_ACTIVATE），
        如果不还回去，游戏的键盘输入就一直打到悬浮窗上 —— 那是灾难。
        """
        try:
            fg = win32gui.GetForegroundWindow()
            if fg == self.hwnd and self._prev_foreground:
                if win32gui.IsWindow(self._prev_foreground):
                    win32gui.SetForegroundWindow(self._prev_foreground)
                self._prev_foreground = 0
        except Exception:
            pass

    def close(self) -> None:
        if self.hwnd:
            try:
                self._save_state()
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
        else:
            # 窗口压根没开成：把线程引用清掉，否则 start() 会一直认为
            # 「已经启动过」而直接返回，再也开不出悬浮窗。
            self._thread = None

    @property
    def visible(self) -> bool:
        return self._visible

    def info(self) -> dict:
        """当前状态快照（供网页面板显示）。"""
        pos = {"x": 0, "y": 0, "w": self._width, "h": self._height}
        try:
            if self.hwnd:
                l, t, r, b = win32gui.GetWindowRect(self.hwnd)
                pos = {"x": l, "y": t, "w": r - l, "b": b - t,
                       "h": b - t}
        except Exception:
            pass
        return {
            "visible": bool(self._visible),
            "topmost": bool(self._topmost),
            "click_through": bool(self._click_through),
            "collapsed": bool(self._collapsed),
            "pos": pos,
        }
