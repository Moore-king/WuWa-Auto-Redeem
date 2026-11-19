# -*- coding: utf-8 -*-
"""用【新代码】跑一遍完整兑换流程的端到端验证（不启动 GUI 服务）。

流程：ESC → 终端页 → 设置 → 其他设置 → 滚动 → 兑换 → 输入 → 确认 → 判定
用的码是 TESTDUMMY1（测试码），结束后会把 used_codes 里的这条清掉，
不会动用户 data/codes.json 里的真实批次。

结果写到 logs/_verify_flow.json。
"""
from __future__ import annotations

import json
import os
import sys
import time

ROOT = r"C:\Users\wds\Desktop\wwautocode"
sys.path.insert(0, ROOT)
out = {"logs": [], "steps": []}


def dump():
    with open(os.path.join(ROOT, "logs", "_verify_flow.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)


def log(text: str, level: str = "info") -> None:
    out["logs"].append([level, text])
    print(f"[{level}] {text}", flush=True)
    dump()


try:
    from app.config import config
    config.load()
    from app.core import Redeemer
    from app import winctrl
    from app.codes import codebook

    win = winctrl.find_window(str(config.get("window.title_keyword", "鸣潮")))
    if win is None:
        out["error"] = "未找到游戏窗口"
        dump()
        sys.exit(0)

    r = Redeemer(log=log)
    # 真后台：窗口句柄 + 消息投递，不碰真实鼠标键盘
    r.screen.window_hwnd = win.hwnd
    r.input.background = True
    r.input.post_mode = True
    r.input.hwnd = win.hwnd
    r.input.client_size = win.size
    out["game"] = {"hwnd": win.hwnd, "title": win.title, "size": list(win.size)}

    t0 = time.time()
    ok = r.open_redeem_panel()
    out["open_redeem_panel"] = {"ok": ok, "seconds": round(time.time() - t0, 1)}
    dump()

    if ok:
        # 输入一个测试码，验证「输入 + 确认 + 结果判定」
        code = "TESTDUMMY1"
        t1 = time.time()
        outcome = r.redeem_one(code)
        out["redeem_one"] = {"code": code, "outcome": outcome,
                             "seconds": round(time.time() - t1, 1)}
        dump()
        # 清理：把测试码从已用记录里去掉
        try:
            with codebook._lock:
                codebook.used = [u for u in codebook.used if u != code]
                codebook._save_used()
        except Exception as e:
            out["cleanup_error"] = repr(e)

        # 复原现场：ESC 关掉可能残留的弹窗
        for _ in range(3):
            r.input.press("esc")
            time.sleep(0.6)
except Exception:
    import traceback
    out["error"] = traceback.format_exc()

out["done"] = True
dump()
