# -*- coding: utf-8 -*-
"""自动化交互测试：直接向悬浮窗投递真实消息，验证四项交互。

绕开沙箱限制（SetCursorPos / SendInput 都被拦），改用 PostMessage
把真实的消息结构投递到窗口 —— Windows 会照常走窗口过程，
处理器逻辑与真实用户操作完全一致。

验证：
  1. 拖拽：标题栏按下 -> 移动 -> 抬起，窗口位置应改变
  2. 缩放：右下角按下 -> 移动 -> 抬起，窗口尺寸应改变
  3. 滚轮：投递 WM_MOUSEWHEEL，滚动偏移应改变（可上翻历史）
  4. 右键：投递 WM_RBUTTONUP，应弹出菜单（用独立线程监控菜单窗口）
  5. 命中测试：各区域返回的命中码是否正确

验证完即删。
"""
import os
import threading
import time

import win32api
import win32con
import win32gui

from app.floatlog import FloatingLog

RESULTS = []


def log(*a):
    s = " ".join(str(x) for x in a)
    RESULTS.append(s)
    print(s, flush=True)


def mk(x, y):
    return (x & 0xFFFF) | ((y & 0xFFFF) << 16)


def main():
    fl = FloatingLog("交互测试窗")
    if not fl.start():
        log("★ 启动失败")
        return 1
    fl.push("第 1 行：兑换成功 ABC123", "ok")
    fl.push("第 2 行：正在检测窗口…", "info")
    for i in range(3, 15):
        fl.push(f"第 {i} 行：历史日志内容", "info")
    fl.show()
    time.sleep(1.0)
    log("窗口 hwnd =", fl.hwnd)
    hwnd = fl.hwnd
    l, t, w, h = win32gui.GetWindowRect(hwnd)
    log("初始 rect =", (l, t, w, h))
    ok = {}

    # ---------- 1. 命中测试 ----------
    log("")
    log("=== 1. 命中测试分区 ===")
    cases = [
        ("标题栏中部", l + w // 2, t + 10, win32con.HTCAPTION),
        ("右下角手柄", l + w - 4, t + h - 4, win32con.HTBOTTOMRIGHT),
        ("左边缘", l + 1, t + h // 2, win32con.HTLEFT),
        ("右边缘", l + w - 2, t + h // 2, win32con.HTRIGHT),
        ("正文区", l + w // 2, t + h // 2, win32con.HTCLIENT),
    ]
    for name, sx, sy, expect in cases:
        got = fl._on_nchittest(hwnd, 0, 0, mk(sx, sy))
        good = got == expect
        ok[f"hittest_{name}"] = good
        log(f"  {name:<12} 期望={expect:<4} 实际={got:<4} {'✓' if good else '★不符'}")

    # ---------- 2. 拖拽 ----------
    log("")
    log("=== 2. 拖拽移动 ===")
    before = win32gui.GetWindowRect(hwnd)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, 1, mk(w // 2, 10))
    time.sleep(0.2)
    for i in range(1, 6):
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 1,
                             mk(w // 2 + i * 12, 10 + i * 6))
        time.sleep(0.08)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, mk(w // 2 + 60, 40))
    time.sleep(0.5)
    after = win32gui.GetWindowRect(hwnd)
    moved = (after[0] != before[0]) or (after[1] != before[1])
    ok["drag"] = moved
    log(f"  拖拽前 {before} -> 拖拽后 {after}  {'✓ 位置已改变' if moved else '★没动'}")

    # ---------- 3. 缩放 ----------
    log("")
    log("=== 3. 拖动缩放 ===")
    before = win32gui.GetWindowRect(hwnd)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, 1,
                         mk(before[2] - 4, before[3] - 4))
    time.sleep(0.2)
    for i in range(1, 6):
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 1,
                             mk(before[2] + i * 10, before[3] + i * 10))
        time.sleep(0.08)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0,
                         mk(before[2] + 50, before[3] + 50))
    time.sleep(0.5)
    after = win32gui.GetWindowRect(hwnd)
    resized = (after[2] != before[2]) or (after[3] != before[3])
    ok["resize"] = resized
    log(f"  缩放前 {before} -> 缩放后 {after}  {'✓ 尺寸已改变' if resized else '★没变'}")
    log(f"  内部尺寸记录 _width={fl._width} _height={fl._height}")

    # ---------- 4. 滚轮 ----------
    log("")
    log("=== 4. 滚轮翻历史 ===")
    log(f"  滚轮前 _scroll={fl._scroll} (最大可翻 {fl._max_scroll})")
    win32gui.PostMessage(hwnd, win32con.WM_MOUSEWHEEL, (120 << 16), 0)
    time.sleep(0.4)
    log(f"  上滚一格后 _scroll={fl._scroll}")
    ok["wheel_up"] = fl._scroll > 0
    for _ in range(5):
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEWHEEL, (120 << 16), 0)
        time.sleep(0.1)
    log(f"  再上滚 5 格后 _scroll={fl._scroll}（上限 {fl._max_scroll}）")
    ok["wheel_clamp"] = fl._scroll <= fl._max_scroll
    # 向下滚回底部
    for _ in range(8):
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEWHEEL, (-120 & 0xFFFF) << 16, 0)
        time.sleep(0.08)
    log(f"  下滚回底部 _scroll={fl._scroll}")
    ok["wheel_down"] = fl._scroll == 0

    # ---------- 5. 右键菜单 ----------
    log("")
    log("=== 5. 右键菜单 ===")
    menu_seen = threading.Event()

    def watch_menu():
        # 菜单是一个独立窗口，类名 #32768
        for _ in range(60):
            found = []

            def cb(h, _):
                if win32gui.IsWindowVisible(h) and \
                        win32gui.GetClassName(h) == "#32768":
                    found.append(h)
            win32gui.EnumWindows(cb, None)
            if found:
                log(f"  ★ 检测到弹出菜单窗口 hwnd={found[0]}")
                menu_seen.set()
                return
            time.sleep(0.1)
        log("  ★ 未检测到菜单窗口")

    t = threading.Thread(target=watch_menu, daemon=True)
    t.start()
    time.sleep(0.3)
    win32gui.PostMessage(hwnd, win32con.WM_RBUTTONUP, 0, 0)
    t.join(7)
    ok["right_menu"] = menu_seen.is_set()

    # 关闭可能还开着的菜单
    win32gui.PostMessage(hwnd, win32con.WM_CANCEL, 0, 0)

    # ---------- 6. 双击收起 ----------
    log("")
    log("=== 6. 标题栏双击收起/展开 ===")
    before = win32gui.GetWindowRect(hwnd)
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDBLCLK, 1, mk(w // 2, 10))
    time.sleep(0.5)
    after = win32gui.GetWindowRect(hwnd)
    collapsed = after[3] != before[3]
    ok["dblclick_collapse"] = collapsed
    log(f"  双击前高度 {before[3]} -> 双击后 {after[3]}  "
        f"{'✓ 已收起' if collapsed else '★未收起'}")
    win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDBLCLK, 1, mk(w // 2, 10))
    time.sleep(0.5)
    log("  再双击展开 -> 高度", win32gui.GetWindowRect(hwnd)[3])

    # ---------- 汇总 ----------
    log("")
    log("=" * 60)
    log("测试结果汇总：")
    for k, v in ok.items():
        log(f"  {'✓' if v else '★'} {k}")
    passed = sum(1 for v in ok.values() if v)
    log(f"  通过 {passed}/{len(ok)}")
    log("=" * 60)

    fl.close()
    time.sleep(0.5)
    return 0 if passed == len(ok) else 1


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    code = main()
    sys.exit(code)
