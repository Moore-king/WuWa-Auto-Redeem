# -*- coding: utf-8 -*-
"""配置管理：加载 / 保存 config.yaml，提供默认值与热更新。"""
from __future__ import annotations

import copy
import threading
from pathlib import Path
from typing import Any, Dict

import yaml

from .paths import ROOT  # 打包成 exe 后也能定位到数据目录
CONFIG_PATH = ROOT / "config.yaml"
DEFAULT_CONFIG_PATH = ROOT / "config.default.yaml"


DEFAULTS: Dict[str, Any] = {
    # 兑换流程相关
    "redeem": {
        "server": "cn",                 # cn=国服, global=国际服（仅用于码库过滤/记录）
        "delay_after_click": 0.45,      # 每次点击后的等待秒数
        "delay_after_input": 0.35,      # 输入兑换码后的等待秒数
        "per_code_timeout": 12,         # 单个兑换码最长处理秒数
        "interval_between_codes": 5.0,  # 每个兑换码之间的间隔秒数（游戏要求，默认5秒）
        "daily_limit": 15,             # 每天最多兑换多少个码（游戏规定15个）；只有兑换成功才计入
        "scroll_down_steps": 6,         # 进入其他设置页后向下滚动的格数（找底部兑换码入口）
        "stop_on_failure": False,       # 遇到失败是否停止
        "recognition_threshold": 0.82,  # 模板匹配阈值
        "use_clipboard": True,          # 用剪贴板粘贴兑换码（更稳，避免输入法）
        "auto_claim_mail": True,        # 兑换结束后自动去邮件领取奖励
    },
    # 窗口与截图
    "window": {
        "title_keyword": "鸣潮",        # 游戏窗口标题关键字
        "capture_backend": "mss",       # mss / pyautogui
        "activate_before_start": True,  # 开始前激活游戏窗口（前台模式）
        "background_mode": False,       # 后台操作模式：窗口放后面也能识别点击
        "input_method": "post",         # 后台输入方式：post=真后台消息投递（不碰鼠标键盘）
        "stop_hotkey": "f10",           # 全局停止热键（后台可用）
    },
    # 界面
    "ui": {
        "theme": "dark",
        "port": 8759,
        "open_browser": True,
        "close_action": "quit",  # 点窗口×的行为：quit=直接退出程序 / tray=隐藏到托盘
        "floating_log": True,    # 悬浮日志窗：游戏在前台时也能看到进度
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


class Config:
    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path
        self._lock = threading.RLock()
        self.data: Dict[str, Any] = {}
        self.load()

    def load(self) -> None:
        disk: Dict[str, Any] = {}
        src = self.path if self.path.exists() else DEFAULT_CONFIG_PATH
        if src.exists():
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
