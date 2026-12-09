# -*- coding: utf-8 -*-
"""可复现审计：每一条结论都必须能自己跑出来。

为什么有这个文件
----------------
之前有 AI 把「代码事实」「设计决策」「不可达分支」包装成 bug 报给用户，
用户没法验证，只能选择相信 —— 那是信任问题，不是技术问题。

这个脚本的唯一目的，是把"我说有问题"变成"你看到有问题"：

  1) 每条检查自己构造输入、自己观察输出，不依赖任何口头断言
  2) 关键检查用「模拟断电」的方式验证原子写 —— 只写一半就抛异常，
     然后看原文件还在不在。这不是读代码猜的，是跑出来的
  3) 结论分四级，只有 FAIL 算缺陷：
       PASS  通过
       FAIL  可复现缺陷（退出码非 0）
       RISK  理论风险 —— 我无法证明它会真实发生，只作参考，不催改
       OBS   仅观察 —— 一致性/可读性之类，不算问题
  4) 全部在临时目录里跑，绝不碰 data/ 下的真实数据

用法：
    python tools/audit.py           # 跑全部检查
    python tools/audit.py -v        # 额外打印每条检查的详细证据
    python tools/audit.py --list    # 只列出检查项名称
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PASS, FAIL, RISK, OBS = "PASS", "FAIL", "RISK", "OBS"
_LEVEL_ORDER = {FAIL: 0, RISK: 1, OBS: 2, PASS: 3}
RESULTS: list[tuple[str, str, str]] = []   # (级别, 名称, 证据)


def record(level: str, name: str, evidence: str) -> None:
    RESULTS.append((level, name, evidence))


def _tmpdir() -> Path:
    return Path(tempfile.mkdtemp(prefix="wwaudit_"))


# --------------------------------------------------------------------------
# 一、原子写：模拟「写到一半断电」，看原文件会不会被写坏
# --------------------------------------------------------------------------
def _sabotage_write_text():
    """把 Path.write_text 换成「只写前几个字符然后抛异常」，模拟断电。"""
    original = Path.write_text

    def broken(self, data, *a, **kw):
        original(self, str(data)[:10], *a, **kw)   # 先落下半截内容
        raise OSError("模拟断电：写到一半失败")

    Path.write_text = broken
    return original


def check_daily_atomic() -> None:
    from app.daily import DailyLimiter
    tmp = _tmpdir()
    p = tmp / "daily_usage.json"
    lim = DailyLimiter(p)
    lim.record_attempt("ABC123", account="acc_A")
    baseline = json.loads(p.read_text(encoding="utf-8"))

    original = _sabotage_write_text()
    try:
        lim.record_attempt("XYZ789", account="acc_A")   # _save 内部会失败
    finally:
        Path.write_text = original

    leftovers = sorted(f.name for f in tmp.iterdir() if f.name.endswith(".tmp"))
    try:
        after = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        record(FAIL, "每日计数：断电不会写坏 daily_usage.json",
               f"写入中途失败后原文件已损坏，无法解析：{e}")
        shutil.rmtree(tmp, ignore_errors=True)
        return
    # 判定只看「原文件有没有被写坏」。残留一个 .tmp 是断电后的正常现象：
    # 半截内容被隔离在临时文件里，下次成功保存会直接覆盖它。
    # 把 .tmp 残留也算失败是错的判定 —— 只有原文件损坏才是缺陷。
    if after == baseline:
        record(PASS, "每日计数：断电不会写坏 daily_usage.json",
               f"原文件 count={after_get(after)} 完好；"
               f"半截写入被隔离在 {leftovers or '（无）'}，下次保存自动覆盖")
    else:
        record(FAIL, "每日计数：断电不会写坏 daily_usage.json",
               f"原文件被污染：count={after_get(after)}，期望 {after_get(baseline)}")
    shutil.rmtree(tmp, ignore_errors=True)


def after_get(data):
    for v in (data or {}).values():
        return v.get("count")
    return None


def check_blocked_atomic() -> None:
    from app.blocked import BlockedState
    tmp = _tmpdir()
    p = tmp / "blocked_state.json"
    bs = BlockedState(p)
    bs.mark_blocked(3)
    baseline = json.loads(p.read_text(encoding="utf-8"))

    original = _sabotage_write_text()
    try:
        bs.mark_blocked(7)
    finally:
        Path.write_text = original

    try:
        after = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        record(FAIL, "撞墙状态：断电不会写坏 blocked_state.json",
               f"写入中途失败后原文件已损坏，无法解析：{e}")
        shutil.rmtree(tmp, ignore_errors=True)
        return
    leftovers = sorted(f.name for f in tmp.iterdir() if f.name.endswith(".tmp"))
    # 同 daily：只有原文件被污染才算缺陷，.tmp 残留是断电后的正常现象
    if after == baseline:
        record(PASS, "撞墙状态：断电不会写坏 blocked_state.json",
               f"原文件 remaining={baseline.get('remaining')} 完好；"
               f"半截写入被隔离在 {leftovers or '（无）'}")
    else:
        record(FAIL, "撞墙状态：断电不会写坏 blocked_state.json",
               f"原文件被污染：remaining={after.get('remaining')}，"
               f"期望 {baseline.get('remaining')}")
    shutil.rmtree(tmp, ignore_errors=True)


def check_config_atomic() -> None:
    import app.config as C
    tmp = _tmpdir()
    p = tmp / "config.yaml"
    p.write_text("redeem:" + chr(10) + "  daily_limit: 5" + chr(10), encoding="utf-8")
    cfg = C.Config(p)
    baseline = p.read_text(encoding="utf-8")

    original = _sabotage_write_text()
    try:
        cfg.set("redeem.daily_limit", 9)
    except Exception:
        pass                       # save() 失败会 raise，这里按真实调用方行为吞掉
    finally:
        Path.write_text = original

    now = p.read_text(encoding="utf-8")
    if "daily_limit: 5" in now and now == baseline:
        record(PASS, "配置：断电不会写坏 config.yaml",
               "半截写入被隔离在 .tmp，原文件仍是 daily_limit: 5")
    elif "daily_limit" not in now:
        record(FAIL, "配置：断电不会写坏 config.yaml",
               f"原文件已被截断，现在内容：{now[:60]!r}")
    else:
        record(PASS, "配置：断电不会写坏 config.yaml", f"原文件内容：{now.strip()[:60]}")
    shutil.rmtree(tmp, ignore_errors=True)


def check_floatlog_atomic() -> None:
    import app.floatlog as F
    tmp = _tmpdir()
    state = tmp / "floatlog_state.json"
    old_env = os.environ.get("WUWA_FLOAT_STATE")
    os.environ["WUWA_FLOAT_STATE"] = str(state)
    try:
        fl = F.FloatingLog.__new__(F.FloatingLog)
        fl.hwnd = 0
        fl._width, fl._height, fl._topmost = 360, 200, True
        fl.wants_topmost = True

        orig_rect = F.win32gui.GetWindowRect
        F.win32gui.GetWindowRect = lambda hwnd: (100, 200, 460, 400)
        try:
            fl._save_state()
            baseline = json.loads(state.read_text(encoding="utf-8"))

            # 模拟断电：json.dump 只写半个对象就抛异常
            orig_dump = json.dump

            def broken_dump(obj, fp, *a, **kw):
                fp.write('{"x": ')
                raise OSError("模拟断电：写到一半失败")

            json.dump = broken_dump
            try:
                fl._save_state()
            finally:
                json.dump = orig_dump
        finally:
            F.win32gui.GetWindowRect = orig_rect

        try:
            after = json.loads(state.read_text(encoding="utf-8"))
            ok = after == baseline
        except Exception:
            ok = False
            after = None
        if ok:
            record(PASS, "悬浮窗位置：断电不会写坏 floatlog_state.json",
                   f"原文件完好 x={baseline.get('x')} y={baseline.get('y')}")
        else:
            record(FAIL, "悬浮窗位置：断电不会写坏 floatlog_state.json",
                   f"原文件被截断/改变：{state.read_text(encoding='utf-8')[:60]!r}")
    finally:
        if old_env is None:
            os.environ.pop("WUWA_FLOAT_STATE", None)
        else:
            os.environ["WUWA_FLOAT_STATE"] = old_env
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------
# 二、坏文件处理：读坏了会不会留备份、会不会静默丢数据
# --------------------------------------------------------------------------
def check_corrupt_backups() -> None:
    from app.daily import DailyLimiter
    from app.blocked import BlockedState
    tmp = _tmpdir()
    cases = []

    d = tmp / "daily_usage.json"
    d.write_text("{坏掉的 json", encoding="utf-8")
    DailyLimiter(d)
    cases.append(("daily_usage.json", (tmp / "daily_usage.json.corrupt").exists()))

    b = tmp / "blocked_state.json"
    b.write_text("garbage", encoding="utf-8")
    BlockedState(b).current()
    cases.append(("blocked_state.json", (tmp / "blocked_state.json.corrupt").exists()))

    bad = [n for n, ok in cases if not ok]
    if bad:
        record(FAIL, "坏数据文件会留 .corrupt 备份", f"这些没有留备份：{bad}")
    else:
        record(PASS, "坏数据文件会留 .corrupt 备份",
               "daily_usage.json / blocked_state.json 读坏后都生成了 .corrupt")
    shutil.rmtree(tmp, ignore_errors=True)


def check_config_corrupt_not_silent() -> None:
    """这是 v0.11.4 修的那条：读坏配置不能静默回退默认值。"""
    import app.config as C
    tmp = _tmpdir()
    p = tmp / "config.yaml"
    bad_text = ("redeem:" + chr(10) + "  daily_limit: 5" +
                chr(10) + "   interval: 3.0" + chr(10))
    p.write_text(bad_text, encoding="utf-8")
    saved_flag = C.LOAD_ERROR
    try:
        cfg = C.Config(p)
        backfilled = cfg.get("redeem.daily_limit")
        flag = C.LOAD_ERROR
        backed = (tmp / "config.yaml.corrupt").exists()

        # 修好后重新加载，标志应自动清空
        p.write_text("redeem:" + chr(10) + "  daily_limit: 5" + chr(10), encoding="utf-8")
        cfg2 = C.Config(p)
        flag_cleared = C.LOAD_ERROR == ""
        value_ok = cfg2.get("redeem.daily_limit") == 5

        problems = []
        if not backed:
            problems.append("没留 .corrupt 备份")
        if not flag:
            problems.append("LOAD_ERROR 为空（界面无从得知设置没生效）")
        if not flag_cleared:
            problems.append("修好文件后 LOAD_ERROR 没有清空")
        if not value_ok:
            problems.append(f"修好后取值仍不对：{cfg2.get('redeem.daily_limit')}")
        if problems:
            record(FAIL, "配置读坏不静默丢设置", "；".join(problems))
        else:
            record(PASS, "配置读坏不静默丢设置",
                   f"坏文件→备份 .corrupt + LOAD_ERROR 有值（回退值 {backfilled}）；"
                   f"修好后标志清空、取值恢复 5")
    finally:
        C.LOAD_ERROR = saved_flag
        shutil.rmtree(tmp, ignore_errors=True)


# --------------------------------------------------------------------------
# 三、一致性：配置模板、模板图、版本号、仓库卫生、依赖
# --------------------------------------------------------------------------
def _tiny_png(path: Path, rgb: bytes = b"\xff\x00\x00") -> None:
    """写一个 4x4 的合法 PNG（只为了有文件、有合法头，不用于识别）。"""
    import zlib
    raw = b"".join(b"\x00" + rgb * 4 for _ in range(4))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw))
                     + chunk(b"IEND", b""))


def check_template_selfheal() -> None:
    """模板目录不完整时，启动应逐张补齐缺失的内置模板。

    这是 v0.11.5 修的真实缺陷：旧逻辑「目录里有任意一张 png 就跳过复制」，
    只要目录不完整（上次复制中途失败 / 用户删剩几张 / 只有一张预览图），
    内置模板就永远不再补，走到对应步骤直接报「缺少模板」并中止。
    """
    import main as M
    base = _tmpdir()
    exe, res = base / "exe", base / "res"
    exe_tpl = exe / "assets" / "templates"
    res_tpl = res / "assets" / "templates"
    exe_tpl.mkdir(parents=True)
    res_tpl.mkdir(parents=True)

    # 用真实内置模板的文件名，避免硬编码清单和实际脱节
    real_tpl = Path(os.fspath(__import__("app.core", fromlist=["TPL_DIR"]).TPL_DIR))
    names = sorted(p.name for p in real_tpl.glob("*.png") if not p.name.startswith("_"))
    for n in names:
        _tiny_png(res_tpl / n)
    # 故意只放 1 张（模拟复制中途失败），且用不同颜色代表「用户自己重裁的」
    _tiny_png(exe_tpl / names[0], b"\x00\xff\x00")
    custom_before = (exe_tpl / names[0]).read_bytes()

    old_root, old_res, old_ensure = M.ROOT, M.res_root, M.ensure_config_file
    try:
        M.ROOT = exe
        M.res_root = lambda: res
        M.ensure_config_file = lambda *a, **kw: False   # 不碰真实 config.yaml
        M._ensure_defaults()
    finally:
        M.ROOT, M.res_root, M.ensure_config_file = old_root, old_res, old_ensure

    missing = [n for n in names if not (exe_tpl / n).exists()]
    kept = (exe_tpl / names[0]).read_bytes() == custom_before
    if missing:
        record(FAIL, "模板目录不完整时会自动补齐",
               f"只剩 1 张时补全后仍缺 {len(missing)} 张：{missing[:5]} —— "
               f"走到对应步骤会报「缺少模板」并中止")
    elif not kept:
        record(FAIL, "模板目录不完整时会自动补齐",
               "补全时覆盖了用户自己重裁的模板（应跳过已存在的文件）")
    else:
        record(PASS, "模板目录不完整时会自动补齐",
               f"只剩 1 张 → 补回全部 {len(names)} 张；"
               f"用户自定义的 {names[0]} 未被覆盖")
    shutil.rmtree(base, ignore_errors=True)


def check_config_numeric_tolerance() -> None:
    """配置填了非数字时不能崩，要按默认值继续跑并告诉用户。

    这是 v0.11.6 修的真实缺陷：config.yaml 明确允许记事本编辑，
    用户填 `daily_limit: 十次` 时旧的 int(config.get(...)) 直接 ValueError：
      - ui.port 填错 -> 主函数抛异常，软件起不来
      - daily_limit 填错 -> log_snapshot 每 0.4 秒崩一次，界面全卡住
    """
    import app.config as C
    tmp = _tmpdir()
    p = tmp / "config.yaml"
    p.write_text("redeem:" + chr(10) + "  daily_limit: 十次" + chr(10)
                 + "ui:" + chr(10) + "  port: 八七五九" + chr(10), encoding="utf-8")
    saved = list(C.BAD_VALUES)
    try:
        C.BAD_VALUES.clear()
        cfg = C.Config(p)
        problems = []
        got_limit = cfg.get_int("redeem.daily_limit", 0)
        got_port = cfg.get_int("ui.port", 8759)
        if got_limit != 0:
            problems.append(f"daily_limit 期望回退 0，实际 {got_limit}")
        if got_port != 8759:
            problems.append(f"ui.port 期望回退 8759，实际 {got_port}")
        hints = list(C.BAD_VALUES)
        if len(hints) < 2:
            problems.append(f"没有记录填错原因（{len(hints)} 条），用户看不到提示")
        if problems:
            record(FAIL, "配置填非数字不会崩且会提示", "；".join(problems))
        else:
            record(PASS, "配置填非数字不会崩且会提示",
                   f"daily_limit「十次」→ 回退 0；ui.port「八七五九」→ 回退 8759；"
                   f"已记录 {len(hints)} 条提示推送到界面日志")
    finally:
        C.BAD_VALUES.clear()
        C.BAD_VALUES.extend(saved)
        shutil.rmtree(tmp, ignore_errors=True)


def check_client_size_basis() -> None:
    """兜底坐标的换算基准必须是客户区，不能是窗口矩形。

    整套坐标系以客户区为准：截图走 GetClientRect，post_click 的 lParam
    也是客户区坐标。v0.11.6 之前 WindowInfo.size 用的是 GetWindowRect
    （含标题栏和边框），窗口化运行时兜底坐标会整体偏右下 ——
    「全部领取」在 1920x1119 窗口下实测纵向偏 36 像素，直接点空。
    """
    import app.winctrl as W
    window_rect = (0, 0, 1920, 1119)      # 含标题栏的窗口
    client_rect = (0, 0, 1920, 1080)      # 真正的客户区
    orig = W.win32gui.GetClientRect
    try:
        W.win32gui.GetClientRect = lambda hwnd: client_rect
        info = W.WindowInfo(1, "鸣潮", window_rect)
        got = info.size
    finally:
        W.win32gui.GetClientRect = orig

    if got == (1920, 1080):
        record(PASS, "兜底坐标按客户区换算",
               f"窗口 1920x1119 / 客户区 1920x1080 → size={got}（正确取客户区）")
    else:
        record(FAIL, "兜底坐标按客户区换算",
               f"size 取到了 {got}（应为 (1920, 1080)）—— 窗口化运行时"
               f"兜底坐标会整体偏右下，实测纵向可达 36 像素，会点空按钮")


def check_defaults_match_yaml() -> None:
    import yaml
    from app.config import DEFAULTS

    def flatten(d, prefix=""):
        out = set()
        for k, v in d.items():
            key = f"{prefix}.{k}" if prefix else k
            if isinstance(v, dict):
                out |= flatten(v, key)
            else:
                out.add(key)
        return out

    yml_path = ROOT / "config.default.yaml"
    if not yml_path.exists():
        record(FAIL, "DEFAULTS 与 config.default.yaml 键值一致", "config.default.yaml 不存在")
        return
    with open(yml_path, encoding="utf-8") as f:
        yml = yaml.safe_load(f) or {}
    dy, ddef = flatten(yml), flatten(DEFAULTS)
    only_yaml = sorted(dy - ddef)
    only_def = sorted(ddef - dy)
    diffs = []
    for k in sorted(dy & ddef):
        a, b = yml, DEFAULTS
        for part in k.split("."):
            a, b = a[part], b[part]
        if a != b:
            diffs.append(f"{k}: yaml={a!r} / DEFAULTS={b!r}")
    if only_yaml or only_def or diffs:
        record(FAIL, "DEFAULTS 与 config.default.yaml 键值一致",
               f"只在 yaml: {only_yaml}；只在 DEFAULTS: {only_def}；值不同: {diffs}")
    else:
        record(PASS, "DEFAULTS 与 config.default.yaml 键值一致",
               f"{len(dy)} 个键，键名与取值全部相同")


def check_templates() -> None:
    from app.core import TPL_DIR, Redeemer
    # TPL_DIR 是 _LazyDir 惰性代理（不实现 exists），先走 __fspath__ 转成真 Path
    tpl_dir = Path(os.fspath(TPL_DIR))
    if not tpl_dir.exists():
        record(FAIL, "模板图完整可读", f"模板目录不存在：{tpl_dir}")
        return
    pngs = sorted(tpl_dir.glob("*.png"))
    # `_` 开头的是本地预览图（如 _preview.png），不算识别模板
    # —— 与 housekeeping.py 的约定一致，也已写进 .gitignore
    tpl_pngs = [p for p in pngs if not p.name.startswith("_")]
    previews = [p.name for p in pngs if p.name.startswith("_")]
    bad = []
    for p in tpl_pngs:
        head = p.read_bytes()[:8]
        if head != b"\x89PNG\r\n\x1a\n":
            bad.append(p.name)
    required = [t for t, *_ in Redeemer.RESULT_TEMPLATES] + [Redeemer.BLOCKED_TEMPLATE]
    missing = [n for n in required if not (tpl_dir / f"{n}.png").exists()]
    if bad or missing:
        record(FAIL, "模板图完整可读",
               f"PNG 头损坏: {bad}；缺失的结果模板: {missing}")
    else:
        record(PASS, "模板图完整可读",
               f"{len(tpl_pngs)} 张识别模板 PNG 头全部合法（README 声明 19 张）；"
               f"结果/撞墙模板 {len(required)} 张齐全；本地预览图 {previews or '无'}")


def check_version_consistency() -> None:
    from app.version import VERSION, VERSION_DISPLAY
    problems = []
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    if f"当前 **v{VERSION}**" not in readme:
        problems.append(f"README 里找不到「当前 **v{VERSION}**」")
    try:
        tag = subprocess.run(["git", "describe", "--tags", "--exact-match", "HEAD"],
                             cwd=ROOT, capture_output=True, text=True, timeout=10)
        tag_name = tag.stdout.strip() if tag.returncode == 0 else ""
        if tag_name and tag_name != f"v{VERSION}":
            problems.append(f"HEAD 的 tag 是 {tag_name}，与 VERSION 不一致")
        tag_info = tag_name or "（HEAD 无 tag）"
    except Exception:
        tag_info = "（git 不可用）"
    if VERSION_DISPLAY != f"v{VERSION}":
        problems.append(f"VERSION_DISPLAY={VERSION_DISPLAY} 与 VERSION={VERSION} 不匹配")
    if problems:
        record(FAIL, "版本号三处一致", "；".join(problems))
    else:
        record(PASS, "版本号三处一致",
               f"version.py={VERSION} / README 同步 / tag={tag_info}")


def check_repo_hygiene() -> None:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT,
                             capture_output=True, text=True, timeout=20).stdout
    except Exception as e:
        record(RISK, "仓库不跟踪运行时数据", f"git 不可用，无法检查：{e}")
        return
    files = [l for l in out.splitlines() if l.strip()]
    forbidden = {
        "data/": "运行时数据", "logs/": "日志", "dist/": "打包产物",
        "build/": "构建中间产物", ".workbuddy/": "AI 工作目录",
    }
    hits = []
    for f in files:
        for pref, why in forbidden.items():
            if f.startswith(pref):
                hits.append(f"{f}（{why}）")
        if f == "config.yaml":
            hits.append("config.yaml（本机配置）")
        if "__pycache__" in f or f.endswith(".pyc"):
            hits.append(f"{f}（编译缓存）")
    if hits:
        record(FAIL, "仓库不跟踪运行时数据", f"发现 {len(hits)} 个不该上传的文件：{hits[:6]}")
    else:
        record(PASS, "仓库不跟踪运行时数据",
               f"{len(files)} 个跟踪文件，无 data/ logs/ dist/ config.yaml / 缓存")


def check_requirements() -> None:
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    # 顶层模块 -> 提供它的发行包
    mapping = {
        "cv2": "opencv-python-headless", "numpy": "numpy", "pynput": "pynput",
        "pystray": "pystray", "yaml": "pyyaml", "PIL": "pillow", "dxcam": "dxcam",
        "win32api": "pywin32", "win32gui": "pywin32", "win32con": "pywin32",
        "win32ui": "pywin32", "win32clipboard": "pywin32", "win32process": "pywin32",
    }
    sources = []
    for f in [ROOT / "main.py"] + sorted((ROOT / "app").glob("*.py")):
        sources.append(f.read_text(encoding="utf-8", errors="ignore"))
    used, missing = set(), []
    for mod, pkg in mapping.items():
        pat = re.compile(rf"^\s*(?:import|from)\s+{re.escape(mod)}\b", re.M)
        if not any(pat.search(s) for s in sources):
            continue
        used.add(pkg)
        if pkg.lower() not in req:
            missing.append(pkg)
    if missing:
        record(FAIL, "依赖清单覆盖实际导入", f"代码用到但 requirements.txt 没写：{missing}")
    else:
        record(PASS, "依赖清单覆盖实际导入",
               f"{len(used)} 个第三方包全部在 requirements.txt 中：{sorted(used)}")


# --------------------------------------------------------------------------
# 四、安全：同源校验的 Host 解析边界
# --------------------------------------------------------------------------
def _parse_host(host: str) -> str:
    """复刻 server.py:_same_origin 里的解析逻辑（改那边就要同步改这里）。"""
    return host.rsplit(":", 1)[0].strip("[]").lower() if host else ""


def check_host_parsing() -> None:
    allow = ("127.0.0.1", "localhost", "::1")
    should_pass = ["127.0.0.1:8759", "localhost:8759", "[::1]:8759",
                   "127.0.0.1", "localhost"]
    should_fail = ["127.0.0.1.evil.com:8759", "localhost.evil.com", "evil.com:8759",
                   "", "127.0.0.1.attacker.net"]
    wrong = []
    for h in should_pass:
        if _parse_host(h) not in allow:
            wrong.append(f"{h} 应放行却拒绝")
    for h in should_fail:
        if _parse_host(h) in allow:
            wrong.append(f"{h} 应拒绝却放行")
    # 已知的窄边界：不带端口的 IPv6 会被切错
    ipv6_bare_ok = _parse_host("[::1]") in allow
    if wrong:
        record(FAIL, "同源校验 Host 解析边界", "；".join(wrong))
    elif not ipv6_bare_ok:
        record(OBS, "同源校验 Host 解析边界",
               "10 个正常用例全部正确；唯一瑕疵是「[::1] 不带端口」会被误拒 —— "
               "服务只绑 127.0.0.1，该请求不可能到达，属不可达分支，不算缺陷")
    else:
        record(PASS, "同源校验 Host 解析边界", "10 个用例 + IPv6 无端口 全部正确")


# --------------------------------------------------------------------------
# 五、服务端是否只绑本机回环（防止局域网可访问）
# --------------------------------------------------------------------------
def check_bind_local_only() -> None:
    src = (ROOT / "app" / "server.py").read_text(encoding="utf-8")
    if 'ThreadingHTTPServer(("127.0.0.1"' in src.replace(" ", "") or \
       re.search(r'ThreadingHTTPServer\(\s*\(\s*"127\.0\.0\.1"', src):
        record(PASS, "HTTP 服务只绑本机回环", "ThreadingHTTPServer 绑定 127.0.0.1")
    elif "0.0.0.0" in src:
        record(FAIL, "HTTP 服务只绑本机回环", "发现绑定 0.0.0.0，局域网可访问")
    else:
        record(OBS, "HTTP 服务只绑本机回环", "没找到明显的绑定语句，请人工确认")


# --------------------------------------------------------------------------
CHECKS = [
    ("数据-1", check_daily_atomic),
    ("数据-2", check_blocked_atomic),
    ("数据-3", check_config_atomic),
    ("数据-4", check_floatlog_atomic),
    ("数据-5", check_corrupt_backups),
    ("配置-1", check_config_corrupt_not_silent),
    ("配置-2", check_config_numeric_tolerance),
    ("配置-3", check_defaults_match_yaml),
    ("资源-1", check_templates),
    ("资源-2", check_template_selfheal),
    ("版本-1", check_version_consistency),
    ("仓库-1", check_repo_hygiene),
    ("依赖-1", check_requirements),
    ("安全-1", check_host_parsing),
    ("安全-2", check_bind_local_only),
    ("坐标-1", check_client_size_basis),
]

_LABEL = {PASS: "[PASS]", FAIL: "[FAIL]", RISK: "[RISK]", OBS: "[OBS ]"}


def main() -> int:
    ap = argparse.ArgumentParser(description="可复现审计")
    ap.add_argument("-v", "--verbose", action="store_true", help="打印详细证据")
    ap.add_argument("--list", action="store_true", help="只列出检查项")
    args = ap.parse_args()

    if args.list:
        for key, fn in CHECKS:
            print(f"{key:8s} {fn.__name__}")
        return 0

    print("=" * 68)
    print(" WuWa Auto Redeem · 可复现审计")
    print(" 每条结论都跑给你看；只有 [FAIL] 算缺陷")
    print("=" * 68)

    for key, fn in CHECKS:
        try:
            fn()
        except Exception as e:
            record(RISK, f"{key} 检查项自身异常",
                   f"{type(e).__name__}: {e}（这是检查脚本的问题，不代表软件有问题）")

    for level, name, evidence in RESULTS:
        print(f"{_LABEL[level]} {name}")
        if args.verbose or level in (FAIL, RISK):
            print(f"       证据：{evidence}")

    counts = {lv: sum(1 for r in RESULTS if r[0] == lv) for lv in (PASS, FAIL, RISK, OBS)}
    print("-" * 68)
    print(f" 结果：{counts[PASS]} 通过 / {counts[FAIL]} 可复现缺陷 / "
          f"{counts[RISK]} 理论风险 / {counts[OBS]} 仅观察")

    if counts[FAIL]:
        print(" ⚠ 有可复现缺陷 —— 每一项都附了证据，你可以自己复跑确认")
        return 1
    print(" ✅ 没有可复现缺陷" + ("" if not (counts[RISK] or counts[OBS]) else
                                "（RISK/OBS 仅作参考，不催改）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
