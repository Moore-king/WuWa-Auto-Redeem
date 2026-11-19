# -*- coding: utf-8 -*-
"""「尝试次数过于频繁」（撞墙）处理 + 每日次数计数规则 自检。

覆盖三件事：
  1. 撞墙模板能识别，且**不会**与其它结果模板互相冒充；
  2. 识别到撞墙 → 整个任务暂停、剩余码保留在待兑换库（不标记已用）；
  3. 每日次数按**尝试**计数（成功/失败都算），且跨重启保留、清空日志不重置。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

PASS = 0
FAIL = 0


def ok(msg: str) -> None:
    global PASS
    PASS += 1
    print(f"  \033[92m✓\033[0m {msg}")


def bad(msg: str) -> None:
    global FAIL
    FAIL += 1
    print(f"  \033[91m✗\033[0m {msg}")


def check(cond: bool, msg: str) -> None:
    ok(msg) if cond else bad(msg)


def section(title: str) -> None:
    print(f"\n\033[1m{title}\033[0m")


# ---------------------------------------------------------------- 1. 模板
def check_template() -> None:
    section("1. 撞墙模板：存在性与交叉匹配")
    import cv2

    root = Path(__file__).resolve().parent.parent
    tpl_dir = root / "assets" / "templates"
    new_path = tpl_dir / "result_too_frequent.png"
    check(new_path.exists(), "result_too_frequent.png 模板已存在")
    if not new_path.exists():
        return

    tpl = cv2.imread(str(new_path), cv2.IMREAD_COLOR)
    check(tpl is not None, "模板可被 OpenCV 读取")
    if tpl is None:
        return
    print(f"       模板尺寸：{tpl.shape[1]} × {tpl.shape[0]}")

    # 1a. 其它结果模板不能在新提示条上冒充命中
    #     （红条底色一样，全靠文字区分，必须验证互不误判）
    root = Path(__file__).resolve().parent.parent
    sample = root / "docs" / "samples" / "blocked_notice.jpg"
    if not sample.exists():
        sample = Path(os.environ.get("WUWA_BLOCK_SHOT", ""))
    if sample.exists() and sample.suffix.lower() in (".jpg", ".jpeg", ".png"):
        shot = cv2.imread(str(sample), cv2.IMREAD_COLOR)
        for other in ["result_used", "result_expired", "result_invalid",
                      "result_typeused", "result_success"]:
            op = tpl_dir / f"{other}.png"
            if not op.exists():
                continue
            o = cv2.imread(str(op), cv2.IMREAD_COLOR)
            score = float(cv2.matchTemplate(shot, o, cv2.TM_CCOEFF_NORMED).max())
            check(score < 0.82,
                  f"{other} 不会在新提示条上误命中（分数 {score:.3f} < 0.82）")
        # 新模板自身在原图上要能满分命中
        self_s = float(cv2.matchTemplate(shot, tpl, cv2.TM_CCOEFF_NORMED).max())
        check(self_s >= 0.95,
              f"新模板在撞墙原图上命中（分数 {self_s:.3f} ≥ 0.95）")
    else:
        print("       （未找到撞墙原图样本，跳过反向匹配检查）")

    # 1b. 新模板在历史截图（各种红条 / 成功弹窗）上不能误命中
    #     注意：**必须排除撞墙提示自己的那张原图**（result_abc456.png 就是
    #     撞墙截图），否则会拿正样本当负样本，必然"误命中"满分。
    logs = root / "logs"
    shots = sorted(logs.glob("result_*.png"))
    # 撞墙原图：正样本，不参与负样本统计
    positive = set()
    if sample.exists():
        try:
            # 用模板自身去各截图里找"完全命中"的那张 —— 命中的就是正样本
            for p in shots:
                img = cv2.imread(str(p), cv2.IMREAD_COLOR)
                if img is None:
                    continue
                s = float(cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED).max())
                if s >= 0.95:
                    positive.add(p.resolve())
                    print(f"       （跳过正样本 {p.name}：它就是撞墙提示的截图）")
        except Exception:
            pass
    if shots:
        worst = 0.0
        worst_name = ""
        n_neg = 0
        for p in shots:
            if p.resolve() in positive:
                continue
            img = cv2.imread(str(p), cv2.IMREAD_COLOR)
            if img is None:
                continue
            n_neg += 1
            s = float(cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED).max())
            if s > worst:
                worst, worst_name = s, p.name
        check(worst < 0.82,
              f"新模板在 {n_neg} 张历史截图（已排除正样本）上都不误命中"
              f"（最高 {worst:.3f} @ {worst_name}）")
    else:
        print("       （无历史截图，跳过）")


# ---------------------------------------------------------------- 2. 撞墙暂停
class _FakeVision:
    """按模板名返回命中/不命中。"""

    def __init__(self, present):
        self.present = set(present)
        self.calls = []

    def find_template(self, name, threshold=None):
        self.calls.append(name)
        hit = name in self.present
        return _Res(hit, f"{name} {'命中' if hit else '未命中'}", (100, 100) if hit else None)

    def find_stable(self, name, threshold=None, frames=None):
        # 测试替身只管"命中/不命中"，多帧确认走一次即可（不重复消费序列）
        return self.find_template(name, threshold)

    def wait_template(self, name, timeout=8.0, threshold=None, interval=0.3,
                      confirm=None):
        return self.find_template(name, threshold)


class _SequenceVision:
    """按调用次数依次返回不同结果 —— 模拟「邮件一开始是空的，过会儿才到」。"""

    def __init__(self, script):
        """script: {模板名: [命中1, 命中2, ...]}，用完最后一个就一直用最后一个。"""
        self.script = {k: list(v) for k, v in script.items()}
        self.calls = []

    def find_template(self, name, threshold=None):
        self.calls.append(name)
        seq = self.script.get(name)
        if not seq:
            return _Res(False, f"{name} 未命中", None)
        idx = min(self.calls.count(name), len(seq) - 1)
        hit = bool(seq[idx])
        return _Res(hit, f"{name} {'命中' if hit else '未命中'}",
                    (100, 100) if hit else None)

    def find_stable(self, name, threshold=None, frames=None):
        # 同上：一次调用 = 一次"命中判定"，避免序列被多帧确认提前消耗
        return self.find_template(name, threshold)

    def wait_template(self, name, timeout=8.0, threshold=None, interval=0.3,
                      confirm=None):
        return self.find_template(name, threshold)


class _Res:
    def __init__(self, ok_, message="", pos=None):
        self.ok = ok_
        self.message = message
        self.pos = pos


def _make_redeemer(present):
    from app.core import Redeemer

    logs = []
    r = Redeemer(log=lambda t, lv="info": logs.append((lv, t)))
    r.vision = _FakeVision(present)
    r._save_result_shot = lambda tag="last_result": None
    r._close_redeem_dialog = lambda: None
    r._close_success_dialog = lambda: None
    r._ensure_redeem_dialog = lambda: True
    r._fill_code = lambda code: True
    r._tap_retry = lambda name, label, tries=3, gap=0.8: True
    r._sleep = lambda key: None
    return r, logs


def check_blocked_flow() -> None:
    section("2. 撞墙 → 暂停任务、剩余码保留在待兑换库")
    from app.core import Redeemer

    r, logs = _make_redeemer({"result_too_frequent"})
    hit = r._check_blocked()
    check(hit is True, "识别到撞墙红条")
    check(any("尝试次数过于频繁" in t for _, t in logs),
          "日志里写明了游戏提示原文")

    # 没撞墙时不应误判
    r2, logs2 = _make_redeemer({"result_used"})
    check(r2._check_blocked() is False, "没有撞墙红条时不误判")
    check(not any("限流" in t for _, t in logs2), "未撞墙时不打限流日志")

    # 模板缺失时不能把流程卡死
    from app.core import TPL_DIR
    tpl_path = Path(TPL_DIR) / "result_too_frequent.png"
    if tpl_path.exists():
        backup = tpl_path.read_bytes()
        try:
            tpl_path.unlink()
            r3, _ = _make_redeemer(set())
            check(r3._check_blocked() is False, "模板缺失时安全返回 False（不卡流程）")
        finally:
            tpl_path.write_bytes(backup)
    else:
        print("       （模板不存在，跳过缺模板检查）")

    # redeem_one 返回 blocked
    r4, logs4 = _make_redeemer({"result_too_frequent"})
    out = r4.redeem_one("TESTCODE01")
    check(out == "blocked", f"redeem_one 撞墙时返回 blocked（实际 {out}）")

    # 撞墙时不能把码标记为已用 —— 必须留在待兑换库
    from app.codes import codebook
    before_used = set(codebook.used_all())
    r5, _ = _make_redeemer({"result_too_frequent"})
    r5.redeem_one("BLOCKED_KEEPCODE")
    after_used = set(codebook.used_all())
    check("BLOCKED_KEEPCODE" not in after_used,
          "撞墙的码没有被标记为已用（仍在待兑换库）")
    check(before_used == after_used, "撞墙没有改动已用列表")


def check_run_pauses() -> None:
    section("3. 主循环：撞墙后停住，不再继续换码")
    from app import core
    from app import winctrl

    # 造 3 个待兑换码，第一个撞墙
    tmp = tempfile.mkdtemp(prefix="blocked_")
    orig_hotkey = winctrl.HotkeyManager
    try:
        import app.codes as codes_mod
        from app.codes import CodeBook

        cb = CodeBook(Path(tmp) / "codes.json", Path(tmp) / "used.json")
        for i in range(3):
            cb.add(f"BLK{i:05d}")

        orig_cb = core.codebook
        orig_dl = core.daily_limiter

        class _DL:
            def __init__(self):
                self.n = 0

            def count(self, day=None):
                return self.n

            def remaining(self, limit):
                return max(0, limit - self.n)

            def record_attempt(self, code, day=None):
                self.n += 1
                return self.n

        class _FakeHotkey:
            def __init__(self, *a, **k):
                pass

            def start(self):
                return False

            def stop(self):
                pass

        core.codebook = cb
        core.daily_limiter = _DL()
        winctrl.HotkeyManager = _FakeHotkey   # 测试环境注册全局热键会失败

        r, logs = _make_redeemer({"result_too_frequent"})
        r.vision.present = {"result_too_frequent"}
        r.open_redeem_panel = lambda: True
        r.claim_rewards = lambda: None
        # 0.4.0 起只有真后台一种模式：直接放行初始化（跳过真实窗口查找/提权）
        r._setup_background = lambda: True
        r._check_window_health = lambda: True
        blocked_cb = {"n": -1}
        r.on_blocked_reached = lambda n: blocked_cb.__setitem__("n", n)
        r._hotkey = None

        import app.config as cfg_mod
        old_limit = cfg_mod.config.get("redeem.daily_limit")
        cfg_mod.config.set("redeem.daily_limit", 0)   # 关掉额度上限，只测撞墙

        try:
            r.run(server="cn")
        finally:
            cfg_mod.config.set("redeem.daily_limit", old_limit)
            core.codebook = orig_cb
            core.daily_limiter = orig_dl
            winctrl.HotkeyManager = orig_hotkey

        check(blocked_cb["n"] == 3,
              f"撞墙后回调剩余码数 = 3（实际 {blocked_cb['n']}）")
        check(r.stats["success"] == 0 and r.stats["failed"] == 0
              and r.stats["skipped"] == 0,
              f"撞墙后没有产生任何兑换结果统计（{r.stats}）")
        check(sum(1 for _, t in logs if "正在兑换" in t) == 1,
              "只尝试了第一个码就停住了（没有继续换码）")
        check(any("保留在待兑换库" in t for _, t in logs),
              "日志里说明剩余码保留在待兑换库")
        check(not cb.used_all(), "没有任何码被标记为已用")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 4. 计数规则
def check_daily_rules() -> None:
    section("4. 每日次数：按尝试计数 + 持久化 + 不被清空日志重置")
    from app.daily import DailyLimiter

    tmp = tempfile.mkdtemp(prefix="daily2_")
    try:
        p = Path(tmp) / "daily_usage.json"
        d = DailyLimiter(p)
        d.record_attempt("A")
        d.record_attempt("B")
        check(d.count() == 2, "两次尝试 → count = 2")

        # 跨重启保留
        d2 = DailyLimiter(p)
        check(d2.count() == 2, f"跨重启保留（读回 {d2.count()}）")

        # 清空日志（reset_stats）不影响它
        from app.server import AppState
        st = AppState()
        st.reset_stats()
        check(d.count() == 2, "清空日志（reset_stats）不影响今日次数")

        # 跨日归零
        data = json.loads(p.read_text("utf-8"))
        data["2000-01-01"] = data.pop(d.today())
        p.write_text(json.dumps(data), encoding="utf-8")
        check(DailyLimiter(p).count() == 0, "换自然日自动归零")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 4b. 撞墙持久化
def check_blocked_persistence() -> None:
    section("4b. 撞墙状态持久化：重启后红条还在，直到次日 04:00")
    from app import blocked as blocked_mod

    tmp = tempfile.mkdtemp(prefix="blocked_state_")
    try:
        p = Path(tmp) / "blocked_state.json"
        b = blocked_mod.BlockedState(p)
        check(b.current() is None, "初始没有撞墙状态")

        st = b.mark_blocked(7)
        check(bool(st.get("reset_at")), f"写入恢复时刻（{st.get('reset_at')}）")

        # 跨进程读回（模拟重启软件）
        b2 = blocked_mod.BlockedState(p)
        got = b2.current()
        check(got is not None, "重启后仍能读回撞墙状态（红条不会消失）")
        check(got and got.get("remaining") == 7,
              f"剩余码数也持久化了（{got and got.get('remaining')}）")

        # 恢复时刻一定是 04:00
        reset = datetime.fromisoformat(got["reset_at"])
        check(reset.hour == 4 and reset.minute == 0,
              f"恢复时刻落在服务器 04:00 日切点（{reset}）")

        # 还没到 04:00 → 状态还在
        check(b2.current() is not None, "未到 04:00 时状态保持")

        # 手工把恢复时刻改到过去 → 自动解除并清文件
        data = json.loads(p.read_text(encoding="utf-8"))
        data["reset_at"] = "2020-01-01T04:00:00"
        p.write_text(json.dumps(data), encoding="utf-8")
        check(blocked_mod.BlockedState(p).current() is None,
              "过了 04:00 自动解除")
        check(not p.exists(), "解除后自动清掉状态文件")

        # next_reset_at 的边界：04:00 整点属于「下一天」
        from datetime import timedelta
        t = datetime(2026, 11, 19, 4, 0, 0)
        check(blocked_mod.next_reset_at(t) == datetime(2026, 11, 20, 4, 0, 0),
              "04:00 整点撞墙 → 恢复到次日 04:00")
        t2 = datetime(2026, 11, 19, 3, 59, 0)
        check(blocked_mod.next_reset_at(t2) == datetime(2026, 11, 19, 4, 0, 0),
              "03:59 撞墙 → 当天 04:00 就恢复")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 4c. 待兑换库 + 结果着色
def check_library_and_colors() -> None:
    section("4c. 待兑换库 + 已用记录按结果着色")
    from app.codes import CodeBook, RESULT_LABELS

    tmp = tempfile.mkdtemp(prefix="lib_")
    try:
        cp, up = Path(tmp) / "c.json", Path(tmp) / "u.json"
        # 旧格式兼容
        up.write_text(json.dumps(["OLD001"]), encoding="utf-8")
        cb = CodeBook(cp, up)
        check(cb.is_used("OLD001"), "旧格式（纯字符串）已用记录仍能被识别")
        check(cb.used_records()[0]["result"] == "success",
              "旧格式记录默认按「成功」处理")

        cb.replace(["AAA111", "BBB222", "CCC333", "DDD444"])
        check(len(cb.pending_all()) == 4, "刚导入时 4 个码都在待兑换库")

        cb.record("AAA111", "success")
        cb.record("BBB222", "used")
        cb.record("CCC333", "typeused")
        cb.record("DDD444", "invalid")
        check(len(cb.pending_all()) == 0, "处理过的码都从待兑换库移出")

        recs = {r["code"]: r for r in cb.used_records()}
        check(recs["BBB222"]["result"] == "used", "记录了「已使用」类型")
        check(recs["CCC333"]["result"] == "typeused", "记录了「同类奖励」类型")
        check(recs["DDD444"]["result"] == "invalid", "记录了「无效兑换码」类型")

        # ⚠️ 关键：出了结果的码必须**真的从码库移出**（2026-11-19 修正）
        #    以前 record() 只写已用记录、不删码库 → 界面上「0 个待兑换」
        #    但列表里列着一堆早就兑换成功的码，非常迷惑。
        lib_codes = {v["code"] for v in cb.library_view()}
        check(not (lib_codes & {"AAA111", "BBB222", "CCC333", "DDD444"}),
              "⚠️ 出结果的码不再出现在待兑换库里（真的移出了）")
        check(len(cb.library_view()) == 0, "全部处理完后待兑换库是空的")
        # 注意：测试开头预置过一条旧格式记录 OLD001，所以是 4+1=5 条
        check(len(cb.used_records()) == 5,
              "但已用记录里结果都还在（历史可查，含预置的旧格式记录）")

        # library_view 的状态标注：只可能出现「待兑换」和「已过期」
        cb.merge(["EEE555", "FFF666"], "cn", None)
        view = {v["code"]: v for v in cb.library_view()}
        check(view["EEE555"]["status"] == "pending", "没处理过的码标为 pending")
        check(view["EEE555"]["status_label"] == "待兑换", "状态有中文标签")
        check(set(v["status"] for v in view.values()) <= {"pending", "expired"},
              "待兑换库里只可能出现「待兑换 / 已过期」两种状态")

        # 5 种结果类型都有对应的颜色类
        check(set(RESULT_LABELS) == {"success", "used", "typeused", "expired", "invalid"},
              "定义了 5 种结果类型（对应 5 种颜色）")

        # 界面：图例 + 着色 class 都要在
        root = Path(__file__).resolve().parent.parent
        js = (root / "app" / "gui" / "app.js").read_text(encoding="utf-8")
        css = (root / "app" / "gui" / "app.css").read_text(encoding="utf-8")
        html = (root / "app" / "gui" / "index.html").read_text(encoding="utf-8")
        for cls in ("ut-success", "ut-used", "ut-typeused", "ut-expired", "ut-invalid"):
            check(cls in js and cls in css, f"结果着色 class {cls} 已接上")
        check("颜色对照" in html, "已用页有颜色图例说明")
        check("待兑换库" in html and "pendingList" in html, "界面有待兑换库面板")
        check("pendingCount" in js, "前端会渲染待兑换库数量")

        # ---- 撞墙后剩余码必须能活过「粘贴新码」这一关 ----
        # 用户硬性要求：撞墙后剩余的码保留在待兑换库。
        # 如果粘贴新码用 replace 把库整个冲掉，这些码就白留了。
        cb2 = CodeBook(Path(tmp) / "c2.json", Path(tmp) / "u2.json")
        cb2.merge(["KEEP1", "KEEP2", "KEEP3"], "cn", None)
        # 模拟撞墙：只有 1 个码出了结果，剩下 2 个没标记
        cb2.record("KEEP1", "success")
        check(len(cb2.pending_all()) == 2, "撞墙后剩 2 个码在待兑换库里")
        # 用户明天粘贴新码
        added = cb2.merge(["NEW01", "NEW02"], "cn", None)
        check(added == 2, "粘贴新码返回「新增 2 个」")
        pend = {c["code"] for c in cb2.pending_all()}
        check("KEEP2" in pend and "KEEP3" in pend,
              "⚠️ 撞墙后剩下的码在粘贴新码后**依然保留**（这是硬性要求）")
        check("NEW01" in pend and "NEW02" in pend, "新码也进来了")
        check(len(pend) == 4, "库里一共 4 个待兑换码")
        # 重复粘贴同一个码不能重复入库
        added2 = cb2.merge(["NEW01", "KEEP2"], "cn", None)
        check(added2 == 0, "重复粘贴的码不重复入库")
        check(len(cb2.pending_all()) == 4, "重复粘贴后数量不变")

        # 服务端「粘贴并开始」走的是 merge 而不是 replace
        srv = (root / "app" / "server.py").read_text(encoding="utf-8")
        check("codebook.merge(codes, server, expires_at)" in srv,
              "服务端粘贴新码走 merge()（保留原有码），不是 replace()")
        check("codebook.replace(codes" not in srv,
              "服务端不再用 replace() 整体冲掉码库")
        check("并入" in html, "界面提示改成「并入」而不是「整体替换」")

        # ---- 历史遗留清理：早期版本把已处理的码留在码库里 ----
        cb3 = CodeBook(Path(tmp) / "c3.json", Path(tmp) / "u3.json")
        cb3.merge(["OLD_A", "OLD_B"], "cn", None)
        cb3.record("OLD_A", "success")      # 记录了，但（模拟旧版）没从码库删
        cb3.codes.append({"code": "OLD_A", "server": "cn", "expires_at": None})
        cb3._save_codes()
        n = cb3.purge_processed()
        check(n == 1, f"清理历史遗留：移除了 {n} 个已处理的码")
        check("OLD_A" not in {c["code"] for c in cb3.library_view()},
              "清理后待兑换库里不再有已处理的码")
        check("OLD_B" in {c["code"] for c in cb3.library_view()},
              "清理时没误伤还没处理的码")

        # ---- 「立即兑换」不粘贴也能兑库里的码 ----
        # 用户 2026-11-19 报的 bug：库里明明有码，点「立即兑换」却弹
        # 「请先粘贴兑换码」。
        check('if (!codes.length) { toast("请先粘贴兑换码"); return; }' not in js,
              "前端不再因为输入框为空就拦下（库里还有码时应该能直接兑）")
        check("redeem-now" in js and "codes, expires_at" in js,
              "前端点「立即兑换」会请求 redeem-now 接口")
        check("pending_now" in srv and 'status", "pending"' in srv,
              "服务端会看库里真正待兑换的码（不粘贴也能开始）")
        check("请粘贴兑换码" in srv,
              "服务端在真的没码可兑时才提示「请粘贴兑换码」")
        check("redeemHintText" in js and "redeemHint" in html,
              "界面上有提示告诉用户「不用粘贴也能兑库里的码」")
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 4d. 邮件领奖
def check_mail_claim() -> None:
    """领奖流程（用户实测确认的规则，2026-11-19）：

      - 奖励邮件是**立刻就下发到邮箱**的，不存在「邮件还在路上」；
      - 每批兑换码跑完都要去邮箱看���眼；
      - 邮箱里有「全部领取」→ 点掉；
      - 邮箱里什么都没有（「暂无邮件」）→ **不点**，直接结束。

    早期版本有两个错：
      1) 找不到「全部领取」就放弃 → 奖励躺在邮箱里没人点；
      2) 只在「本次有兑换成功」时才去邮箱 → 上一批遗留的奖励永远领不到。
    """
    section("4d. 邮件领奖：有「全部领取」就点，空邮箱就不点")
    from app.core import Redeemer

    root = Path(__file__).resolve().parent.parent
    tpl_dir = root / "assets" / "templates"
    check((tpl_dir / "mail_empty.png").exists(), "mail_empty.png 模板已存在")

    import app.config as cfgmod

    def build(vision):
        logs = []
        r = Redeemer(log=lambda t, lv="info": logs.append((lv, t)))
        r.vision = vision
        r._save_result_shot = lambda tag="last_result": None
        r.input = type("I", (), {"press": lambda self, k: None,
                                "click": lambda self, x, y: None,
                                "click_relative": lambda self, x, y: None})()
        r._sleep = lambda key: None
        return r, logs

    def with_cfg(**kw):
        """临时改配置跑测试，结束后还原。"""
        olds = {k: cfgmod.config.get(k) for k in kw}
        for k, v in kw.items():
            cfgmod.config.set(k, v)

        def _run(fn):
            try:
                return fn()
            finally:
                for k, v in olds.items():
                    cfgmod.config.set(k, v)
        return _run

    # 场景 1：邮箱里有待领奖励（「全部领取」在）→ 点掉
    r, logs = build(_SequenceVision({
        "mail_entry": [True],
        "mail_empty": [False],
        "claim_all": [True],
    }))
    r._tap_safe = lambda name: True
    got = with_cfg(**{"redeem.claim_wait_timeout": 5,
                     "redeem.claim_settle_delay": 1})(lambda: r.claim_rewards())
    check(got is True, "邮箱里有「全部领取」→ 成功点击")
    check(any("已点击「全部领取」" in t for _, t in logs),
          "日志写明已点击「全部领取」")

    # 场景 2：邮箱是空的（「暂无邮件」）→ **不点**，直接结束
    r, logs = build(_SequenceVision({
        "mail_entry": [True],
        "mail_empty": [True],
        "claim_all": [False],
    }))
    tapped = []
    r._tap_safe = lambda name: (tapped.append(name), True)[1]
    got = with_cfg(**{"redeem.claim_wait_timeout": 5,
                     "redeem.claim_settle_delay": 1})(lambda: r.claim_rewards())
    check(got is False, "邮箱是空的 → 返回 False（不假装领到了）")
    check("claim_all" not in tapped,
          "邮箱是空的 → **没有**去点「全部领取」（这是用户明确要求的行为）")
    check(any("邮箱里什么都没有" in t for _, t in logs),
          "日志写明邮箱里什么都没有、无可点")

    # 场景 3：两个模板都没命中（页面没渲染出来）→ 超时放弃并存截图
    shots = []
    r, logs = build(_SequenceVision({
        "mail_entry": [True],
        "mail_empty": [False],
        "claim_all": [False],
    }))
    r._save_result_shot = lambda tag="last_result": shots.append(tag)
    r._tap_safe = lambda name: True
    got = with_cfg(**{"redeem.claim_wait_timeout": 1,
                     "redeem.claim_settle_delay": 1})(lambda: r.claim_rewards())
    check(got is False, "两个模板都没匹配上 → 到点放弃，不假装成功")
    check("mail_page" in shots, "放弃时存下 mails 页面截图便于事后核对")

    # 场景 4：**每批都去邮箱**，不只在有成功时去
    src = (root / "app" / "core.py").read_text(encoding="utf-8")
    check("if self.stats[\"success\"] > 0:" not in src,
          "不再受「本次是否有兑换成功」限制 —— 每批跑完都去邮箱看一眼")
    check("self.claim_rewards()" in src,
          "任务末尾无条件调用 claim_rewards()")
    check("self._claim_in_mail_page()" in src,
          "claim_rewards() 走新的 _claim_in_mail_page() 逻辑")
    check("_wait_and_claim" not in src,
          "旧的「等邮件到达」的 _wait_and_claim 已彻底移除")

    # 场景 5：模板在真实截图上的表现
    import cv2
    import os
    shots_dir = os.path.expanduser("~/.workbuddy/clipboard-images")
    mail_shot = os.path.join(shots_dir, "clipboard-2026-11-18T17-44-38-376Z-e21a6b7a.jpg")
    empty_shot = os.path.join(shots_dir, "clipboard-2026-11-18T17-44-38-377Z-4481ccf0.jpg")
    if os.path.exists(mail_shot) and os.path.exists(empty_shot):
        a = cv2.imread(mail_shot)
        b = cv2.imread(empty_shot)
        ca = cv2.imread(str(tpl_dir / "claim_all.png"))
        ce = cv2.imread(str(tpl_dir / "mail_empty.png"))
        if ca is not None and ce is not None:
            s_a = float(cv2.matchTemplate(a, ca, cv2.TM_CCOEFF_NORMED).max())
            s_b = float(cv2.matchTemplate(b, ca, cv2.TM_CCOEFF_NORMED).max())
            check(s_a >= 0.95, f"「全部领取」在有邮件的页面上满分命中（{s_a:.3f}）")
            check(s_b < 0.82, f"「全部领取」在空邮箱页不误命中（{s_b:.3f}）")
            e_a = float(cv2.matchTemplate(a, ce, cv2.TM_CCOEFF_NORMED).max())
            e_b = float(cv2.matchTemplate(b, ce, cv2.TM_CCOEFF_NORMED).max())
            check(e_b >= 0.95, f"「暂无邮件」在空邮箱页满分命中（{e_b:.3f}）")
            check(e_a < 0.82, f"「暂无邮件」在有邮件的页不误命中（{e_a:.3f}）")


# ---------------------------------------------------------------- 4e. 运行模式
def check_foreground_background() -> None:
    """运行模式自查（0.4.0 起**只有真后台一种模式**）。

    历史：0.3.x 之前有「前台/后台」两种模式，但实测用的是同一套流程代码
    （都走 PrintWindow 截图 + PostMessage 消息投递、都用剪贴板+粘贴图标填码），
    前台只是启动时把游戏切到前台、从不移动真实鼠标——0.4.0 起前台模式
    已**彻底删除**，只保留真后台一条路。要"看着跑"请用观察开关
    （window.foreground_when_running，只切窗口焦点，不影响流程）。

    ⚠️ 2026-11-19 修掉的 bug：前台模式下**找不到游戏窗口时只打个 WARN 就继续**，
       此时 screen.window_hwnd 是 None → 截图退化成整屏截图，
       而点击坐标按客户区算 → 坐标系不一致，会在桌面上乱点。
       现在统一为：找不到窗口直接终止，且 Input 没有任何真实鼠标退路。
    """
    section("4e. 运行模式（0.4.0 起仅真后台）")
    root = Path(__file__).resolve().parent.parent
    src = (root / "app" / "core.py").read_text(encoding="utf-8")

    # 1) 找不到窗口 → 必须终止，不能继续
    check("游戏窗口，任务终止" in src,
          "找不到游戏窗口时**终止任务**（不再继续乱点）")
    check("窗口未激活，仍将尝试继续" not in src,
          "旧的「仍将尝试继续」已移除")

    # 2) 前台模式已彻底删除（函数与配置键都不复存在）
    check("def activate_window" not in src,
          "前台模式入口 activate_window() 已删除")
    check("activate_before_start" not in src,
          "window.activate_before_start 配置键已删除")
    check("background_mode" not in src,
          "window.background_mode 配置键已删除（只有一种模式，无需开关）")

    # 3) 点击/按键一律走 PostMessage（不占真实鼠标键盘），且没有 pyautogui 退路
    check("winctrl.post_click(self._require_hwnd()" in src,
          "点击一律走 PostMessage 消息投递（不碰真实鼠标）")
    check("winctrl.post_key(self._require_hwnd()" in src,
          "按键一律走 PostMessage 消息投递")
    check("import pyautogui" not in src,
          "core.py 不再 import pyautogui（真实鼠标退路已彻底堵死）")
    check("def _require_hwnd" in src,
          "Input 在窗口未初始化时会直接抛错，绝不退回真实鼠标操作")

    # 4) 截图一律按游戏窗口截（坐标系统一致），窗口未初始化时拒绝截图
    check("self.screen.window_hwnd = win.hwnd" in src,
          "截图目标固定为游戏窗口（客户区坐标，和点击坐标一致）")
    check("拒绝整屏截图" in src,
          "窗口未初始化时拒绝整屏截图（避免坐标系错乱）")

    # 5) 窗口健康检查（每次操作前检查最小化，等还原再继续）
    check("def _check_window_health" in src,
          "有窗口健康检查（窗口最小化时暂停等待还原）")

    # 6) 权限不足 → 转成人话，不打堆栈
    wsrc = (root / "app" / "winctrl.py").read_text(encoding="utf-8")
    check("def _permission_error" in wsrc,
          "winctrl 有权限错误转换函数")
    check("raise _permission_error(e) from e" in wsrc,
          "PostMessage 失败会转成可读的错误")
    check("except PermissionError as e:" in src,
          "core 单独捕获权限错误（只显示提示，不打堆栈）")

    # 7) 滚动失败不能被静默吞掉
    check("except Exception:\n        pass" not in wsrc.split("def post_scroll")[1].split("def set_foreground")[0],
          "post_scroll 不再静默吞异常（以前滚不动会报不相干的错）")

    # 8) 观察开关：只切窗口焦点，流程不变
    check("foreground_when_running" in src,
          "有观察开关（window.foreground_when_running，看着跑用）")
    cfgsrc = (root / "app" / "config.py").read_text(encoding="utf-8")
    check('"foreground_when_running": False' in cfgsrc,
          "观察开关默认关闭（不打扰前台）")

    # 9) 流程代码不分叉（同一套 redeem_one）
    check("def redeem_one" in src and "def _fill_code" in src,
          "兑换流程是同一套代码（不按模式分叉）")


# ---------------------------------------------------------------- 5. 界面文案
def check_ui_text() -> None:
    section("5. 界面文案与模板清单")
    root = Path(__file__).resolve().parent.parent
    js = (root / "app" / "gui" / "app.js").read_text(encoding="utf-8")
    html = (root / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    css = (root / "app" / "gui" / "app.css").read_text(encoding="utf-8")

    check("（可选）" not in js and "(可选)" not in js,
          "模板清单里没有「（可选）」标注")
    check("⑥ 粘贴图标\"" in js or "⑥ 粘贴图标," in js or '"⑥ 粘贴图标"' in js,
          "粘贴图标仍列在流程模板里")
    check("result_too_frequent" in js, "模板清单里包含撞墙模板")
    check("blockBanner" in js and "blockBanner" in html,
          "界面有撞墙提示条（HTML + JS 都接上了）")
    check("s.blocked" in js, "JS 会根据后端状态显示提示条")
    check("只有兑换成功才计入" not in html,
          "界面不再说「只有兑换成功才计入」")
    check("经验值" in html, "界面写明了 15 是经验值、规则不确定")
    check("今日次数" in html, "统计框标签改为「今日次数」")
    # 统计框注释
    check("stat-legend" in html and "stat-legend" in css,
          "成功/失败/跳过三个统计框有注释说明")
    check("stat-tip" in html and "stat-tip" in css,
          "统计框有悬停小提示")
    for word in ("无效兑换码", "已兑换过同类奖励", "兑换成功"):
        check(word in html, f"统计注释里写明了「{word}」归到哪一类")
    # 撞墙提示常驻
    check("blocked_reset_at" in js, "前端会显示撞墙的恢复时刻")
    check("blocked_state" in (root / "app" / "server.py").read_text(encoding="utf-8"),
          "服务端接上了撞墙状态的持久化")


def main() -> int:
    print("\033[1m=== 撞墙处理 & 每日次数 自检 ===\033[0m")
    check_template()
    check_blocked_flow()
    check_run_pauses()
    check_daily_rules()
    check_blocked_persistence()
    check_library_and_colors()
    check_mail_claim()
    check_foreground_background()
    check_ui_text()
    print(f"\n\033[1m结果：{PASS} 通过 / {FAIL} 失败\033[0m")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
