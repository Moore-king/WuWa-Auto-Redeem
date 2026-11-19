# -*- coding: utf-8 -*-
"""确认按钮这一步的细查：
  - 用规范格式的码（8 位大写字母数字）走「点输入框 → WM_CHAR 输入 → 点确认」；
  - 点确认后每 0.25 秒抓一帧，连续 5 秒，记录与基准帧的最大差异与各元素匹配分，
    用来抓一闪而过的提示条（成功/无效）。
结果写到 logs/_confirm_test.json。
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
    with open(os.path.join(ROOT, "logs", "_confirm_test.json"), "w", encoding="utf-8") as f:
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
         ["input_box", "paste_button", "confirm", "result_confirm"]}

    def grab():
        return winctrl._printwindow_capture(hwnd)

    def sc(img, name):
        t = T.get(name)
        if img is None or t is None:
            return 0.0, None
        r = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(r)
        return round(float(mx), 3), list(loc)

    def post_click(x, y):
        lp = win32api.MAKELONG(int(x), int(y))
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp)
        time.sleep(0.1)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp)
        time.sleep(0.08)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp)

    def fdiff(a, b):
        return round(float(np.mean(np.abs(a.astype(np.int16) - b.astype(np.int16)))), 2)

    img = grab()
    out["popup"] = {n: sc(img, n) for n in T}
    if out["popup"]["input_box"][0] < 0.6:
        out["note"] = "当前不在兑换弹窗"
        dump()
        sys.exit(0)

    loc_in = out["popup"]["input_box"][1]
    loc_conf = out["popup"]["confirm"][1]
    x_in = loc_in[0] + T["input_box"].shape[1] // 2
    y_in = loc_in[1] + T["input_box"].shape[0] // 2
    x_cf = loc_conf[0] + T["confirm"].shape[1] // 2
    y_cf = loc_conf[1] + T["confirm"].shape[0] // 2

    # 先清空输入框：点进去 + Ctrl+A + Delete
    post_click(x_in, y_in)
    time.sleep(0.5)
    winctrl.post_hotkey(hwnd, "ctrl", "a")
    time.sleep(0.2)
    win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, win32con.VK_DELETE, 0)
    win32gui.PostMessage(hwnd, win32con.WM_KEYUP, win32con.VK_DELETE, 0)
    time.sleep(0.5)

    base = grab()
    out["box_diff_after_clear"] = fdiff(base, grab())

    # 输入规范格式码
    winctrl.post_text(hwnd, "ABCD1234")
    time.sleep(1.0)
    typed = grab()
    out["box_diff_after_typing"] = fdiff(base, typed)
    cv2.imwrite(os.path.join(TPL, "_confirm_typed.png"), typed)

    # 点确认，连续观察 5 秒
    post_click(x_cf, y_cf)
    frames = []
    for i in range(20):
        f = grab()
        frames.append({"t": round(i * 0.25, 2), "diff": fdiff(base, f),
                       "scores": {n: sc(f, n)[0] for n in T}})
        time.sleep(0.25)
    out["frames"] = frames
    out["max_diff"] = max(f["diff"] for f in frames)
    best = max(frames, key=lambda f: f["diff"])
    out["max_diff_frame"] = best
    cv2.imwrite(os.path.join(TPL, "_confirm_final.png"), grab())

    winctrl.post_key(hwnd, "esc")
    time.sleep(0.6)
except Exception:
    import traceback
    out["error"] = traceback.format_exc()

out["done"] = True
dump()
