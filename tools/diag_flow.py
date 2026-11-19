# -*- coding: utf-8 -*-
"""整条兑换流程的逐步验证（以 ESC 进终端页为入口）。

每一步：
  1) 读当前画面 → 判定页面 → 报告关键模板分数；
  2) 定位目标元素 → 先用 PostMessage 点 → 1.5 秒后复检；
  3) 没生效再用真实鼠标点一次 → 复检；
  4) 记录每步哪种方式有效。

结果写到 logs/_flow_test.json。
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = r"C:\Users\wds\Desktop\wwautocode"
sys.path.insert(0, ROOT)
TPL = os.path.join(ROOT, "assets", "templates")
NAMES = ["terminal_entry", "settings_gear", "mail_entry", "other_settings",
         "redeem_button", "input_box", "paste_button", "confirm",
         "result_confirm", "claim_all"]
out = {"steps": []}


def dump():
    with open(os.path.join(ROOT, "logs", "_flow_test.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


try:
    import cv2
    import numpy as np
    import win32api
    import win32con
    import win32gui

    from app import winctrl

    hwnd = winctrl.find_window("鸣潮").hwnd
    T = {n: cv2.imread(os.path.join(TPL, n + ".png")) for n in NAMES}

    def grab():
        return winctrl._printwindow_capture(hwnd)

    def sc(img, name, thr=0.75):
        t = T.get(name)
        if img is None or t is None:
            return 0.0, None
        r = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(r)
        return round(float(mx), 3), list(loc)

    def page_of(img):
        s = {n: sc(img, n)[0] for n in NAMES}
        if s["claim_all"] >= 0.6:
            return "mail", s
        if s["confirm"] >= 0.6 and s["paste_button"] >= 0.6:
            return "popup", s
        if s["redeem_button"] >= 0.6:
            return "other", s
        if s["other_settings"] >= 0.6:
            return "set", s
        if s["settings_gear"] >= 0.6 and s["mail_entry"] >= 0.6:
            return "term", s
        if s["terminal_entry"] >= 0.6:
            return "main", s
        return "unknown", s

    def post_click(x, y):
        lp = win32api.MAKELONG(int(x), int(y))
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp)
        time.sleep(0.12)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp)
        time.sleep(0.10)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp)

    def real_click(cx, cy):
        import pyautogui
        sx, sy = win32gui.ClientToScreen(hwnd, (cx, cy))
        pyautogui.moveTo(sx, sy, duration=0.1)
        time.sleep(0.2)
        pyautogui.click(sx, sy)

    def step(tag, expect_page):
        img = grab()
        p, s = page_of(img)
        rec = {"tag": tag, "page": p, "expect": expect_page,
               "scores": {k: v for k, v in s.items() if v >= 0.5}}
        out["steps"].append(rec)
        dump()
        return p, img, s

    def try_click(tag, target, expect_page, thr=0.75):
        """在当前画面定位 target 并点击；先用 PostMessage，不行再用真实鼠标。"""
        img = grab()
        score, loc = sc(img, target)
        rec = {"tag": tag, "target": target, "target_score": score, "target_loc": loc}
        if score < thr or loc is None:
            rec["result"] = "目标未找到"
            out["steps"].append(rec)
            dump()
            return False
        cx = loc[0] + T[target].shape[1] // 2
        cy = loc[1] + T[target].shape[0] // 2
        rec["click_at"] = [cx, cy]
        post_click(cx, cy)
        time.sleep(1.6)
        p, s = page_of(grab())
        rec["after_postmessage"] = {"page": p,
                                    "hits": {k: v for k, v in s.items() if v >= 0.6}}
        if p == expect_page:
            rec["result"] = "PostMessage 有效"
            out["steps"].append(rec)
            dump()
            return True
        # 真实鼠标再试一次
        winctrl.set_foreground(hwnd)
        time.sleep(0.4)
        real_click(cx, cy)
        time.sleep(1.6)
        p2, s2 = page_of(grab())
        rec["after_realmouse"] = {"page": p2,
                                  "hits": {k: v for k, v in s2.items() if v >= 0.6}}
        rec["result"] = "真实鼠标有效" if p2 == expect_page else "两种都没生效"
        out["steps"].append(rec)
        dump()
        return p2 == expect_page

    # 步骤 1：ESC 进终端页
    winctrl.post_key(hwnd, "esc")
    time.sleep(1.5)
    p, img, s = step("esc_open", "term")
    out["esc_scores_all"] = {n: sc(img, n)[0] for n in NAMES}

    if p == "term":
        # 步骤 2：点齿轮 → 设置页
        if try_click("click_gear", "settings_gear", "set"):
            # 步骤 3：点其他设置 → 其他设置页
            if try_click("click_other_settings", "other_settings", "other"):
                # 步骤 4：滚动找兑换码
                winctrl.post_scroll(hwnd, 960, 540, -6)
                time.sleep(1.2)
                p4, img4, s4 = step("after_scroll", "other")
                out["scroll_hits"] = {k: v for k, v in s4.items() if v >= 0.5}
                try_click("click_redeem", "redeem_button", "popup")
    else:
        out["note"] = f"ESC 后页面不是 term（是 {p}），流程未继续"
except Exception:
    import traceback
    out["error"] = traceback.format_exc()

out["done"] = True
dump()
