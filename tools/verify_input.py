# -*- coding: utf-8 -*-
"""兑换码输入方式自检（**剪贴板 + 游戏自带粘贴图标**）。

对应用户实测截图明确指定的流程：
    看到兑换码弹窗 → **直接点输入框右端的剪贴板小图标** →
    点「确认」→ 判断兑换码的使用后状态。

明确不做的事（用户原话「不要用逐字符投递，何必这么麻烦」）：
    · 不点输入框本身，也不点「请输入兑换码」那行占位文字；
    · 不用 WM_CHAR 一个一个字符敲；
    · 不用 Ctrl+A 清空（物理 Ctrl 没按下时游戏会当成字母 A，
      兑换码前面凭空多一个 "a"，实测踩过）。

所以这里验这些事：
  A. 剪贴板能写进去、也能原样读回来；
  B. winctrl 里**不再有**逐字符投递 / 退格清空这两个函数；
  C. _fill_code 的行为：写剪贴板 → 点粘贴图标 → 校验占位文字消失；
     粘贴不生效 / 剪贴板写失败 → 明确报错退出，**绝不退回逐字符**；
  D. 框里残留旧码时，先关弹窗重开，绝不把新码接在旧码后面。
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core import Redeemer, StepResult  # noqa: E402
from app import winctrl  # noqa: E402

PASS = 0
FAIL = 0

# 粘贴图标在模板匹配中的落点（FakeVision 固定返回这个位置）
PASTE_POS = (100, 200)


def check(desc: str, ok: bool, extra: str = "") -> bool:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [OK] {desc}")
    else:
        FAIL += 1
        print(f"  [FAIL] {desc}" + (f"  {extra}" if extra else ""))
    return ok


# ---------------------------------------------------------------- 桩件
class FakeVision:
    """模拟模板匹配 + 界面状态变化。

    「兑换码」入口在游戏主界面一直可见，所以默认就常驻。
    """

    # 各关键元素的模拟落点（互不相同，便于断言"点到了哪一个"）
    POS = {
        "paste_button": (100, 200),
        "cancel_button": (50, 300),
        "redeem_button": (80, 120),
        "confirm": (150, 300),
    }

    def __init__(self, present):
        self.present = set(present) | {"redeem_button"}

    def find_template(self, name, threshold=None):
        ok = name in self.present
        return StepResult(ok, f"找到 {name}" if ok else f"未匹配 {name}",
                          self.POS.get(name, (10, 10)) if ok else None)

    def find_stable(self, name, threshold=None, frames=None):
        # 测试替身：多帧确认压缩成一次判定
        return self.find_template(name, threshold)

    def wait_template(self, name, timeout=8.0, threshold=None, interval=0.3,
                      confirm=None):
        return self.find_template(name, threshold)


class FakeInput:
    """模拟输入动作，并记录每一步，便于断言。

    关键：点击要产生**界面状态变化**，否则测不出"关弹窗重开"这类分支：
      · 点「取消」→ 兑换码弹窗关闭（cancel_button / input_box 都没了）
      · 点「兑换码」入口 → 弹窗重新打开（cancel_button / input_box 回来）
      · 点「粘贴」图标 → 游戏把剪贴板内容粘进框里（占位文字消失）
    """

    def __init__(self, vision, paste_ok=True, clip_ok=True):
        self.vision = vision
        self.paste_ok = paste_ok
        self.clip_ok = clip_ok
        self.background = False   # 前台模式（后台模式会先做窗口健康检查）
        self.reopen_gives_empty = True   # 重开弹窗后输入框是不是空的
        self.calls = []

    def _which(self, x, y):
        for name, pos in FakeVision.POS.items():
            if pos == (x, y):
                return name
        return ""

    def _react(self, name):
        v = self.vision
        if name == "paste_button":
            if self.paste_ok:
                v.present.discard("input_box")
        elif name == "cancel_button":
            v.present.discard("cancel_button")
            v.present.discard("input_box")
        elif name == "redeem_button":
            v.present.add("cancel_button")
            if self.reopen_gives_empty:
                v.present.add("input_box")

    def click(self, x, y):
        self.calls.append(("click", x, y))
        self._react(self._which(x, y))

    def click_relative(self, rx, ry):
        self.calls.append(("click_relative", rx, ry))
        if (rx, ry) == Redeemer.FALLBACK["paste_button"]:
            if self.paste_ok:
                self.vision.present.discard("input_box")

    def set_clipboard(self, text):
        self.calls.append(("set_clipboard", text))
        return self.clip_ok

    def hotkey(self, *keys):
        self.calls.append(("hotkey",) + tuple(keys))

    def press(self, key):
        self.calls.append(("press", key))

    def scroll(self, amount, x=None, y=None):
        self.calls.append(("scroll", amount))


def make_redeemer(present, paste_ok=True, clip_ok=True):
    logs = []
    r = Redeemer(log=lambda m, lv="info": logs.append((lv, m)))
    vis = FakeVision(present)
    inp = FakeInput(vis, paste_ok=paste_ok, clip_ok=clip_ok)
    r.vision = vis
    r.input = inp
    return r, vis, inp, logs


CODE = "BXSZGHTFW7Q4"


# ---------------------------------------------------------------- 各组检查
def test_clipboard() -> None:
    print("\n[1] 系统剪贴板读写")
    original = winctrl.get_clipboard_text()
    ok = winctrl.set_clipboard_text(CODE)
    check("写入剪贴板成功", ok)
    check(f"读回来的内容与兑换码一致（{winctrl.get_clipboard_text()!r}）",
          winctrl.get_clipboard_text() == CODE)
    # 还原用户原来的剪贴板
    if original:
        winctrl.set_clipboard_text(original)


def test_no_char_by_char_api() -> None:
    print("\n[2] 逐字符投递 / 退格清空已从底层删除")
    check("winctrl 里没有 post_text（逐字符投递）",
          not hasattr(winctrl, "post_text"))
    check("winctrl 里没有 post_clear_field（退格清空）",
          not hasattr(winctrl, "post_clear_field"))
    check("winctrl 里还留着 post_key（单个按键，ESC 等要用）",
          hasattr(winctrl, "post_key"))
    check("winctrl 里还留着 set_clipboard_text（粘贴图标要靠它）",
          hasattr(winctrl, "set_clipboard_text"))


def test_fill_code_paste_ok() -> None:
    print("\n[3] 正常路径：写剪贴板 → 点粘贴图标 → 占位文字消失")
    r, vis, inp, logs = make_redeemer(
        {"cancel_button", "input_box", "paste_button"}, paste_ok=True)
    ok = r._fill_code(CODE)
    check("_fill_code 返回成功", ok)
    names = [c[0] for c in inp.calls]
    check("有写剪贴板这一步", "set_clipboard" in names)
    check("写了正确的兑换码",
          any(c[0] == "set_clipboard" and c[1] == CODE for c in inp.calls))
    check("点了粘贴图标（模板命中，用模板坐标）",
          any(c[0] == "click" and (c[1], c[2]) == FakeVision.POS["paste_button"]
              for c in inp.calls))
    check("全程没有逐字符输入", "type_text" not in names)
    check("全程没有退格清空", "clear_field" not in names)
    check("全程没有发任何组合键", "hotkey" not in names)
    # 只点一次、且点的是粘贴图标 —— 不能点输入框本身
    clicks = [c for c in inp.calls if c[0] == "click"]
    check(f"只点击了一次（实际 {len(clicks)} 次）", len(clicks) == 1)


def test_fill_code_paste_fallback() -> None:
    print("\n[3b] 粘贴图标模板没匹配上 → 用固定坐标兜底（弹窗确认开着才点）")
    r, vis, inp, logs = make_redeemer({"cancel_button", "input_box"}, paste_ok=True)
    ok = r._fill_code(CODE)
    check("_fill_code 返回成功", ok)
    check("用了固定坐标点粘贴图标",
          any(c[0] == "click_relative"
              and (c[1], c[2]) == Redeemer.FALLBACK["paste_button"]
              for c in inp.calls))
    check("全程没有逐字符输入", "type_text" not in [c[0] for c in inp.calls])


def test_fill_code_paste_fail() -> None:
    print("\n[4] 粘贴图标没生效 → 明确报错退出，不退回逐字符")
    r, vis, inp, logs = make_redeemer({"cancel_button", "input_box"}, paste_ok=False)
    ok = r._fill_code(CODE)
    check("_fill_code 返回失败", ok is False)
    names = [c[0] for c in inp.calls]
    check("没有逐字符输入（绝不退回逐字符投递）", "type_text" not in names)
    check("没有退格清空", "clear_field" not in names)
    check("日志里说明了粘贴没生效",
          any("粘贴没生效" in m for _, m in logs))


def test_fill_code_clip_fail() -> None:
    print("\n[5] 剪贴板写不进去 → 报错退出，不去点粘贴图标")
    r, vis, inp, logs = make_redeemer({"cancel_button", "input_box"}, clip_ok=False)
    ok = r._fill_code(CODE)
    check("_fill_code 返回失败", ok is False)
    names = [c[0] for c in inp.calls]
    check("没有逐字符输入", "type_text" not in names)
    check("剪贴板写失败时不该再去点粘贴图标",
          not any(c[0] in ("click", "click_relative") for c in inp.calls))
    check("日志里说明了剪贴板失败",
          any("剪贴板" in m for _, m in logs))


def test_residue_guard() -> None:
    print("\n[6] 框里残留旧码 → 关弹窗重开；重开后仍不空 → 放弃")
    # 只有「取消」可见 = 弹窗开着；没有「input_box」= 占位文字不见了 = 框里有字
    r, vis, inp, logs = make_redeemer({"cancel_button"}, paste_ok=True)
    ok = r._fill_code(CODE)
    check("_fill_code 返回成功（关掉重开后粘贴生效）", ok is True)
    check("先点「取消」关掉了旧弹窗",
          any(c[0] == "click" and (c[1], c[2]) == FakeVision.POS["cancel_button"]
              for c in inp.calls))
    check("再点「兑换码」入口重开了弹窗",
          any(c[0] == "click" and (c[1], c[2]) == FakeVision.POS["redeem_button"]
              for c in inp.calls))
    check("没有逐字符输入", "type_text" not in [c[0] for c in inp.calls])

    # 再来一次：重开后**依然**不是空的 → 放弃，不把新码接在旧码后面
    r2, vis2, inp2, logs2 = make_redeemer({"cancel_button"}, paste_ok=True)
    inp2.reopen_gives_empty = False      # 重开后框里还是旧码
    ok2 = r2._fill_code(CODE)
    check("重开后仍不是空的 → 返回失败", ok2 is False)
    check("日志里说明了放弃原因",
          any("放弃本次输入" in m for _, m in logs2))
    check("没有逐字符输入", "type_text" not in [c[0] for c in inp2.calls])


def test_no_char_api_in_source() -> None:
    print("\n[7] 源码里不再有逐字符投递 / 退格清空")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    core_src = open(os.path.join(root, "app", "core.py"), encoding="utf-8").read()
    check("core.py 里没有 type_text", "type_text" not in core_src)
    check("core.py 里没有 clear_field", "clear_field" not in core_src)
    check("core.py 里没有 _focus_input_box（不点输入框本身）",
          "_focus_input_box" not in core_src)
    check("core.py 里用了剪贴板（set_clipboard）", "set_clipboard" in core_src)
    check("core.py 里用了粘贴图标模板（paste_button）",
          "paste_button" in core_src)
    # 注意区分两种组合键：
    #   self.input.hotkey(...) / self.hotkey(...)  → 走窗口消息投递，游戏不认 Ctrl
    #   pg.hotkey(...)                            → 真实键盘（物理 Ctrl 真的按下），有效，保留
    check("core.py 里没有用消息投递发 Ctrl 组合键",
          'input.hotkey("ctrl"' not in core_src
          and 'input.hotkey(\'ctrl\'' not in core_src
          and 'self.hotkey("ctrl"' not in core_src
          and 'self.hotkey(\'ctrl\'' not in core_src)


def test_gui_switch_removed() -> None:
    print("\n[8] 界面上的勾选项已删除")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    js = open(os.path.join(root, "app", "gui", "app.js"), encoding="utf-8").read()
    check("设置页不再有「使用剪贴板粘贴兑换码」", "使用剪贴板粘贴兑换码" not in js)
    check("设置页不再有 redeem.use_clipboard", "redeem.use_clipboard" not in js)


def test_dialog_detection() -> None:
    print("\n[9] 「弹窗是否还开着」改用「取消」按钮判定")
    r, vis, inp, logs = make_redeemer({"cancel_button"})
    check("只匹配到「取消」→ 判定弹窗还开着", r._dialog_open() is True)
    r2, vis2, inp2, logs2 = make_redeemer({"input_box"})
    check("只有占位文字、没有「取消」→ 判定弹窗已关", r2._dialog_open() is False)


def test_ensure_dialog() -> None:
    print("\n[10] 弹窗被关掉后能重新打开（批量兑换的关键）")
    r, vis, inp, logs = make_redeemer({"cancel_button"})
    check("弹窗还开着时直接放行", r._ensure_redeem_dialog() is True)
    check("弹窗开着时不做多余点击",
          not any(c[0].startswith("click") for c in inp.calls))

    r2, vis2, inp2, logs2 = make_redeemer({"redeem_button", "input_box"})
    check("弹窗关着时重新点开并成功", r2._ensure_redeem_dialog() is True)
    check("点了「兑换码」入口",
          any(c[0] == "click" for c in inp2.calls))


def main() -> int:
    print("=" * 58)
    print("兑换码输入方式自检（剪贴板 + 游戏自带粘贴图标）")
    print("=" * 58)
    test_clipboard()
    test_no_char_by_char_api()
    test_fill_code_paste_ok()
    test_fill_code_paste_fallback()
    test_fill_code_paste_fail()
    test_fill_code_clip_fail()
    test_residue_guard()
    test_no_char_api_in_source()
    test_gui_switch_removed()
    test_dialog_detection()
    test_ensure_dialog()
    print("\n" + "=" * 58)
    print(f"结果：{PASS} 项通过，{FAIL} 项失败")
    print("=" * 58)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
