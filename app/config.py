# -*- coding: utf-8 -*-
"""配置管理：加载 / 保存 config.yaml，提供默认值与热更新。"""
from __future__ import annotations

import copy
import json
import re
import threading
from pathlib import Path
from typing import Any, Dict

import yaml

from .paths import ROOT, default_config_path  # 打包成 exe 后也能定位到数据目录
CONFIG_PATH = ROOT / "config.yaml"
# 兼容旧代码里的引用；真正定位请用 default_config_path()（会同时找包内那份）
DEFAULT_CONFIG_PATH = ROOT / "config.default.yaml"


DEFAULTS: Dict[str, Any] = {
    # 兑换流程相关
    "redeem": {
        "server": "cn",                 # cn=国服, global=国际服（仅用于码库过滤/记录）
        "delay_after_click": 0.45,      # 每次点击后的等待秒数
        "delay_after_input": 0.35,      # 输入兑换码后的等待秒数
        "per_code_timeout": 12,         # 单个兑换码最长处理秒数
        "interval_between_codes": 5.0,  # 每个兑换码之间的间隔秒数（游戏要求，默认5秒）
        "daily_limit": 0,               # 每天最多提交多少次兑换；0=不限（一直试到撞墙，实测约 15 次）
        "scroll_down_steps": 6,         # 进入其他设置页后向下滚动的格数（找底部兑换码入口）
        "stop_on_failure": False,       # 遇到失败是否停止
        "recognition_threshold": 0.82,  # 模板匹配阈值
        "confirm_frames": 2,            # 多帧确认：连续 N 帧命中才认定（防弹窗淡入误判），1=关闭
        # 兑换码一律走「剪贴板 + 游戏自带粘贴图标」自动完成，无需开关
        "auto_claim_mail": True,        # 每批兑换跑完都去邮箱点「全部领取」（没有就不点）
        "claim_wait_timeout": 15,        # 领奖时最多等多少秒让邮件页渲染出「全部领取」/「暂无邮件」
        "claim_settle_delay": 3,         # 判定「暂无邮件」后，再等几秒复查一次（防页面刚开的误判）
    },
    # 窗口与截图
    "window": {
        "title_keyword": "鸣潮",        # 游戏窗口标题关键字
        # 观察开关：任务开始时把鸣潮窗口切到前台，方便盯着看。
        # 只是"看"，不影响后台流程 —— 截图/点击仍走窗口消息，不碰鼠标键盘。
        "foreground_when_running": False,
        "stop_hotkey": "f10",           # 全局停止热键（后台可用）
    },
    # 界面
    "ui": {
        "theme": "light",              # 首次打开的主题（light / dark）；用户手动切过之后以界面为准
        "port": 8759,
        "open_browser": True,
        "close_action": "quit",  # 点窗口×的行为：quit=直接退出程序 / tray=隐藏到托盘
        # 悬浮窗的两个**自动**行为。注意这里**没有**「总开关」：
        # 界面上的「▣ 悬浮窗」按钮是手动开关，随时可用，不受这两项影响。
        "floatlog_auto_show": True,  # 任务开始时自动打开悬浮窗
        "floatlog_auto_hide": True,  # 任务停止/结束后自动隐藏悬浮窗
    },
    # 本地文件（logs/ 的清理策略）
    "storage": {
        # logs/ 里最多保留多少张结果截图。一个码一张、单张 0.7~1.2 MB，
        # 50 张约 35 MB，够回看最近三四天的全部兑换记录；填 0 = 不清理
        "keep_result_shots": 50,
    },
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _scalar(value: Any) -> str:
    """把单个值渲染成 YAML 标量。只有必要的时候才加引号。"""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    s = str(value)
    if (not s or s.strip() != s
            or any(ch in s for ch in ":#{}[],&*!|>%@`\"'\n\r\t")
            or s.lower() in ("true", "false", "null", "yes", "no", "on", "off", "~")
            or re.fullmatch(r"[-+]?\d+(\.\d+)?", s)):
        return json.dumps(s, ensure_ascii=False)
    return s


def _render_with_comments(data: dict, template: str) -> str:
    """以带中文注释的 config.default.yaml 为骨架，把值替换成当前配置。

    为什么不直接 `yaml.safe_dump(self.data)`：那样会把默认文件里的中文注释
    全部冲掉，用户第一次点「保存设置」就拿到一份没有任何说明的配置，
    与 README / ensure_config_file() 承诺的「带注释」不符。
    这里逐行替换 `key: value` 的值部分，行尾注释原样保留。
    """
    out: list[str] = []
    stack: list[str] = []
    for line in template.splitlines():
        m = re.match(r"^(\s*)([A-Za-z_][\w-]*)\s*:\s*(.*)$", line)
        if not m:
            out.append(line)          # 注释行 / 空行 / 看不懂的行：原样保留
            continue
        indent, key, rest = m.groups()
        stack = stack[:len(indent) // 2]
        node: Any = data
        for part in stack + [key]:
            if not isinstance(node, dict) or part not in node:
                node = None
                break
            node = node[part]
        if node is None:
            out.append(line)
            continue
        cm = re.search(r"\s+#.*$", rest)
        comment = cm.group(0) if cm else ""
        if isinstance(node, dict):
            out.append(f"{indent}{key}:{comment}")
            stack = stack + [key]
        else:
            out.append(f"{indent}{key}: {_scalar(node)}{comment}")
    # 模板里没有、但 data 里存在的键（用户手改过 yaml，或旧版本留下的键）
    # 必须补到末尾 —— 否则 save() 的 round-trip 校验会失败，
    # 退回到 safe_dump，把整份配置的中文注释全部冲掉。
    known = _known_paths(template)
    extra = _collect_extra(data, known)
    if extra:
        out.append("")
        out.append("# ---- 以下为模板之外的自定义键（自动保留）----")
        for path, val in extra:
            out.append(f"{path}: {_scalar(val)}")
    return "\n".join(out).rstrip() + "\n"


def _known_paths(template: str) -> set:
    """模板里出现过的点号路径集合，如 {"ui.theme", "redeem.daily_limit"}。"""
    known: set = set()
    stack: list[str] = []
    for line in template.splitlines():
        m = re.match(r"^(\s*)([A-Za-z_][\w-]*)\s*:", line)
        if not m:
            continue
        indent, key = m.groups()
        stack = stack[:len(indent) // 2]
        parts = stack + [key]
        known.add(".".join(parts))
        # 只有后面还有更深缩进的键时它才算父节点，这里统一压栈，
        # 多余的路径在 _collect_extra 里按实际数据存在性过滤。
        stack = parts
    return known


def _collect_extra(data: dict, known: set, prefix: str = "") -> list:
    """列出 data 里存在、但模板里没有的叶子键（点号路径 + 值）。"""
    out: list = []
    for k, v in (data or {}).items():
        path = f"{prefix}{k}"
        if isinstance(v, dict):
            out.extend(_collect_extra(v, known, prefix=path + "."))
        elif path not in known:
            out.append((path, v))
    return out


def ensure_config_file(path: Path = CONFIG_PATH) -> bool:
    """首次运行时把「默认配置」原样抄一份成 `config.yaml`。

    为什么要抄而不是直接 `yaml.safe_dump(DEFAULTS)`：默认文件里全是中文注释，
    `safe_dump` 会把注释全丢掉，用户拿到手就是一堆没有说明的键值对。
    这里按**文本**复制，注释一并保留。返回 True 表示这次新建了文件。

    打包成 exe 后，默认配置在包内（只读），exe 同级没有；
    `default_config_path()` 会先把包内那份复制出来，这里再抄成 config.yaml。
    """
    try:
        if path.exists():
            return False
    except OSError:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        src = default_config_path()
        if src is not None:
            path.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        else:
            path.write_text(
                yaml.safe_dump(DEFAULTS, allow_unicode=True, sort_keys=False),
                encoding="utf-8")
        return True
    except Exception:
        return False


# 最近一次 load() 是否发现 config.yaml 读坏了。
# 读坏时程序只能用默认值继续跑（总比起不来强），但必须让用户知道
# 「你改的设置没生效」—— 否则界面不报错、设置无声丢失，没人查得出原因。
# 界面/日志可读这个标志给出提示。
LOAD_ERROR: str = ""


# 配置里读不出来的值（填了非数字之类）。由 Config._coerce 写入，
# 界面日志（server.log_snapshot）会把它取走并显示给用户 —— 否则
# 「填错一个字 → 软件看起来卡死」这件事永远没人查得出来。
BAD_VALUES: list[str] = []


class Config:
    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self._lock = threading.RLock()
        self.data: Dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        global LOAD_ERROR
        LOAD_ERROR = ""
        # 重新加载后旧的「填错」告警就不再相关了（用户可能已经改好）
        BAD_VALUES.clear()
        disk: Dict[str, Any] = {}
        src = self.path if self.path.exists() else default_config_path()
        if src is not None and src.exists():
            try:
                with open(src, "r", encoding="utf-8") as f:
                    disk = yaml.safe_load(f) or {}
            except Exception as e:
                # config.yaml 读坏了（多半是手改时缩进/引号写错）。
                # 以前这里直接 disk = {} 静默回退默认值：用户明明设了
                # daily_limit=5，软件却按 0（不限）跑，界面不报错，
                # 设置就这么无声丢了。codes/daily/blocked 读坏都会留
                # .corrupt 备份，这里补齐同一套做法，并把原因记下来。
                disk = {}
                if src == self.path:
                    LOAD_ERROR = f"config.yaml 无法解析（{e}）"
                    try:
                        bak = self.path.with_suffix(self.path.suffix + ".corrupt")
                        if not bak.exists():
                            self.path.replace(bak)
                        else:
                            self.path.replace(
                                self.path.with_suffix(self.path.suffix + ".corrupt2"))
                    except OSError:
                        pass
                    try:
                        import logging
                        logging.getLogger("wuwa").error(
                            "config.yaml 解析失败，已备份为 .corrupt 并回退默认配置：%s", e)
                    except Exception:
                        pass
        with self._lock:
            self.data = _deep_merge(DEFAULTS, disk)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = copy.deepcopy(self.data)
            text: str | None = None
            try:
                src = default_config_path()
                if src is not None and src.exists():
                    rendered = _render_with_comments(
                        data, src.read_text(encoding="utf-8"))
                    # 校验：渲染出来的文件必须能还原出**完全相同**的数据。
                    # 加了新配置项 / 模板格式变化时宁可退回无注释的 safe_dump，
                    # 也绝不能把用户的设置写丢。
                    if yaml.safe_load(rendered) == data:
                        text = rendered
            except Exception:
                text = None
            if text is None:
                text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
            # 全程持锁 + 先写临时文件再 replace：以前是放掉锁之后才 open(...,"w")，
            # 两个并发保存会互相截断，load() 读到半截文件会静默回退到默认值。
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            try:
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(self.path)
            except Exception:
                try:
                    if tmp.exists():
                        tmp.unlink()
                except Exception:
                    pass
                raise

    def get(self, key: str, default=None):
        """支持点号路径，如 get('redeem.delay_after_click')。"""
        with self._lock:
            node: Any = self.data
            for part in key.split("."):
                if not isinstance(node, dict) or part not in node:
                    return default
                node = node[part]
            return node

    def get_int(self, key: str, default: int = 0) -> int:
        """按整数读配置，读不出来就用默认值，**绝不抛异常**。

        为什么必须有：config.yaml 是明确允许用记事本改的，用户很容易写成
        `daily_limit: 十次` / `interval_between_codes: 5秒`。以前这些地方
        直接 `int(config.get(...))`，一填错就 ValueError：
          - ui.port 填错 → 主函数抛异常，**软件直接起不来**
          - daily_limit 填错 → log_snapshot 每次调用都炸，
            SSE 每 0.4 秒断一次再重连，界面数字和日志**全部卡住不动**，
            而且报错完全不指向配置文件 —— 用户只会以为软件坏了
        现在统一走这里：读不出就按默认值跑，并把原因记进 BAD_VALUES，
        由界面日志明确告诉用户是哪一项填错了。
        """
        return self._coerce(key, default, int)

    def get_float(self, key: str, default: float = 0.0) -> float:
        """按浮点读配置，读不出来就用默认值（与 get_int 同一套保护）。"""
        return self._coerce(key, default, float)

    def _coerce(self, key: str, default, caster):
        raw = self.get(key, default)
        try:
            return caster(raw)
        except (TypeError, ValueError):
            global BAD_VALUES
            hint = (f"配置项 {key} 的值「{raw}」不是数字，已按默认值 "
                    f"{default} 处理。请检查 config.yaml 里这一项。")
            with self._lock:
                if hint not in BAD_VALUES:
                    BAD_VALUES.append(hint)
            # 日志里也留一条（界面日志不可用时作为兜底）
            try:
                import logging
                logging.getLogger("wuwa").warning(hint)
            except Exception:
                pass
            try:
                return caster(default)
            except (TypeError, ValueError):
                return default

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            parts = key.split(".")
            node = self.data
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value
        self.save()

    def update_many(self, updates: Dict[str, Any]) -> None:
        with self._lock:
            for key, value in updates.items():
                parts = key.split(".")
                node = self.data
                for part in parts[:-1]:
                    node = node.setdefault(part, {})
                node[parts[-1]] = value
        self.save()

    def all(self) -> Dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self.data)


config = Config()
