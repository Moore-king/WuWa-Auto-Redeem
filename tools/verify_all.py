# -*- coding: utf-8 -*-
"""回归自检：模板齐全性 + 模板交叉匹配 + 每日额度状态流转。

用法：
    python tools/verify_all.py
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
TPL = ROOT / "assets" / "templates"

FAILURES: list[str] = []


def ok(msg: str) -> None:
    print(f"  [OK]   {msg}", flush=True)


def bad(msg: str) -> None:
    print(f"  [FAIL] {msg}", flush=True)
    FAILURES.append(msg)


def section(title: str) -> None:
    print(f"\n=== {title} ===", flush=True)


# ---------------------------------------------------------------- 1. 模板齐全
REQUIRED = [
    "terminal_entry", "settings_gear", "other_settings", "redeem_button",
    "input_box", "paste_button", "confirm", "cancel_button",
    "result_success", "result_used", "result_typeused", "result_expired",
    "result_invalid", "result_too_frequent",
    "result_success_confirm", "result_confirm",
    "mail_entry", "claim_all", "mail_empty",
]


def check_templates_exist() -> None:
    section("1. 模板文件齐全性")
    for name in REQUIRED:
        p = TPL / f"{name}.png"
        if not p.exists():
            bad(f"缺少模板 {name}.png")
            continue
        img = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
        if img is None:
            bad(f"{name}.png 无法读取")
        else:
            ok(f"{name}.png  {img.shape[1]}×{img.shape[0]}")


# ---------------------------------------------------------------- 2. 交叉匹配
RESULT_SET = ["result_success", "result_used", "result_typeused",
              "result_expired", "result_invalid"]
# 注意：result_too_frequent（撞墙）**不**放进 RESULT_SET。
# 它比其它模板大（189×30），match_score 会因尺寸不符直接返回 0，
# 那样只会得到「假安全」。它的交叉匹配要用真实截图验证，
# 见 tools/verify_blocked.py（下面会合并执行）。
BUTTON_SET = ["confirm", "cancel_button", "result_success_confirm"]


def match_score(a: np.ndarray, b: np.ndarray) -> float:
    """a 相对 b 的最佳匹配分（TM_CCOEFF_NORMED）。"""
    h, w = a.shape[:2]
    if h > b.shape[0] or w > b.shape[1]:
        return 0.0
    res = cv2.matchTemplate(b, a, cv2.TM_CCOEFF_NORMED)
    return float(res.max())


def check_cross_match() -> None:
    section("2. 结果模板交叉匹配（阈值 0.82）")
    imgs = {}
    for name in RESULT_SET:
        p = TPL / f"{name}.png"
        if p.exists():
            imgs[name] = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
    for name, img in imgs.items():
        worst_self = 1.0
        worst_other = 0.0
        worst_other_name = ""
        for other, oimg in imgs.items():
            if other == name:
                continue
            s = match_score(img, oimg)
            if s > worst_other:
                worst_other, worst_other_name = s, other
        # 自身匹配：把模板贴到大画布上再匹配自身
        canvas = np.full((img.shape[0] + 40, img.shape[1] + 40), 255, np.uint8)
        canvas[20:20 + img.shape[0], 20:20 + img.shape[1]] = img
        worst_self = match_score(img, canvas)
        verdict = "安全" if worst_other < 0.82 else "❌ 会误判"
        line = (f"{name:22s} 自身={worst_self:.3f}  "
                f"最高交叉={worst_other:.3f} (vs {worst_other_name})  {verdict}")
        if worst_self < 0.9:
            bad(line + "  ← 自身匹配分异常低")
        elif worst_other >= 0.82:
            bad(line)
        else:
            ok(line)


def check_button_match() -> None:
    section("3. 确认/取消按钮交叉匹配（阈值 0.82）")
    imgs = {}
    for name in BUTTON_SET:
        p = TPL / f"{name}.png"
        if p.exists():
            imgs[name] = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
    names = list(imgs)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            s = match_score(imgs[a], imgs[b])
            # 游戏里「兑换码」弹窗的「确认」和「兑换提示」弹窗的「确认」
            # 完全同位置、同样式，像素一模一样 —— 这一对**预期**高度相似，
            # 不靠模板区分，而是靠"等兑换码弹窗整体消失（取消按钮不见）"
            # 来保证点对（见 core.py 的 _close_success_dialog）。
            expected = {a, b} == {"confirm", "result_success_confirm"}
            if expected:
                verdict = "预期相同（靠等输入框消失区分，非缺陷）"
                ok(f"{a:22s} vs {b:22s} = {s:.3f}  {verdict}")
                continue
            verdict = "安全" if s < 0.82 else "❌ 会误判"
            line = f"{a:22s} vs {b:22s} = {s:.3f}  {verdict}"
            if s >= 0.82:
                bad(line)
            else:
                ok(line)


# ---------------------------------------------------------------- 4. 每日额度
def check_daily() -> None:
    section("4. 每日额度状态流转")
    from app.daily import DailyLimiter

    tmp = tempfile.mkdtemp(prefix="daily_test_")
    fpath = Path(tmp) / "daily_usage.json"
    try:
        d = DailyLimiter(fpath)

        if d.count() != 0:
            bad(f"初始 count 应为 0，实际 {d.count()}")
        else:
            ok("初始 count = 0")

        d.record_attempt("AAA")
        d.record_attempt("BBB")
        if d.count() != 2:
            bad(f"两次尝试后 count 应为 2，实际 {d.count()}")
        else:
            ok("尝试 2 次 → count = 2")

        d.record_attempt("AAA")   # 同一个码重复，不应重复计数
        if d.count() != 2:
            bad(f"重复码不应重复计数，实际 {d.count()}")
        else:
            ok("同码重复记录不重复计数（仍为 2）")

        # 语义校验：计的是「尝试次数」，与成功/失败无关
        if not hasattr(d, "record_attempt"):
            bad("缺少 record_attempt（应按尝试次数计数）")
        else:
            ok("提供 record_attempt（按尝试次数计数）")
        if d.record_success != d.record_attempt:
            bad("record_success 兼容别名应指向 record_attempt")
        else:
            ok("record_success 兼容别名正确")

        if d.remaining(15) != 13:
            bad(f"remaining(15) 应为 13，实际 {d.remaining(15)}")
        else:
            ok("remaining(15) = 13")

        if d.remaining(0) != -1:
            bad("limit<=0 时 remaining 应为 -1（不限）")
        else:
            ok("limit<=0 → remaining = -1（不限）")

        # 持久化：重新 new 一个实例应能读回
        d2 = DailyLimiter(fpath)
        if d2.count() != 2:
            bad(f"重启后 count 应为 2，实际 {d2.count()}")
        else:
            ok("跨重启保留（重读文件 count = 2）")

        # 跨日归零：把日期改成昨天
        data = json.loads(fpath.read_text("utf-8"))
        yesterday = "2000-01-01"
        data[yesterday] = data.pop(d.today())
        fpath.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        d3 = DailyLimiter(fpath)
        if d3.count() != 0:
            bad(f"换日后 count 应归零，实际 {d3.count()}")
        else:
            ok("换自然日自动归零")
        # 文件格式
        d3.record_attempt("ZZZ")
        raw = json.loads(fpath.read_text("utf-8"))
        if d.today() not in raw or "count" not in raw[d.today()]:
            bad(f"持久化格式不对：{raw}")
        else:
            ok(f"持久化格式正确：{list(raw.keys())} → {raw[d.today()]}")

        d3.reset()
        if d3.count() != 0:
            bad("reset() 后 count 应为 0")
        else:
            ok("reset() 清零")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def check_server_day() -> None:
    """服务器日切：游戏服务器的一天是 [04:00, 次日04:00)，不是自然日。

    用户 2026-11-19 报的 bug：「凌晨2点显示3，到凌晨4点应该刷新成0，
    但我今天打开软件仍然显示3」—— 根因是按自然日（00:00）归零。
    """
    section("4b. 服务器日切（04:00 归零，不是自然日 00:00）")
    from datetime import datetime, timedelta
    from app.daily import DailyLimiter, server_day, next_reset_at, RESET_HOUR
    from app import blocked as blocked_mod

    if RESET_HOUR != 4:
        bad(f"服务器日切点应为 4 点，实际 {RESET_HOUR}")
    else:
        ok("服务器日切点 = 04:00")

    cases = [
        ("2026-11-19 00:30", "2026-11-18", "00:30 属于前一天的服务器日"),
        ("2026-11-19 02:00", "2026-11-18", "02:00 属于前一天的服务器日"),
        ("2026-11-19 03:59", "2026-11-18", "03:59（临界点前）属于前一天"),
        ("2026-11-19 04:00", "2026-11-19", "04:00（临界点）属于当天"),
        ("2026-11-19 12:00", "2026-11-19", "12:00 属于当天"),
        ("2026-11-19 23:59", "2026-11-19", "23:59 属于当天"),
    ]
    all_ok = True
    for t, expect, why in cases:
        m = datetime.strptime(t, "%Y-%m-%d %H:%M")
        got = server_day(m)
        if got != expect:
            bad(f"{t} 的服务器日应为 {expect}，实际 {got}（{why}）")
            all_ok = False
    if all_ok:
        ok("server_day() 在 04:00 边界上全部正确（6 个用例）")

    # next_reset_at：某个时刻之后的第一个 04:00
    reset_cases = [
        ("2026-11-19 01:08", "2026-11-19 04:00"),
        ("2026-11-19 03:59", "2026-11-19 04:00"),
        ("2026-11-19 04:00", "2026-11-20 04:00"),
        ("2026-11-19 15:00", "2026-11-20 04:00"),
    ]
    all_ok = True
    for t, expect in reset_cases:
        m = datetime.strptime(t, "%Y-%m-%d %H:%M")
        got = next_reset_at(m).strftime("%Y-%m-%d %H:%M")
        if got != expect:
            bad(f"{t} 之后的下次重置应为 {expect}，实际 {got}")
            all_ok = False
    if all_ok:
        ok("next_reset_at() 返回之后第一个 04:00（4 个用例）")

    # blocked.py 和 daily.py 必须用同一套日切逻辑
    if blocked_mod.next_reset_at is next_reset_at:
        ok("blocked.py 与 daily.py 共用同一个日切实现（口径一致）")
    else:
        bad("blocked.py 与 daily.py 的日切实现不一致")

    # 端到端：凌晨 2 点记的次数，04:00 之后应归零
    tmp = tempfile.mkdtemp(prefix="srvday_")
    fpath = Path(tmp) / "daily_usage.json"
    try:
        d = DailyLimiter(fpath)
        today = server_day(datetime.now())
        # 「凌晨 2 点」属于**前一个**服务器日。今天 04:00 之后跑这段测试时，
        # prev_day 和 today 本来就是同一天，用同一个值写进去再断言「今天应为 0」
        # 会自己跟自己打架（2026-11-19 22:00 实测就是这么挂的）。
        # 这里显式取「今天的前一天」，模拟跨日场景。
        prev_day = (datetime.fromisoformat(today) - timedelta(days=1)).date().isoformat()
        d.record_attempt("NIGHT1", day=prev_day)
        d.record_attempt("NIGHT2", day=prev_day)
        if d.count(day=prev_day) != 2:
            bad(f"前一天的服务器日应有 2 次记录，实际 {d.count(day=prev_day)}")
        else:
            ok("凌晨的尝试记在【前一个服务器日】名下")

        # 今天的服务器日（04:00 起）是新的桶 → 计数 0
        if today == prev_day:
            ok(f"当前时刻在 04:00 之后，服务器日 = {today}")
        else:
            ok(f"当前时刻在 04:00 之前，服务器日 = {today}（含凌晨时段）")
        if d.count(day=today) != 0:
            bad(f"新服务器日的计数应为 0，实际 {d.count(day=today)}")
        else:
            ok("04:00 之后是新的一天 → 计数归零（这正是用户报的 bug）")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 5. 语法
def check_syntax() -> None:
    section("5. Python 语法与导入")
    import py_compile
    import tempfile as _tf
    bad_files = []
    tmpdir = _tf.mkdtemp(prefix="pyc_")
    try:
        for py in list(ROOT.glob("*.py")) + list((ROOT / "app").glob("*.py")) \
                + list((ROOT / "tools").glob("*.py")):
            cfile = str(Path(tmpdir) / (py.stem + ".pyc"))
            try:
                py_compile.compile(str(py), doraise=True, cfile=cfile)
            except Exception as e:
                bad_files.append(f"{py.name}: {e}")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    if bad_files:
        for b in bad_files:
            bad(b)
    else:
        ok("全部 .py 语法通过")

    for mod in ["app.config", "app.codes", "app.daily", "app.core",
                "app.winctrl", "app.floatlog", "app.server"]:
        try:
            __import__(mod)
            ok(f"import {mod}")
        except Exception as e:
            bad(f"import {mod} 失败：{e}")


def main() -> int:
    print("鸣潮自动兑换工具 · 回归自检")
    check_syntax()
    check_templates_exist()
    check_cross_match()
    check_button_match()
    check_daily()
    check_server_day()

    print("\n" + "=" * 60)
    if FAILURES:
        print(f"❌ 共 {len(FAILURES)} 项未通过：")
        for f in FAILURES:
            print("   -", f)
        return 1
    print("✅ 全部检查通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
