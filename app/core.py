# -*- coding: utf-8 -*-
"""核心引擎：截图、模板匹配、键鼠模拟、兑换流程状态机。

设计参考 March7thAssistant / BetterGI：
  - 把界面关键按钮/界面本身做成模板图片，存到 assets/templates/；
  - 用 OpenCV 模板匹配在屏幕上定位，找到即点击；
  - 缺模板时降级到 config 里的固定坐标（相对 1920x1080），方便先跑通。
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from .config import config
from .codes import codebook
from .daily import daily_limiter

from .paths import ROOT  # 打包成 exe 后也能定位到数据目录
from .paths import templates_dir
TPL_DIR = templates_dir()
RECISION_BASE = (1920.0, 1080.0)  # 模板/坐标基准分辨率


class LogLevel:
    INFO = "info"
    OK = "ok"
    WARN = "warn"
    ERROR = "error"


LogFn = Callable[[str, str], None]


class State(str, Enum):
    IDLE = "idle"
    RUNNING = "running"
    STOPPING = "stopping"


@dataclass
class StepResult:
    ok: bool
    message: str = ""
    pos: Optional[Tuple[int, int]] = None


# ---------------------------------------------------------------- 截图
class Screen:
    def __init__(self):
        self._lock = threading.RLock()
        self._mss = None
        self.window_hwnd: Optional[int] = None  # 后台模式：窗口句柄；None=全屏截图
        self.offset: Tuple[int, int] = (0, 0)   # 窗口截图相对屏幕左上角的偏移
        try:
            import mss
            self._mss = mss.mss()
        except Exception:
            self._mss = None

    def size(self) -> Tuple[int, int]:
        try:
            import pyautogui
            return pyautogui.size()
        except Exception:
            return (1920, 1080)

    def grab(self) -> np.ndarray:
        """返回 BGR 截图。后台模式用 PrintWindow 截窗口，否则全屏。"""
        with self._lock:
            if self.window_hwnd is not None:
                from . import winctrl
                img = winctrl.capture_window(self.window_hwnd)
                if img is not None:
                    return img
                # 窗口截图失败：抛错让上层停止，不回退到桌面截图（参考三月七）
                reason = getattr(winctrl, "LAST_CAPTURE_REASON", "")
                raise RuntimeError(
                    "窗口截图失败（窗口可能最小化或 GPU 画面无法捕获）"
                    + (f"：{reason}" if reason else ""))
            if self._mss is not None:
                mon = self._mss.monitors[0]
                raw = self._mss.grab(mon)
                arr = np.frombuffer(raw.rgb, dtype=np.uint8)
                arr = arr.reshape(mon["height"], mon["width"], 3)
                return arr[:, :, ::-1].copy()  # RGB -> BGR
            try:
                import pyautogui
                from PIL import Image
                im = pyautogui.screenshot()
                return np.array(im)[:, :, ::-1].copy()
            except Exception as e:
                raise RuntimeError(f"截图失败: {e}")

    def save(self, path: Path) -> bool:
        try:
            import cv2
            cv2.imwrite(str(path), self.grab())
            return True
        except Exception:
            return False


# ---------------------------------------------------------------- 图像识别
class Vision:
    def __init__(self, screen: Screen):
        self.screen = screen

    def find_template(self, name: str, threshold: float | None = None) -> StepResult:
        """在屏幕上找名为 <name>.png 的模板，返回中心坐标。"""
        import cv2
        tpl_path = TPL_DIR / f"{name}.png"
        if not tpl_path.exists():
            return StepResult(False, f"缺少模板: {name}.png")
        tpl = cv2.imread(str(tpl_path), cv2.IMREAD_COLOR)
        if tpl is None:
            return StepResult(False, f"模板无法读取: {name}.png")
        if threshold is None:
            threshold = float(config.get("redeem.recognition_threshold", 0.82))
        try:
            img = self.screen.grab()
            res = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)
            if max_val >= threshold:
                h, w = tpl.shape[:2]
                cx = int(max_loc[0] + w / 2)
                cy = int(max_loc[1] + h / 2)
                return StepResult(True, f"找到 {name} ({max_val:.2f})", (cx, cy))
            return StepResult(False, f"未匹配 {name} ({max_val:.2f} < {threshold})")
        except Exception as e:
            return StepResult(False, f"匹配异常 {name}: {e}")

    def wait_template(self, name: str, timeout: float = 8.0,
                      threshold: float | None = None,
                      interval: float = 0.3) -> StepResult:
        deadline = time.time() + timeout
        last = StepResult(False, f"等待 {name} 超时")
        while time.time() < deadline:
            last = self.find_template(name, threshold)
            if last.ok:
                return last
            time.sleep(interval)
        return last


# ---------------------------------------------------------------- 键鼠模拟
class Input:
    def __init__(self):
        self._fail = "none"
        self.background = False
        self.post_mode = False      # True=用 PostMessage 真后台输入（WWA 方案）
        self.hwnd = None            # 目标窗口句柄
        self.client_size = None     # 客户区尺寸 (w,h)，用于相对坐标换算

    def _pyautogui(self):
        import pyautogui
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.05
        return pyautogui

    def _convert(self, x: int, y: int) -> Tuple[int, int]:
        return (x, y)

    def click(self, x: int, y: int) -> None:
        # 有游戏窗口句柄时一律用消息投递点击：
        # 实测该游戏认 PostMessage 点击（齿轮/其他设置/兑换入口都验证通过），
        # 而且完全不占用真实鼠标，不会出现"角色莫名乱动"。
        if self.hwnd is not None:
            from . import winctrl
            winctrl.post_click(self.hwnd, int(x), int(y))
            return
        sx, sy = self._convert(x, y)
        pg = self._pyautogui()
        pg.moveTo(int(sx), int(sy), duration=0.12)
        pg.click(int(sx), int(sy))

    def click_relative(self, rx: float, ry: float) -> None:
        """基于 1920x1080 的相对坐标点击（降级方案）。"""
        w, h = self.client_size if self.client_size else self.screen_size()
        self.click(int(rx / RECISION_BASE[0] * w), int(ry / RECISION_BASE[1] * h))

    @staticmethod
    def screen_size() -> Tuple[int, int]:
        if self.post_mode and self.client_size:
            return self.client_size
        try:
            pg = self._pyautogui()
            return int(pg.size().width), int(pg.size().height)
        except Exception:
            return (1920, 1080)

    def type_text(self, text: str) -> None:
        # 只要有游戏窗口句柄，就用 WM_CHAR 投递：
        # ① 实测这个游戏认 WM_CHAR（输入框内容确实变化）；
        # ② 不占用真实键盘，用户前台可以继续打字。
        if self.hwnd is not None:
            from . import winctrl
            winctrl.post_text(self.hwnd, text)
            return
        pg = self._pyautogui()
        if config.get("redeem.use_clipboard", True):
            try:
                import pyperclip
                pyperclip.copy(text)
                pg.hotkey("ctrl", "v")
                return
            except Exception:
                pass
        pg.write(text, interval=0.04)

    def hotkey(self, *keys: str) -> None:
        if self.hwnd is not None:
            from . import winctrl
            winctrl.post_hotkey(self.hwnd, *keys)
            return
        self._pyautogui().hotkey(*keys)

    def press(self, key: str) -> None:
        if self.hwnd is not None:
            from . import winctrl
            winctrl.post_key(self.hwnd, key)
            return
        self._pyautogui().press(key)

    def scroll(self, amount: int, x: int | None = None, y: int | None = None) -> None:
        """滚动。amount<0 向下，>0 向上。有窗口句柄时用消息投递，不动真实滚轮。"""
        from . import winctrl
        if self.hwnd is not None:
            cw, ch = self.client_size or (1920, 1080)
            cx = x if x is not None else int(cw * 0.5)
            cy = y if y is not None else int(ch * 0.55)
            winctrl.post_scroll(self.hwnd, cx, cy, amount)
            return
        pg = self._pyautogui()
        if x is not None and y is not None:
            pg.moveTo(int(x), int(y), duration=0.05)
        pg.scroll(amount)


# ---------------------------------------------------------------- 流程编排
class Redeemer:
    """兑换流程状态机（按鸣潮真实界面流程）。

    每一步统一走 _tap_safe(name)：
      1) 有模板 → 模板匹配定位；匹配失败 → 自动降级到 FALLBACK 坐标（不再卡死）
      2) 无模板 → 直接用 FALLBACK 坐标
    所有坐标为游戏客户区相对坐标，基准 1920x1080。
    """

    # 相对 1920x1080 客户区的兜底坐标（按用户真实截图标定，模板优先覆盖）
    # 说明：这些坐标来自 1080p 窗口截图，不同分辨率按比例缩放；仅作模板缺失时的兜底。
    # 坐标由用户提供的 1920x1080 截图 + 模板匹配反算得到，准确度高。
    FALLBACK: Dict[str, Tuple[float, float]] = {
        # 阶段1：进入兑换弹窗（入口已改为 ESC，终端图标点击无效，仅作最后兜底）
        "terminal_entry": (1832, 50),    # 主界面右上角「终端」圆形图标
        "settings_gear":  (1773, 1032),  # 终端页右下「设置」齿轮
        "other_settings": (76, 867),     # 设置页左侧「其他设置」扳手
        "redeem_button":  (1416, 910),   # 其他设置页【滚动到底后】的「兑换码」按钮
        "input_box":      (567, 509),    # 兑换弹窗输入框
        "paste_button":   (1416, 510),   # 弹窗内「粘贴」小图标（输入框右侧）
        "confirm":        (1261, 677),   # 兑换弹窗右侧「确认」
        # 阶段2：结果处理
        "cancel_button":      (646, 694),    # 兑换弹窗左侧「取消」（失败时用它关掉弹窗）
        "result_confirm":     (1261, 677),   # 「兑换提示」弹窗的「确认」
        "result_success_confirm": (1261, 677),
        # 阶段3：领取奖励
        "mail_entry":     (1236, 1036),  # 终端页底栏「邮件」信封图标
        "claim_all":      (258, 990),    # 邮件页左下「全部领取」
    }

    def __init__(self, log: LogFn, on_result: Callable[[str], None] | None = None,
                 on_daily_limit: Callable[[int, int], None] | None = None):
        self.log = log
        self.on_result = on_result  # 每个兑换结果回调，驱动界面四个统计框
        self.on_daily_limit_reached = on_daily_limit  # 达到每日上限时回调
        self.screen = Screen()
        self.vision = Vision(self.screen)
        self.input = Input()
        self.state = State.IDLE
        self._stop = threading.Event()
        self.stats = {"success": 0, "failed": 0, "skipped": 0}
        self._hotkey = None
        self._window = None

    # ---------- 控制 ----------
    def stop(self) -> None:
        self._stop.set()
        if self.state == State.RUNNING:
            self.state = State.STOPPING
            self.log("收到停止指令，将在当前步骤后停止…", LogLevel.WARN)

    def is_running(self) -> bool:
        return self.state == State.RUNNING

    def _sleep(self, key: str) -> None:
        time.sleep(float(config.get(f"redeem.{key}", 0.4)))

    # ---------- 后台模式 ----------
    def _setup_background(self) -> bool:
        """初始化后台模式：统一使用 PostMessage 真后台输入（WWA 方案）。"""
        from . import winctrl
        if not winctrl.HAS_WIN32:
            self.log("后台模式需要 pywin32 支持（当前不可用），将使用前台模式", LogLevel.WARN)
            return False
        kw = str(config.get("window.title_keyword", "鸣潮"))
        win = winctrl.find_window(kw)
        if win is None:
            self.log(f"后台模式未找到标题含「{kw}」的窗口，请使用前台模式或检查窗口标题", LogLevel.ERROR)
            return False
        if winctrl.is_minimized(win.hwnd):
            self.log("游戏窗口处于最小化状态，后台模式无法截图。请先还原窗口", LogLevel.ERROR)
            return False
        self._window = win
        self.screen.window_hwnd = win.hwnd
        self.input.background = True
        self.input.client_size = win.size
        # 真后台：消息投递，完全不碰真实鼠标键盘，前台可开浏览器/全屏
        self.input.post_mode = True
        self.input.hwnd = win.hwnd
        winctrl.post_activate(win.hwnd)

        # ---- 开跑前的截图健康检查（关键）----
        # 必须确认「真的抓得到游戏画面」再开始。否则会在错误画面上做模板匹配，
        # 误判成「找不到按钮」或「结果提示不匹配」，轻则全程失败，
        # 重则在错误坐标上乱点、让角色在游戏里乱跑。
        probe = winctrl.capture_window(win.hwnd)
        if probe is None:
            reason = getattr(winctrl, "LAST_CAPTURE_REASON", "") or "未知原因"
            method = getattr(winctrl, "LAST_CAPTURE_METHOD", "none")
            self.log(f"截图自检失败（{method}）：{reason}", LogLevel.ERROR)
            self.log("已中止任务：不会在无法确认的画面上乱点。", LogLevel.ERROR)
            self._reset_mode()
            return False
        self.log(f"截图自检通过（{winctrl.LAST_CAPTURE_METHOD}，画面尺寸 "
                 f"{probe.shape[1]}x{probe.shape[0]}）", LogLevel.OK)

        self.log(f"真后台模式已启用（消息投递）：{win.title}", LogLevel.OK)
        self.log("完全不占用你的鼠标键盘，前台可正常上网/看视频/全屏", LogLevel.OK)
        return True

    def _reset_mode(self) -> None:
        """还原为前台模式状态。"""
        self.screen.window_hwnd = None
        self.input.background = False
        self.input.post_mode = False
        self.input.hwnd = None
        self.input.client_size = None
        self._window = None

    def _check_window_health(self) -> bool:
        """后台模式下每次操作前检查窗口是否可用。"""
        from . import winctrl
        w = self._window
        if w is None:
            return True
        if winctrl.is_minimized(w.hwnd):
            self.log("游戏窗口已最小化，暂停操作。请还原窗口（保持系统解锁）", LogLevel.WARN)
            # 等待还原，最多 60 秒（参考三月七）
            deadline = time.time() + 60
            while time.time() < deadline and not self._stop.is_set():
                time.sleep(0.5)
                if not winctrl.is_minimized(w.hwnd):
                    self.log("游戏窗口已还原，继续执行", LogLevel.OK)
                    return True
            self.log("等待窗口还原超时，任务停止", LogLevel.ERROR)
            self._stop.set()
            return False
        return True

    def _tap_posted(self, name: str) -> bool:
        """真后台点击：只用 PostMessage，不碰真实光标。"""
        return self._tap(name)

    def _tap_safe(self, name: str) -> bool:
        """统一点击入口：后台模式做窗口健康检测；前台模式直接点。"""
        if self.input.background:
            if not self._check_window_health():
                return False
            return self._tap_posted(name)
        return self._tap(name)

    # ---------- 定位并点击 ----------
    def _locate(self, name: str) -> Optional[Tuple[str, Tuple[float, float]]]:
        """返回 (来源, 坐标)。来源: 'tpl'=匹配到的绝对像素坐标, 'fallback'=1920x1080 相对坐标。

        关键策略（已按用户反馈修正）：
        - 模板在、且匹配成功 → 用模板坐标（准）。
        - 模板【不存在】（用户没提供）→ 用兜底坐标（会明确提示）。
        - 模板存在但【匹配不上】→ 不再用兜底坐标盲点！
          早期版本这里会盲点，结果坐标砸在游戏世界里，角色莫名乱动乱按。
          现在交给上层做"等待/重试/中止"，避免在游戏里乱操作。
        """
        r = self.vision.find_template(name)
        if r.ok and r.pos:
            self.log(r.message, LogLevel.INFO)
            return ("tpl", r.pos)
        tpl_exists = (TPL_DIR / f"{name}.png").exists()
        if not tpl_exists and name in self.FALLBACK:
            self.log(f"没有 {name}.png 模板，降级用兜底坐标点击（建议提供模板）", LogLevel.WARN)
            return ("fallback", self.FALLBACK[name])
        if tpl_exists:
            self.log(f"模板 {name}.png 未匹配到（{r.message}）", LogLevel.WARN)
        else:
            self.log(f"无法定位 {name}：既无模板也无兜底坐标", LogLevel.ERROR)
        return None

    def _tap(self, name: str) -> bool:
        loc = self._locate(name)
        if loc is None:
            return False
        source, coord = loc
        if source == "tpl":
            self.input.click(int(coord[0]), int(coord[1]))
        else:
            self.input.click_relative(float(coord[0]), float(coord[1]))
        self._sleep("delay_after_click")
        return True

    # ---------- 主流程 ----------
    def activate_window(self) -> bool:
        """前台模式：把游戏窗口切到前台，并记住句柄（点击仍走消息投递）。

        注意：前台模式也用 PostMessage 点击——实测该游戏认消息点击，
        这样既不会挪动你的鼠标，也不会因为坐标偏差让角色在世界里乱动。
        """
        if not config.get("window.activate_before_start", True):
            return True
        from . import winctrl
        kw = str(config.get("window.title_keyword", "鸣潮"))
        win = winctrl.find_window(kw)
        if win is None:
            self.log(f"未找到标题含「{kw}」的窗口，请确保游戏已打开", LogLevel.WARN)
            return False
        self.input.hwnd = win.hwnd
        self.input.client_size = win.size
        # 前台模式同样按【游戏窗口】截图：这样模板坐标就是客户区坐标，
        # 和 PostMessage 点击坐标一致（前台截整个屏幕会算出屏幕坐标，点偏）。
        self.screen.window_hwnd = win.hwnd
        if winctrl.set_foreground(win.hwnd):
            self.log(f"已将游戏窗口切到前台: {win.title}", LogLevel.OK)
            return True
        self.log("激活窗口未确认成功，仍会用消息投递继续（前台模式建议手动点一下游戏窗口）",
                 LogLevel.WARN)
        return False

    # ---------- 阶段1：进入兑换弹窗 ----------
    def _wait_for(self, name: str, timeout: float) -> bool:
        """等待某模板出现；模板文件不存在则直接返回 False（没有等待依据）。"""
        if not (TPL_DIR / f"{name}.png").exists():
            return False
        return self.vision.wait_template(name, timeout=timeout).ok

    def _tap_retry(self, name: str, label: str, tries: int = 3, gap: float = 0.8) -> bool:
        """定位并点击某元素，找不到就重试几次（页面可能还在加载）。"""
        for i in range(tries):
            if self._stop.is_set():
                return False
            if self._tap_safe(name):
                return True
            if i < tries - 1:
                self.log(f"{label}还没出现，{gap:g} 秒后重试（{i+1}/{tries}）", LogLevel.WARN)
                time.sleep(gap)
        self.log(f"无法定位{label}（{name}），任务中止", LogLevel.ERROR)
        return False

    def _click_expect(self, target: str, expect: str, label: str,
                      tries: int = 3, wait: float = 4.0) -> bool:
        """点击 target 并等待 expect 出现；失败重试；仍失败就中止。

        这是本次修复的核心：以前"点完不等页面加载"就判定失败，然后拿兜底坐标
        盲点，坐标落在游戏世界里 → 角色莫名乱动。现在宁可中止也不盲点。
        """
        has_expect = bool(expect) and (TPL_DIR / f"{expect}.png").exists()
        for i in range(tries):
            if self._stop.is_set():
                return False
            if not self._tap_safe(target):
                self.log(f"无法定位{label}（{target}），任务中止", LogLevel.ERROR)
                return False
            if not has_expect:
                self._sleep("delay_after_click")
                return True
            if self.vision.wait_template(expect, timeout=wait).ok:
                self.log(f"{label} 已生效（检测到 {expect}）", LogLevel.OK)
                return True
            self.log(f"点击{label}后 {wait:g} 秒内没检测到「{expect}」，重试（{i+1}/{tries}）",
                     LogLevel.WARN)
        self.log(
            f"点击{label}后始终没检测到「{expect}」，任务中止。"
            "为避免在游戏里乱点，这里不再用盲坐标继续。"
            "若游戏界面有变化，请到「模板引导」页重新裁剪对应模板。",
            LogLevel.ERROR)
        return False

    def _ensure_terminal_page(self) -> bool:
        """确保进入【终端页】（右下角有设置齿轮）。

        实测结论：主界面右上角的「终端」图标点击后没有任何反应（真实鼠标、
        PostMessage、双击、四角偏移都试过），但 ESC 一次就能打开终端页，
        所以入口统一改成 ESC。
        """
        if self.vision.find_template("settings_gear").ok:
            self.log("已在终端页", LogLevel.OK)
            return True
        for i in range(3):
            if self._stop.is_set():
                return False
            self.log("按 ESC 打开终端页…", LogLevel.INFO)
            self.input.press("esc")
            time.sleep(1.2)
            if self.vision.wait_template("settings_gear", timeout=3).ok:
                self.log("已进入终端页", LogLevel.OK)
                return True
            # ESC 打开的可能是别的菜单，再按一次关掉后重试
            self.input.press("esc")
            time.sleep(0.8)
        self.log("ESC 未能打开终端页，尝试点击主界面「终端」图标", LogLevel.WARN)
        return self._click_expect("terminal_entry", "settings_gear", "主界面「终端」入口", tries=2)

    def _scroll_to_redeem(self) -> None:
        """其他设置页需向下滚动才能看到底部「兑换码」入口。"""
        steps = int(config.get("redeem.scroll_down_steps", 6))
        if steps <= 0:
            return
        self.log(f"向下滚动 {steps} 格，寻找底部「兑换码」入口…", LogLevel.INFO)
        if self.input.hwnd is not None:
            cw, ch = self.input.client_size or (1920, 1080)
            self.input.scroll(-steps, int(cw * 0.5), int(ch * 0.55))
        else:
            import pyautogui
            sz = pyautogui.size()
            self.input.scroll(-steps, int(sz.width / 2), int(sz.height / 2))
        time.sleep(0.8)

    def open_redeem_panel(self) -> bool:
        """从游戏主界面进入兑换码输入弹窗（ESC→终端→设置→其他设置→滚动→兑换）。"""
        self.log("进入兑换界面：ESC 终端 → 设置 → 其他设置 → 兑换码", LogLevel.INFO)
        # 已在兑换弹窗则跳过（有 input_box 模板且能匹配到）
        if (TPL_DIR / "input_box.png").exists() and self.vision.find_template("input_box").ok:
            self.log("检测到已在兑换码弹窗，跳过进入步骤", LogLevel.OK)
            return True
        # 1) 进终端页
        if not self._ensure_terminal_page():
            self.log("无法进入终端页，任务终止", LogLevel.ERROR)
            return False
        # 2) 终端页 → 设置页（等「其他设置」扳手出现）
        if not self._click_expect("settings_gear", "other_settings", "终端页「设置」齿轮"):
            self.log("打开设置页失败，任务终止", LogLevel.ERROR)
            return False
        # 3) 设置页 → 其他设置页：点扳手后滚动到底，找「兑换码」入口
        for i in range(3):
            if self._stop.is_set():
                return False
            if not self._tap_safe("other_settings"):
                self.log("无法定位「其他设置」扳手，任务终止", LogLevel.ERROR)
                return False
            self._scroll_to_redeem()
            if not (TPL_DIR / "redeem_button.png").exists():
                break
            if self.vision.wait_template("redeem_button", timeout=4).ok:
                break
            self.log(f"滚动后没看到「兑换码」入口，重试（{i+1}/3）", LogLevel.WARN)
        else:
            self.log("进入「其他设置」页失败，任务终止", LogLevel.ERROR)
            return False
        # 4) 点「兑换码」→ 等输入框出现
        if not self._click_expect("redeem_button", "input_box", "「兑换码」入口"):
            self.log("打开兑换码弹窗失败，任务终止", LogLevel.ERROR)
            return False
        self.log("已进入兑换码弹窗", LogLevel.OK)
        return True

    # ---------- 阶段2：逐个兑换 ----------
    def redeem_one(self, code: str) -> str:
        """兑换单个码，返回 success / failed / skipped / stopped。"""
        if self._stop.is_set():
            return "stopped"
        if codebook.is_used(code):
            self.log(f"跳过已使用: {code}", LogLevel.INFO)
            return "skipped"

        self.log(f"正在兑换: {code}", LogLevel.INFO)
        if not self._tap_retry("input_box", "兑换码输入框", tries=3):
            return "failed"
        # 先清空输入框
        self.input.hotkey("ctrl", "a")
        self.input.press("delete")
        time.sleep(0.2)
        # 逐字符投递兑换码：实测该游戏认 WM_CHAR，且完全不占用真实键盘
        self.input.type_text(code)
        time.sleep(0.4)
        self._sleep("delay_after_input")
        if not self._tap_retry("confirm", "「确认」按钮", tries=3):
            return "failed"
        return self._judge_result(code)

    def _save_result_shot(self, tag: str = "last_result") -> None:
        """保存当前游戏画面，方便事后核对到底是成功还是无效。"""
        try:
            d = ROOT / "logs"
            d.mkdir(parents=True, exist_ok=True)
            self.screen.save(d / f"{tag}.png")
        except Exception:
            pass

    # 结果提示模板 -> (判定结果, 展示文字, 日志级别)
    # 顺序有意义：先判成功（成功弹窗是独立的白底弹窗，不会与红条混淆），
    # 再判各种红条失败提示。
    RESULT_TEMPLATES = [
        ("result_success",  "success", "兑换成功", LogLevel.OK),
        ("result_used",     "skipped", "该兑换码已使用过", LogLevel.WARN),
        ("result_typeused", "skipped", "已兑换过同类奖励", LogLevel.WARN),
        ("result_expired",  "failed",  "兑换码已过期", LogLevel.ERROR),
        ("result_invalid",  "failed",  "无效兑换码", LogLevel.ERROR),
    ]

    def _judge_result(self, code: str) -> str:
        """等待并识别游戏内的兑换结果提示。

        重要事实（来自用户提供的实测截图）：
          - 成功时弹的是**另一个独立弹窗**（标题「兑换提示」，白底，写着
            「兑换成功 / 请前往邮箱领取奖励」），需要点它的「确认」关闭。
          - 失败时**兑换码弹窗不关闭**，只是在输入框上方出现一条红色提示条
            （无效兑换码 / 兑换码已使用 / 已兑换过同类奖励 / 兑换码已过期），
            此时点「取消」关闭弹窗即可继续下一个码。
        因此两类结果的收尾动作完全不同，不能统一按 ESC。
        """
        available = [(t, o, m, lv) for t, o, m, lv in self.RESULT_TEMPLATES
                     if (TPL_DIR / f"{t}.png").exists()]
        if not available:
            # 没有结果模板：只能以「兑换弹窗关闭」作为提交成功的信号
            timeout = float(config.get("redeem.per_code_timeout", 12))
            deadline = time.time() + timeout
            while time.time() < deadline and not self._stop.is_set():
                if not self.vision.find_template("input_box").ok:
                    self.log(f"兑换弹窗已关闭，判定提交成功: {code}", LogLevel.OK)
                    self._save_result_shot(f"result_{code}")
                    codebook.mark_used(code)
                    return "success"
                time.sleep(0.3)
            self.log(f"提交后 {timeout:g} 秒内没有结果提示: {code}", LogLevel.WARN)
            self._save_result_shot()
            self._close_redeem_dialog()
            return "failed"

        timeout = float(config.get("redeem.per_code_timeout", 12))
        deadline = time.time() + timeout
        while time.time() < deadline and not self._stop.is_set():
            for tpl, outcome, label, lvl in available:
                r = self.vision.find_template(tpl)
                if r.ok:
                    self.log(f"{label}: {code}", lvl)
                    self._save_result_shot(f"result_{code}")
                    if outcome in ("success", "skipped"):
                        codebook.mark_used(code)
                    if outcome == "success":
                        # 成功弹窗是独立弹窗，点它的「确认」关掉
                        self._close_success_dialog()
                    else:
                        # 失败时兑换码弹窗还开着，点「取消」关掉
                        self._close_redeem_dialog()
                    return outcome
            time.sleep(0.3)

        self.log(
            f"提交后 {timeout:g} 秒内没有识别到结果提示: {code}（画面已存到 logs/result_{code}.png）",
            LogLevel.WARN)
        self._save_result_shot(f"result_{code}")
        self._close_redeem_dialog()
        return "failed"

    def _close_success_dialog(self) -> None:
        """关闭「兑换成功」提示弹窗（白底、只有一个「确认」按钮）。

        注意（实测）：成功弹窗的「确认」与兑换码输入弹窗的「确认」在游戏里
        **完全同位置、同样式**（都是白底黑色药丸），像素一模一样，模板无法
        区分二者。唯一的可靠信号是：**成功弹窗出现时，输入框已经消失**。
        所以这里先等输入框不见，再去点那个「确认」，避免点到还在淡出的
        旧弹窗上的确认（那会导致空码被再次提交、弹一个"无效兑换码"）。
        """
        deadline = time.time() + 3.0
        while time.time() < deadline and not self._stop.is_set():
            try:
                if not self.vision.find_template("input_box").ok:
                    break
            except Exception:
                break
            time.sleep(0.2)
        if not self._tap_safe("result_success_confirm"):
            # 无专用模板时，用「兑换提示」弹窗的确认按钮坐标兜底
            self.input.click_relative(1261, 677)
        self._sleep("delay_after_click")

    def _close_redeem_dialog(self) -> None:
        """关闭兑换码输入弹窗（点左侧「取消」；找不到就按 ESC）。"""
        try:
            if self.vision.find_template("input_box").ok:
                if not self._tap_safe("cancel_button"):
                    self.input.press("esc")
                self._sleep("delay_after_click")
        except Exception:
            pass

    # ---------- 阶段3：领取奖励 ----------
    def claim_rewards(self) -> None:
        """兑换结束后逐级 ESC 回到终端页 → 邮件 → 全部领取。"""
        if not config.get("redeem.auto_claim_mail", True):
            return
        self.log("兑换结束，前往邮件领取奖励…", LogLevel.INFO)
        # 弹窗 → 其他设置 → 设置 → 终端页（邮件图标是终端页底栏元素）
        for i in range(5):
            if self._stop.is_set():
                return
            if self.vision.find_template("mail_entry").ok:
                break
            self.input.press("esc")
            time.sleep(0.8)
        if not self.vision.find_template("mail_entry").ok:
            self.log("未能回到终端页（没找到邮件图标），跳过领取奖励", LogLevel.WARN)
            return
        if not self._click_expect("mail_entry", "claim_all", "「邮件」图标", tries=2, wait=4.0):
            self.log("邮件页没出现「全部领取」按钮，跳过领取", LogLevel.WARN)
            return
        self.log("已点击「全部领取」，奖励请在游戏内查收", LogLevel.OK)

    def run(self, server: str = "cn") -> Dict[str, int]:
        self.state = State.RUNNING
        self._stop.clear()
        self.stats = {"success": 0, "failed": 0, "skipped": 0}
        background = bool(config.get("window.background_mode", False))
        self.log("===== 开始兑换任务 =====", LogLevel.INFO)
        try:
            # F10 全局热键停止（后台也能用）
            from . import winctrl
            self._hotkey = winctrl.HotkeyManager(on_stop=self.stop,
                                                 key=str(config.get("window.stop_hotkey", "f10")))
            if self._hotkey.start():
                self.log("全局热键已启用：按 F10 可随时停止任务", LogLevel.INFO)

            if background:
                if not self._setup_background():
                    self.log("后台模式初始化失败，任务终止", LogLevel.ERROR)
                    return self.stats
            else:
                if not self.activate_window():
                    self.log("窗口未激活，仍将尝试继续（请确保游戏在前台）", LogLevel.WARN)

            if not self.open_redeem_panel():
                self.log("进入兑换界面失败，任务终止", LogLevel.ERROR)
                return self.stats

            pending = codebook.pending(server=server, skip_used=True)
            # 每日上限：游戏规定每天最多兑换 15 个；只有【兑换成功】才计入。
            daily_limit = int(config.get("redeem.daily_limit", 15) or 0)
            used_today = daily_limiter.count()
            if daily_limit > 0:
                self.log(
                    f"今日已成功兑换 {used_today}/{daily_limit} 个"
                    f"（每天最多 {daily_limit} 个，只有兑换成功才计入）", LogLevel.INFO)
                if used_today >= daily_limit:
                    self.log(
                        f"今日兑换上限 {daily_limit} 个已用完，任务不再执行。"
                        "（无效码、已使用的码不占名额）", LogLevel.WARN)
                    return self.stats
            interval = float(config.get("redeem.interval_between_codes", 5.0))
            self.log(f"待兑换 {len(pending)} 个码，每个间隔 {interval:g} 秒", LogLevel.INFO)
            for idx, item in enumerate(pending):
                if self._stop.is_set():
                    break
                # 每轮都重新检查上限（只有成功才 +1，所以这里动态判断）
                if daily_limit > 0 and daily_limiter.count() >= daily_limit:
                    self.log(f"今日已达 {daily_limit} 个上限，停止兑换", LogLevel.OK)
                    break
                code = item["code"]
                outcome = self.redeem_one(code)
                if outcome == "stopped":
                    break
                # 统一在这里计数：无论成功/失败/跳过都只算一次。
                # 同时回调界面统计框（待兑换 = n - 已出结果数）。
                if outcome in self.stats:
                    self.stats[outcome] += 1
                # 只有成功才消耗每日额度
                if outcome == "success":
                    total = daily_limiter.record_success(code)
                    self.log(
                        f"今日已成功兑换 {total}/{daily_limit if daily_limit > 0 else '不限'} 个",
                        LogLevel.INFO)
                    if daily_limit > 0 and total >= daily_limit:
                        self.log(f"今日 {daily_limit} 个上限已达成，剩余码不再尝试", LogLevel.OK)
                        self.on_daily_limit_reached(total, daily_limit)
                        break
                if self.on_result is not None:
                    self.on_result(outcome)
                if outcome == "failed" and config.get("redeem.stop_on_failure", False):
                    self.log("遇到失败且已开启「失败即停止」，终止任务", LogLevel.WARN)
                    break
                # 码间间隔（最后一个不等待），每 0.5s 检查停止响应
                if idx < len(pending) - 1 and interval > 0:
                    self.log(f"等待 {interval:g} 秒后兑换下一个…", LogLevel.INFO)
                    deadline = time.time() + interval
                    while time.time() < deadline and not self._stop.is_set():
                        time.sleep(0.5)
            if not self._stop.is_set():
                self.claim_rewards()
            self.log(
                f"===== 任务结束：成功 {self.stats['success']} / 失败 {self.stats['failed']} / 跳过 {self.stats['skipped']} =====",
                LogLevel.OK,
            )
        except Exception as e:
            self.log(f"任务异常: {e}", LogLevel.ERROR)
        finally:
            self._reset_mode()
            if self._hotkey is not None:
                self._hotkey.stop()
                self._hotkey = None
            self.state = State.IDLE
        return self.stats


# 预览/截图辅助：给 GUI 调用
def snapshot(path: Path, detail: dict | None = None) -> bool:
    """截取当前画面供界面预览。

    优先截【鸣潮游戏窗口】——无论前台还是后台模式，
    这样你看到的预览就是程序识别时用的同一块画面（前台截整屏会看到别的窗口）。
    找不到游戏窗口时：后台模式直接报错（不退回整屏，避免拍到工具自己），
    前台模式才退回整屏。
    """
    info = detail if isinstance(detail, dict) else {}
    background = bool(config.get("window.background_mode", False))
    s = Screen()
    info.update(mode="background" if background else "foreground",
                target=None, error=None)
    from . import winctrl
    kw = str(config.get("window.title_keyword", "鸣潮"))
    win = winctrl.find_window(kw)
    if win is None:
        if background:
            cands = winctrl.list_candidates(kw)
            names = "、".join(c["title"] for c in cands) or "无"
            info["error"] = (
                f"未找到游戏窗口（关键字：{kw}；命中的窗口：{names}）。"
                "请检查设置里的窗口标题关键字，或改用前台模式。"
            )
            return False
        info["target"] = "整个屏幕（未找到游戏窗口）"
    else:
        if winctrl.is_minimized(win.hwnd):
            if background:
                info["error"] = "游戏窗口已最小化，请先还原（后台模式不能最小化窗口）"
                return False
        else:
            s.window_hwnd = win.hwnd
            info["target"] = f"鸣潮游戏窗口（{win.title}）"

    ok = s.save(path)
    method = getattr(winctrl, "LAST_CAPTURE_METHOD", "none") if s.window_hwnd else "screen"
    reason = getattr(winctrl, "LAST_CAPTURE_REASON", "") if s.window_hwnd else ""
    info["method"] = method
    if s.window_hwnd:
        if method in ("failed", "blocked"):
            # 抓不到干净画面时**绝不返回一张可能是遮挡物的图片**，
            # 否则用户会以为程序认错了画面，实际上是截图源错了。
            info["error"] = reason or "无法捕获游戏画面。"
            return False
        if method == "dxcam":
            info["warning"] = (
                "窗口直抓不可用，已回退为「抓屏」方式（画面可信，"
                "但要求游戏窗口没有被其它窗口遮挡）。")
    if not ok:
        info["error"] = (
            "截图失败：窗口画面无法捕获。请确认游戏未最小化、系统未锁屏；"
            "若游戏是管理员权限，请以管理员身份运行本程序。"
        )
    return ok
