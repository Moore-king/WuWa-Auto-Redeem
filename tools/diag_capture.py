# -*- coding: utf-8 -*-
"""提权诊断脚本（一次性的，用于确认后台截图与模板匹配的真实情况）。

做三件事：
  1) 不置顶直接 PrintWindow 抓游戏窗口 —— 验证真后台抓图是否可行、会不会抢焦点；
  2) 对当前画面逐个模板算匹配分 —— 区分"模板错了"还是"页面还没打开"；
  3) PostMessage 点一下终端图标，等 2 秒再抓一次 —— 看终端页打开后齿轮/邮件图标能不能匹配上。

结果写到 logs/_diag.json，截图写到 assets/templates/_diag_*.png。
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

out = {"step": "start"}


def fg_title() -> str:
    try:
        import win32gui
        return win32gui.GetWindowText(win32gui.GetForegroundWindow())
    except Exception:
        return "?"


def score(img, name):
    import cv2
    p = os.path.join(TPL, name + ".png")
    t = cv2.imread(p)
    if t is None or img is None:
        return None
    if t.shape[0] > img.shape[0] or t.shape[1] > img.shape[1]:
        return {"score": -1, "loc": None, "tpl_size": [t.shape[1], t.shape[0]]}
    r = cv2.matchTemplate(img, t, cv2.TM_CCOEFF_NORMED)
    _, mx, _, loc = cv2.minMaxLoc(r)
    return {"score": round(float(mx), 3), "loc": list(loc),
            "tpl_size": [t.shape[1], t.shape[0]]}


def dump():
    with open(os.path.join(ROOT, "logs", "_diag.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


try:
    import cv2
    import numpy as np
    from app import winctrl

    w = winctrl.find_window("鸣潮")
    if w is None:
        out["error"] = "未找到鸣潮窗口"
        dump()
        sys.exit(0)
    hwnd = w.hwnd
    out["hwnd"] = hwnd
    out["title"] = w.title
    out["rect"] = list(w.rect)
    out["fg_before"] = fg_title()

    # 1) 不置顶抓图
    img = winctrl._printwindow_capture(hwnd)
    out["fg_after_capture"] = fg_title()
    if img is None:
        out["capture_no_topmost"] = "FAILED(全黑/失败)"
    else:
        out["capture_no_topmost"] = {"std": round(float(img.std()), 2),
                                      "mean": round(float(img.mean()), 2),
                                      "size": [img.shape[1], img.shape[0]]}
        cv2.imwrite(os.path.join(TPL, "_diag_notop.png"), img)
        out["scores_main"] = {n: score(img, n) for n in NAMES}

    # 2) 点终端图标，等页面加载后再抓
    if img is not None:
        s = score(img, "terminal_entry")
        if s and s.get("loc"):
            cx = s["loc"][0] + s["tpl_size"][0] // 2
            cy = s["loc"][1] + s["tpl_size"][1] // 2
            out["click_terminal_at"] = [cx, cy]
            winctrl.post_click(hwnd, cx, cy)
            time.sleep(2.5)
            img2 = winctrl._printwindow_capture(hwnd)
            if img2 is None:
                out["capture_after_click"] = "FAILED"
            else:
                cv2.imwrite(os.path.join(TPL, "_diag_terminal.png"), img2)
                out["scores_terminal"] = {n: score(img2, n) for n in NAMES}
        out["fg_after_click"] = fg_title()
except Exception as e:
    import traceback
    out["error"] = traceback.format_exc()

out["step"] = "done"
dump()
