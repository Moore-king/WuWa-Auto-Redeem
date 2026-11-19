# -*- coding: utf-8 -*-
"""页面识别 + 逐步试点：找出到底怎样才能从主界面打开终端页。

页面特征（用模板在整幅画面里的最高分判定）：
  main    终端图标
  term    设置齿轮 + 邮件图标（终端页底栏）
  set     其他设置扳手（设置页左侧）
  other   兑换码入口（其他设置页底部）
  popup   确认按钮 + 粘贴图标（兑换弹窗）
  mail    全部领取（邮件页）

操作序列逐步执行，每步之后分类当前页面，写入 logs/_page_probe.json。
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = r"C:\Users\wds\Desktop\wwautocode"
sys.path.insert(0, ROOT)
TPL = os.path.join(ROOT, "assets", "templates")
out = {"steps": []}


def dump():
    with open(os.path.join(ROOT, "logs", "_page_probe.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


try:
    import cv2
    import numpy as np
    import win32api
    import win32con
    import win32gui

    from app import winctrl

    hwnd = winctrl.find_window("鸣潮").hwnd
    T = {n: cv2.imread(os.path.join(TPL, n + ".png")) for n in
         ["terminal_entry", "settings_gear", "mail_entry", "other_settings",
          "redeem_button", "confirm", "paste_button", "claim_all"]}

    def grab():
        return winctrl._printwindow_capture(hwnd)

    def sc(img, name):
        t = T.get(name)
        if img is None or t is None:
            return 0.0, None
        r = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(r)
        return round(float(mx), 3), list(loc)

    def classify(img):
        s = {n: sc(img, n) for n in T}
        # 页面判定
        if s["claim_all"][0] >= 0.6:
            page = "mail"
        elif s["confirm"][0] >= 0.6 and s["paste_button"][0] >= 0.6:
            page = "popup"
        elif s["redeem_button"][0] >= 0.6:
            page = "other"
        elif s["other_settings"][0] >= 0.6:
            page = "set"
        elif s["settings_gear"][0] >= 0.6 and s["mail_entry"][0] >= 0.6:
            page = "term"
        elif s["terminal_entry"][0] >= 0.6:
            page = "main"
        else:
            page = "unknown"
        return page, s

    def record(tag, img, extra=None):
        page, s = classify(img)
        rec = {"tag": tag, "page": page,
               "scores": {k: v[0] for k, v in s.items()},
               "locs": {k: v[1] for k, v in s.items()}}
        if extra:
            rec.update(extra)
        out["steps"].append(rec)
        dump()
        return page

    def real_click(sx, sy, double=False):
        import pyautogui
        pyautogui.moveTo(sx, sy, duration=0.1)
        time.sleep(0.2)
        pyautogui.click(sx, sy)
        if double:
            time.sleep(0.12)
            pyautogui.click(sx, sy)

    def post_click(x, y):
        lp = win32api.MAKELONG(int(x), int(y))
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp)
        time.sleep(0.1)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp)
        time.sleep(0.08)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp)

    # 0) 初始状态
    img = grab()
    page = record("initial", img)

    # 1) 前台激活 + 等 1 秒
    winctrl.set_foreground(hwnd)
    time.sleep(1.0)
    img = grab()
    page = record("after_foreground", img,
                  {"fg": win32gui.GetWindowText(win32gui.GetForegroundWindow())})

    # 2) 定位终端图标 → 真实鼠标点击图标中心
    s_icon, loc = sc(img, "terminal_entry")
    out["icon"] = {"score": s_icon, "loc": loc, "size": list(T["terminal_entry"].shape[:2][::-1])}
    if loc:
        cx = loc[0] + T["terminal_entry"].shape[1] // 2
        cy = loc[1] + T["terminal_entry"].shape[0] // 2
        sx, sy = win32gui.ClientToScreen(hwnd, (cx, cy))
        out["icon"]["client"] = [cx, cy]
        out["icon"]["screen"] = [sx, sy]
        real_click(sx, sy)
        time.sleep(1.5)
        img = grab()
        page = record("after_real_click_center", img, {"clicked": [sx, sy]})

        # 3) 还是主界面就再点一次（第一次可能被激活吞掉）
        if page == "main":
            real_click(sx, sy, double=True)
            time.sleep(1.5)
            img = grab()
            page = record("after_double_click", img)

        # 4) 还不行：试图标四个角的偏移（可能点到了红点或边缘）
        if page == "main":
            w = T["terminal_entry"].shape[1]
            h = T["terminal_entry"].shape[0]
            for name, (dx, dy) in {"topleft": (8, 8), "topright": (w - 8, 8),
                                   "bottomleft": (8, h - 8),
                                   "bottomright": (w - 8, h - 8)}.items():
                sx2, sy2 = win32gui.ClientToScreen(hwnd, (loc[0] + dx, loc[1] + dy))
                real_click(sx2, sy2)
                time.sleep(1.2)
                img = grab()
                p = record(f"after_click_{name}", img, {"clicked": [sx2, sy2]})
                if p != "main":
                    break

        # 5) 还不行：PostMessage 点图标
        if page == "main":
            post_click(cx, cy)
            time.sleep(1.5)
            img = grab()
            page = record("after_postmessage", img)
except Exception:
    import traceback
    out["error"] = traceback.format_exc()

out["done"] = True
dump()
