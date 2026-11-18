# -*- coding: utf-8 -*-
"""码库管理：兑换码列表、已用记录、有效期与服务器过滤。

数据结构参考 March7thAssistant 的 redemption_codes.json：
  { "server": "cn", "expires_at": "2026-10-31T23:59:59+08:00", "code": "..." }
同时兼容简单的字符串数组。
"""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from .paths import ROOT  # 打包成 exe 后也能定位到数据目录
CODES_PATH = ROOT / "data" / "codes.json"
USED_PATH = ROOT / "data" / "used_codes.json"


class CodeBook:
    def __init__(self, codes_path: Path = CODES_PATH, used_path: Path = USED_PATH):
        self.codes_path = codes_path
        self.used_path = used_path
        self._lock = threading.RLock()
        self.codes: List[Dict[str, Any]] = []
        self.used: List[str] = []
        self._load()

    # ---------- 持久化 ----------
    def _load(self) -> None:
        with self._lock:
            if self.codes_path.exists():
                try:
                    raw = json.loads(self.codes_path.read_text(encoding="utf-8"))
                    self.codes = [self._normalize(x) for x in raw]
                except Exception:
                    self.codes = []
            if self.used_path.exists():
                try:
                    raw = json.loads(self.used_path.read_text(encoding="utf-8"))
                    self.used = [str(x) for x in raw]
                except Exception:
                    self.used = []

    def _save_codes(self) -> None:
        self.codes_path.parent.mkdir(parents=True, exist_ok=True)
        self.codes_path.write_text(
            json.dumps(self.codes, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    def _save_used(self) -> None:
        self.used_path.parent.mkdir(parents=True, exist_ok=True)
        self.used_path.write_text(
            json.dumps(self.used, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    @staticmethod
    def _normalize(item: Any) -> Dict[str, Any]:
        if isinstance(item, str):
            return {"code": item.strip(), "server": "cn", "expires_at": None}
        item = dict(item or {})
        return {
            "code": str(item.get("code", "")).strip(),
            "server": str(item.get("server", "cn") or "cn"),
            "expires_at": item.get("expires_at"),
        }

    @staticmethod
    def clean_code(text: str) -> str:
        """批量导入时过滤空格等无效字符。"""
        return re.sub(r"\s+", "", str(text or "")).strip()

    # ---------- 兑换码 CRUD ----------
    def add(self, code: str, server: str = "cn", expires_at: str | None = None) -> bool:
        code = self.clean_code(code)
        if not code:
            return False
        with self._lock:
            if any(c["code"].lower() == code.lower() for c in self.codes):
                return False
            self.codes.append({"code": code, "server": server, "expires_at": expires_at})
            self._save_codes()
            return True

    def add_many(self, texts: List[str], server: str = "cn",
                 expires_at: str | None = None) -> int:
        n = 0
        for t in texts:
            if self.add(t, server, expires_at):
                n += 1
        return n

    def replace(self, codes: List[str], server: str = "cn",
                expires_at: str | None = None) -> int:
        """用本批码替换整个码库（一步式兑换用），返回实际存入数量。

        codes      —— 一批兑换码，逐个清理空白并去重（大小写不敏感）。
        expires_at —— 可选，对【整批】码统一使用同一个过期时间；None 表示长期有效。
                      当前数据模型不支持"每个码各自的有效期"，
                      若将来要支持（如联网获取的前瞻码各自截止），需改为逐码传 (code, expires_at)。
        """
        cleaned = []
        seen = set()
        for t in codes:
            code = self.clean_code(t)
            if code and code.lower() not in seen:
                cleaned.append(code)
                seen.add(code.lower())
        with self._lock:
            self.codes = [
                {"code": c, "server": server, "expires_at": expires_at}
                for c in cleaned
            ]
            self._save_codes()
            return len(self.codes)

    def remove(self, code: str) -> bool:
        with self._lock:
            before = len(self.codes)
            self.codes = [c for c in self.codes if c["code"] != code]
            self._save_codes()
            return len(self.codes) != before

    def clear(self) -> None:
        with self._lock:
            self.codes = []
            self._save_codes()

    def all(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(c) for c in self.codes]

    # ---------- 已用记录 ----------
    def is_used(self, code: str) -> bool:
        code = self.clean_code(code).lower()
        with self._lock:
            return code in {u.lower() for u in self.used}

    def mark_used(self, code: str) -> None:
        code = self.clean_code(code)
        if not code:
            return
        with self._lock:
            if code.lower() not in {u.lower() for u in self.used}:
                self.used.append(code)
                self._save_used()

    def used_all(self) -> List[str]:
        with self._lock:
            return list(self.used)

    def clear_used(self) -> None:
        with self._lock:
            self.used = []
            self._save_used()

    # ---------- 过滤 ----------
    @staticmethod
    def _expired(expires_at: str | None) -> bool:
        if not expires_at:
            return False
        try:
            exp = datetime.fromisoformat(expires_at)
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            return exp < datetime.now(timezone.utc)
        except Exception:
            return False

    def pending(self, server: str = "cn", skip_used: bool = True) -> List[Dict[str, Any]]:
        """返回待兑换列表：匹配服务器、未过期、未使用。"""
        with self._lock:
            used_lower = {u.lower() for u in self.used}
            out = []
            for c in self.codes:
                if server and c["server"] not in (server, "all", ""):
                    continue
                if self._expired(c.get("expires_at")):
                    continue
                if skip_used and c["code"].lower() in used_lower:
                    continue
                out.append(dict(c))
            return out


codebook = CodeBook()
