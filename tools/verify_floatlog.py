# -*- coding: utf-8 -*-
"""悬浮窗交互回归测试 —— **用真实鼠标事件**驱动。

为什么必须用真实鼠标（而不是 PostMessage）：
  PostMessage(WM_LBUTTONDOWN) 直接投递**客户区消息**，绕过了 Windows 的
  命中测试分派。而当 WM_NCHITTEST 返回 HTCAPTION / HTBOTTOMRIGHT 这类
  非客户区码时，真实点击会走 WM_NCLBUTTONDOWN / WM_NCLBUTTONDBLCLK /
  WM_NCRBUTTONUP —— 我们注册在客户区消息上的处理器根本收不到。
  上一版自检正是因此「全部通过」而实际双击和缩放完全失效。

  所以这里的验收标准是：**真的把鼠标移过去、真的按下、真的松手**。

跑法：python tools/verify_floatlog.py
退出码 0 = 全部通过。
"""
from __future__ import annotations

import ctypes
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import win32api
import win32con
import win32gui
import win32ui

from app.floatlog import (
    FloatingLog, _set_ex_style, ACCENT_COLOR, HINT_COLOR, GRIP,
)

# 避免在测试时真的动用户的鼠标位置
_ORIG_CURSOR = None


def ex_style(hwnd) -> int:
    """读扩展样式（用 64 位安全的 API）。"""
    import ctypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    fn = user32.GetWindowLongPtrW
    fn.restype = ctypes.c_ssize_t
    fn.argtypes = [ctypes.c_void_p, ctypes.c_int]
    return fn(ctypes.c_void_p(hwnd & 0xFFFFFFFFFFFFFFFF), -20) & 0xFFFFFFFF


def signed32(v: int) -> int:
    """转成合法的有符号 32 位 int（pywin32 不接受超过 int32 的值）。"""
    v &= 0xFFFFFFFF
    return v - 0x100000000 if v >= 0x80000000 else v


def move(x, y):
    """移动真实光标。

    ⚠️ 自动化环境里 SetCursorPos 偶发失败（桌面正忙/被别的进程占着输入队列，
    返回 pywintypes.error(0, 'SetCursorPos')）。这是**环境问题不是代码问题**，
    重试几次即可；三次都失败才真的报错。
    """
    last = None
    for _ in range(3):
        try:
            win32api.SetCursorPos((int(x), int(y)))
            break
        except Exception as e:  # pywintypes.error
            last = e
            time.sleep(0.2)
    else:
        raise last  # type: ignore[misc]
    time.sleep(0.05)


def click(x, y, right=False):
    move(x, y)
    down = win32con.MOUSEEVENTF_RIGHTDOWN if right else win32con.MOUSEEVENTF_LEFTDOWN
    up = win32con.MOUSEEVENTF_RIGHTUP if right else win32con.MOUSEEVENTF_LEFTUP
    win32api.mouse_event(down, 0, 0, 0, 0)
    time.sleep(0.06)
    win32api.mouse_event(up, 0, 0, 0, 0)
    time.sleep(0.18)


def double_click(x, y):
    move(x, y)
    for _ in range(2):
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.04)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        time.sleep(0.04)
    time.sleep(0.45)


def drag(x1, y1, x2, y2, steps=10):
    move(x1, y1)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.15)
    for i in range(1, steps + 1):
        move(x1 + (x2 - x1) * i / steps, y1 + (y2 - y1) * i / steps)
        time.sleep(0.04)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    time.sleep(0.4)


def wheel(x, y, clicks):
    """滚轮。clicks>0 向上（看更早），<0 向下（回到底部）。

    mouse_event 的 dwData 是无符号 DWORD，但 pywin32 传参走的是
    有符号 C long —— 直接写 clicks*120 在负数时会 OverflowError，
    必须先截断成 32 位补码再转回有符号。
    """
    move(x, y)
    dwdata = signed32(clicks * 120)
    win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, dwdata, 0)
    time.sleep(0.35)


def rect_wh(hwnd):
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    return l, t, r - l, b - t


def menu_visible():
    found = []

    def cb(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "#32768":
            found.append(h)
    win32gui.EnumWindows(cb, None)
    return bool(found)


def close_menu():
    """关掉弹出菜单（Esc）。"""
    try:
        win32api.keybd_event(win32con.VK_ESCAPE, 0, 0, 0)
        win32api.keybd_event(win32con.VK_ESCAPE, 0, win32con.KEYEVENTF_KEYUP, 0)
    except Exception:
        pass
    time.sleep(0.4)


def focus_of(hwnd):
    """查**前台线程**的键盘焦点窗口。

    注意：不能用 win32gui.GetFocus() —— 它只返回**调用线程自己**的焦点，
    在别的线程里调用永远拿到 None。要用 GetGUIThreadInfo。
    """
    import ctypes

    class GUITHREADINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_ulong), ("flags", ctypes.c_ulong),
                    ("hwndActive", ctypes.c_void_p), ("hwndFocus", ctypes.c_void_p),
                    ("hwndCapture", ctypes.c_void_p),
                    ("hwndMenuOwner", ctypes.c_void_p),
                    ("hwndMoveSize", ctypes.c_void_p),
                    ("hwndCaret", ctypes.c_void_p),
                    ("rcCaret", ctypes.c_long * 4)]

    u = ctypes.WinDLL("user32")
    ti = GUITHREADINFO()
    ti.cbSize = ctypes.sizeof(GUITHREADINFO)
    tid = u.GetWindowThreadProcessId(ctypes.c_void_p(hwnd & 0xFFFFFFFFFFFFFFFF), None)
    u.GetGUIThreadInfo(tid, ctypes.byref(ti))
    return ti.hwndFocus or 0


# ------------------------------------------------------------ 光标形状
class _CURSORINFO(ctypes.Structure):
    """GetCursorInfo 需要的结构（读系统当前光标）。"""
    _fields_ = [("cbSize", ctypes.c_ulong),
                ("flags", ctypes.c_ulong),
                ("hCursor", ctypes.c_void_p),
                ("hScreenPos", ctypes.c_void_p)]


def cursor_id() -> int:
    """读回系统当前的光标是「哪一支箭头」，返回 IDC_* 常量（认不出时返回 0）。

    这是验「鼠标形状对不对」的唯一可靠办法：光标是系统资源，
    只能读回来比，不能靠猜。
    """
    u = ctypes.WinDLL("user32", use_last_error=True)
    ci = _CURSORINFO()
    ci.cbSize = ctypes.sizeof(_CURSORINFO)
    if not u.GetCursorInfo(ctypes.byref(ci)):
        return 0
    h = ci.hCursor or 0
    for cid in (win32con.IDC_ARROW, win32con.IDC_SIZEWE, win32con.IDC_SIZENS,
                win32con.IDC_SIZENWSE, win32con.IDC_SIZENESW, win32con.IDC_WAIT):
        try:
            if win32api.LoadCursor(0, cid) == h:
                return cid
        except Exception:
            pass
    return 0


# ------------------------------------------------------------ 手柄可见性
def _rgb(colorref: int) -> int:
    """把 COLORREF（0x00BBGGRR）转成 0xRRGGBB，方便和位图像素比较。"""
    r = colorref & 0xFF
    g = (colorref >> 8) & 0xFF
    b = (colorref >> 16) & 0xFF
    return (r << 16) | (g << 8) | b


def grip_pixel_count(fl, hover: bool) -> int:
    """在内存 DC 上跑一次 _draw_grip，数一数真的画出了多少个斜线像素。

    为什么不在真窗口上截图：悬浮窗是分层窗口 + 圆角区域，
    PrintWindow 对透明区的输出不稳定（有时是黑块，有时只剩边框色），
    量出来的像素数忽高忽低。直接在内存 DC 上跑绘制逻辑最可靠。
    """
    hdc = win32gui.GetDC(0)
    src = win32ui.CreateDCFromHandle(hdc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, 400, 260)
    mem.SelectObject(bmp)
    mem.FillSolidRect((0, 0, 400, 260), 0x241A18)   # 铺个背景色
    old_hover = getattr(fl, "_hover", "")
    fl._hover = "grip" if hover else ""
    try:
        fl._draw_grip(mem, 400, 260)
    finally:
        fl._hover = old_hover
    info = bmp.GetInfo()
    stride = info["bmWidth"] * 4
    bits = bmp.GetBitmapBits(True)
    want = {_rgb(HINT_COLOR), _rgb(ACCENT_COLOR)}
    n = 0
    for y in range(260 - 40, 260):
        for x in range(400 - 40, 400):
            i = y * stride + x * 4
            # GDI 32bpp 是 BGRA 排列
            if ((bits[i + 2] << 16) | (bits[i + 1] << 8) | bits[i]) in want:
                n += 1
    win32gui.DeleteObject(bmp.GetHandle())
    mem.DeleteDC()
    src.DeleteDC()
    win32gui.ReleaseDC(0, hdc)
    return n


def main() -> int:
    global _ORIG_CURSOR
    checks: list[tuple[str, bool]] = []

    def check(name, cond):
        checks.append((name, bool(cond)))
        print(f"  [{'OK ' if cond else 'FAIL'}] {name}")

    try:
        _ORIG_CURSOR = win32api.GetCursorPos()
    except Exception:
        _ORIG_CURSOR = None

    fl = FloatingLog("悬浮窗交互自检")
    if not fl.start():
        print("  [FAIL] 悬浮窗启动失败")
        return 1
    for i in range(20):
        fl.push(f"历史日志第 {i + 1} 行", "info")
    fl.show()
    time.sleep(0.8)
    hwnd = fl.hwnd

    try:
        # 固定到一个确定的位置，避免受上次运行留下的状态影响
        win32gui.SetWindowPos(hwnd, 0, 600, 300, 0, 0,
                              win32con.SWP_NOSIZE | win32con.SWP_NOZORDER)
        time.sleep(0.4)

        # ---------- 1. 命中分区（纯逻辑） ----------
        print("\n[1] 区域判定")
        l, t, w, h = rect_wh(hwnd)
        mid_y = t + h // 2
        for name, sx, sy, expect in (
            ("标题栏", l + w // 2, t + 10, "title"),
            ("右下角手柄", l + w - 4, t + h - 4, "grip"),
            ("左边缘", l + 2, mid_y, "edge_l"),
            ("右边缘", l + w - 3, mid_y, "edge_r"),
            ("下边缘", l + w // 2, t + h - 2, "edge_b"),
            ("正文区", l + w // 2, mid_y, "body"),
        ):
            got = fl._region_at(sx - l, sy - t)
            check(f"{name} -> {got}（期望 {expect}）", got == expect)
        check("命中测试统一返回 HTCLIENT（保证走客户区消息）",
              fl._on_nchittest(hwnd, 0, 0, 0) == win32con.HTCLIENT)

        # ---------- 1b. 鼠标指针形状 ----------
        # 用户实测反馈：「我鼠标移到悬浮窗的时候鼠标的样子不对劲，
        # 我移到悬浮窗啥都没干，鼠标的样子应该还是鼠标吧，
        # 怎么会是左右或者上下的图标呢？」
        # 根因：WM_SETCURSOR 的 lParam 在本机恒为垃圾值 0x02000001，
        # 用它换算落点永远算出「下边缘」→ 一进窗口就变成上下箭头。
        # 现在改成用 GetCursorPos() 取真实位置。
        print("\n[1b] 鼠标指针形状（真实鼠标 + 读回系统光标）")
        l, t, w, h = rect_wh(hwnd)
        for name, sx, sy, expect in (
            ("标题栏", l + w // 2, t + 10, win32con.IDC_ARROW),
            ("正文区", l + w // 2, t + h // 2, win32con.IDC_ARROW),
            ("左边缘", l + 2, t + h // 2, win32con.IDC_SIZEWE),
            ("右边缘", l + w - 3, t + h // 2, win32con.IDC_SIZEWE),
            ("下边缘", l + w // 2, t + h - 2, win32con.IDC_SIZENS),
            ("右下角手柄", l + w - 6, t + h - 6, win32con.IDC_SIZENWSE),
        ):
            move(sx, sy)
            # 光标形状是异步更新的：鼠标移动后要等系统派发 WM_SETCURSOR
            # 并让 SetCursor 真正生效。0.25s 偶尔不够（会读到上一位置的形状），
            # 所以改成「最多等 1.5s，读到期望形状就算过」。
            names = {win32con.IDC_ARROW: "普通箭头", win32con.IDC_SIZEWE: "左右",
                     win32con.IDC_SIZENS: "上下", win32con.IDC_SIZENWSE: "斜向"}
            got = 0
            deadline = time.time() + 1.5
            while time.time() < deadline:
                time.sleep(0.12)
                got = cursor_id()
                if got == expect:
                    break
            check(f"{name} 的光标是「{names.get(expect)}」（实际"
                  f"「{names.get(got, got)}」）", got == expect)
        # 移出窗口后应恢复系统默认
        move(l - 80, t + h // 2)
        time.sleep(0.25)
        check("鼠标移出悬浮窗后恢复普通箭头",
              cursor_id() in (win32con.IDC_ARROW, 0))

        # ---------- 1c. 缩放手柄真的画出来了 ----------
        # 用户实测反馈：「鼠标操作悬浮窗缩放你是不是还加了一个小手柄，
        # 手柄呢？」—— 原先用 "◢" 字符画，雅黑字体里没这个字形，
        # 屏幕上什么都不剩。现在用 GDI 真画三条 45° 斜线。
        print("\n[1c] 缩放手柄可见性")
        n_plain = grip_pixel_count(fl, hover=False)
        n_hover = grip_pixel_count(fl, hover=True)
        check(f"手柄画出来了（普通态 {n_plain} 个斜线像素）", n_plain >= 15)
        check(f"悬停时更醒目（{n_hover} > {n_plain}）", n_hover > n_plain)
        check("手柄命中区够大（GRIP >= 16 像素）", GRIP >= 16)

        # ---------- 2. 标题栏拖动 ----------
        print("\n[2] 标题栏拖动")
        before = rect_wh(hwnd)
        drag(before[0] + before[2] // 2, before[1] + 10,
             before[0] + before[2] // 2 - 120, before[1] + 10 + 60)
        after = rect_wh(hwnd)
        moved = (after[0] - before[0], after[1] - before[1])
        check(f"窗口移动 {moved}（期望约 (-120, 60)）",
              abs(moved[0] + 120) <= 12 and abs(moved[1] - 60) <= 12)
        check("拖动后仍在屏幕内",
              0 <= after[0] <= 1920 and 0 <= after[1] <= 1080)

        # ---------- 3. 右下角缩放 ----------
        print("\n[3] 右下角拖动缩放")
        # 先复位成小窗口：窗口太大时右下角会超出屏幕，鼠标拖不到目标位置
        fl._width, fl._height = fl.WIDTH, fl.HEIGHT
        win32gui.SetWindowPos(hwnd, 0, 600, 200, fl.WIDTH, fl.HEIGHT,
                              win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE)
        time.sleep(0.4)
        before = rect_wh(hwnd)
        drag(before[0] + before[2] - 3, before[1] + before[3] - 3,
             before[0] + before[2] + 100, before[1] + before[3] + 80)
        after = rect_wh(hwnd)
        check(f"尺寸 {before[2:]} -> {after[2:]}（期望变大）",
              after[2] > before[2] + 40 and after[3] > before[3] + 30)
        check("缩放后不小于最小值", after[2] >= 280 and after[3] >= 120)

        # ---------- 4. 右边缘单独改宽 ----------
        print("\n[4] 右边缘拖动（只改宽）")
        before = rect_wh(hwnd)
        drag(before[0] + before[2] - 2, before[1] + before[3] // 2,
             before[0] + before[2] - 80, before[1] + before[3] // 2)
        after = rect_wh(hwnd)
        check(f"宽度 {before[2]} -> {after[2]}（应变窄）", after[2] < before[2] - 30)
        check(f"高度 {before[3]} -> {after[3]}（应不变）", abs(after[3] - before[3]) <= 3)

        # ---------- 5. 正文右键菜单 ----------
        print("\n[5] 正文区右键菜单")
        l, t, w, h = rect_wh(hwnd)
        click(l + w // 2, t + h // 2, right=True)
        got_menu = menu_visible()
        check("右键弹出菜单", got_menu)
        if got_menu:
            close_menu()

        # ---------- 6. 标题栏双击收起 / 展开 ----------
        print("\n[6] 标题栏双击收起/展开")
        before = rect_wh(hwnd)
        double_click(before[0] + before[2] // 2, before[1] + 10)
        after = rect_wh(hwnd)
        check(f"双击收起：高度 {before[3]} -> {after[3]}",
              after[3] < before[3] / 2 and fl._collapsed)
        double_click(after[0] + after[2] // 2, after[1] + 10)
        again = rect_wh(hwnd)
        check(f"再双击展开：高度 -> {again[3]}（应恢复）",
              again[3] > after[3] * 2 and not fl._collapsed)

        # ---------- 7. 滚轮翻历史 ----------
        print("\n[7] 正文区滚轮翻历史")
        # 前面几步把窗口放大了，可见行数变多，得补足日志才翻得动
        for i in range(60):
            fl.push(f"补充日志第 {i + 1} 行", "info")
        l, t, w, h = rect_wh(hwnd)
        click(l + w // 2, t + h // 2)          # 先点一下拿到焦点
        fl._scroll = 0

        # 说明：PostMessage 这一路验的是**处理器逻辑**（有符号 delta 换算、
        # 累积器、上下限钳制）；下面还会用**真实滚轮**验一遍「消息送达 + 方向」。
        def send_wheel(delta):
            win32gui.PostMessage(hwnd, win32con.WM_MOUSEWHEEL,
                                 signed32(delta << 16), 0)
            time.sleep(0.25)

        send_wheel(360)                     # 上滚 3 格
        up = fl._scroll
        check(f"向上滚 3 格 -> _scroll={up}（应为 3）", up == 3)
        send_wheel(-600)                    # 下滚 5 格
        check(f"向下滚 5 格 -> _scroll={fl._scroll}（应回到底部 0）",
              fl._scroll == 0)
        fl._scroll = 0
        for _ in range(3):
            send_wheel(40)                 # 高精度鼠标的小步进
        check(f"3 次 40 的小步进 -> _scroll={fl._scroll}（应累积成 1）",
              fl._scroll == 1)
        check("滚动偏移不超过上限", fl._scroll <= fl._max_scroll)

        # ⚠️ 真实滚轮（v0.7.0 加，这条才是当初漏掉的）：
        # 向下滚时 wParam 的最高位是 1，pywin32 按**无符号** 32 位传入，
        # 旧代码用 win32api.HIWORD() 会抛 OverflowError，又被 except 吞掉 →
        # 「只能往上滚、不能往下滚」，而 PostMessage 传的是有符号值，
        # 永远测不出来。必须用真实鼠标事件才能复现。
        fl._scroll = 0
        wheel(l + w // 2, t + h // 2, 3)
        real_up = fl._scroll
        wheel(l + w // 2, t + h // 2, -3)
        real_down = fl._scroll
        check(f"真实滚轮：上滚 3 -> {real_up}，下滚 3 -> {real_down}（应 3 / 0）",
              real_up == 3 and real_down == 0)

        # ---------- 8. 焦点获取与归还 ----------
        print("\n[8] 焦点获取与归还")
        # 焦点要「还」给某个窗口，所以拿记事本当游戏窗口：
        # 让它当前台 -> 点悬浮窗抢走焦点 -> 鼠标移出 -> 应该还回来。
        # 悬浮窗内部用 0.5 秒的定时器跟踪前台窗口，所以这里要等它跑一轮。
        other = None
        proc = None
        try:
            import subprocess
            proc = subprocess.Popen(["notepad.exe"])
            time.sleep(1.8)
            # 新版记事本会开**多个**顶层窗口，不能枚举取第一个 ——
            # 必须取「当前前台的记事本窗口」，否则比对的是另一个窗口。
            fg = win32gui.GetForegroundWindow()
            if fg and "Notepad" in win32gui.GetClassName(fg):
                other = fg
            else:
                found = []

                def cb(h, _):
                    if win32gui.IsWindowVisible(h) and \
                            "Notepad" in win32gui.GetClassName(h):
                        found.append(h)
                win32gui.EnumWindows(cb, None)
                other = found[0] if found else None
            if other:
                win32gui.SetForegroundWindow(other)
                time.sleep(1.2)      # 等浮窗的定时器记下记事本
        except Exception:
            other = None

        l, t, w, h = rect_wh(hwnd)
        move(l + w // 2, t + h // 2)
        time.sleep(0.15)                       # 触发 WM_MOUSEMOVE -> 注册离开跟踪
        click(l + w // 2, t + h // 2)
        check("点击正文区后成为前台窗口",
              win32gui.GetForegroundWindow() == hwnd)
        check("点击正文区后拿到键盘焦点（滚轮靠这个）",
              focus_of(hwnd) == hwnd)
        check("记住了要归还的目标窗口",
              fl._prev_foreground == other)
        # 鼠标移出 -> 应触发 WM_MOUSELEAVE -> 归还焦点
        # 必须**连续移动**才能触发离开事件：一步跳到远处，
        # Windows 可能不产生 WM_MOUSELEAVE（真实用户是连续移动的）
        l2, t2, _, _ = rect_wh(hwnd)
        for i in range(1, 13):
            move(l2 - i * 30, t2 - i * 20)
        move(5, 5)
        time.sleep(1.2)
        if other:
            check(f"鼠标移出后把焦点还给原来的窗口"
                  f"（现在是 {win32gui.GetForegroundWindow()}，应为 {other}）",
                  win32gui.GetForegroundWindow() == other)
        else:
            check("鼠标移出后不再占据前台（无对照窗口时只查这一点）",
                  win32gui.GetForegroundWindow() != hwnd)
        if proc:
            try:
                proc.terminate()
            except Exception:
                pass

        # ---------- 9. 点击穿透 ----------
        print("\n[9] 点击穿透开关")
        fl.set_click_through(True)
        time.sleep(0.3)
        check("开启后带 WS_EX_TRANSPARENT",
              bool(ex_style(hwnd) & win32con.WS_EX_TRANSPARENT))
        fl.set_click_through(False)
        time.sleep(0.3)
        check("关闭后 WS_EX_TRANSPARENT 被清掉",
              not (ex_style(hwnd) & win32con.WS_EX_TRANSPARENT))

        # ---------- 10. 位置/大小记忆 ----------
        print("\n[10] 位置与大小记忆")
        check("状态文件已写入", os.path.exists(fl._state_path()))

    finally:
        try:
            fl.close()
        except Exception:
            pass
        time.sleep(0.4)
        # 把鼠标放回原处，别打扰用户
        if _ORIG_CURSOR:
            try:
                win32api.SetCursorPos(_ORIG_CURSOR)
            except Exception:
                pass

    passed = sum(1 for _, v in checks if v)
    print(f"\n{'=' * 56}")
    print(f"悬浮窗交互自检（真实鼠标）：{passed}/{len(checks)} 通过")
    print("=" * 56)
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    sys.exit(main())
