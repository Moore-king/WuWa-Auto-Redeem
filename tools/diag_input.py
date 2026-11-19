# -*- coding: utf-8 -*-
"""验证兑换弹窗内「输入兑换码」这一步：
  1) 点输入框 → 投递 WM_CHAR 逐字符输入 → 看输入框区域有没有出现文字；
  2) 剪贴板 + 点「粘贴」小图标 → 看文字是否被粘贴进去；
  3) 点「确认」→ 看弹窗是否消失（用于判定结果）。
最后按 ESC 复原现场。

结果写到 logs/_input_test.json。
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
    with open(os.path.join(ROOT, "logs", "_input_test.json"), "w", encoding="utf-8") as f:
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

    def region_diff(a, b, box):
        if a is None or b is None:
            return -1
        x, y, w, h = box
        ra = a[y:y + h, x:x + w].astype(np.int16)
        rb = b[y:y + h, x:x + w].astype(np.int16)
        return round(float(np.mean(np.abs(ra - rb))), 3)

    img = grab()
    out["popup_scores"] = {n: sc(img, n)[0] for n in T}
    s_in, loc_in = sc(img, "input_box")
    s_paste, loc_paste = sc(img, "paste_button")
    s_conf, loc_conf = sc(img, "confirm")
    out["locs"] = {"input_box": loc_in, "paste_button": loc_paste, "confirm": loc_conf}

    if loc_in:
        x0, y0 = loc_in
        w = T["input_box"].shape[1]
        h = T["input_box"].shape[0]
        box = (x0 - 10, y0 - 10, w + 300, h + 20)

        # --- 方式1：WM_CHAR 逐字符输入 ---
        base = grab()
        post_click(x0 + w // 2, y0 + h // 2)
        time.sleep(0.6)
        winctrl.post_text(hwnd, "TESTCODE123")
        time.sleep(0.8)
        after = grab()
        out["wchar_region_diff"] = region_diff(base, after, box)
        out["wchar_box"] = list(box)
        cv2.imwrite(os.path.join(TPL, "_input_after_wchar.png"), after)

        # --- 方式2：剪贴板 + 点粘贴图标 ---
        base2 = grab()
        try:
            import pyperclip
            pyperclip.copy("PASTETEST")
            out["clipboard_set"] = True
        except Exception as e:
            out["clipboard_set"] = repr(e)
        if loc_paste:
            post_click(loc_paste[0] + T["paste_button"].shape[1] // 2,
                       loc_paste[1] + T["paste_button"].shape[0] // 2)
            time.sleep(1.0)
            after2 = grab()
            out["paste_region_diff"] = region_diff(base2, after2, box)
            cv2.imwrite(os.path.join(TPL, "_input_after_paste.png"), after2)

        # --- 点确认，看弹窗是否消失 ---
        base3 = grab()
        if loc_conf:
            post_click(loc_conf[0] + T["confirm"].shape[1] // 2,
                       loc_conf[1] + T["confirm"].shape[0] // 2)
            time.sleep(2.0)
            after3 = grab()
            out["confirm_full_diff"] = region_diff(
                base3, after3, (0, 0, base3.shape[1], base3.shape[0]))
            out["after_confirm_scores"] = {n: sc(after3, n)[0] for n in T}
            cv2.imwrite(os.path.join(TPL, "_input_after_confirm.png"), after3)

        # 复原现场
        winctrl.post_key(hwnd, "esc")
        time.sleep(0.8)
        winctrl.post_key(hwnd, "esc")
        time.sleep(0.8)
except Exception:
    import traceback
    out["error"] = traceback.format_exc()

out["done"] = True
dump()
