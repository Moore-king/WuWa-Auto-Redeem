# -*- coding: utf-8 -*-
"""检查后台抓到的是不是「活画面」：
  1) 连抓 5 帧（间隔 0.6 秒），算相邻帧差异 —— 差异≈0 说明画面是冻结的旧帧；
  2) 用 PostMessage 送 ESC，看画面有没有变（ESC 会开菜单）；
  3) 把游戏切到前台后再连抓 5 帧，对比差异。

结果写到 logs/_liveness.json。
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
    with open(os.path.join(ROOT, "logs", "_liveness.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


try:
    import cv2
    import numpy as np
    import win32gui

    from app import winctrl

    hwnd = winctrl.find_window("鸣潮").hwnd
    icon_tpl = cv2.imread(os.path.join(TPL, "terminal_entry.png"))

    def grab():
        return winctrl._printwindow_capture(hwnd)

    def d(a, b):
        if a is None or b is None:
            return -1
        return round(float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16)))), 3)

    def icon(img):
        if img is None:
            return 0.0
        r = cv2.matchTemplate(img, icon_tpl, cv2.TM_CCOEFF_NORMED)
        return round(float(cv2.minMaxLoc(r)[1]), 3)

    def series(tag, n=5, gap=0.6):
        frames = [grab() for _ in range(n)]
        diffs = [d(frames[i], frames[i + 1]) for i in range(len(frames) - 1)]
        out[tag] = {"diffs": diffs, "icon_scores": [icon(f) for f in frames]}
        dump()
        return frames

    out["fg_start"] = win32gui.GetWindowText(win32gui.GetForegroundWindow())

    # 1) 后台（当前状态）连抓
    series("background_frames")

    # 2) 后台送 ESC
    before = grab()
    winctrl.post_key(hwnd, "esc")
    time.sleep(1.2)
    after = grab()
    out["esc_diff"] = d(before, after)
    out["esc_icon_before_after"] = [icon(before), icon(after)]
    dump()

    # 3) 切前台后连抓
    winctrl.set_foreground(hwnd)
    time.sleep(1.0)
    out["fg_now"] = win32gui.GetWindowText(win32gui.GetForegroundWindow())
    series("foreground_frames", n=5, gap=0.6)

    # 4) 前台送 ESC
    before = grab()
    winctrl.post_key(hwnd, "esc")
    time.sleep(1.2)
    after = grab()
    out["esc_fg_diff"] = d(before, after)
    out["esc_fg_icon"] = [icon(before), icon(after)]
    dump()
except Exception:
    import traceback
    out["error"] = traceback.format_exc()

out["done"] = True
dump()
