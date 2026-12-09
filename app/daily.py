# -*- coding: utf-8 -*-
"""每日兑换尝试次数计数（游戏限制的是「尝试次数」）。

规则（**按游戏提示推断，作者并不完全确定游戏官方的精确口径**）：
  - 游戏弹窗原话是「今日**尝试**次数过于频繁，请于服务器时间次日04:00后再尝试」
    —— 限的是**尝试次数**，不是成功次数。所以这里**每提交一次兑换就 +1**，
    无论这一码最后是成功、无效、已使用还是已过期。
    （早期版本只统计「兑换成功」，导致撞墙时界面还显示 0/15，
      程序以为还有额度继续兑换，结果被服务器拒绝 —— 已修正。）
  - 计数按**服务器日**跨程序重启保留（当天重启程序不会把已用的名额清零）；
    过了服务器日切点（**04:00**）自动归零。

⚠️ 日切点必须是 **04:00** 而不是自然日 00:00（用户 2026-11-19 明确要求）：
  游戏服务器的一天是 [04:00, 次日 04:00)。用户凌晨 2 点看到的计数，
  属于「前一天」那个服务器日，04:00 一到就该清零 ——
  如果按 00:00 归零，凌晨 2 点的计数会一直挂到当天 24:00，
  用户第二天打开软件看到的还是旧数字（这正是被报的那个 bug）。
  所以这里的「今天」= **服务器日**：本地时间 < 04:00 算作前一天。

  - **尝试次数的上限由设置里的 `redeem.daily_limit` 决定**，默认 0 = 不限
    （一直试到游戏弹「今日尝试次数过于频繁」为止，实测约 15 次）。
    填 N 则当天累计到 N 次就主动停下，避免撞墙。游戏官方未公开确切数字。

  - **计数按 (账号, 兑换码) 去重**：前瞻/社区码每个账号都能各兑一次，
    A、B 两个号兑同一个码算**两次**尝试。只按码去重会少算一半，
    程序误以为还有额度继续提交，结果撞墙。

数据文件：data/daily_usage.json
  { "2026-11-18": { "count": 7,
                     "codes": ["ABC", "DEF"],
                     "keys": ["acc_A|abc", "acc_B|abc", "acc_A|def"] } }
  （key 是**服务器日**的日期字符串；keys 是 (账号, 码) 去重键，
    codes 保留纯码列表便于查看。老数据没有 keys，读取时自动补一套。）
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from .paths import ROOT  # 打包成 exe 后也能定位到数据目录
USAGE_PATH = ROOT / "data" / "daily_usage.json"

# 服务器日切点（小时）—— 与 app/blocked.py 的 RESET_HOUR 保持一致
RESET_HOUR = 4

# 游戏服务器固定按 UTC+8（日切点 04:00）。以前用 datetime.now() 取本机时间，
# 用户机器时区不是 UTC+8（或手动改过系统时间）时，「今日额度」会提前或延后
# 清零，撞墙提示也会在错误的时间消失。统一固定到 UTC+8 计算。
SERVER_TZ = timezone(timedelta(hours=8))


def server_now() -> datetime:
    """当前**服务器**时间（固定 UTC+8，不受本机时区影响）。"""
    return datetime.now(SERVER_TZ).replace(tzinfo=None)


def server_day(moment: Optional[datetime] = None) -> str:
    """返回某一时刻所属的**服务器日**的日期字符串。

    服务器的一天是 [04:00, 次日 04:00)：
      - 04:00 ~ 23:59  → 当天
      - 00:00 ~ 03:59  → **前一天**（还没到日切点，仍算昨天的额度）
    """
    m = moment or server_now()
    if m.hour < RESET_HOUR:
        m = m - timedelta(days=1)
    return m.strftime("%Y-%m-%d")


def next_reset_at(moment: Optional[datetime] = None) -> datetime:
    """给定时刻，返回它之后的第一个 04:00（服务器日切点）。"""
    m = moment or server_now()
    candidate = m.replace(hour=RESET_HOUR, minute=0, second=0, microsecond=0)
    if candidate <= m:
        candidate += timedelta(days=1)
    return candidate


class DailyLimiter:
    """按**服务器日**统计"兑换尝试次数"的上限器。"""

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
                        loaded: Dict[str, dict] = {}
                        for k, v in raw.items():
                            v = v or {}
                            codes = [str(c) for c in (v.get("codes") or [])]
                            keys = [str(x) for x in (v.get("keys") or [])]
                            # 老数据只有 codes（纯码）：补一套「空账号」前缀的
                            # 去重键，这样新调用不会和老记录误判成同一次尝试
                            if not keys and codes:
                                keys = [f"|{c.lower()}" for c in codes]
                            loaded[str(k)] = {
                                "count": int(v.get("count", 0) or 0),
                                "codes": codes,
                                "keys": keys,
                            }
                        self._data = loaded
                except Exception:
                    # 文件读坏（写一半断电/被别的程序改坏）：先留一份 .corrupt
                    # 备份再重建，不静默清掉 —— 与 codes.py 的做法一致。
                    # 清零的后果很实际：程序以为还有额度继续提交，结果撞墙。
                    try:
                        self.path.replace(
                            self.path.with_suffix(self.path.suffix + ".corrupt"))
                    except OSError:
                        pass
                    self._data = {}

    def _save(self) -> None:
        """原子写入：先写 .tmp 再 replace —— 写一半崩溃/断电不会留下坏文件。

        0.11.2 把码库/账号/配置改成了原子写，这里当时漏改了：计数文件若在
        写入瞬间断电，_load() 读坏会把当日计数静默清零，程序误判「还有额度」
        继续提交，结果撞墙。
        """
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass

    # ---------- 计数 ----------
    @staticmethod
    def today() -> str:
        """当前的**服务器日**key（04:00 之前算前一天）。"""
        return server_day()

    def count(self, day: Optional[str] = None) -> int:
        """某服务器日已尝试兑换的数量（默认当前服务器日）。"""
        key = day or self.today()
        with self._lock:
            return int(self._data.get(key, {}).get("count", 0))

    def codes(self, day: Optional[str] = None) -> List[str]:
        key = day or self.today()
        with self._lock:
            return list(self._data.get(key, {}).get("codes", []))

    def record_attempt(self, code: str, day: Optional[str] = None,
                       account: str = "") -> int:
        """记一次兑换尝试，返回当日累计数量。

        为什么叫「尝试」而不是「成功」：游戏限的是尝试次数
        （弹窗原话「今日尝试次数过于频繁」），失败/无效的码同样占名额。

        去重键是 **(账号, 码)**：前瞻/社区码每个账号各能兑一次，
        A、B 两个号兑同一个码是两次独立尝试，各占一个名额。
        早期只按码去重，两个号兑同一批公共码时会少算一半，
        程序误判「还有额度」继续提交，结果撞墙。
        """
        key = day or self.today()
        code = (code or "").strip()
        tag = f"{account or ''}|{code.lower()}" if code else ""
        with self._lock:
            rec = self._data.setdefault(key, {"count": 0, "codes": [], "keys": []})
            rec.setdefault("keys", [])
            # 比较时统一转小写：账号 id 里可能有大小写（acc_A / acc_a），
            # 只把码小写、键不转小写会导致同一个键永远匹配不上。
            if tag and tag.lower() in {str(x).lower() for x in rec["keys"]}:
                return int(rec["count"])
            rec["count"] = int(rec["count"]) + 1
            if code:
                rec["codes"].append(code)
                rec["keys"].append(tag)
            self._save()
            return int(rec["count"])

    # 兼容旧名：早期版本把"记一次"叫 record_success，实际记的是尝试次数。
    # 保留别名免得外部脚本/旧文档里的调用直接断掉。
    record_success = record_attempt

    def remaining(self, limit: int) -> int:
        """当前服务器日还能尝试兑换多少个（limit<=0 表示不限）。"""
        if limit <= 0:
            return -1
        return max(0, limit - self.count())

    def reset_at(self) -> datetime:
        """当前服务器日的下一次重置时刻（= 之后的第一个 04:00）。"""
        return next_reset_at()

    def prune(self, keep_days: int = 7) -> None:
        """删掉太老的服务器日记录（数据文件别无限膨胀）。"""
        cutoff = (server_now() - timedelta(days=max(1, keep_days))).strftime("%Y-%m-%d")
        with self._lock:
            old = [k for k in self._data if k < cutoff]
            if old:
                for k in old:
                    self._data.pop(k, None)
                self._save()

    def reset(self, day: Optional[str] = None) -> None:
        key = day or self.today()
        with self._lock:
            self._data.pop(key, None)
            self._save()


daily_limiter = DailyLimiter()
