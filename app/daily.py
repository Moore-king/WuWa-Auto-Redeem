# -*- coding: utf-8 -*-
"""每日兑换上限计数（游戏限制：每天最多兑换 15 个兑换码）。

规则（用户明确要求）：
  - 每天最多成功兑换 15 个兑换码；
  - **只有兑换成功才计入上限**，无效/已使用/已过期都不占名额；
  - 计数按【自然日】跨程序重启保留（当天重启程序不会把已用的名额清零）；
  - 过了零点自动归零。

数据文件：data/daily_usage.json
  { "2026-11-18": { "count": 7, "codes": ["ABC", "DEF"] } }
"""
from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .paths import ROOT  # 打包成 exe 后也能定位到数据目录
USAGE_PATH = ROOT / "data" / "daily_usage.json"


class DailyLimiter:
    """按天统计"兑换成功"次数的上限器。"""

    def __init__(self, path: Path = USAGE_PATH):
        self.path = path
        self._lock = threading.RLock()
        self._data: Dict[str, dict] = {}
        self._load()

    # ---------- 持久化 ----------
    def _load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        self._data = {
                            str(k): {
                                "count": int((v or {}).get("count", 0) or 0),
                                "codes": [str(c) for c in (v or {}).get("codes", [])],
                            }
                            for k, v in raw.items()
                        }
                except Exception:
                    self._data = {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    # ---------- 计数 ----------
    @staticmethod
    def today() -> str:
        return datetime.now().strftime("%Y-%m-%d")

    def count(self, day: Optional[str] = None) -> int:
        """某天已成功兑换的数量（默认今天）。"""
        key = day or self.today()
        with self._lock:
            return int(self._data.get(key, {}).get("count", 0))

    def codes(self, day: Optional[str] = None) -> List[str]:
        key = day or self.today()
        with self._lock:
            return list(self._data.get(key, {}).get("codes", []))

    def record_success(self, code: str, day: Optional[str] = None) -> int:
        """记一次兑换成功，返回当日累计数量。同一个码不重复计数。"""
        key = day or self.today()
        code = (code or "").strip()
        with self._lock:
            rec = self._data.setdefault(key, {"count": 0, "codes": []})
            if code and code.lower() in {c.lower() for c in rec["codes"]}:
                return int(rec["count"])
            rec["count"] = int(rec["count"]) + 1
            if code:
                rec["codes"].append(code)
            self._save()
            return int(rec["count"])

    def remaining(self, limit: int) -> int:
        """今天还能成功兑换多少个（limit<=0 表示不限）。"""
        if limit <= 0:
            return -1
        return max(0, limit - self.count())

    def reset(self, day: Optional[str] = None) -> None:
        key = day or self.today()
        with self._lock:
            self._data.pop(key, None)
            self._save()


daily_limiter = DailyLimiter()
