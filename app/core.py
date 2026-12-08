# -*- coding: utf-8 -*-
"""核心引擎：截图、模板匹配、键鼠模拟、兑换流程状态机。

设计参考 March7thAssistant / BetterGI：
  - 把界面关键按钮/界面本身做成模板图片，存到 assets/templates/；
  - 用 OpenCV 模板匹配在屏幕上定位，找到即点击；
  - 缺模板时降级到 config 里的固定坐标（相对 1920x1080），方便先跑通。
"""
from __future__ import annotations

import os
import re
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
from .housekeeping import DEFAULT_KEEP as DEFAULT_KEEP_SHOTS
from .housekeeping import prune_shots

from .paths import ROOT  # 打包成 exe 后也能定位到数据目录
from .paths import templates_dir


class _LazyDir:
    """惰性求值的目录代理。

    为什么不能 import 期就定死：`templates_dir()` 的规则是「exe 同级有 png
    就优先用同级，否则用包内那份」。而 main.py 是先 import 各模块、后才把
    内置模板复制到同级目录的 —— import 期求值时同级目录还是空的，于是
    永久指向包内那份。后果就是 README 承诺的「用户可以直接替换自己重新
    裁的图」在本次运行里不生效，必须重启。
    改成每次访问时才解析，模板替换立即生效。
    """

    __slots__ = ()

    def _p(self):
        return templates_dir()

    def __truediv__(self, other):
        return self._p() / other

    def __str__(self):
        return str(self._p())

    def __repr__(self):
        return repr(self._p())

    def __fspath__(self):
        return str(self._p())

    def __eq__(self, other):
        return self._p() == other

    def __hash__(self):
        return hash(self._p())


TPL_DIR = _LazyDir()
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
    # fatal=True 表示「再等也没用」（截图失败、窗口没了），
    # 等待循环应当立刻返回，而不是白等到超时。
    fatal: bool = False


# ---------------------------------------------------------------- 截图
class Screen:
    def __init__(self):
        self._lock = threading.RLock()
        self.window_hwnd: Optional[int] = None  # 游戏窗口句柄；None=未初始化（拒绝截图）

    def grab(self) -> np.ndarray:
        """返回 BGR 截图。真后台模式用 PrintWindow 截游戏窗口。

        window_hwnd 为 None（窗口没找到/未初始化）时抛错，让上层停止——
        绝不退回整屏截图（坐标系会和点击对不上，会在桌面上乱点）。
        """
        with self._lock:
            if self.window_hwnd is not None:
                from . import winctrl
                img = winctrl.capture_window(self.window_hwnd)
                if img is not None:
                    return img
                # 窗口截图失败：抛错让上层停止，不回退到桌面截图（参考三月七）
                raise RuntimeError("窗口截图失败（窗口可能最小化或 GPU 画面无法捕获）")
            raise RuntimeError("游戏窗口未初始化，拒绝整屏截图（坐标系会错乱）")

    def save(self, path: Path) -> bool:
        try:
            import cv2
            cv2.imwrite(str(path), self.grab())
            return True
        except Exception:
            return False


# ---------------------------------------------------------------- 图像识别
class Vision:
    """模板匹配识别。

    两处性能/稳定性设计：
      1) **模板内存缓存**：识别等待循环每 0.3 秒匹配一次，以前每次都
         `cv2.imread` 读盘。现在按 (路径, mtime) 缓存，模板不变就只读一次；
         重新裁剪模板导致 mtime 变化时自动重新加载，不用重启程序。
      2) **多帧确认**：弹窗淡入、按钮呼吸动画的中间帧偶尔会"恰好"匹配上
         （单帧误判）。命中后立刻再连拍 N-1 帧，全都命中才算真的出现了。
         补帧之间只隔 60ms 且不占用等待间隔，正常情况只多几十毫秒。
    """

    _tpl_cache: Dict[str, Tuple[float, np.ndarray]] = {}
    _tpl_lock = threading.RLock()

    def __init__(self, screen: Screen):
        self.screen = screen

    # ---------- 模板缓存 ----------
    @classmethod
    def load_template(cls, name: str) -> Optional[np.ndarray]:
        """读取模板图像（带缓存）。文件不存在/读不了返回 None。"""
        import cv2
        path = TPL_DIR / f"{name}.png"
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return None
        key = str(path)
        with cls._tpl_lock:
            hit = cls._tpl_cache.get(key)
            if hit is not None and hit[0] == mtime:
                return hit[1]
        tpl = cv2.imread(key, cv2.IMREAD_COLOR)
        if tpl is None:
            return None
        with cls._tpl_lock:
            cls._tpl_cache[key] = (mtime, tpl)
        return tpl

    @classmethod
    def clear_cache(cls) -> None:
        """清空模板缓存（模板引导页重新裁剪后可调用，非必需——mtime 已能自愈）。"""
        with cls._tpl_lock:
            cls._tpl_cache.clear()

    # ---------- 匹配 ----------
    @staticmethod
    def _match_once(img, tpl, threshold: float):
        """在 img 里找 tpl，返回 (最高分, 中心坐标或 None)。"""
        import cv2
        res = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(res)
        if max_val < threshold:
            return float(max_val), None
        h, w = tpl.shape[:2]
        return float(max_val), (int(max_loc[0] + w / 2), int(max_loc[1] + h / 2))

    def find_template(self, name: str, threshold: float | None = None) -> StepResult:
        """在屏幕上找名为 <name>.png 的模板（单帧），返回中心坐标。

        2K/4K 适配（2026-12-08 实测后加）：模板是在 1080p 下裁的，游戏跑在
        2560x1440 / 3840x2160 时按钮的**像素尺寸**跟着变大，直接 matchTemplate
        的分数会掉到 0.49~0.63（实测 result_used 0.982 → 0.496），等于全部失配。
        所以第一次失败后，把画面**按高度缩回 1080** 再匹配一次，坐标按同一
        比例反算回去 —— 实测分数恢复到 0.96~0.99。

        1080p 下第一次就命中，永远不会走缩放那条路，原行为一字未改。
        按高度而不是按 1920x1080 硬缩放，是为了 21:9 带鱼屏不变形：
        游戏 UI 的尺寸跟高度走，宽度多出来的部分交给 matchTemplate 自己搜索。
        """
        import cv2
        tpl = self.load_template(name)
        if tpl is None:
            if not (TPL_DIR / f"{name}.png").exists():
                return StepResult(False, f"缺少模板: {name}.png")
            return StepResult(False, f"模板无法读取: {name}.png")
        if threshold is None:
            threshold = float(config.get("redeem.recognition_threshold", 0.82))
        try:
            img = self.screen.grab()
            score, pos = self._match_once(img, tpl, threshold)
            if pos is not None:
                return StepResult(True, f"找到 {name} ({score:.2f})", pos)

            ih, iw = img.shape[:2]
            base_h = int(RECISION_BASE[1])
            if ih != base_h and ih > 0:
                scale = ih / float(base_h)
                sw = max(1, int(round(iw / scale)))
                s2, pos2 = 0.0, None
                try:
                    small = cv2.resize(img, (sw, base_h), interpolation=cv2.INTER_AREA)
                    s2, pos2 = self._match_once(small, tpl, threshold)
                except Exception:
                    pass
                if pos2 is not None:
                    ox = int(round(pos2[0] * iw / float(sw)))
                    oy = int(round(pos2[1] * ih / float(base_h)))
                    return StepResult(
                        True, f"找到 {name} ({s2:.2f}，按 {iw}x{ih}→{sw}x{base_h} 缩放)",
                        (ox, oy))
                return StepResult(
                    False, f"未匹配 {name} (原图 {score:.2f} / 缩放后 {s2:.2f} < {threshold})")

            return StepResult(False, f"未匹配 {name} ({score:.2f} < {threshold})")
        except Exception as e:
            # 截图本身失败（窗口最小化 / 权限不足 / 游戏进程退了）要单独报出来。
            # 以前统一吞成「匹配异常」，用户只会看到一串「匹配异常 …」然后
            # 「无法定位X，任务中止」，完全猜不到真因是窗口被最小化了。
            msg = str(e)
            if "截图失败" in msg or "未初始化" in msg:
                return StepResult(False, f"截图失败：{msg}", fatal=True)
            return StepResult(False, f"匹配异常 {name}: {e}")

    @staticmethod
    def _confirm_frames() -> int:
        try:
            n = int(config.get("redeem.confirm_frames", 2) or 1)
        except Exception:
            n = 2
        return max(1, n)

    def find_stable(self, name: str, threshold: float | None = None,
                    frames: int | None = None) -> StepResult:
        """连续 frames 帧都匹配上才算数（默认取配置 confirm_frames）。"""
        if frames is None:
            frames = self._confirm_frames()
        last = self.find_template(name, threshold)
        if not last.ok or frames <= 1:
            return last
        for _ in range(frames - 1):
            time.sleep(0.06)          # 让画面刷新一帧（PrintWindow 是即时抓取）
            again = self.find_template(name, threshold)
            if not again.ok:
                # 中间帧丢了 → 判定为"还没稳定"，交给上层继续等/重试
                return StepResult(False, f"{name} 命中不连续（{again.message}）")
            last = again
        return StepResult(True, f"{last.message}（连续 {frames} 帧稳定）", last.pos)

    def wait_template(self, name: str, timeout: float = 8.0,
                      threshold: float | None = None,
                      interval: float = 0.3,
                      confirm: int | None = None) -> StepResult:
        """等待模板出现；要求连续 confirm 帧命中，防弹窗淡入瞬间的误判。"""
        deadline = time.time() + timeout
        last = StepResult(False, f"等待 {name} 超时")
        while time.time() < deadline:
            last = self.find_stable(name, threshold, confirm)
            if last.ok:
                return last
            # 截图失败（窗口最小化/权限不足）再等也是白等，立刻把真因报上去
            if last.fatal:
                return last
            time.sleep(interval)
        return last


# ---------------------------------------------------------------- 键鼠模拟
class Input:
    """真后台输入器：只把窗口消息投递给游戏（WWA 方案），绝不碰真实鼠标键盘。

    0.4.0 起「前台模式」已彻底删除——此前的前台模式与后台模式用的是同一套
    截图（PrintWindow）+ 点击（PostMessage）代码，唯一区别是启动时把游戏
    切到前台；而 hwnd 为 None 时还会退回 pyautogui 真实鼠标点击（危险）。
    现在流程**必须**先拿到游戏窗口句柄（_setup_background），否则直接终止，
    本类没有任何真实鼠标的退路。
    """

    def __init__(self):
        self.hwnd = None            # 目标窗口句柄（未初始化时调用会抛错）
        self.client_size = None     # 客户区尺寸 (w,h)，用于相对坐标换算

    def _require_hwnd(self) -> int:
        if self.hwnd is None:
            raise RuntimeError(
                "游戏窗口未初始化（找不到窗口时任务必须终止，"
                "本工具不会退回真实鼠标操作）")
        return self.hwnd

    def click(self, x: int, y: int) -> None:
        # 实测该游戏认 PostMessage 点击（齿轮/其他设置/兑换入口都验证通过），
        # 而且完全不占用真实鼠标，不会出现"角色莫名乱动"。
        from . import winctrl
        winctrl.post_click(self._require_hwnd(), int(x), int(y))

    def click_relative(self, rx: float, ry: float) -> None:
        """基于 1920x1080 的相对坐标点击。"""
        w, h = self.client_size or (1920, 1080)
        self.click(int(rx / RECISION_BASE[0] * w), int(ry / RECISION_BASE[1] * h))

    def set_clipboard(self, text: str) -> bool:
        """把文本写进系统剪贴板。

        用途：写好后点游戏输入框右端那个「粘贴」小图标，游戏自己会从
        系统剪贴板里读 —— 整串兑换码一次进框，不会一个字母一个数字地敲。
        """
        from . import winctrl
        return winctrl.set_clipboard_text(text)

    def hotkey(self, *keys: str) -> None:
        from . import winctrl
        winctrl.post_hotkey(self._require_hwnd(), *keys)

    def press(self, key: str) -> None:
        from . import winctrl
        winctrl.post_key(self._require_hwnd(), key)

    def scroll(self, amount: int, x: int | None = None, y: int | None = None) -> None:
        """滚动。amount<0 向下，>0 向上。一律消息投递，不动真实滚轮。"""
        from . import winctrl
        cw, ch = self.client_size or (1920, 1080)
        cx = x if x is not None else int(cw * 0.5)
        cy = y if y is not None else int(ch * 0.55)
        winctrl.post_scroll(self._require_hwnd(), cx, cy, amount)


# ---------------------------------------------------------------- 流程编排
def _current_account_id() -> str:
    """当前账号 id —— 只用来给「已用记录」打标签，不影响兑换流程。

    兑换时游戏里只有一个登录态，程序不切账号；所以这里取不到就返回空串，
    已用记录归到「默认账号」，绝不因为账号模块出问题而中断兑换。
    """
    try:
        from .accounts import accounts
        return str(accounts.current_account().get("id") or "")
    except Exception:
        return ""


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
        # 「全部领取」在邮件页**左下角**（实测截图 1920×1080 下按钮左上角在
        # (85,959)，中心约 (145,984)）。这里取按钮中心。
        "claim_all":      (145, 984),
        # 「暂无邮件」：奖励邮件还没下发到时，邮箱页中间显示这四个字
        "mail_empty":     (960, 578),
    }

    def __init__(self, log: LogFn, on_result: Callable[[str], None] | None = None,
                 on_daily_limit: Callable[[int, int], None] | None = None,
                 on_blocked: Callable[[int], None] | None = None,
                 on_abnormal: Callable[[str], None] | None = None):
        self.log = log
        self.on_result = on_result  # 每个兑换结果回调，驱动界面四个统计框
        self.on_daily_limit_reached = on_daily_limit  # 达到每日上限时回调
        self.on_blocked_reached = on_blocked  # 撞到游戏限流时回调（参数=剩余未兑码数）
        # 技术性失败回调（不是游戏判定的失败）：界面单独提示，不污染「失败」计数
        self.on_abnormal_result = on_abnormal
        self.screen = Screen()
        self.vision = Vision(self.screen)
        self.input = Input()
        self.state = State.IDLE
        self._stop = threading.Event()
        self._seq_lock = threading.Lock()
        # 任务代次：每启动一次 +1。旧线程收尾时靠它判断「我还是当前任务吗」，
        # 否则旧线程的 finally 会把新任务的状态写回 IDLE，界面显示空闲，
        # 用户又能再点一次启动 —— 变成三个线程同时操作游戏。
        self._run_seq = 0
        self.stats = {"success": 0, "failed": 0, "skipped": 0}
        self.abnormal = 0        # 本批「没拿到游戏结果」的码数（技术问题）
        self._hotkey = None
        self._window = None
        self._clip_backup = ""   # 任务开始前用户的剪贴板内容，任务结束还回去

    # ---------- 控制 ----------
    def stop(self) -> None:
        self._stop.set()
        if self.state == State.RUNNING:
            self.state = State.STOPPING
            self.log("收到停止指令，将在当前步骤后停止…", LogLevel.WARN)

    def _superseded(self, my_seq: int) -> bool:
        """我这个线程是不是已经被更新的任务顶掉了。"""
        with self._seq_lock:
            return my_seq != self._run_seq

    def is_running(self) -> bool:
        # STOPPING 也算「还在跑」：点了停止之后线程还要收尾（关弹窗、领奖
        # 最多十几秒），这段时间里如果允许再次启动，就会出现两个线程同时
        # 抢剪贴板、同时点游戏弹窗 —— 码被重复提交、点错按钮、停不下来。
        return self.state in (State.RUNNING, State.STOPPING)

    def is_busy(self) -> bool:
        """线程是否真的还活着（比状态机更可靠：状态可能已被旧线程写回 IDLE）。"""
        return self.state in (State.RUNNING, State.STOPPING)

    def _sleep(self, key: str) -> None:
        time.sleep(float(config.get(f"redeem.{key}", 0.4)))

    # ---------- 后台模式（0.4.0 起唯一运行模式） ----------
    def _setup_background(self) -> bool:
        """初始化真后台模式：PrintWindow 截图 + PostMessage 消息投递（WWA 方案）。

        0.4.0 起「前台模式」已彻底删除——实测前台/后台用的是同一套
        截图与点击代码，前台只是启动时多切一次窗口，从未移动过真实鼠标。
        找不到游戏窗口必须终止（绝不退回真实鼠标/整屏截图）。
        """
        from . import winctrl
        if not winctrl.HAS_WIN32:
            self.log("需要 pywin32 支持才能后台操作游戏窗口，任务终止", LogLevel.ERROR)
            return False
        kw = str(config.get("window.title_keyword", "鸣潮"))
        win = winctrl.find_window(kw)
        if win is None:
            self.log(f"未找到标题含「{kw}」的游戏窗口，任务终止（不会在桌面上乱点）", LogLevel.ERROR)
            self.log("请确认游戏已启动、窗口标题里含关键字；也可在「设置」里改窗口标题关键字",
                     LogLevel.WARN)
            return False
        if winctrl.is_minimized(win.hwnd):
            self.log("游戏窗口处于最小化状态，无法截图。请先还原窗口", LogLevel.ERROR)
            return False
        self._window = win
        self.screen.window_hwnd = win.hwnd
        self.input.hwnd = win.hwnd
        self.input.client_size = win.size
        # 真后台：消息投递，完全不碰真实鼠标键盘，前台可开浏览器/全屏
        winctrl.post_activate(win.hwnd)
        self.log(f"真后台模式已启用（消息投递）：{win.title}", LogLevel.OK)
        self.log("完全不占用你的鼠标键盘，前台可正常上网/看视频/全屏", LogLevel.OK)
        # 启动时如果游戏已经在前台，先把丑话说在前面（2026-11-20 用户实测：
        # 他特意把游戏切前台乱动鼠标，结果「确认」按钮识别不到、任务中止）
        if winctrl.get_foreground_window() == win.hwnd:
            self.log(
                "提醒：鸣潮窗口现在就在前台。运行期间请**不要**在游戏里移动鼠标或点击 —— "
                "游戏会自己响应（按钮高亮、弹窗被点掉、滚轮被游戏吃掉），程序就认不出画面，"
                "轻则跳过这个码，重则任务中止。想边用电脑边跑，把游戏窗口放到后面即可。",
                LogLevel.WARN)
        # 观察开关：只是把游戏窗口切到前台方便看，流程本身不变
        if bool(config.get("window.foreground_when_running", False)):
            if winctrl.set_foreground(win.hwnd):
                self.log("观察模式：已把鸣潮窗口切到前台（流程仍是真后台，不受影响）",
                         LogLevel.INFO)
            else:
                self.log("观察模式：把鸣潮窗口切到前台失败（不影响后台流程，可手动切过去看）",
                         LogLevel.WARN)
        return True

    def _reset_mode(self) -> None:
        """任务结束：还原为空闲状态（清掉窗口句柄等）。"""
        self.screen.window_hwnd = None
        self.input.hwnd = None
        self.input.client_size = None
        self._window = None

    def _check_window_health(self) -> bool:
        """每次操作前检查窗口是否可用（最小化时暂停等待还原）。"""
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
        """统一点击入口：先做窗口健康检测，再消息投递点击。"""
        if not self._check_window_health():
            return False
        return self._tap_posted(name)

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
        # 用多帧确认定位：点错位置比多点一次危险得多（会砸在游戏世界里）
        r = self.vision.find_stable(name)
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
    # （0.4.0 起「前台模式」已彻底删除：窗口激活入口及其对应配置键
    #   一并移除，运行只有真后台一条路。）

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
        if self.vision.find_stable("settings_gear").ok:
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
        cw, ch = self.input.client_size or (1920, 1080)
        self.input.scroll(-steps, int(cw * 0.5), int(ch * 0.55))
        time.sleep(0.8)

    def open_redeem_panel(self) -> bool:
        """从游戏主界面进入兑换码输入弹窗（ESC→终端→设置→其他设置→滚动→兑换）。"""
        self.log("进入兑换界面：ESC 终端 → 设置 → 其他设置 → 兑换码", LogLevel.INFO)
        # 已在兑换弹窗则跳过（有 input_box 模板且连续多帧都匹配到）
        if (TPL_DIR / "input_box.png").exists() and self.vision.find_stable("input_box").ok:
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
            self._log_interference_hint()
            self.log("进入「其他设置」页失败（滚了 3 次都没看到底部「兑换码」入口）",
                     LogLevel.ERROR)
            return False
        # 4) 点「兑换码」→ 等输入框出现
        if not self._click_expect("redeem_button", "input_box", "「兑换码」入口"):
            # 弹窗可能本来就开着（上一个码没关干净），只要确认它开着就继续
            if not self._dialog_open():
                self.log("打开兑换码弹窗失败，任务终止", LogLevel.ERROR)
                return False
            self.log("兑换码弹窗本来就是开着的，继续使用", LogLevel.INFO)
        self.log("已进入兑换码弹窗", LogLevel.OK)
        return True

    # ---------- 阶段2：逐个兑换 ----------
    def _dialog_open(self) -> bool:
        """兑换码输入弹窗是否还开着。

        判定用**「取消」按钮**而不是输入框：
          - 输入框模板是占位文字「请输入兑换码」，一旦输入了字就没了，
            拿它判断「弹窗还开着」会误判（弹窗明明在，模板却匹配不到）；
          - 「取消」按钮只有兑换码输入弹窗有，兑换结果弹窗只有「确认」。
        """
        if not (TPL_DIR / "cancel_button.png").exists():
            return False
        return self.vision.find_stable("cancel_button").ok

    def _field_is_empty(self) -> Optional[bool]:
        """输入框是不是还是空的。

        True  = 空的（还能看到占位文字「请输入兑换码」）
        False = 已经有字了
        None  = 没有占位文字模板，判断不了
        """
        if not (TPL_DIR / "input_box.png").exists():
            return None
        return self.vision.find_stable("input_box").ok

    def _click_paste_icon(self) -> bool:
        """点输入框右端的「粘贴」小图标。

        用户实测的关键一步：**不用点输入框本身**，直接点这个剪贴板小图标，
        游戏自己会从系统剪贴板读取并把整串兑换码填进去。

        模板优先；模板匹配不上时才用固定坐标兜底 —— 前提是弹窗确实开着，
        这样点到的只会是弹窗内部，不会误伤游戏世界。
        """
        r = self.vision.find_stable("paste_button")
        if r.ok and r.pos:
            self.log(r.message, LogLevel.INFO)
            self.input.click(int(r.pos[0]), int(r.pos[1]))
            return True
        if self._dialog_open():
            x, y = self.FALLBACK["paste_button"]
            self.log("用固定坐标点输入框右端的粘贴图标（弹窗已确认打开）", LogLevel.INFO)
            self.input.click_relative(float(x), float(y))
            return True
        self.log(f"定位粘贴图标失败: {r.message}", LogLevel.WARN)
        return False

    def _fill_code(self, code: str) -> bool:
        """把兑换码填进输入框 —— **整串走「剪贴板 + 游戏自带粘贴图标」**。

        用户明确指定的流程（实测截图）：
            看到兑换码弹窗 → 点输入框右端的剪贴板小图标（**直接点**，
            不要先点输入框、更不要点「请输入兑换码」那行占位文字）→
            点「确认」→ 等待并判断兑换码的使用后状态。

        所以这里只做两件事：
            1) 把整串兑换码写进【系统剪贴板】；
            2) 点粘贴图标，让游戏自己整串读进去。

        明确不做的事：
          - 不点输入框 / 不点占位文字：多余的一下，还可能点偏；
          - 不用逐字符投递（WM_CHAR 一个一个敲）：慢、易漏字，
            用户原话「不要用逐字符投递，何必这么麻烦」；
          - 不用 Ctrl+A 清空：物理 Ctrl 没按下时游戏会当成字母 A，
            兑换码前面凭空多一个 "a"（实测踩过）。
        """
        # 0) 输入框必须是空的。
        #    框里还留着上一个码时，粘贴图标可能不出现，或者会把新码接在
        #    旧码后面（那必然是无效码）—— 所以先关掉弹窗重开一个空的。
        if self._field_is_empty() is False:
            self.log("输入框里还留着上一个码，关掉弹窗重开一个空的", LogLevel.INFO)
            self._close_redeem_dialog()
            if not self._ensure_redeem_dialog():
                return False
            if self._field_is_empty() is False:
                self.log("重开后输入框仍不是空的，放弃本次输入（避免拼出 旧码+新码）",
                         LogLevel.ERROR)
                return False

        # 1) 整串兑换码写进系统剪贴板
        if not self.input.set_clipboard(code):
            self.log("写入系统剪贴板失败，无法用粘贴图标填码", LogLevel.ERROR)
            return False

        # 2) 点粘贴图标 —— 游戏自己从剪贴板读，整串一次进框
        if not self._click_paste_icon():
            return False

        # 3) 校验：占位文字「请输入兑换码」消失 = 框里已经有字了
        #    （粘贴成功时占位文字会被真实内容顶掉，这是最直接的信号）
        deadline = time.time() + 2.0
        while time.time() < deadline and not self._stop.is_set():
            empty = self._field_is_empty()
            if empty is False:
                self.log("已用剪贴板粘贴填入兑换码", LogLevel.OK)
                return True
            if empty is None:
                # 没有占位文字模板，判断不了 —— 点了粘贴图标就按成功算
                self.log("已点粘贴图标（没有占位文字模板，无法校验）", LogLevel.INFO)
                return True
            time.sleep(0.2)
        self.log("点粘贴图标后输入框仍是空的（粘贴没生效），放弃本次输入",
                 LogLevel.ERROR)
        return False

    def _ensure_redeem_dialog(self) -> bool:
        """确保兑换码弹窗是开着的。

        为什么需要：兑换失败后我们会把弹窗关掉（点「取消」），
        下一个码就得重新点开「兑换码」入口 —— 否则没有输入框可填。
        """
        if self._dialog_open():
            return True
        self.log("兑换码弹窗已关闭，重新点开「兑换码」入口", LogLevel.INFO)
        if self._tap_safe("redeem_button"):
            # 等弹窗真的出现：空的新弹窗会显示占位文字「请输入兑换码」
            if self.vision.wait_template("input_box", timeout=3).ok:
                return True
            if self._dialog_open():
                return True
        self.log("重新打开兑换码弹窗失败", LogLevel.ERROR)
        return False

    def redeem_one(self, code: str) -> str:
        """兑换单个码，返回值有 7 种：

        =======  ==========================================================
        success  游戏提示「兑换成功」
        failed   **游戏明确判定码有问题**（无效兑换码 / 已过期）——只有这两种算失败
        skipped  已使用过 / 已兑换过同类奖励（码没坏，不用重试）
        blocked  撞到限流，整个任务必须停下
        stopped  用户按了停止
        error    **技术性失败**：弹窗没打开 / 码没填进去 / 确认按钮没点到。
                 根本没提交给服务器 → 不算失败、不消耗码，可安全重试
        unknown  已提交，但超时没认出结果提示 → 结果未知，
                 不算失败，码留在待兑换库（下次再兑；若其实成功了，游戏会回「已使用」）
        =======  ==========================================================

        为什么要区分（2026-11-20 用户实测提的 bug）：
        以前上面 error/unknown 这几种情况都直接 `return "failed"`，界面
        「失败」就 +1。可界面上明明写着「失败 = 无效兑换码 / 已过期（码本身
        有问题）」，用户看到 3 个失败、去已用列表却一条都没有 —— 因为那几个码
        **压根没提交**。统计口径必须和文案一致。
        """
        if self._stop.is_set():
            return "stopped"
        if codebook.is_used(code, _current_account_id()):
            self.log(f"跳过已使用: {code}", LogLevel.INFO)
            return "skipped"

        self.log(f"正在兑换: {code}", LogLevel.INFO)
        if not self._ensure_redeem_dialog():
            self._log_interference_hint()
            return "error"
        # 提交前先看一眼有没有限流红条 —— 弹窗里可能还留着上一轮的提示。
        # 此时点了「确认」也是白点（服务器直接拒），不如立刻停。
        if self._check_blocked():
            return "blocked"
        if not self._fill_code(code):
            self._log_interference_hint()
            return "error"
        time.sleep(0.4)
        self._sleep("delay_after_input")
        if not self._tap_retry("confirm", "「确认」按钮", tries=3):
            self._log_interference_hint()
            return "error"
        # 服务器已经收到这次提交 → 计入今日尝试额度
        # （游戏限的是「尝试次数」，成功的码也占一个名额）
        daily_limiter.record_attempt(code, account=_current_account_id())
        return self._judge_result(code)

    def _log_interference_hint(self) -> None:
        """定位失败时，如果鼠标正停在游戏窗口里，提醒一句「可能是你碰了游戏」。

        为什么要有：真后台的边界是「你别去操作游戏」。游戏在前台时你移动鼠标，
        会让按钮高亮/出现游戏内光标，模板匹配分数会从 0.95 掉到 0.65 左右，
        于是定位失败。这不是程序的锅，但日志里必须说清楚，否则用户以为软件坏了。
        """
        try:
            from . import winctrl
            w = self._window
            if w is None:
                return
            cx, cy = winctrl.get_cursor_pos()
            l, t, r, b = winctrl.get_window_rect(w.hwnd)
            if l <= cx <= r and t <= cy <= b:
                self.log(
                    "提示：鼠标当前停在游戏窗口内。游戏在前台时移动鼠标会让按钮高亮/"
                    "出现游戏内光标，导致模板匹配分数下降——运行期间尽量不要操作游戏，"
                    "或把鼠标移到窗口外。", LogLevel.WARN)
        except Exception:
            pass

    def _check_blocked(self) -> bool:
        """检查画面上有没有「今日尝试次数过于频繁」的限流红条。

        命中 = 今天的兑换次数已经被服务器用完，后面所有码都兑不了。
        必须整个任务停下（不是跳过当前码继续）。

        模板不存在时直接返回 False —— 没模板就当没有这个功能，
        不能因为缺模板把正常流程卡死。
        """
        if not (TPL_DIR / f"{self.BLOCKED_TEMPLATE}.png").exists():
            return False
        try:
            # 红条淡入的中间帧可能"像"模板，必须连续多帧都命中才算撞墙
            r = self.vision.find_stable(self.BLOCKED_TEMPLATE)
        except Exception:
            return False
        if not r.ok:
            return False
        self.log(f"检测到游戏限流提示：{self.BLOCKED_TEXT}", LogLevel.ERROR)
        self._save_result_shot("blocked")
        return True

    def _save_result_shot(self, tag: str = "last_result") -> None:
        """保存当前游戏画面，方便事后核对到底是成功还是无效。

        存完顺手清理一次：`logs/` 里只留最近 N 张结果截图（默认 50，
        配置 `storage.keep_result_shots`，填 0 = 不清理）。这些图单张
        0.7~1.2 MB，一个码一张，长期跑会攒到几百 MB。
        """
        d = ROOT / "logs"
        try:
            d.mkdir(parents=True, exist_ok=True)
            # 兑换码可能含 \ / : * ? " < > | 等字符，直接拼文件名会写失败
            # （cv2.imwrite 静默返回 False，截图悄悄丢了），含 .. 还能写到
            # logs 外面去。统一清洗成安全文件名。
            safe = re.sub(r'[\\/:*?"<>|\s]+', "_", str(tag or "last_result")).strip("._")
            if not safe:
                safe = "last_result"
            self.screen.save(d / f"{safe[:80]}.png")
        except Exception:
            pass
        try:
            keep = int(config.get("storage.keep_result_shots", DEFAULT_KEEP_SHOTS) or 0)
            removed = prune_shots(d, keep)
            if removed > 0:
                self.log(f"已清理 {removed} 张较旧的结果截图（仅保留最近 {keep} 张）",
                         LogLevel.INFO)
        except Exception:
            pass   # 清理失败绝不能影响兑换流程

    # 结果提示模板 -> (判定结果, 展示文字, 日志级别, 记录到码库的结果类型)
    # 顺序有意义：先判成功（成功弹窗是独立的白底弹窗，不会与红条混淆），
    # 再判各种红条失败提示。
    # 第 4 项是写进 used_codes.json 的 result 字段，界面按它给已用记录上色。
    RESULT_TEMPLATES = [
        ("result_success",  "success", "兑换成功", LogLevel.OK, "success"),
        ("result_used",     "skipped", "该兑换码已使用过", LogLevel.WARN, "used"),
        ("result_typeused", "skipped", "已兑换过同类奖励", LogLevel.WARN, "typeused"),
        ("result_expired",  "failed",  "兑换码已过期", LogLevel.ERROR, "expired"),
        ("result_invalid",  "failed",  "无效兑换码", LogLevel.ERROR, "invalid"),
    ]

    # 「撞墙」提示：游戏说今天尝试次数用完了，再兑也没用，必须停下来。
    # 这条红条和上面的失败红条**不是一回事**：
    #   - 失败红条：这个码不行，换下一个码还能继续；
    #   - 撞墙红条：服务器在限流，**后面所有码都兑不了**，必须整个任务停下。
    # 所以它单独判、单独处理（见 _judge_result / _check_blocked）。
    BLOCKED_TEMPLATE = "result_too_frequent"
    BLOCKED_TEXT = "今日尝试次数过于频繁，请于服务器时间次日04:00后再尝试"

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
        available = [(t, o, m, lv, k) for t, o, m, lv, k in self.RESULT_TEMPLATES
                     if (TPL_DIR / f"{t}.png").exists()]
        if not available:
            # 一个结果模板都没有：不能凭「弹窗关了」就记成功 ——
            # 用户自己按 ESC、或红条把布局顶歪导致弹窗消失，都会被误记成成功，
            # 码被移出待兑换库再也不试了。宁可记 unknown 保留在库里。
            timeout = float(config.get("redeem.per_code_timeout", 12))
            deadline = time.time() + timeout
            while time.time() < deadline and not self._stop.is_set():
                if not self._dialog_open():
                    self.log(f"兑换弹窗已关闭，但没有结果模板，无法确认是否成功: {code}",
                             LogLevel.WARN)
                    self._save_result_shot(f"result_{code}")
                    return "unknown"
                time.sleep(0.3)
            self.log(f"提交后 {timeout:g} 秒内没有结果提示: {code}", LogLevel.WARN)
            self._save_result_shot()
            self._close_redeem_dialog()
            return "unknown"

        timeout = float(config.get("redeem.per_code_timeout", 12))
        deadline = time.time() + timeout
        while time.time() < deadline and not self._stop.is_set():
            # 先看是不是撞墙了。撞墙红条和普通失败红条**长得一样**（红底白字），
            # 但含义完全不同：撞墙 = 服务器限流，后面所有码都兑不了，
            # 整个任务必须停下，绝不能当普通失败继续换下一个码。
            if self._check_blocked():
                self._close_redeem_dialog()
                return "blocked"
            for tpl, outcome, label, lvl, kind in available:
                r = self.vision.find_template(tpl)
                if r.ok:
                    # 单帧只是候选，补帧确认后再认定为结果（防色块/动画误判）
                    r = self.vision.find_stable(tpl)
                if r.ok:
                    self.log(f"{label}: {code}", lvl)
                    self._save_result_shot(f"result_{code}")
                    # 记录结果类型：界面按它给已用记录着色（成功/已使用/过期/无效…）
                    codebook.record(code, kind, account=_current_account_id())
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
        return "unknown"

    def _close_success_dialog(self) -> None:
        """关闭「兑换成功」提示弹窗（白底、只有一个「确认」按钮）。

        注意（实测）：成功弹窗的「确认」与兑换码输入弹窗的「确认」在游戏里
        **完全同位置、同样式**（都是白底黑色药丸），像素一模一样，模板无法
        区分二者。唯一的可靠信号是：**兑换码输入弹窗整体消失**了
        （它的「取消」按钮不见了）。
        所以这里先等兑换码弹窗不见，再去点那个「确认」，避免点到还在淡出的
        旧弹窗上的确认（那会导致空码被再次提交、弹一个"无效兑换码"）。
        """
        deadline = time.time() + 3.0
        while time.time() < deadline and not self._stop.is_set():
            try:
                if not self._dialog_open():
                    break
            except Exception:
                break
            time.sleep(0.2)
        if not self._tap_safe("result_success_confirm"):
            # 模板没命中时**不能盲点坐标**：弹窗可能已经自己消失，
            # 那一点击就砸在游戏世界里（角色乱动/误触按钮）。
            # 改用 ESC 关弹窗 —— ESC 对「兑换提示」弹窗同样有效，且无副作用。
            self.log("没识别到成功弹窗的确认按钮，改用 ESC 关闭", LogLevel.WARN)
            self.input.press("esc")
        self._sleep("delay_after_click")

    def _close_redeem_dialog(self) -> None:
        """关闭兑换码输入弹窗（点左侧「取消」；点不掉就按 ESC）。"""
        try:
            if self._dialog_open():
                if not self._tap_safe("cancel_button"):
                    self.input.press("esc")
                self._sleep("delay_after_click")
                # 还关不掉（红条把布局顶歪，点空了）就按 ESC 兜底
                if self._dialog_open():
                    self.input.press("esc")
                    self._sleep("delay_after_click")
        except Exception:
            pass

    # ---------- 阶段3：领取奖励 ----------
    def claim_rewards(self) -> bool:
        """兑换结束后逐级 ESC 回到终端页 → 邮件 → 点「全部领取」。

        规则（用户实测确认，2026-11-19）：
          - 奖励邮件是**立刻就下发到邮箱**的，不存在「邮件还在路上」这种情况；
          - 所以进到邮件页**看一眼**就行：看到「全部领取」→ 点掉；
            看到「暂无邮件」（邮箱里什么都没有）→ **不点**，直接结束；
          - 每批兑换码跑完都要走这一步（哪怕这批没成功过 —— 邮箱里
            可能还躺着上一批没领的奖励）。

        返回 True = 点了「全部领取」；False = 没点（原因都写进日志了）。
        """
        if not config.get("redeem.auto_claim_mail", True):
            self.log("已关闭「自动领取邮件奖励」，跳过领奖", LogLevel.INFO)
            return False
        self.log("前往邮件查看奖励…", LogLevel.INFO)
        # 弹窗 → 其他设置 → 设置 → 终端页（邮件图标是终端页底栏元素）
        # 注意：用户中途点了停止也要尽量走到终端页领奖 —— 奖励已经发出去了，
        # 不领就白费。所以这里**不受停止标志限制**，但最多按 6 次 ESC。
        for i in range(6):
            if self.vision.find_template("mail_entry").ok:
                break
            self.input.press("esc")
            time.sleep(0.8)
        if not self.vision.find_template("mail_entry").ok:
            self.log("未能回到终端页（没找到邮件图标），跳过领取奖励", LogLevel.WARN)
            return False
        if not self._tap_safe("mail_entry"):
            self.log("点不开「邮件」图标，跳过领取奖励", LogLevel.WARN)
            return False
        return self._claim_in_mail_page()

    def _claim_in_mail_page(self) -> bool:
        """在邮件页点「全部领取」。

        判定依据（模板实测，真实样本图见 docs/samples/）：
          - claim_all  ——「全部领取」按钮，邮箱里有待领奖励时必然出现（实测 0.997）
          - mail_empty ——「暂无邮件」，说明邮箱里**什么都没有** → **不点**

        ⚠️ 奖励邮件是**立刻到**的（用户实测确认），所以这里不存在
        「等邮件到达」的问题。之所以还要短暂轮询，是因为刚点进邮件页时
        画面可能还没渲染完 —— 那一刻既匹配不到「全部领取」也匹配不到
        「暂无邮件」，两个都不中就再等 0.6 秒看一眼。

        判定到「暂无邮件」后会再给一次短暂缓冲（默认 3 秒）复查，
        确认确实没有待领奖励才收工，避免页面刚打开那一瞬间的误判。

        用户按了停止时的区别：只给一小段等待时间快速试一次，
        拿到就点；拿不到就走，不让停止指令卡住太久。
        """
        has_empty_tpl = (TPL_DIR / "mail_empty.png").exists()
        stopped = self._stop.is_set()
        timeout = float(config.get("redeem.claim_wait_timeout", 15))
        settle = float(config.get("redeem.claim_settle_delay", 3))
        if stopped:
            timeout = min(timeout, settle)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.vision.find_template("claim_all").ok:
                if not self._tap_safe("claim_all"):
                    self.log("「全部领取」按钮定位失败，放弃领取", LogLevel.ERROR)
                    return False
                self.log("已点击「全部领取」，奖励已收进背包", LogLevel.OK)
                self._save_result_shot("claimed")
                return True
            if has_empty_tpl and self.vision.find_stable("mail_empty").ok:
                # 刚打开邮件页那一瞬可能还没刷新完，给一次缓冲再复查
                self.log("邮箱里没有待领取的奖励，稍后再确认一次…", LogLevel.INFO)
                end = time.time() + settle
                while time.time() < end:
                    time.sleep(0.5)
                    if self.vision.find_template("claim_all").ok:
                        if not self._tap_safe("claim_all"):
                            self.log("「全部领取」按钮定位失败，放弃领取",
                                     LogLevel.ERROR)
                            return False
                        self.log("已点击「全部领取」，奖励已收进背包", LogLevel.OK)
                        self._save_result_shot("claimed")
                        return True
                self.log("邮箱里什么都没有（「暂无邮件」），没有「全部领取」可点，"
                         "跳过领奖", LogLevel.INFO)
                return False
            time.sleep(0.6)
        # 两个模板都没匹配上：可能是邮件页没加载出来，也可能按钮位置变了。
        # 存一张图，方便用户事后核对。
        self._save_result_shot("mail_page")
        self.log(f"等了 {timeout:g} 秒，既没看到「全部领取」也没看到「暂无邮件」，"
                 "未能领取奖励。画面已存到 logs/mail_page.png", LogLevel.WARN)
        return False

    def run(self, server: str = "cn") -> Dict[str, int]:
        # 抢占代次：只有拿到最新代次的线程才有资格改状态。
        # 这样即使旧线程还没收尾就又启动了新任务，旧线程也会立刻发现
        # 「我不是当前任务了」而安静退出，不会去动剪贴板、窗口和状态。
        with self._seq_lock:
            self._run_seq += 1
            my_seq = self._run_seq
        self.state = State.RUNNING
        self._stop.clear()
        self.stats = {"success": 0, "failed": 0, "skipped": 0}
        self.abnormal = 0
        self.log("===== 开始兑换任务 =====", LogLevel.INFO)
        # 兑换码要借系统剪贴板传给游戏，先把用户原来的剪贴板存一份，任务结束还回去
        try:
            from . import winctrl
            self._clip_backup = winctrl.get_clipboard_text()
        except Exception:
            self._clip_backup = ""
        try:
            # F10 全局热键停止（后台也能用）
            from . import winctrl
            self._hotkey = winctrl.HotkeyManager(on_stop=self.stop,
                                                 key=str(config.get("window.stop_hotkey", "f10")))
            if self._hotkey.start():
                self.log("全局热键已启用：按 F10 可随时停止任务", LogLevel.INFO)

            # 0.4.0 起只有真后台一条路：截图按游戏窗口（PrintWindow），
            # 点击/按键/滚动全部 PostMessage 投递，绝不碰真实鼠标键盘。
            # 找不到窗口必须终止——绝不退回整屏截图/真实鼠标。
            if not self._setup_background():
                self.log("后台模式初始化失败，任务终止", LogLevel.ERROR)
                return self.stats

            if not self.open_redeem_panel():
                self.log(
                    "进入兑换界面失败，任务终止。最常见的原因是**运行期间你在游戏里操作了鼠标**"
                    "（按钮高亮/滚轮被游戏吃掉/弹窗被点掉）—— 请把游戏窗口放到后面，不要在前台操作，"
                    "再点一次「立即兑换」即可。", LogLevel.ERROR)
                return self.stats

            pending = codebook.pending(server=server, skip_used=True,
                                       account=_current_account_id())
            # 每日上限：游戏限的是「今日尝试次数」（弹窗原话「今日尝试次数过于频繁，
            # 请于服务器时间次日04:00后再尝试」），所以**每提交一次兑换就占一个名额**，
            # 成功/失败/无效都算。默认 0 = 不限，可在设置里填一个上限。
            daily_limit = int(config.get("redeem.daily_limit", 0) or 0)
            used_today = daily_limiter.count()
            if daily_limit > 0:
                self.log(
                    f"今日已尝试兑换 {used_today}/{daily_limit} 次"
                    f"（每天最多尝试 {daily_limit} 次，成功和失败都占名额）", LogLevel.INFO)
                if used_today >= daily_limit:
                    self.log(
                        f"今日兑换次数已达上限 {daily_limit} 次，任务不再执行。"
                        "剩余兑换码保留在待兑换库，明天可继续", LogLevel.WARN)
                    return self.stats
            interval = float(config.get("redeem.interval_between_codes", 5.0))
            self.log(f"待兑换 {len(pending)} 个码，每个间隔 {interval:g} 秒", LogLevel.INFO)
            for idx, item in enumerate(pending):
                if self._stop.is_set() or self._superseded(my_seq):
                    break
                # 每轮都重新检查上限（尝试一次就 +1，所以这里动态判断）
                if daily_limit > 0 and daily_limiter.count() >= daily_limit:
                    self.log(
                        f"今日已达 {daily_limit} 次上限，停止兑换。"
                        "剩余兑换码保留在待兑换库", LogLevel.OK)
                    break
                code = item["code"]
                outcome = self.redeem_one(code)
                # 技术性失败（弹窗没开 / 没填进去 / 确认没点到）说明**根本没提交**，
                # 属于可恢复的临时问题（常见于用户此时在游戏里动了鼠标），
                # 自动重试一次：重开弹窗、重新填码，绝大多数情况一次就好。
                if outcome == "error" and not self._stop.is_set():
                    self.log(f"上一个码没提交成功（界面没准备好），重试一次: {code}",
                             LogLevel.WARN)
                    time.sleep(1.0)
                    outcome = self.redeem_one(code)
                if outcome == "stopped":
                    break
                if outcome == "blocked":
                    # 撞到游戏限流：服务器今天不再受理任何兑换。
                    # 剩余的码**不标记为已用**，全部留在待兑换库里，明天接着兑。
                    # 当前这个撞墙的码**不会**被标记已用，同样留在待兑换库里，
                    # 所以它也算「剩余」，明天会连它一起重试。
                    remaining = len(pending) - idx
                    self.log(
                        f"游戏提示「{self.BLOCKED_TEXT}」—— "
                        f"今天的兑换次数已经用完，任务已暂停。"
                        f"剩余 {remaining} 个兑换码保留在待兑换库"
                        "（未标记为已用），服务器时间次日 04:00 后可继续兑换",
                        LogLevel.ERROR)
                    self.on_blocked_reached(remaining)
                    break
                # 统一在这里计数：无论成功/失败/跳过都只算一次。
                # 同时回调界面统计框（待兑换 = n - 已出结果数）。
                # ⚠️ 回调要放在「达到上限 break」之前——否则最后那个码的结果
                #    不会进界面统计框（0.4.0 复查修掉的计数漏更）。
                #
                # ⚠️ error / unknown **不进这四个框**（2026-11-20 用户实测）：
                #    「失败」的定义是「游戏判定码无效/已过期」，而这两种情况
                #    根本没拿到游戏结果，算进失败会让统计与文案自相矛盾。
                if outcome in ("error", "unknown"):
                    self.abnormal += 1
                    if outcome == "error":
                        self.log(
                            f"{code} 没能提交（界面没准备好），码已保留在待兑换库，"
                            "可以稍后重试", LogLevel.ERROR)
                    else:
                        self.log(
                            f"{code} 已提交但没认出结果提示，码已保留在待兑换库；"
                            "若其实兑换成功了，下次会提示「已使用」", LogLevel.WARN)
                    if self.on_abnormal_result is not None:
                        self.on_abnormal_result(outcome)
                else:
                    if outcome in self.stats:
                        self.stats[outcome] += 1
                    if self.on_result is not None:
                        self.on_result(outcome)
                # 尝试次数在 redeem_one 提交成功时已经记过了，这里只报进度
                total = daily_limiter.count()
                self.log(
                    f"今日已尝试兑换 {total}/{daily_limit if daily_limit > 0 else '不限'} 次",
                    LogLevel.INFO)
                if daily_limit > 0 and total >= daily_limit:
                    self.log(
                        f"今日 {daily_limit} 次上限已达成，剩余码不再尝试"
                        "（剩余码保留在待兑换库）", LogLevel.OK)
                    self.on_daily_limit_reached(total, daily_limit)
                    break
                if outcome == "failed" and config.get("redeem.stop_on_failure", False):
                    self.log("遇到失败且已开启「失败即停止」，终止任务", LogLevel.WARN)
                    break
                # 码间间隔（最后一个不等待），每 0.5s 检查停止响应
                if idx < len(pending) - 1 and interval > 0:
                    self.log(f"等待 {interval:g} 秒后兑换下一个…", LogLevel.INFO)
                    deadline = time.time() + interval
                    while time.time() < deadline and not self._stop.is_set():
                        time.sleep(0.5)
            # 领奖：**每批兑换跑完都去邮箱看一眼**（用户规则）。
            # 有「全部领取」就点掉；邮箱是空的（没有可领的）就不点。
            # 即使中途按了停止 / 撞墙了也要去 —— 成功的码奖励已经发到邮箱，
            # 不领就是白白浪费。
            self.claim_rewards()
            self.log(
                f"===== 任务结束：成功 {self.stats['success']} / 失败 {self.stats['failed']} / 跳过 {self.stats['skipped']}"
                f"{f' / 未完成 {self.abnormal}' if self.abnormal else ''} =====",
                LogLevel.OK,
            )
            if self.abnormal:
                self.log(
                    f"有 {self.abnormal} 个码没拿到游戏结果（不是失败，也没有消耗额度），"
                    "已原样保留在待兑换库；再点一次「立即兑换」就会重新尝试",
                    LogLevel.WARN)
        except PermissionError as e:
            # 权限不足（游戏以管理员运行、工具不是）→ 给一句人话，不打堆栈
            self.log(f"任务中止：{e}", LogLevel.ERROR)
        except Exception as e:
            # 带完整堆栈：出错时能直接看出是哪一步炸的（只打 e 的话很难查）
            import traceback
            self.log(f"任务异常: {e}", LogLevel.ERROR)
            self.log(traceback.format_exc(), LogLevel.ERROR)
        finally:
            if self._superseded(my_seq):
                # 已经被新任务顶掉了：只收自己的尾，绝不动共享状态
                # （否则会把新任务的状态写回 IDLE、还会还原掉新任务正在用的剪贴板）。
                if self._hotkey is not None:
                    try:
                        self._hotkey.stop()
                    except Exception:
                        pass
                    self._hotkey = None
                return self.stats
            self._restore_clipboard()
            self._reset_mode()
            if self._hotkey is not None:
                self._hotkey.stop()
                self._hotkey = None
            self.state = State.IDLE
        return self.stats

    def _restore_clipboard(self) -> None:
        """把用户原来的剪贴板内容还回去（别把人家剪的东西弄丢了）。"""
        if not self._clip_backup:
            return
        try:
            from . import winctrl
            if winctrl.get_clipboard_text() != self._clip_backup:
                winctrl.set_clipboard_text(self._clip_backup)
                self.log("已把你原来的剪贴板内容还回去", LogLevel.INFO)
        except Exception:
            pass


# 预览/截图辅助：给 GUI 调用
def snapshot(path: Path, detail: dict | None = None) -> bool:
    """截取当前画面供界面预览（0.4.0 起只有真后台一种模式）。

    优先截【鸣潮游戏窗口】——这样你看到的预览就是程序识别时用的同一块画面。
    找不到游戏窗口 / 窗口最小化：直接报错（不退回整屏，避免拍到工具自己）。
    """
    info = detail if isinstance(detail, dict) else {}
    s = Screen()
    info.update(mode="background", target=None, error=None)
    from . import winctrl
    kw = str(config.get("window.title_keyword", "鸣潮"))
    win = winctrl.find_window(kw)
    if win is None:
        cands = winctrl.list_candidates(kw)
        names = "、".join(c["title"] for c in cands) or "无"
        info["error"] = (
            f"未找到游戏窗口（关键字：{kw}；命中的窗口：{names}）。"
            "请检查设置里的窗口标题关键字，并确认游戏已启动。"
        )
        return False
    if winctrl.is_minimized(win.hwnd):
        info["error"] = "游戏窗口已最小化，请先还原（后台模式不能最小化窗口）"
        return False
    s.window_hwnd = win.hwnd
    info["target"] = f"鸣潮游戏窗口（{win.title}）"

    ok = s.save(path)
    info["method"] = getattr(winctrl, "LAST_CAPTURE_METHOD", "none")
    if ok and info["method"] == "dxcam":
        info["warning"] = (
            "窗口直抓不可用（多半是游戏以管理员运行、工具不是），已回退为抓屏；"
            "画面可能被前面的窗口挡住。请以管理员身份运行本程序"
            "（exe 双击会弹 UAC 选「是」；源码运行则右键「启动工具.bat」→ 以管理员身份运行）。"
        )
    if not ok:
        info["error"] = (
            "截图失败：窗口画面无法捕获。请确认游戏未最小化、系统未锁屏；"
            "若游戏是管理员权限，请以管理员身份运行本程序"
            "（exe 双击会弹 UAC 选「是」；源码运行则右键「启动工具.bat」→ 以管理员身份运行）。"
        )
    return ok
