# -*- coding: utf-8 -*-
"""配置管理：加载 / 保存 config.yaml，提供默认值与热更新。"""
from __future__ import annotations

import copy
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
        "daily_limit": 15,             # 每天最多提交多少次兑换（游戏限「尝试次数」）；15 是经验值，0=不限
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
        "theme": "dark",
        "port": 8759,
        "open_browser": True,
        "close_action": "quit",  # 点窗口×的行为：quit=直接退出程序 / tray=隐藏到托盘
        "floating_log": True,    # 悬浮日志窗总开关：允许使用悬浮窗
        # 悬浮窗的两个自动行为（v0.7.0 起可配，以前是写死的）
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


class Config:
    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self._lock = threading.RLock()
        self.data: Dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        disk: Dict[str, Any] = {}
        src = self.path if self.path.exists() else default_config_path()
        if src is not None and src.exists():
            try:
                with open(src, "r", encoding="utf-8") as f:
                    disk = yaml.safe_load(f) or {}
            except Exception:
                disk = {}
        with self._lock:
            self.data = _deep_merge(DEFAULTS, disk)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                yaml.safe_dump(self.data, f, allow_unicode=True, sort_keys=False)

    def get(self, key: str, default=None):
        """支持点号路径，如 get('redeem.delay_after_click')。"""
        with self._lock:
            node: Any = self.data
            for part in key.split("."):
                if not isinstance(node, dict) or part not in node:
                    return default
                node = node[part]
            return node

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
