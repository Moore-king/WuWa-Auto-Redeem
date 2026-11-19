# -*- coding: utf-8 -*-
"""后台点击方式隔离对照实验（第二次）。

每种点法都从同一基线出发：先 ESC 复位 → 抓基线图 → 点终端图标 → 等 2 秒 → 抓结果图，
用画面差异和「设置齿轮」匹配分判断是否真的打开了终端页。

结果写到 logs/_click_test2.json。
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = r"C:\Users\wds\Desktop\wwautocode"
sys.path.insert(0, ROOT)
TPL = os.path.join(ROOT, "assets", "templates")
NAMES = ["terminal_entry", "settings_gear", "other_settings", "redeem_button",
         "input_box", "paste_button", "confirm", "result_confirm",
         "mail_entry", "claim_all"]
out = {"variants": []}


def dump():
    with open(os.path.join(ROOT, "logs", "_click_test2.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


try:
    import cv2
    import numpy as np
    import win32api
    import win32con
    import win32gui

    from app import winctrl

    w = winctrl.find_window("鸣潮")
    hwnd = w.hwnd
    out["hwnd"] = hwnd

    def grab():
        return winctrl._printwindow_capture(hwnd)

    def scores(img):
        res = {}
        for n in NAMES:
            t = cv2.imread(os.path.join(TPL, n + ".png"))
            if t is None or img is None:
                continue
            r = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
            _, mx, _, loc = cv2.minMaxLoc(r)
            res[n] = [round(float(mx), 3), list(loc)]
        return res

    def diff(a, b):
        if a is None or b is None:
            return -1.0
        return round(float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16)))), 2)

    # 定位终端图标
    img0 = grab()
    tpl = cv2.imread(os.path.join(TPL, "terminal_entry.png"))
    _, mx, _, loc = cv2.minMaxLoc(cv2.matchTemplate(img0, tpl, cv2.TM_CCOEFF_NORMED))
    x = loc[0] + tpl.shape[1] // 2
    y = loc[1] + tpl.shape[0] // 2
    out["icon"] = {"x": x, "y": y, "score": round(float(mx), 3)}

    def lp(px, py):
        return win32api.MAKELONG(int(px), int(py))

    def v_a():
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.06)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))

    def v_b():
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp(x, y))
        time.sleep(0.12)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.06)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))

    def v_c():
        win32gui.PostMessage(hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
        time.sleep(0.15)
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp(x, y))
        time.sleep(0.15)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.06)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))

    def v_d():
        win32gui.SendMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp(x, y))
        time.sleep(0.12)
        win32gui.SendMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.06)
        win32gui.SendMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))

    def v_e():
        # 真实鼠标：把游戏窗口点到前台，用 SendInput 移动+点击，再还回原位置
        prev = win32gui.GetForegroundWindow()
        winctrl.set_foreground(hwnd)
        time.sleep(0.4)
        import ctypes
        user32 = ctypes.windll.user32
        sx, sy = win32gui.ClientToScreen(hwnd, (x, y))
        old = win32api.GetCursorPos()
        user32.SetCursorPos((sx, sy))
        time.sleep(0.15)
        user32.mouse_event(0x0002, 0, 0, 0, 0)  # LEFTDOWN
        time.sleep(0.08)
        user32.mouse_event(0x0004, 0, 0, 0, 0)  # LEFTUP
        time.sleep(0.2)
        try:
            win32api.SetCursorPos(old)
        except Exception:
            pass
        out["real_mouse_used"] = True

    variants = [("A_post_only", v_a), ("B_move_then_click", v_b),
                ("C_activate_move_click", v_c), ("D_sendmessage", v_d),
                ("E_real_mouse", v_e)]

    for name, fn in variants:
        # 复位：ESC 关掉可能打开的面板
        winctrl.post_key(hwnd, "esc")
        time.sleep(1.0)
        before = grab()
        try:
            fn()
        except Exception as e:
            out["variants"].append({"name": name, "error": repr(e)})
            dump()
            continue
        time.sleep(2.0)
        after = grab()
        rec = {"name": name, "screen_diff": diff(before, after)}
        sc = scores(after)
        if sc:
            rec["gear"] = sc.get("settings_gear")
            rec["mail"] = sc.get("mail_entry")
            rec["other"] = sc.get("other_settings")
            rec["redeem"] = sc.get("redeem_button")
        if after is not None:
            cv2.imwrite(os.path.join(TPL, f"_ck2_{name}.png"), after)
        out["variants"].append(rec)
        dump()
except Exception:
    import traceback
    out["error"] = traceback.format_exc()

out["done"] = True
dump()
