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
            now = datetime.now()
            today = server_day(now)
            # 模拟「凌晨 2 点」：从现在往前推足够多的小时，保证落进
            # 凌晨时段（<04:00）。用 10 小时是安全的（12 点 → 02 点）。
            prev_day = server_day(now - timedelta(hours=10))
            d.record_attempt("NIGHT1", day=prev_day)
            d.record_attempt("NIGHT2", day=prev_day)
            if d.count(day=prev_day) != 2:
                bad(f"前一个服务器日应有 2 次记录，实际 {d.count(day=prev_day)}")
            else:
                ok("凌晨的尝试记在【前一个服务器日】名下")

            # 关键：跨过 04:00 之后，计数归零
            if now.hour >= 4:
                # 现在在 04:00 之后 → 10 小时前落在昨天那个服务器日
                if today == prev_day:
                    bad("04:00 之后，10 小时前应该属于前一个服务器日")
                else:
                    ok(f"04:00 之后：新服务器日 {today} ≠ 昨天的 {prev_day}")
                    if d.count(day=today) != 0:
                        bad(f"新服务器日的计数应为 0，实际 {d.count(day=today)}")
                    else:
                        ok("跨过 04:00 → 计数归零（这正是用户报的 bug）")
            else:
                # 现在在 04:00 之前 → 今天的服务器日还是「昨天」那个
                if today != prev_day:
                    bad("04:00 之前，今天和昨天的服务器日应该相同")
                else:
                    ok(f"04:00 之前：仍在同一个服务器日 {today}（凌晨时段）")
                    if d.count(day=today) != 2:
                        bad(f"同一服务器日计数应为 2，实际 {d.count(day=today)}")
                    else:
                        ok("凌晨时段没被提前清零（凌晨 2 点的计数还在）")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 4c. 识别与日志
def check_vision_and_log() -> None:
    """模板缓存 / 多帧确认 / app.log 轮转。

    这三项都是"跑久了才出问题"的稳定性改动，用假画面 + 临时目录实测，
    不依赖真实游戏窗口。
    """
    section("4c. 模板缓存 / 多帧确认 / 日志轮转")
    import app.core as core
    from app.logutil import RotatingLog

    # ---------- 模板缓存 ----------
    tmp = Path(tempfile.mkdtemp(prefix="tpl_"))
    old_dir = core.TPL_DIR
    try:
        core.TPL_DIR = tmp
        rng = np.random.default_rng(20261120)
        tpl = rng.integers(0, 255, (20, 30, 3), np.uint8)
        cv2.imwrite(str(tmp / "t.png"), tpl)
        a = core.Vision.load_template("t")
        b = core.Vision.load_template("t")
        if a is not None and a is b:
            ok("模板第二次读取命中内存缓存（识别循环不再每 0.3 秒读盘）")
        else:
            bad("模板缓存未生效（每次仍在读盘）")

        cv2.imwrite(str(tmp / "t.png"), rng.integers(0, 255, (20, 30, 3), np.uint8))
        os.utime(tmp / "t.png", (os.path.getmtime(tmp / "t.png") + 5,) * 2)
        c = core.Vision.load_template("t")
        if c is not None and c is not a:
            ok("模板文件被改动（重新裁剪）后自动重新加载，不用重启")
        else:
            bad("模板改动后缓存没失效（会一直用旧模板）")

        if core.Vision.load_template("__not_exist__") is None:
            ok("缺模板时返回 None（不会抛异常）")
        else:
            bad("缺模板应返回 None")

        # ---------- 多帧确认 ----------
        class _Frames:
            """按命中序列生成画面：命中就把模板贴到 (100,50)。"""
            def __init__(self, hits):
                self.hits = list(hits)
                self.n = 0

            def grab(self):
                i = min(self.n, len(self.hits) - 1)
                self.n += 1
                img = rng.integers(0, 255, (300, 400, 3), np.uint8)
                if self.hits[i]:
                    img[50:70, 100:130] = core.Vision.load_template("t")
                return img

        v = core.Vision(_Frames([True, True, True]))
        r = v.find_stable("t", frames=2)
        if r.ok and "连续" in r.message:
            ok("连续 2 帧命中才算确认（单帧不算数）")
        else:
            bad(f"多帧确认未生效：{r.message}")

        v = core.Vision(_Frames([True, False, False]))
        if not v.find_stable("t", frames=2).ok:
            ok("命中后丢帧 → 判定为未稳定（挡掉淡入瞬间的误匹配）")
        else:
            bad("命中后丢帧仍被判为确认")

        v = core.Vision(_Frames([True]))
        if v.find_stable("t", frames=1).ok:
            ok("frames=1 可关闭多帧确认（留退路）")
        else:
            bad("frames=1 关闭确认时不该失败")
    finally:
        core.TPL_DIR = old_dir
        shutil.rmtree(tmp, ignore_errors=True)

    # ---------- 配置 / 调用点 ----------
    from app.config import config
    try:
        n = int(config.get("redeem.confirm_frames", 0))
    except Exception:
        n = 0
    if n >= 2:
        ok(f"配置里有 confirm_frames（当前 {n}）")
    else:
        bad("配置缺少 redeem.confirm_frames")

    src = (ROOT / "app" / "core.py").read_text(encoding="utf-8")
    if "self.vision.find_stable(name)" in src:
        ok("点击前也用多帧确认定位（点错位置比多点一次危险）")
    else:
        bad("点击路径没有使用多帧确认")
    if "def load_template" in src and "cv2.imread" in src:
        ok("模板读取统一走 load_template（只有一处 imread）")
    else:
        bad("模板读取入口不对")

    # ---------- 日志轮转 ----------
    main_src = (ROOT / "main.py").read_text(encoding="utf-8")
    if "RotatingLog" in main_src and 'open(ROOT / "logs" / "app.log"' not in main_src:
        ok("main.py 用 RotatingLog 打开 app.log（不再纯追加）")
    else:
        bad("main.py 仍在直接 append 打开 app.log")

    d = Path(tempfile.mkdtemp(prefix="log_"))
    try:
        lg = RotatingLog(d / "app.log", max_bytes=2000, backups=2)
        for _ in range(200):
            lg.write("x" * 80 + "\n")
        lg.flush()
        lg.close()
        names = sorted(p.name for p in d.iterdir())
        if names == ["app.log", "app.log.1", "app.log.2"]:
            ok(f"日志轮转：{names}（保留 2 份历史）")
        else:
            bad(f"日志轮转文件名不对：{names}")
        over = [p.name for p in d.iterdir() if p.stat().st_size > 2000]
        if not over:
            ok("每份日志都不超过体积上限")
        else:
            bad(f"这些日志超过上限：{over}")
    finally:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- 4d. 工程健壮性
def check_engineering() -> None:
    """全局异常钩子 / SSE 推送 / 托盘菜单 / 检查更新（v0.6.0）。

    SSE 用真实 HTTP 连接验（起一个临时端口的服务，读两帧），其余为静态检查
    + 小函数实测 —— 这些是"平时看不出、出事时才救命"的改动。
    """
    section("4d. 工程健壮性（异常钩子 / SSE / 托盘 / 更新）")
    import threading
    import time
    import urllib.request
    from http.server import ThreadingHTTPServer

    main_src = (ROOT / "main.py").read_text(encoding="utf-8")
    srv_src = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
    js_src = (ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
    html_src = (ROOT / "app" / "gui" / "index.html").read_text(encoding="utf-8")

    # ---------- 全局异常钩子 ----------
    if "def _install_excepthooks" in main_src and "_install_excepthooks()" in main_src:
        ok("main.py 安装全局异常钩子")
    else:
        bad("main.py 没有安装全局异常钩子（pythonw 下异常会凭空消失）")
    if "threading.excepthook" in main_src:
        ok("子线程异常也接了钩子（threading.excepthook）")
    else:
        bad("子线程异常没接钩子")
    if "traceback.print_exception(exc_type, exc, tb, file=_log_fp)" in main_src:
        ok("异常堆栈写入 app.log（带时间戳）")
    else:
        bad("异常堆栈没有写入 app.log")

    # ---------- SSE 静态结构 ----------
    if '"/api/events"' in srv_src and "text/event-stream" in srv_src:
        ok("后端提供 /api/events（text/event-stream）")
    else:
        bad("后端缺少 /api/events 推送端点")
    if "Transfer-Encoding" in srv_src and "def _chunk" in srv_src:
        ok("长连接用 chunked 分片，边产生边发（不攒包）")
    else:
        bad("SSE 没有用 chunked 分片")
    if "select.select([self.connection]" in srv_src:
        ok("客户端断开后及时回收线程（peek 检测，不白占 1 小时）")
    else:
        bad("SSE 没有断连检测")
    if "new EventSource(" in js_src and "startEvents()" in js_src:
        ok("前端用 EventSource 接收推送")
    else:
        bad("前端没有接入 EventSource")
    if "startPolling()" in js_src and "stopPolling()" in js_src:
        ok("推送断了会自动退回 1 秒轮询（界面不会卡死）")
    else:
        bad("缺少轮询兜底")

    # ---------- 托盘 / 检查更新 ----------
    for label in ("打开日志目录", "检查更新"):
        if label in main_src:
            ok(f"托盘菜单含「{label}」")
        else:
            bad(f"托盘菜单缺「{label}」")
    if "def check_update" in srv_src and "/api/update/check" in srv_src:
        ok("检查更新：/api/update/check（界面按钮与托盘共用）")
    else:
        bad("缺少检查更新接口")

    from app.server import _ver_tuple, check_update
    if _ver_tuple("v0.6.0") > _ver_tuple("0.5.9") > _ver_tuple("0.5.0"):
        ok("版本比较正确（0.6.0 > 0.5.9 > 0.5.0）")
    else:
        bad("版本比较函数有误")
    u = check_update()
    need = {"ok", "current", "latest", "has_update", "url", "message"}
    if isinstance(u, dict) and need <= set(u):
        # 离线/仓库未发布时 ok=False 是正常结果，只要不抛异常、字段齐全
        ok(f"检查更新可安全降级（当前返回：{u['message']}）")
    else:
        bad("检查更新返回值缺字段")

    # ---------- 反馈入口 / 手动更新（v0.11.1） ----------
    if ('id="linkFeedback"' in html_src and "/issues/new" in html_src
            and "feedbackAction" not in js_src):
        ok("「提供反馈」直达 GitHub Issues 新建页（不再复制 QQ）")
    else:
        bad("反馈按钮没有正确接到 GitHub Issues")
    if "作者 QQ" in html_src and "作者 QQ" in js_src:
        ok("QQ 明确标注为作者联系方式")
    else:
        bad("QQ 缺少作者联系方式说明")
    if ('id="updateGuide"' in html_src and "如何手动更新" in html_src
            and 'id="linkLatestRelease"' in html_src
            and "latestLink.hidden = false" in js_src):
        ok("发现新版后显示官方下载按钮，并提供手动更新步骤")
    else:
        bad("手动更新指引或新版下载按钮缺失")
    if "window.open(r.url" not in js_src:
        ok("更新检查不依赖异步弹窗（避免被浏览器拦截）")
    else:
        bad("更新检查仍依赖可能被拦截的 window.open")

    # ---------- exe 专属回归（v0.11.1 修掉的三个坑） ----------
    wc_src = (ROOT / "app" / "winctrl.py").read_text(encoding="utf-8")
    fl_src = (ROOT / "app" / "floatlog.py").read_text(encoding="utf-8")
    core_src = (ROOT / "app" / "core.py").read_text(encoding="utf-8")
    if "def find_own_window" in wc_src and "find_own_window(APP_SUBTITLE)" in srv_src:
        ok("标题栏主题同步能定位到工具自身窗口（find_own_window）")
    else:
        bad("标题栏主题同步仍可能找不到自身窗口（/api/window/theme）")
    if ("from .paths import ROOT" in fl_src
            and 'ROOT / "data" / "floatlog_state.json"' in fl_src
            and 'ROOT / "logs" / "_floatlog_error.txt"' in fl_src
            and "os.path.abspath(__file__)" not in fl_src):
        ok("悬浮窗状态与错误日志写进可写根目录（不会落进 _internal）")
    else:
        bad("悬浮窗状态/错误日志仍按 __file__ 定位（exe 下会写进 _internal）")
    # 旧的提示只提 bat（发布包里根本没有这个文件）；现在允许提，但必须同时给出
    # exe 的说法，否则 exe 用户照着做会找不到文件。
    old_hints = ("请右键「启动工具.bat」", "重新双击「启动工具.bat」",
                 "请以管理员身份运行「启动工具.bat」")
    stale = []
    for f, s in (("app/core.py", core_src), ("app/server.py", srv_src),
                 ("app/winctrl.py", wc_src)):
        if any(h in s for h in old_hints):
            stale.append(f"{f}（仍是旧的只提 bat 措辞）")
        elif "启动工具.bat" in s and "exe" not in s.lower():
            stale.append(f"{f}（提了 bat 却没给 exe 的说法）")
    if not stale:
        ok("用户可见提示不再让 exe 用户去找发布包里没有的 bat")
    else:
        bad("bat 提示仍可能误导 exe 用户：" + "；".join(stale))
    # ---------- 本轮新增回归（2026-12-09 终检）----------
    # 1) 撞墙时当前码也算「剩余」：它没被标记已用，仍留在待兑换库，
    #    以前有人（含 AI 审查）误以为多报 1 而改成 -1，结果明天不会重试它。
    core_src2 = (ROOT / "app" / "core.py").read_text(encoding="utf-8")
    if "remaining = len(pending) - idx" in core_src2 and "- idx - 1" not in core_src2:
        ok("撞墙时当前码计入剩余（它未被标记已用，仍在待兑换库）")
    else:
        bad("撞墙剩余码数计算被改错（当前码必须计入剩余）")

    # 2) POST 必须校验同源，否则任意网页都能清空用户码库
    if "def _same_origin" in srv_src and "_same_origin()" in srv_src:
        ok("POST 有同源校验（防止跨站请求清空码库）")
    else:
        bad("POST 缺少同源校验，跨站网页可清空码库")

    # 3) 停止中不允许再次启动（否则双线程同时操作游戏窗口）
    if "def is_busy" in core_src2 and "is_busy()" in srv_src:
        ok("停止中禁止再次启动（避免双线程抢剪贴板/点弹窗）")
    else:
        bad("停止中仍可再次启动，会出现双线程同时操作游戏")

    # 4) 悬浮窗绘制必须走 BeginPaint/EndPaint，否则 CPU 空转
    fl_src = (ROOT / "app" / "floatlog.py").read_text(encoding="utf-8")
    if "BeginPaint" in fl_src and "EndPaint" in fl_src:
        ok("悬浮窗绘制走 BeginPaint/EndPaint（不会 CPU 空转）")
    else:
        bad("悬浮窗绘制未校验更新区域，开着就烧 CPU")

    # 5) 码库/账号写入必须原子，且读坏要留备份
    codes_src = (ROOT / "app" / "codes.py").read_text(encoding="utf-8")
    acc_src = (ROOT / "app" / "accounts.py").read_text(encoding="utf-8")
    if ("_atomic_write" in codes_src and "_backup_corrupt" in codes_src
            and "_backup_corrupt" in acc_src):
        ok("码库/账号写入原子且读坏留备份（不会一次崩溃丢光记录）")
    else:
        bad("码库/账号写入非原子或读坏不备份，可能丢光兑换记录")

    # 6) 日切点固定 UTC+8，不受本机时区影响
    daily_src = (ROOT / "app" / "daily.py").read_text(encoding="utf-8")
    if "SERVER_TZ" in daily_src and "def server_now" in daily_src:
        ok("服务器日切点固定 UTC+8（不受本机时区/改时间影响）")
    else:
        bad("日切点仍用本机时间，时区变化会导致额度算错")

    # 7) 配置写入有类型与范围校验（端口填 0 会让界面打不开）
    if "_sanitize_config" in srv_src and "ui.port" in srv_src:
        ok("配置写入有类型与范围校验（端口/阈值不会被写坏）")
    else:
        bad("配置写入缺少校验，端口填 0 会导致界面打不开")

    # 8) 成功弹窗不能盲点坐标（弹窗已消失时会点在游戏世界里）
    if "click_relative(1261, 677)" not in core_src2:
        ok("成功弹窗不再盲点坐标（改用 ESC 兜底）")
    else:
        bad("成功弹窗仍存在盲点坐标，可能误点游戏世界")

    # 9) 无结果模板时不能凭「弹窗关了」记成功
    if 'codebook.record(code, "success"' not in core_src2.split("if not available:")[1][:600]:
        ok("无结果模板时不误记成功（码保留在待兑换库）")
    else:
        bad("无结果模板时仍会把关闭弹窗误记为成功")

    # 10) 模板目录惰性求值（用户替换模板立即生效，不用重启）
    if "class _LazyDir" in core_src2 and "_LazyDir()" in core_src2:
        ok("模板目录惰性求值（替换模板立即生效）")
    else:
        bad("模板目录在 import 期冻结，替换模板必须重启才生效")

    if '"result_confirm"' in js_src:
        ok("模板引导页列出全部 19 张模板（含 result_confirm 兼容名）")
    else:
        bad("模板引导页漏列 result_confirm")

    # ---------- SSE 实测 ----------
    from app.server import APIHandler, state

    def next_event(resp, timeout=6):
        t0 = time.time()
        while time.time() - t0 < timeout:
            line = resp.readline()
            if not line:
                return None
            s = line.decode("utf-8", "replace").strip()
            if s.startswith("data:"):
                return json.loads(s[5:].strip())
        return None

    srv = None
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), APIHandler)
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        resp = urllib.request.urlopen(
            f"http://127.0.0.1:{port}/api/events?since=0", timeout=6)
        first = next_event(resp)
        if first and "state" in first and "last_id" in first:
            ok("SSE 首帧立刻到达（含 state / last_id）")
        else:
            bad("SSE 首帧异常")

        state.push_log("SSE 自检用日志", "info")
        second = next_event(resp)
        logs = (second or {}).get("logs") or []
        if logs and logs[0].get("text") == "SSE 自检用日志":
            ok("状态一变就推送（不用等下一次轮询）")
        else:
            bad("SSE 没有推送新增日志")
        resp.close()

        # 关掉客户端后线程应很快回收
        time.sleep(1.2)
        left = [t.name for t in threading.enumerate() if "process_request" in t.name]
        if not left:
            ok("客户端断开后服务端线程已回收")
        else:
            bad(f"SSE 线程未回收：{left}")
    except Exception as e:
        bad(f"SSE 实测失败：{e}")
    finally:
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass


# ---------------------------------------------------------------- 4e. 截图清理
def check_housekeeping() -> None:
    """结果截图只留最近 N 张（v0.6.1）。

    logs/ 里的 result_<兑换码>.png 是"事后核对"用的：一个码一张，
    撞墙 / 领奖 / 邮件页认不出来时另存，单张 0.7~1.2 MB。以前只增不减，
    跑几个月能攒到几百 MB。这里用临时目录实测清理逻辑，不碰真实 logs/。
    """
    section("4e. 结果截图自动清理")
    import time as _time
    import app.core as core
    from app.housekeeping import DEFAULT_KEEP, prune_shots

    tmp = Path(tempfile.mkdtemp(prefix="shots_"))
    try:
        # 1) 60 张只留 50：删掉最旧的 10 张（按修改时间，不是文件名）
        base = _time.time() - 6000
        names = []
        for i in range(60):
            p = tmp / f"result_CODE{i:03d}.png"
            p.write_bytes(b"x" * 16)
            ts = base + i * 10.0          # 编号越大越新
            os.utime(p, (ts, ts))
            names.append(p.name)
        removed = prune_shots(tmp, 50)
        left = {p.name for p in tmp.glob("*.png")}
        if removed == 10 and len(left) == 50:
            ok("60 张留 50 张：删掉最旧的 10 张")
        else:
            bad(f"清理数量不对：删了 {removed} 张、剩 {len(left)} 张（应为 10 / 50）")
        if names[0] not in left and names[9] not in left and names[-1] in left:
            ok("保留的确实是最新的一批（按修改时间，不按文件名）")
        else:
            bad("保留的不是最新的一批（可能按文件名排序了）")

        # 2) keep=0 表示不限制
        if prune_shots(tmp, 0) == 0 and len(list(tmp.glob("*.png"))) == 50:
            ok("keep=0 表示不清理（想全留着核对时用）")
        else:
            bad("keep=0 时不该删任何文件")

        # 3) 上限比现有张数大 → 一张都不删
        if prune_shots(tmp, 999) == 0:
            ok("上限大于现有张数时不删任何东西")
        else:
            bad("上限大于现有张数却删了文件")

        # 4) `_` 开头的临时截图不参与清理（_preview.png 之类）
        (tmp / "_preview.png").write_bytes(b"p")
        prune_shots(tmp, 3)
        if (tmp / "_preview.png").exists():
            ok("`_` 开头的临时截图不参与清理")
        else:
            bad("临时文件被误删（_preview.png 不该动）")

        # 5) 文件被占用时静默跳过，不抛异常（你正开着图看的情况）
        occ = tmp / "occ"
        occ.mkdir()
        (occ / "a.png").write_bytes(b"a")
        (occ / "b.png").write_bytes(b"b")
        (occ / "locked.png").write_bytes(b"l")
        old = _time.time() - 99999
        os.utime(occ / "locked.png", (old, old))   # 让它成为最旧的，第一个被尝试删
        fh = open(occ / "locked.png", "rb")
        try:
            prune_shots(occ, 1)
            ok("文件被占用时安静跳过（不抛异常、不影响兑换流程）")
        except Exception as e:
            bad(f"清理遇到被占用文件时抛异常了：{e}")
        finally:
            fh.close()

        # 6) 接线：兑换流程落盘后确实会调用清理，并且读的是配置项
        src = (ROOT / "app" / "core.py").read_text(encoding="utf-8")
        seg = src.split("def _save_result_shot", 1)[-1][:1200]
        if "prune_shots(d, keep)" in seg and "storage.keep_result_shots" in seg:
            ok("存完结果截图后会自动清理（读 storage.keep_result_shots）")
        else:
            bad("_save_result_shot 没有接上清理逻辑")

        # 7) 配置默认值 + 默认配置文件 + 设置页字段
        from app.config import config
        if int(config.get("storage.keep_result_shots", -1)) == DEFAULT_KEEP:
            ok(f"配置默认值 = {DEFAULT_KEEP} 张")
        else:
            bad(f"配置默认值不是 {DEFAULT_KEEP}")
        if "keep_result_shots" in (ROOT / "config.default.yaml").read_text(encoding="utf-8"):
            ok("config.default.yaml 里有该配置项（用户可自行修改）")
        else:
            bad("config.default.yaml 缺 keep_result_shots")
        if "storage.keep_result_shots" in (ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8"):
            ok("设置页有「结果截图最多保留」输入框")
        else:
            bad("设置页没加该字段")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 4f. 打包
def check_packaging() -> None:
    """打包成 exe 前的四个坑（v0.6.2）。

    这四个坑都是「源码跑得好好的，打成 exe 才炸」的类型：

    1. 死依赖：pyautogui / mss 在 0.4.0 后已无引用，留着只会让体积变大、
       还会连累 pyscreeze/pymsgbox/mouseinfo 一起被打进去（杀软误报常客）。
    2. 默认配置打包后找不到：`config.default.yaml` 在包内（只读），
       exe 同级没有 → 以前读不到 → 生成的 config.yaml 丢掉全部中文注释。
    3. 没有 UAC 提权声明：游戏是管理员权限，本程序普通权限会被 UIPI 拦掉
       截图和消息投递 → 表现成「找不到窗口 / 点了没反应」。
    4. 目录不可写没有提示：放在 Program Files 下时 config/logs/data 全写不进，
       而各处都是 `except OSError: pass`，用户完全猜不到原因。
    """
    section("4f. 打包前检查（死依赖 / 默认配置 / UAC / 目录可写）")

    # ---- 1) 死依赖：requirements 与代码都要干净 ----
    req_lines = [
        ln.strip() for ln in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    for dead in ("pyautogui", "mss"):
        if any(ln.lower().startswith(dead) for ln in req_lines):
            bad(f"requirements.txt 里还有死依赖 {dead}")
        else:
            ok(f"requirements.txt 已移除死依赖 {dead}")

    py_files = list((ROOT / "app").glob("*.py")) + [ROOT / "main.py"]
    for dead in ("pyautogui", "mss"):
        hits = [p.name for p in py_files
                if f"import {dead}" in p.read_text(encoding="utf-8")]
        if hits:
            bad(f"仍有代码 import {dead}：{hits}")
        else:
            ok(f"全项目没有 import {dead}（删掉不会影响运行）")

    # ---- 2) 打包配置 ----
    spec_path = ROOT / "build_exe.spec"
    if not spec_path.exists():
        bad("缺少 build_exe.spec（PyInstaller 配置）")
    else:
        spec = spec_path.read_text(encoding="utf-8")
        for token, label in [
            ("uac_admin=True", "UAC 提权声明（双击自动请求管理员）"),
            ("COLLECT(", "onedir 布局（启动快、不招杀软）"),
            ("config.default.yaml", "默认配置打进包内"),
            ('"app/gui"', "界面 html/css/js 打进包内"),
            ("assets/templates", "模板图打进包内"),
            ("upx=False", "未启用 UPX（避开误报重灾区）"),
            ("console=False", "不弹黑色控制台窗口"),
        ]:
            if token in spec:
                ok(f"build_exe.spec：{label}")
            else:
                bad(f"build_exe.spec 缺少：{label}")

    # ---- 3) 默认配置定位（源码 + 模拟打包） ----
    from app.paths import check_writable, default_config_path
    p = default_config_path()
    if p is not None and p.name == "config.default.yaml":
        ok(f"默认配置可定位：{p.name}")
    else:
        bad("default_config_path() 找不到 config.default.yaml")

    # 模拟「exe 同级没有、包内有」：这正是打包后第一次运行的真实处境
    import app.config as cfgmod
    tmp = Path(tempfile.mkdtemp())
    try:
        res = tmp / "_internal"
        res.mkdir()
        (res / "config.default.yaml").write_text(
            "redeem:\n  daily_limit: 7\n", encoding="utf-8")
        exe_dir = tmp / "dist"
        exe_dir.mkdir()
        orig = cfgmod.default_config_path
        cfgmod.default_config_path = lambda: res / "config.default.yaml"
        try:
            cfg = cfgmod.Config(path=exe_dir / "config.yaml")
        finally:
            cfgmod.default_config_path = orig
        got = cfg.get("redeem.daily_limit")
        if got == 7:
            ok("打包后能从包内读默认配置（daily_limit=7 生效）")
        else:
            bad(f"打包后没读到包内默认配置（daily_limit={got}，应为 7）")
        if cfg.get("redeem.confirm_frames") == 2:
            ok("包内配置缺失的键由内置 DEFAULTS 兜底")
        else:
            bad("内置 DEFAULTS 兜底失效")

        # 首次运行生成 config.yaml：必须带中文注释
        gen = exe_dir / "config.yaml"
        created = cfgmod.ensure_config_file(gen)
        text = gen.read_text(encoding="utf-8") if gen.exists() else ""
        if created and "#" in text:
            ok("首次运行自动生成 config.yaml（保留注释）")
        else:
            bad("首次运行没生成带注释的 config.yaml")
        if cfgmod.ensure_config_file(gen) is False:
            ok("已存在时不会覆盖用户配置")
        else:
            bad("重复调用会覆盖已有 config.yaml")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # ---- 4) 目录可写检测 ----
    if check_writable() == "":
        ok("项目目录可写（正常情况不打扰用户）")
    else:
        bad(f"项目目录竟然不可写：{check_writable()}")
    bogus = ROOT / "README.md" / "sub"   # 拿文件当目录用，必然失败
    if check_writable(bogus):
        ok("不可写目录能返回具体原因（不会静默失败）")
    else:
        bad("不可写目录没有被检测出来")

    # 日志文件写不进去时不能崩
    tmp = Path(tempfile.mkdtemp())
    try:
        from app.logutil import RotatingLog
        blocker = tmp / "blocked"
        blocker.write_text("x", encoding="utf-8")
        lg = RotatingLog(blocker / "app.log")
        if lg.ok is False and lg.write("hi\n") == 3:
            ok("日志目录不可写时降级为静默（不拖垮主流程）")
        else:
            bad("日志目录不可写时仍会抛异常")
        lg.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # ---- 5) 接线：main.py 真的调了检测 ----
    m = (ROOT / "main.py").read_text(encoding="utf-8")
    if "def _check_writable" in m and "_check_writable()" in m.split("def main()", 1)[-1]:
        ok("main() 启动时先检测目录可写，再继续")
    else:
        bad("main() 没有调用目录可写检测")
    if "MessageBoxW" in m:
        ok("目录不可写会弹原生提示框（pythonw 下唯一能告知用户的途径）")
    else:
        bad("目录不可写时没有提示框，用户只会看到双击没反应")


# ---------------------------------------------------------------- 4g. 悬浮窗设置
def check_floatlog_settings() -> None:
    """悬浮窗三项改动（v0.7.0）：滚轮下滚 bug、显隐开关、日志目录按钮。"""
    section("4g. 悬浮窗（滚轮方向 / 显隐开关 / 日志目录）")

    # ---- 1) 滚轮 delta：真实事件传无符号、PostMessage 传有符号，都要算对 ----
    from app.floatlog import FloatingLog
    cases = [
        (0x00780000, 120, "上滚 +120（有符号能装下）"),
        (0xFF880000, -120, "下滚 -120（pywin32 按无符号传：4287102976）"),
        (-7864320, -120, "下滚 -120（有符号传入，PostMessage 路径）"),
        (0xFFF10000 & 0xFFFFFFFF, -15, "高精度鼠标 -15（无符号传入）"),
        (0x00000000, 0, "纯按键、无滚动"),
    ]
    for raw, want, desc in cases:
        got = FloatingLog._wheel_delta(raw)
        if got == want:
            ok(f"滚轮 delta {desc} → {got}")
        else:
            bad(f"滚轮 delta {desc} → {got}（应为 {want}）")

    # 旧实现会在下滚时抛 OverflowError（HIWORD 入参是 C long）
    try:
        import win32api
        try:
            win32api.HIWORD(0xFF880000)
            overflow = False
        except OverflowError:
            overflow = True
        if overflow:
            ok("确认旧写法 win32api.HIWORD(0xFF880000) 会 OverflowError（bug 根因）")
        else:
            ok("本机 HIWORD 未溢出（新版 pywin32 已修），但位运算实现仍然安全")
    except Exception:
        ok("跳过 HIWORD 行为确认（pywin32 不可用）")

    src = (ROOT / "app" / "floatlog.py").read_text(encoding="utf-8")
    if "win32api.HIWORD(wparam)" not in src:
        ok("_on_mousewheel 不再用 win32api.HIWORD 解析 wparam")
    else:
        bad("_on_mousewheel 仍在用 HIWORD（下滚会静默失效）")

    # ---- 2) 两个自动行为开关（**没有总开关**，别再加回来） ----
    import app.config as cfgmod
    from app.config import DEFAULTS, config
    for key in ("ui.floatlog_auto_show", "ui.floatlog_auto_hide"):
        # 注意：校验的是**代码里的默认值**，不是运行中的值 ——
        # 用户完全可能自己在设置里把这个勾去掉了，那不是 bug。
        if DEFAULTS["ui"].get(key.split(".")[-1]) is True:
            ok(f"代码默认值 {key} = true")
        else:
            bad(f"代码默认值 {key} 不是 true")
        if isinstance(config.get(key), bool):
            ok(f"运行中的 {key} 已加载（当前 {config.get(key)}）")
        else:
            bad(f"运行中的 {key} 不是布尔值")
        if key.split(".")[-1] in (ROOT / "config.default.yaml").read_text(encoding="utf-8"):
            ok(f"config.default.yaml 有 {key.split('.')[-1]}")
        else:
            bad(f"config.default.yaml 缺 {key.split('.')[-1]}")
        if key in (ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8"):
            ok(f"设置页有 {key} 勾选框")
        else:
            bad(f"设置页没加 {key}")

    # 用户 2026-11-20 明确否掉了「允许使用悬浮日志窗」总开关：
    # 设置页只留两个自动行为开关，界面「▣ 悬浮窗」按钮就是手动开关本身。
    if "ui.floating_log" not in (ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8"):
        ok("设置页没有「总开关」（只有两个自动行为）")
    else:
        bad("设置页又出现了总开关 ui.floating_log")

    srv = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
    show_seg = srv.split("def _float_show", 1)[-1][:600]
    hide_seg = srv.split("def _float_hide", 1)[-1][:600]
    if "floating_log" not in show_seg:
        ok("自动弹出只看 floatlog_auto_show（不再受总开关拦截）")
    else:
        bad("_float_show 还在读 ui.floating_log")
    if "floatlog_auto_show" in show_seg:
        ok("任务开始时的自动弹出受 floatlog_auto_show 控制")
    else:
        bad("_float_show 没有读 floatlog_auto_show")
    if "floatlog_auto_hide" in hide_seg and "force" in hide_seg:
        ok("停止后自动隐藏受 floatlog_auto_hide 控制（手动隐藏 force 不受限）")
    else:
        bad("_float_hide 没有正确区分自动/手动")
    if "_float_hide(force=True)" in srv:
        ok("面板上「隐藏」按钮永远生效（不看配置）")
    else:
        bad("面板「隐藏」按钮会被配置挡住")

    # ---- 3) 日志目录按钮 ----
    if "/api/logs/open" in srv:
        ok("后端有 /api/logs/open 接口")
    else:
        bad("后端缺 /api/logs/open")
    js = (ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    if "btnOpenLogDir" in js and "btnOpenLogDir" in html:
        ok("「运行日志」卡片有「日志目录」按钮并接上了接口")
    else:
        bad("界面没有「日志目录」按钮")

    # 真调一次（把 os.startfile 换掉，避免测试时弹一堆资源管理器窗口）
    import app.server as srvmod
    called = {}
    orig = getattr(os, "startfile", None)
    try:
        os.startfile = lambda p: called.setdefault("path", p)  # type: ignore[attr-defined]
        good, msg = srvmod.open_logs_dir()
    finally:
        if orig is not None:
            os.startfile = orig  # type: ignore[attr-defined]
    if good and called.get("path", "").endswith("logs"):
        ok(f"open_logs_dir() 指向 logs 目录：{called.get('path')}")
    else:
        bad(f"open_logs_dir() 异常：{good} / {msg}")


    # ---- 4) 「清空显示」只清界面，绝不删文件 ----
    # 只截到下一个方法为止，否则会把 push_log 里的 self.logs.append 也算进来
    rs = srv.split("def reset_stats", 1)[-1].split("\n    def ", 1)[0]
    if "unlink" in rs or "rmtree" in rs or "remove(" in rs:
        bad("reset_stats 里出现删文件操作（「清空显示」绝不能删 logs）")
    else:
        ok("reset_stats 不碰任何文件（只清内存计数）")
    if "self.logs" not in rs:
        ok("reset_stats 不清后端日志缓冲（刷新页面还能看回历史）")
    else:
        bad("reset_stats 清了 self.logs，刷新后历史会丢")

    # 真调一次：logs 里的文件必须原封不动
    from app.server import state as _st
    marker = ROOT / "logs" / "_clear_test_marker.txt"
    try:
        marker.write_text("keep me", encoding="utf-8")
        before_logs = len(_st.logs)
        _st.push_log("清空显示自检用日志", "info")
        after_push = len(_st.logs)
        _st.reset_stats()
        if marker.exists():
            ok("「清空显示」后 logs 里的文件仍在（用户不必担心丢日志）")
        else:
            bad("「清空显示」把 logs 文件删掉了")
        if len(_st.logs) >= after_push and after_push == before_logs + 1:
            ok("「清空显示」不动后端日志缓冲（F5 可恢复历史）")
        else:
            bad("「清空显示」把后端日志缓冲也清了")
    finally:
        try:
            marker.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- 4h. 结果语义
def check_result_semantics() -> None:
    """「失败」的定义必须和界面文案一致（v0.7.3 修的统计口径 bug）。

    用户实测：游戏在前台时他动了鼠标 → 弹窗被关掉/按钮高亮 → 定位失败 →
    3 个码根本没提交，界面却显示「失败 3」。而界面文案写的是
    「失败 = 无效兑换码 / 已过期（码本身有问题）」——两者自相矛盾。

    现在的口径：
      failed  = 只有游戏明确判定「无效兑换码 / 已过期」
      error   = 技术性失败（弹窗没开 / 没填进去 / 确认没点到）→ 可重试、不消耗码
      unknown = 已提交但没认出结果 → 不算失败、码留在待兑换库
    """
    section("4h. 结果语义（失败 / 未完成 的口径）+ 干扰提示")

    def _code_only(text: str) -> str:
        """去掉三引号文档字符串，只留真正会被执行的代码。

        为什么要这样：说明里会引用旧写法（例如「以前这里直接 return "failed"」），
        直接 str 匹配会把**注释**当成代码，误报。
        """
        parts = text.split('"""')
        return "".join(parts[0::2])

    core = (ROOT / "app" / "core.py").read_text(encoding="utf-8")
    srv = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
    js = (ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "gui" / "index.html").read_text(encoding="utf-8")

    # 1) redeem_one 里三条技术失败路径返回 error，不再 return failed
    body = _code_only(core.split("def redeem_one", 1)[-1].split("\n    def ", 1)[0])
    n_err = body.count('return "error"')
    if n_err >= 3:
        ok(f"redeem_one 有 {n_err} 处技术失败返回 error（弹窗/填码/确认）")
    else:
        bad(f"redeem_one 只有 {n_err} 处 error（应 ≥3）")
    if 'return "failed"' not in body:
        ok("redeem_one 里没有任何 return failed（失败只由游戏判定）")
    else:
        bad("redeem_one 仍在直接 return failed（会把技术问题算成失败）")

    # 2) 结果模板表：failed 只对应 已过期 / 无效
    tpl_seg = core.split("RESULT_TEMPLATES", 1)[-1][:800]
    if '("result_expired",  "failed"' in tpl_seg and '("result_invalid",  "failed"' in tpl_seg:
        ok("结果模板里只有「已过期 / 无效」两种算 failed")
    else:
        bad("RESULT_TEMPLATES 的 failed 映射不对")
    if "unknown" in tpl_seg:
        bad("结果模板表里不该出现 unknown")

    # 3) 判结果超时返回 unknown（两处：有模板 / 无模板两条路）
    judge = _code_only(core.split("def _judge_result", 1)[-1][:4000])
    if judge.count('return "unknown"') >= 2:
        ok("结果超时（两条路径）都返回 unknown，不算失败")
    else:
        bad(f"_judge_result 超时返回不对（unknown 出现 {judge.count('return \"unknown\"')} 次）")

    # 4) 主循环：error 自动重试一次；error/unknown 不进四个统计框
    loop_seg = _code_only(core.split("for idx, item in enumerate(pending)")[-1][:4000])
    if 'if outcome == "error"' in loop_seg and loop_seg.count("redeem_one(code)") >= 2:
        ok("主循环对 error 自动重试一次（重开弹窗重新填码）")
    else:
        bad("主循环没有对 error 做重试")
    if 'if outcome in ("error", "unknown"):' in loop_seg and "self.abnormal += 1" in loop_seg:
        ok("error/unknown 单独计数，不进「失败」")
    else:
        bad("主循环没有把 error/unknown 单独处理")
    if 'outcome == "failed" and config.get("redeem.stop_on_failure"' in loop_seg:
        ok("「失败即停止」只对真正的 failed 生效")
    else:
        bad("「失败即停止」的判定条件被改坏了")

    # 5) 服务端：abnormal 计数 <-> pending 不动 + 对外暴露 + 接线
    if "def on_abnormal" in srv:
        seg = _code_only(srv.split("def on_abnormal", 1)[-1].split("\n    def ", 1)[0])
        if 'session["pending"]' not in seg:
            ok("on_abnormal 不动待兑换数（码确实还在库里）")
        else:
            bad("on_abnormal 改了 pending，会把没兑的码从待兑换里扣掉")
    else:
        bad("server 没有 on_abnormal")
    if '"abnormal": self.session.get("abnormal", 0)' in srv:
        ok("/api/state 暴露 abnormal（界面才能提示）")
    else:
        bad("状态接口没暴露 abnormal")
    if "on_abnormal=self.on_abnormal" in srv:
        ok("Redeemer 的回调已接线")
    else:
        bad("Redeemer 没有接上 on_abnormal 回调")

    # 6) 界面：单独一行小字提示，不与「失败」混用
    if 'id="abnormalHint"' in html and "abnormalHint" in js:
        ok("界面有独立的「未完成/没拿到结果」提示条")
    else:
        bad("界面没有未完成提示")
    if "abnormal-hint" in (ROOT / "app" / "gui" / "app.css").read_text(encoding="utf-8"):
        ok("提示条有独立样式（黄色，不与红色失败混淆）")
    else:
        bad("提示条缺样式")

    # 7) 功能实测：两次 on_abnormal → abnormal=2，pending 不变
    from app.server import state as _st
    with _st.lock:
        _st.session = {"success": 0, "failed": 0, "skipped": 0,
                       "pending": 5, "abnormal": 0}
    _st.on_abnormal("error")
    _st.on_abnormal("unknown")
    with _st.lock:
        snap = (dict(_st.session), _st.log_snapshot(0)["abnormal"])
    if snap[0]["abnormal"] == 2 and snap[0]["pending"] == 5 and snap[1] == 2:
        ok("实测：2 次未完成 → abnormal=2，待兑换仍是 5（没被扣掉）")
    else:
        bad(f"实测不符：{snap[0]}，接口 {snap[1]}")
    with _st.lock:
        _st.session = {"success": 0, "failed": 0, "skipped": 0,
                       "pending": 0, "abnormal": 0}


    # 8) 「别操作游戏」这条必须写在软件里（v0.7.4，用户实测后要求）
    if "notice-warn" in html and "运行期间请不要操作游戏窗口" in html:
        ok("兑换页顶部有「运行期间请不要操作游戏窗口」警示条")
    else:
        bad("兑换页缺少「别操作游戏」的警示条")
    if "别去动游戏" in html:
        ok("设置页的说明里也写了同一条（用户可能只看设置）")
    else:
        bad("设置页说明没写这条")
    if "notice-warn" in (ROOT / "app" / "gui" / "app.css").read_text(encoding="utf-8"):
        ok("警示条有独立黄色样式（和普通蓝/绿提示区分开）")
    else:
        bad("警示条缺样式")

    # 启动时如果游戏已经在前台，要主动提醒
    if "get_foreground_window" in core and "GetForegroundWindow" in (
            ROOT / "app" / "winctrl.py").read_text(encoding="utf-8"):
        ok("启动时检测游戏是否在前台，并据此提醒")
    else:
        bad("启动时没有检查游戏是否在前台")
    if "运行期间请**不要**在游戏里移动鼠标或点击" in core:
        ok("前台提醒的措辞明确（点出按钮高亮/弹窗被点掉/滚轮被吃）")
    else:
        bad("前台提醒缺失或措辞不清")

    # 任务终止时要给出人话原因，而不是只说"失败"
    if "最常见的原因是**运行期间你在游戏里操作了鼠标**" in core:
        ok("进入兑换界面失败时，日志直接指向「你在操作游戏」")
    else:
        bad("任务终止时没有给出可操作的原因")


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


def check_input_method() -> None:
    """兑换码输入方式自检（剪贴板 + 游戏自带粘贴图标）。"""
    import subprocess
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "verify_input.py")
    try:
        r = subprocess.run([sys.executable, script], capture_output=True,
                           text=True, timeout=120)
    except Exception as e:
        bad(f"输入方式自检无法运行：{e}")
        return
    if r.returncode == 0:
        tail = [x for x in (r.stdout or "").splitlines() if "通过" in x]
        ok("兑换码输入自检 " + (tail[-1].strip() if tail else ""))
    else:
        bad("兑换码输入自检未通过")
        for line in (r.stdout or "").splitlines():
            if "FAIL" in line:
                print("     " + line.strip())
        if r.stderr:
            for line in r.stderr.splitlines()[-5:]:
                print("     " + line.strip())


def check_blocked_flow() -> None:
    """合并执行「撞墙处理 & 每日次数」自检（独立脚本，见 tools/verify_blocked.py）。"""
    import subprocess
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "verify_blocked.py")
    try:
        r = subprocess.run([sys.executable, script], capture_output=True,
                           text=True, timeout=180)
    except Exception as e:
        bad(f"撞墙自检无法运行：{e}")
        return
    if r.returncode == 0:
        tail = [x for x in (r.stdout or "").splitlines() if "通过" in x]
        ok("撞墙处理自检 " + (tail[-1].strip() if tail else ""))
    else:
        bad("撞墙处理自检未通过")
        for line in (r.stdout or "").splitlines():
            if "✗" in line:
                print("     " + line.strip())
        if r.stderr:
            for line in r.stderr.splitlines()[-5:]:
                print("     " + line.strip())


def check_account_isolation() -> None:
    """多账号互不影响 + 「恢复默认」完整性。

    这几项是 0.10.6 修的一批 bug，之前 158 项自检全绿却没挡住，因为
    完全没测账号切换/清理/计数。这里全部用临时目录，不碰真实 data/。
    """
    section("账号隔离（多账号互不影响）")

    from app import codes as CM
    from app.codes import CodeBook

    tmp = Path(tempfile.mkdtemp(prefix="wuwa_acc_"))
    used = tmp / "used.json"
    old_dir = CM.CODES_DIR
    CM.CODES_DIR = tmp            # 让 codes_path_for() 落到临时目录

    def write_used(records) -> None:
        used.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")

    def write_codes(acc: str, codes_) -> Path:
        p = tmp / f"codes.{acc}.json"
        p.write_text(json.dumps(
            [{"code": c, "server": "cn", "expires_at": None} for c in codes_],
            ensure_ascii=False), encoding="utf-8")
        return p

    try:
        A, B = "acc_A", "acc_B"

        # 1) A 号兑过 X；B 号的待兑换库里有 X —— 启动清理不能删 B 的
        write_used([{"code": "X", "result": "success", "skippable": True, "account": A}])
        p_b = write_codes(B, ["X", "Y"])
        bk = CodeBook(codes_path=p_b, used_path=used, account=B)
        removed = bk.purge_processed(B)
        left = [c["code"] for c in bk.pending_all(account=B)]
        if removed == 0 and left == ["X", "Y"]:
            ok("启动清理不删别的账号的码（A 兑过 X，B 的 X 仍在）")
        else:
            bad(f"启动清理跨账号误删：removed={removed}, B 剩余={left}")

        # 2) 本账号自己已出结果的码仍要清掉（历史遗留修复没被削弱）
        write_used([{"code": "X", "result": "success", "skippable": True, "account": B}])
        bk2 = CodeBook(codes_path=p_b, used_path=used, account=B)
        removed2 = bk2.purge_processed(B)
        left2 = [c["code"] for c in bk2.pending_all(account=B)]
        if removed2 == 1 and left2 == ["Y"]:
            ok("本账号已处理的码仍会被清理（历史遗留修复有效）")
        else:
            bad(f"本账号清理失效：removed={removed2}, 剩余={left2}")

        # 3) 清空已用只清指定账号
        write_used([
            {"code": "P", "result": "success", "skippable": True, "account": A},
            {"code": "Q", "result": "success", "skippable": True, "account": B},
        ])
        bk3 = CodeBook(codes_path=write_codes(A, []), used_path=used, account=A)
        bk3.clear_used(A)
        remain = sorted((u["code"], u["account"]) for u in bk3.used)
        if remain == [("Q", B)]:
            ok("清空已用只清当前账号（B 的记录保留）")
        else:
            bad(f"清空已用跨账号：剩余={remain}")

        # 4) is_used / record 按账号判断
        bk4 = CodeBook(codes_path=write_codes("acc_C", []), used_path=used, account="acc_C")
        bk4.record("Z", "success", account=A)
        if bk4.is_used("Z", A) and not bk4.is_used("Z", B):
            ok("is_used 按账号判断（A 兑过 Z，B 仍要尝试）")
        else:
            bad("is_used 没有按账号隔离（A 兑过的码，B 也被判成已用）")

        # 5) 切账号后待兑换库跟着换
        write_codes(A, ["A1"])
        write_codes(B, ["B1"])
        bk5 = CodeBook(codes_path=None, used_path=used, account=A)
        bk5.switch_account(B)
        got_b = [c["code"] for c in bk5.all()]
        bk5.switch_account(A)
        got_a = [c["code"] for c in bk5.all()]
        if got_b == ["B1"] and got_a == ["A1"]:
            ok("切账号后码库独立切换（A 看不到 B 的残留）")
        else:
            bad(f"切账号码库没切换：B={got_b}, A={got_a}")

        # 6) 删账号连带清记录 + 码库文件
        write_used([
            {"code": "D1", "result": "success", "skippable": True, "account": B},
            {"code": "D2", "result": "success", "skippable": True, "account": A},
        ])
        p_del = write_codes(B, ["D3"])
        bk6 = CodeBook(codes_path=p_del, used_path=used, account=B)
        n_del = bk6.purge_account(B)
        if n_del == 1 and not p_del.exists() and \
                all(u.get("account") != B for u in bk6.used):
            ok("删账号连带清掉它的记录与码库文件")
        else:
            bad(f"删账号没清干净：removed={n_del}, 文件还在={p_del.exists()}")
    finally:
        CM.CODES_DIR = old_dir
        shutil.rmtree(tmp, ignore_errors=True)

    # 7) 每日次数按 (账号, 码) 去重
    from app.daily import DailyLimiter
    dtmp = Path(tempfile.mkdtemp(prefix="wuwa_daily_"))
    try:
        d = DailyLimiter(dtmp / "daily.json")
        d.record_attempt("SAME", account="acc_A")
        d.record_attempt("SAME", account="acc_B")
        if d.count() == 2:
            ok("同一公共码两个账号各兑一次 = 2 次尝试（不再少算）")
        else:
            bad(f"每日次数没按账号区分：count={d.count()}（应为 2）")
        d.record_attempt("SAME", account="acc_A")
        if d.count() == 2:
            ok("同一账号重复提交同一个码不重复计数")
        else:
            bad(f"同一账号重复计数了：count={d.count()}（应为 2）")
    finally:
        shutil.rmtree(dtmp, ignore_errors=True)

    # 8) 保存设置保留中文注释
    from app.config import Config
    ctmp = Path(tempfile.mkdtemp(prefix="wuwa_cfg_"))
    try:
        cfg = Config(ctmp / "config.yaml")
        cfg.set("redeem.daily_limit", 3)
        txt = (ctmp / "config.yaml").read_text(encoding="utf-8")
        if "daily_limit: 3" in txt and "#" in txt:
            ok("保存设置后 config.yaml 的中文注释仍在")
        else:
            bad("保存设置把 config.yaml 的注释冲掉了")
    finally:
        shutil.rmtree(ctmp, ignore_errors=True)

    # 9) 静态检查：恢复默认 / QQ 单一来源 / 静态目录穿越
    js = (ROOT / "app" / "gui" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "gui" / "index.html").read_text(encoding="utf-8")
    srv = (ROOT / "app" / "server.py").read_text(encoding="utf-8")

    if '$$("#settingsForm [data-key]")' in js:
        ok("恢复默认从表单 DOM 收集全部字段（复选框不再漏掉）")
    else:
        bad("恢复默认仍只取 SETTING_FIELDS（四个复选框会被漏掉）")
    if "2132661428" not in js and "2132661428" not in html:
        ok("QQ 号只在 app/version.py 一处定义")
    else:
        bad("QQ 号仍有写死副本（HTML/JS）")
    if "relative_to" in srv and ".." in srv:
        ok("/static/ 拦截路径穿越（只允许本目录 .png）")
    else:
        bad("/static/ 没有路径穿越防护")


def main() -> int:
    print("鸣潮自动兑换工具 · 回归自检")
    check_syntax()
    check_templates_exist()
    check_cross_match()
    check_button_match()
    check_daily()
    check_server_day()
    check_vision_and_log()
    check_engineering()
    check_housekeeping()
    check_packaging()
    check_floatlog_settings()
    check_result_semantics()
    check_input_method()
    check_floatlog_interact()
    check_blocked_flow()
    check_account_isolation()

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
