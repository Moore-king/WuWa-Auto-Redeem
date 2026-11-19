# -*- coding: utf-8 -*-
"""四种输入组合矩阵测试：
  1) 后台 + PostMessage 点击
  2) 后台 + SendMessage 点击
  3) 前台激活 + PostMessage 点击
  4) 前台激活 + 真实鼠标点击

每种都先 ESC 复位到主界面（用终端图标匹配分验证），点击后每 0.5 秒探测一次
「设置齿轮」的匹配分，8 秒内看它是否出现在真实位置 (1737,1005)。

结果写到 logs/_click_matrix.json。
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = r"C:\Users\wds\Desktop\wwautocode"
sys.path.insert(0, ROOT)
TPL = os.path.join(ROOT, "assets", "templates")
out = {"cases": []}


def dump():
    with open(os.path.join(ROOT, "logs", "_click_matrix.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


try:
    import cv2
    import numpy as np
    import win32api
    import win32con
    import win32gui

    from app import winctrl

    hwnd = winctrl.find_window("鸣潮").hwnd
    gear_tpl = cv2.imread(os.path.join(TPL, "settings_gear.png"))
    icon_tpl = cv2.imread(os.path.join(TPL, "terminal_entry.png"))

    def grab():
        return winctrl._printwindow_capture(hwnd)

    def m(img, tpl):
        if img is None or tpl is None:
            return 0.0, None
        r = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(r)
        return round(float(mx), 3), list(loc)

    def lp(x, y):
        return win32api.MAKELONG(int(x), int(y))

    def reset_to_main():
        for _ in range(8):
            winctrl.post_key(hwnd, "esc")
            time.sleep(0.7)
            img = grab()
            s, loc = m(img, icon_tpl)
            if s >= 0.85:
                return True, s, loc, img
        img = grab()
        s, loc = m(img, icon_tpl)
        return False, s, loc, img

    def probe_gear(seconds=8.0):
        """点击后连续探测齿轮出现情况，返回时间线。"""
        timeline = []
        t0 = time.time()
        while time.time() - t0 < seconds:
            img = grab()
            s, loc = m(img, gear_tpl)
            timeline.append([round(time.time() - t0, 1), s, loc])
            if s >= 0.75:
                return True, timeline
            time.sleep(0.5)
        return False, timeline

    def post_click(x, y):
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp(x, y))
        time.sleep(0.12)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.08)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))

    def send_click(x, y):
        win32gui.SendMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp(x, y))
        time.sleep(0.12)
        win32gui.SendMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.08)
        win32gui.SendMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))

    def real_click(x, y):
        import pyautogui
        sx, sy = win32gui.ClientToScreen(hwnd, (x, y))
        pyautogui.moveTo(sx, sy, duration=0.08)
        time.sleep(0.15)
        pyautogui.click(sx, sy)

    cases = [
        ("bg_postmessage", False, post_click),
        ("bg_sendmessage", False, send_click),
        ("fg_postmessage", True, post_click),
        ("fg_realmouse", True, real_click),
    ]
    for name, foreground, fn in cases:
        if foreground:
            winctrl.set_foreground(hwnd)
            time.sleep(0.6)
        ok, s_icon, loc, img = reset_to_main()
        rec = {"case": name, "reset_ok": ok, "icon_score": s_icon, "icon_loc": loc}
        if not ok or img is None:
            rec["skip"] = "复位失败"
            out["cases"].append(rec)
            dump()
            continue
        x = loc[0] + icon_tpl.shape[1] // 2
        y = loc[1] + icon_tpl.shape[0] // 2
        rec["click_at"] = [x, y]
        try:
            fn(x, y)
        except Exception as e:
            rec["error"] = repr(e)
            out["cases"].append(rec)
            dump()
            continue
        opened, timeline = probe_gear(8.0)
        rec["opened"] = opened
        rec["gear_timeline"] = timeline
        out["cases"].append(rec)
        dump()
except Exception:
    import traceback
    out["error"] = traceback.format_exc()

out["done"] = True
dump()
