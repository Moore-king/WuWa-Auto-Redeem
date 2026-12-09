# -*- coding: utf-8 -*-
"""撞墙（游戏限流）状态的持久化。

背景：游戏弹窗原话是「今日尝试次数过于频繁，请于服务器时间次日 04:00 后再尝试」。
用户反馈「重新打开软件后，红色提示就消失了」—— 因为以前这个状态只存在内存里
（AppState.blocked），进程一退出就没了。

所以把撞墙时刻写进 data/blocked_state.json，程序启动时读回来：
只要还没到服务器 04:00 的日切点，红条就一直挂着；到点了自动清除。

关于「04:00」的算法：
  游戏服务器的一天是 [04:00, 次日 04:00) —— 每天 04:00 重置「今日尝试次数」。
  所以某个时刻被限流后，能重新兑换的时刻 = **该时刻之后的第一个 04:00**。
  （例：11-19 01:08 被限流 → 11-19 04:00 恢复；11-19 15:00 被限流 → 11-20 04:00 恢复。）
  界面上会把**精确的恢复时刻**显示出来，避免用户猜。
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Optional

from .daily import RESET_HOUR, next_reset_at, server_day, server_now
from .paths import ROOT  # 打包成 exe 后也能定位到数据目录

BLOCKED_PATH = ROOT / "data" / "blocked_state.json"

__all__ = ["RESET_HOUR", "next_reset_at", "server_day", "BlockedState",
           "blocked_state"]


class BlockedState:
    """撞墙状态的读写。进程重启后依然记得「今天撞过墙」。"""

    def __init__(self, path: Path = BLOCKED_PATH):
        self.path = path
        self._lock = threading.RLock()

    # ---------- 持久化 ----------
    def _load(self) -> Optional[Dict[str, Any]]:
        if not self.path.exists():
            return None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return None
            return raw
        except Exception:
            # 文件读坏：先留一份 .corrupt 备份再当作「没有状态」，
            # 不静默吞掉 —— 与 codes.py / daily.py 的做法一致。
            try:
                self.path.replace(
                    self.path.with_suffix(self.path.suffix + ".corrupt"))
            except OSError:
                pass
            return None

    def _save(self, data: Dict[str, Any]) -> None:
        """原子写入：先写 .tmp 再 replace —— 写一半崩溃/断电不会留下坏文件。

        0.11.2 把码库/账号/配置改成了原子写，这里当时漏改了：撞墙状态若在
        写入瞬间断电，重启后红条会悄悄消失，用户不知道「今天已经撞过墙」。
        """
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    # ---------- 对外接口 ----------
    def mark_blocked(self, remaining: int = 0) -> Dict[str, Any]:
        """记一次撞墙。返回写入的状态。"""
        with self._lock:
            now = server_now()
            data = {
                "blocked_at": now.isoformat(timespec="seconds"),
                "reset_at": next_reset_at(now).isoformat(timespec="seconds"),
                "remaining": max(0, int(remaining or 0)),
            }
            self._save(data)
            return data

    def current(self) -> Optional[Dict[str, Any]]:
        """当前是否处于撞墙状态。

        返回 None 表示「没撞墙 / 已经过了 04:00 自动解除」；
        否则返回 { blocked_at, reset_at, remaining }。
        """
        with self._lock:
            data = self._load()
            if not data:
                return None
            raw_reset = str(data.get("reset_at") or "")
            try:
                reset_at = datetime.fromisoformat(raw_reset)
            except Exception:
                # 老文件没有 reset_at（理论上不会），按 blocked_at 推算
                try:
                    reset_at = next_reset_at(
                        datetime.fromisoformat(str(data.get("blocked_at"))))
                except Exception:
                    return None
            if server_now() >= reset_at:
                # 已经过日切点 → 自动解除，并清掉文件（下次撞墙重新写）
                self.clear()
                return None
            data["reset_at"] = reset_at.isoformat(timespec="seconds")
            return data

    def clear(self) -> None:
        """清掉撞墙状态（过了 04:00 自动调用，或用户手动确认后调用）。"""
        with self._lock:
            try:
                if self.path.exists():
                    self.path.unlink()
            except Exception:
                pass


blocked_state = BlockedState()
