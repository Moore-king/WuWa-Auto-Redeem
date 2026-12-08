# -*- coding: utf-8 -*-
"""账号管理：多个账号的增删与切换。

定位要说清楚（免得以后误解）：
**这里不是"多开"**。真正兑换时游戏里只有一个登录态，程序不切账号、
不碰登录框。账号的唯一作用是**给兑换记录打标签** —— 让「已用兑换码」
能按账号分别核对，A 账号兑过的码不会淹没 B 账号的记录。

为什么需要：前瞻兑换码每个账号各能兑一次，社区/活动码一个账号只能兑一次。
一个账号一份记录，才看得清"这个码在我这个号上到底兑没兑过"。
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from .paths import ROOT

ACCOUNTS_PATH = ROOT / "data" / "accounts.json"

# 服务器选项：鸣潮国服分官服/B 服，国际服另算。留成自由文本，兼容以后的区服。
SERVER_CHOICES = ("国服", "B服", "国际服")

DEFAULT_NAME = "默认账号"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Accounts:
    """data/accounts.json 的读写。

    结构：
      { "current": "<id>", "list": [ {"id","name","server","uid","note","created_at"} ] }
    文件不存在时自动建一个「默认账号」，保证界面永远至少有一个账号。
    """

    def __init__(self, path: Path = ACCOUNTS_PATH):
        self.path = path
        self._lock = threading.RLock()
        self.current: str = ""
        self.list: List[Dict[str, Any]] = []
        self._load()

    # ---------- 持久化 ----------
    def _load(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    self.list = [self._normalize(x) for x in (raw.get("list") or [])]
                    self.current = str(raw.get("current") or "")
                except Exception:
                    # 读坏了不能直接当空：下面会新建默认账号并 _save() 覆盖，
                    # 用户原来的账号列表就永久没了。先把坏文件留一份备份。
                    self._backup_corrupt()
                    self.list, self.current = [], ""
            if not self.list:
                acc = {
                    "id": "acc_" + uuid.uuid4().hex[:8],
                    "name": DEFAULT_NAME,
                    "server": "国服",
                    "uid": "",
                    "note": "",
                    "created_at": _now(),
                }
                self.list = [acc]
                self.current = acc["id"]
                self._save()
            if not any(a["id"] == self.current for a in self.list):
                self.current = self.list[0]["id"]
                self._save()

    @staticmethod
    def _normalize(x: Any) -> Dict[str, Any]:
        if not isinstance(x, dict):
            return {"id": "acc_" + uuid.uuid4().hex[:8], "name": str(x) or DEFAULT_NAME,
                    "server": "国服", "uid": "", "note": "", "created_at": _now()}
        return {
            "id": str(x.get("id") or "acc_" + uuid.uuid4().hex[:8]),
            "name": str(x.get("name") or DEFAULT_NAME)[:24],
            "server": str(x.get("server") or "国服")[:12],
            "uid": str(x.get("uid") or "")[:24],
            "note": str(x.get("note") or "")[:60],
            "created_at": str(x.get("created_at") or _now()),
        }

    def _backup_corrupt(self) -> None:
        """把读坏的 json 挪成 .corrupt 备份，避免被后续的 _save() 直接覆盖。"""
        try:
            if not self.path.exists():
                return
            bak = self.path.with_suffix(".json.corrupt")
            # 已有旧备份就别再覆盖（第一次坏的那份才是最有价值的）
            if not bak.exists():
                self.path.replace(bak)
            else:
                self.path.replace(self.path.with_suffix(".json.corrupt2"))
        except Exception:
            pass

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(
                {"current": self.current, "list": self.list},
                ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self.path)
        except Exception:
            pass   # 落盘失败不能让界面崩，内存里仍然可用

    # ---------- 查询 ----------
    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "ok": True,
                "current": self.current,
                "list": [dict(a) for a in self.list],
                "servers": list(SERVER_CHOICES),
            }

    def current_account(self) -> Dict[str, Any]:
        with self._lock:
            for a in self.list:
                if a["id"] == self.current:
                    return dict(a)
            return dict(self.list[0]) if self.list else {"id": "", "name": DEFAULT_NAME}

    def exists(self, aid: str) -> bool:
        with self._lock:
            return any(a["id"] == aid for a in self.list)

    # ---------- 修改 ----------
    def add(self, name: str, server: str = "国服", uid: str = "", note: str = "") -> Dict[str, Any]:
        with self._lock:
            acc = {
                "id": "acc_" + uuid.uuid4().hex[:8],
                "name": (name or "").strip()[:24] or f"账号 {len(self.list) + 1}",
                "server": (server or "国服").strip()[:12],
                "uid": (uid or "").strip()[:24],
                "note": (note or "").strip()[:60],
                "created_at": _now(),
            }
            self.list.append(acc)
            self._save()
            return dict(acc)

    def update(self, aid: str, **fields: Any) -> bool:
        with self._lock:
            for a in self.list:
                if a["id"] != aid:
                    continue
                for key, limit in (("name", 24), ("server", 12), ("uid", 24), ("note", 60)):
                    if key in fields and fields[key] is not None:
                        a[key] = str(fields[key]).strip()[:limit]
                if not a["name"]:
                    a["name"] = DEFAULT_NAME
                self._save()
                return True
            return False

    def switch(self, aid: str) -> bool:
        with self._lock:
            if not any(a["id"] == aid for a in self.list):
                return False
            self.current = aid
            self._save()
            return True

    def remove(self, aid: str) -> tuple[bool, str]:
        """删除账号。最后一个不能删（界面永远要有一个当前账号）。"""
        with self._lock:
            if len(self.list) <= 1:
                return False, "至少要保留一个账号"
            for i, a in enumerate(self.list):
                if a["id"] == aid:
                    self.list.pop(i)
                    if self.current == aid:
                        self.current = self.list[0]["id"]
                    self._save()
                    return True, ""
            return False, "账号不存在"


accounts = Accounts()
