# -*- coding: utf-8 -*-
"""后台点击方式对照实验（一次性的）。

在终端图标上依次尝试 5 种"点法"，用「点击前后画面差异」判定哪种真的生效：
  A  仅 PostMessage DOWN/UP            （当前实现）
  B  先 WM_MOUSEMOVE 再 DOWN/UP
  C  先 WM_ACTIVATE + WM_MOUSEMOVE 再 DOWN/UP
  D  SendMessage（同步投递）代替 PostMessage
  E  PostMessage 先动一下再点（分两步移动，模拟真人）

结果写到 logs/_click_test.json。
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = r"C:\Users\wds\Desktop\wwautocode"
sys.path.insert(0, ROOT)
TPL = os.path.join(ROOT, "assets", "templates")
out = {"variants": []}


def dump():
    with open(os.path.join(ROOT, "logs", "_click_test.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


try:
    import ctypes

    import cv2
    import numpy as np
    import win32api
    import win32con
    import win32gui

    from app import winctrl

    w = winctrl.find_window("鸣潮")
    if w is None:
        out["error"] = "未找到鸣潮窗口"
        dump()
        sys.exit(0)
    hwnd = w.hwnd

    # 终端图标位置：用模板在当前画面里定位
    img = winctrl._printwindow_capture(hwnd)
    tpl = cv2.imread(os.path.join(TPL, "terminal_entry.png"))
    res = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
    _, mx, _, loc = cv2.minMaxLoc(res)
    x = loc[0] + tpl.shape[1] // 2
    y = loc[1] + tpl.shape[0] // 2
    out["terminal_icon"] = {"score": round(float(mx), 3), "x": x, "y": y}

    def grab():
        return winctrl._printwindow_capture(hwnd)

    def diff(a, b):
        if a is None or b is None:
            return -1.0
        return round(float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16)))), 2)

    def lp(px, py):
        return win32api.MAKELONG(int(px), int(py))

    def v_a():  # 仅 DOWN/UP
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.05)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))

    def v_b():  # 先移动再点
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp(x, y))
        time.sleep(0.12)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.06)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))

    def v_c():  # 激活 + 移动 + 点击
        win32gui.PostMessage(hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
        time.sleep(0.1)
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp(x, y))
        time.sleep(0.15)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.06)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))

    def v_d():  # SendMessage 同步
        win32gui.SendMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp(x, y))
        time.sleep(0.1)
        win32gui.SendMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.06)
        win32gui.SendMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))

    def v_e():  # 分两步移动（先远处再目标）后点击
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp(x - 40, y - 40))
        time.sleep(0.08)
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp(x, y))
        time.sleep(0.15)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.06)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))

    variants = [("A_post_only", v_a), ("B_move_then_click", v_b),
                ("C_activate_move_click", v_c), ("D_sendmessage", v_d),
                ("E_two_step_move", v_e)]

    for name, fn in variants:
        before = grab()
        try:
            fn()
        except Exception as e:
            out["variants"].append({"name": name, "error": repr(e)})
            continue
        time.sleep(1.8)
        after = grab()
        d = diff(before, after)
        rec = {"name": name, "screen_diff": d}
        if after is not None:
            rec["gear_score_after"] = round(float(cv2.minMaxLoc(
                cv2.matchTemplate(after, cv2.imread(os.path.join(TPL, "settings_gear.png")),
                                  cv2.TM_CCOEFF_NORMED))[1]), 3)
            rec["mail_score_after"] = round(float(cv2.minMaxLoc(
                cv2.matchTemplate(after, cv2.imread(os.path.join(TPL, "mail_entry.png")),
                                  cv2.TM_CCOEFF_NORMED))[1]), 3)
            cv2.imwrite(os.path.join(TPL, f"_click_{name}.png"), after)
        out["variants"].append(rec)
        dump()
        if d > 8:  # 画面明显变了 = 点开了
            out["winner"] = name
            break
except Exception:
    import traceback
    out["error"] = traceback.format_exc()

out["done"] = True
dump()
