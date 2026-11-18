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
    print(f"  [OK]   {msg}")


def bad(msg: str) -> None:
    print(f"  [FAIL] {msg}")
    FAILURES.append(msg)


def section(title: str) -> None:
    print(f"\n=== {title} ===")


# ---------------------------------------------------------------- 1. 模板齐全
REQUIRED = [
    "terminal_entry", "settings_gear", "other_settings", "redeem_button",
    "input_box", "paste_button", "confirm", "cancel_button",
    "result_success", "result_used", "result_typeused", "result_expired",
    "result_invalid", "result_success_confirm", "result_confirm",
    "mail_entry", "claim_all",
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
            # 不靠模板区分，而是靠"先等输入框消失"来保证点对（见 core.py）。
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

        d.record_success("AAA")
        d.record_success("BBB")
        if d.count() != 2:
            bad(f"两次成功后 count 应为 2，实际 {d.count()}")
        else:
            ok("成功 2 次 → count = 2")

        d.record_success("AAA")   # 同一个码重复，不应重复计数
        if d.count() != 2:
            bad(f"重复码不应重复计数，实际 {d.count()}")
        else:
            ok("同码重复记录不重复计数（仍为 2）")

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
        d3.record_success("ZZZ")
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


def check_floatlog_interact() -> None:
    """悬浮窗交互自检（拖拽/缩放/滚轮/右键菜单/命中分区）。

    单独放在 tools/verify_floatlog.py 里，因为它会真的创建窗口、
    投递消息，耗时约 5 秒，不适合和纯静态检查混在一起。
    """
    import subprocess
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "verify_floatlog.py")
    try:
        r = subprocess.run([sys.executable, script], capture_output=True,
                           text=True, timeout=90)
    except Exception as e:
        bad(f"悬浮窗交互自检无法运行：{e}")
        return
    if r.returncode == 0:
        # 只摘最后一行结论，避免刷屏
        tail = [x for x in (r.stdout or "").splitlines() if "通过" in x]
        ok("悬浮窗交互自检 " + (tail[-1].strip() if tail else ""))
    else:
        bad("悬浮窗交互自检未通过")
        for line in (r.stdout or "").splitlines():
            if "FAIL" in line:
                print("     " + line.strip())
        if r.stderr:
            for line in r.stderr.splitlines()[-5:]:
                print("     " + line.strip())


def main() -> int:
    print("鸣潮自动兑换工具 · 回归自检")
    check_syntax()
    check_templates_exist()
    check_cross_match()
    check_button_match()
    check_daily()
    check_floatlog_interact()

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
