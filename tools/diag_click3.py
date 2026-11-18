# -*- coding: utf-8 -*-
"""决定性对照：先 ESC 复位到主界面（用终端图标匹配分验证复位成功），
再分别测试「只点」与「先移动再点」，看终端页的齿轮/邮件图标是否出现在真实位置。

结果写到 logs/_click_test3.json。
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = r"C:\Users\wds\Desktop\wwautocode"
sys.path.insert(0, ROOT)
TPL = os.path.join(ROOT, "assets", "templates")
out = {}


def dump():
    with open(os.path.join(ROOT, "logs", "_click_test3.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


try:
    import cv2
    import numpy as np
    import win32api
    import win32con
    import win32gui

    from app import winctrl

    hwnd = winctrl.find_window("鸣潮").hwnd

    def grab():
        return winctrl._printwindow_capture(hwnd)

    def m(img, name):
        t = cv2.imread(os.path.join(TPL, name + ".png"))
        r = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(r)
        return round(float(mx), 3), list(loc)

    def diff(a, b):
        return round(float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16)))), 2)

    def lp(x, y):
        return win32api.MAKELONG(int(x), int(y))

    def reset_to_main():
        """ESC 复位，直到主界面的终端图标能被高置信度匹配到。"""
        for i in range(6):
            winctrl.post_key(hwnd, "esc")
            time.sleep(0.8)
            img = grab()
            if img is None:
                continue
            s, loc = m(img, "terminal_entry")
            if s >= 0.8:
                return True, s, loc, img
        img = grab()
        s, loc = m(img, "terminal_entry") if img is not None else (0, None)
        return False, s, loc, img

    for name, move_first in (("only_click", False), ("move_then_click", True)):
        ok, s_icon, loc, img = reset_to_main()
        rec = {"variant": name, "reset_ok": ok, "icon_score": s_icon, "icon_loc": loc}
        if not ok or img is None:
            rec["skip"] = "无法复位到主界面"
            out[name] = rec
            dump()
            continue
        x = loc[0] + 27
        y = loc[1] + 22
        rec["click_at"] = [x, y]
        before = img
        if move_first:
            win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp(x, y))
            time.sleep(0.15)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp(x, y))
        time.sleep(0.08)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp(x, y))
        time.sleep(2.0)
        after = grab()
        rec["screen_diff"] = diff(before, after) if after is not None else -1
        if after is not None:
            rec["gear"] = m(after, "settings_gear")
            rec["mail"] = m(after, "mail_entry")
            rec["other_settings"] = m(after, "other_settings")
            rec["redeem_button"] = m(after, "redeem_button")
            rec["input_box"] = m(after, "input_box")
            rec["confirm"] = m(after, "confirm")
            cv2.imwrite(os.path.join(TPL, f"_ck3_{name}.png"), after)
        out[name] = rec
        dump()
except Exception:
    import traceback
    out["error"] = traceback.format_exc()

out["done"] = True
dump()
