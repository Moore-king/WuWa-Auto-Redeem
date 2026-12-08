# -*- coding: utf-8 -*-
"""码库管理：兑换码列表、已用记录、有效期与服务器过滤。

数据结构参考 March7thAssistant 的 redemption_codes.json：
  { "server": "cn", "expires_at": "2026-10-31T23:59:59+08:00", "code": "..." }
同时兼容简单的字符串数组。

「已用记录」升级为带结果类型的对象数组（2026-11-19）：
  { "code": "ABC123", "result": "success", "at": "2026-11-19T01:05:00", "skippable": true }
旧版是纯字符串数组 ["ABC123"]，读取时自动兼容（当作 success 处理）。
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

# 兑换结果类型 → 中文名。界面上用它做颜色图例、已用列表按结果着色。
#   success  —— 兑换成功（奖励已到邮箱）
#   used     —— 该兑换码已使用过（别人兑过 / 你自己兑过）
#   typeused —— 已兑换过同类奖励（这个码本身有效，但同类奖品拿过了）
#   expired  —— 兑换码已过期
#   invalid  —— 无效兑换码
RESULT_LABELS = {
    "success": "兑换成功",
    "used": "已使用",
    "typeused": "同类奖励",
    "expired": "已过期",
    "invalid": "无效兑换码",
}
# 会被「下次兑换自动跳过」的结果 —— 五个结果全部算，
# 即成功 / 已使用 / 同类奖励 / 已过期 / 无效码都会被跳过。
#
# 为什么过期/无效也跳过：游戏每天的兑换尝试次数有限，明知无效的码再去试
# 一次就是白白浪费名额（用户已经因为撞墙吃过亏）。模板匹配实测 0.99+，
# 识别可靠；万一漏判，界面上的「待兑换库」里能一眼看到，删掉重加即可。
SKIPPABLE_RESULTS = ("success", "used", "typeused", "expired", "invalid")


# 每个账号一份码库：data/codes.<账号id>.json
# 「待兑换库」的语义（2026-12-08 用户明确）：它是**当前这批还没兑完的码**，
# 不是历史池。A 号兑完就该空；换 B 号是另一批码，不该看到 A 的残留。
CODES_DIR = CODES_PATH.parent


def codes_path_for(account: str) -> Path:
    acc = (account or "default").strip() or "default"
    return CODES_DIR / f"codes.{acc}.json"


class CodeBook:
    def __init__(self, codes_path: Path | None = None, used_path: Path = USED_PATH,
                 account: str = "default"):
        self.account = (account or "default").strip() or "default"
        self.used_path = used_path
        self._lock = threading.RLock()
        self.codes: List[Dict[str, Any]] = []
        self.used: List[Dict[str, Any]] = []
        # 显式给了路径（测试用）就用它，否则按账号定位
        self._fixed_path = codes_path
        self.codes_path = codes_path or codes_path_for(self.account)
        self._load()
        self._migrate_legacy()
        self._tag_legacy_used()

    def _migrate_legacy(self) -> None:
        """老版本的单个 codes.json → 归到当前账号（只在目标文件为空时迁移一次）。"""
        legacy = CODES_DIR / "codes.json"
        if self._fixed_path is not None or not legacy.exists():
            return
        if self.codes_path.exists():
            return
        try:
            raw = json.loads(legacy.read_text(encoding="utf-8"))
            self.codes = [self._normalize(x) for x in raw]
            self._save_codes()
        except Exception:
            pass

    def _tag_legacy_used(self) -> None:
        """给「没有账号标签」的旧已用记录补一个归属（只做一次）。

        旧版 used_codes.json 的记录没有 account 字段。多账号版本上线后，
        空标签记录既不属于 A 也不属于 B：按账号过滤时会被当成孤儿，
        启动时清理历史码库时也认不出来。它们产生于「只有一个账号」的年代，
        所以统一归到账号列表里的第一个账号（= 初始默认账号）。
        """
        if self._fixed_path is not None:
            return   # 测试用的固定路径实例不碰真实归属
        try:
            from .accounts import accounts as _acc
            first = str((_acc.snapshot().get("list") or [{}])[0].get("id") or "")
        except Exception:
            first = ""
        owner = first or self.account
        with self._lock:
            changed = False
            for u in self.used:
                if not (u.get("account") or ""):
                    u["account"] = owner
                    changed = True
            if changed:
                self._save_used()

    def switch_account(self, account: str) -> None:
        """切换账号：先存当前，再按新账号重新加载码库（已用记录是共享文件，按字段过滤）。"""
        acc = (account or "default").strip() or "default"
        if acc == self.account:
            return
        with self._lock:
            if self.account:      # 只有当前账号还有效时才回写（避免重建已删的文件）
                try:
                    self._save_codes()
                except Exception:
                    pass
            self.account = acc
            if self._fixed_path is None:
                self.codes_path = codes_path_for(acc)
            # 只加载一次：_load() 会同时读码库和已用记录，
            # 以前这里手动读一遍码库又调 _load() 再读一遍，纯浪费。
            self.codes = []
            self._load()

    # ---------- 持久化 ----------
    def _load(self) -> None:
        with self._lock:
            if self.codes_path.exists():
                try:
                    raw = json.loads(self.codes_path.read_text(encoding="utf-8"))
                    self.codes = [self._normalize(x) for x in raw]
                except Exception:
                    # 读坏了不能静默清空：下一次 add/merge 就会把空列表写回去，
                    # 用户所有待兑换码凭空消失。先留备份。
                    self._backup_corrupt(self.codes_path)
                    self.codes = []
            if self.used_path.exists():
                try:
                    raw = json.loads(self.used_path.read_text(encoding="utf-8"))
                    self.used = [self._normalize_used(x) for x in raw]
                except Exception:
                    self._backup_corrupt(self.used_path)
                    self.used = []

    @staticmethod
    def _backup_corrupt(path) -> None:
        """把读坏的 json 挪成 .corrupt 备份，避免被下一次写入直接覆盖。"""
        try:
            if not path.exists():
                return
            bak = path.with_suffix(path.suffix + ".corrupt")
            if not bak.exists():
                path.replace(bak)
            else:
                path.replace(path.with_suffix(path.suffix + ".corrupt2"))
        except Exception:
            pass

    @staticmethod
    def _atomic_write(path, obj) -> None:
        """先写临时文件再 replace：写一半崩溃/断电也不会留下损坏的 json。

        以前直接 write_text 覆盖原文件，写到一半崩了文件就是坏的，
        而 _load() 读坏会静默清空 —— 等于所有兑换码和已用记录一起消失。
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(path)

    def _save_codes(self) -> None:
        try:
            self._atomic_write(self.codes_path, self.codes)
        except Exception as e:
            # 落盘失败不能让任务崩：以前 OSError 会从 record() 一路冒到 run()，
            # 已经兑换成功的码变成「任务异常」且没落盘。内存态仍然可用。
            try:
                import logging
                logging.getLogger("wuwa").error(
                    "码库写入失败（%s）：%s", self.codes_path, e)
            except Exception:
                pass

    def _save_used(self) -> None:
        try:
            self._atomic_write(self.used_path, self.used)
        except Exception as e:
            try:
                import logging
                logging.getLogger("wuwa").error(
                    "已用记录写入失败（%s）：%s", self.used_path, e)
            except Exception:
                pass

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
    def _normalize_used(item: Any) -> Dict[str, Any]:
        """兼容两种已用记录格式：新版对象 / 旧版纯字符串。"""
        if isinstance(item, str):
            return {"code": item.strip(), "result": "success", "at": None,
                    "skippable": True}
        item = dict(item or {})
        code = str(item.get("code", "")).strip()
        result = str(item.get("result", "success") or "success")
        if result not in RESULT_LABELS:
            result = "success"
        return {
            "code": code,
            "result": result,
            "at": item.get("at"),
            "skippable": bool(item.get("skippable", result in SKIPPABLE_RESULTS)),
            # 这条记录属于哪个账号（老记录没有 → 空串，界面归到「默认账号」）
            "account": str(item.get("account") or ""),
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
        """用本批码**替换**整个码库，返回实际存入数量。

        ⚠️ 注意：这是**清空重建**，库里原有的码（包括撞墙后留下的）
        会被丢掉。日常「粘贴新码」走的是 `merge()`，不是这个。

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

    def merge(self, codes: List[str], server: str = "cn",
              expires_at: str | None = None) -> int:
        """把本批码**并入**现有码库，返回**新增**的码数。

        为什么要有这个而不是直接 replace：
        撞墙（今日尝试次数过于频繁）后，剩余的码会**留在库里**等明天继续兑。
        如果用户明天粘贴新码时用 replace 把库整个冲掉，这些码就白留了 ——
        直接违背「剩余码保留」这条硬性要求。

        规则：
          - 库里已有的码**原样保留**（含它自己的 server / expires_at）；
          - 新码按大小写不敏感去重，已存在的重复码不重复添加；
          - 新码统一打上本批的 server / expires_at。
        """
        cleaned = []
        seen = set()
        for t in codes:
            code = self.clean_code(t)
            if code and code.lower() not in seen:
                cleaned.append(code)
                seen.add(code.lower())
        if not cleaned:
            return 0
        with self._lock:
            existing = {c["code"].lower() for c in self.codes}
            added = 0
            for code in cleaned:
                if code.lower() in existing:
                    continue
                self.codes.append(
                    {"code": code, "server": server, "expires_at": expires_at})
                existing.add(code.lower())
                added += 1
            if added:
                self._save_codes()
            return added

    def remove(self, code: str) -> bool:
        # 大小写不敏感：add / merge / is_used 都不区分大小写，
        # 以前这里区分，导致粘贴进来的小写码删不掉却还是写了文件。
        want = str(code or "").strip().lower()
        with self._lock:
            before = len(self.codes)
            self.codes = [c for c in self.codes
                          if str(c.get("code") or "").strip().lower() != want]
            changed = len(self.codes) != before
            if changed:
                self._save_codes()
            return changed

    def purge_processed(self, account: str | None = None) -> int:
        """把**本账号已经出过结果**的码从待兑换库里清掉，返回清理了几条。

        为什么需要：早期版本 `record()` 只写已用记录、不删码库，
        所以码库里堆着一大堆早就兑换成功的码 ——
        界面上「待兑换库」列出来全是已处理的码（计数还是 0，很迷惑）。
        2026-11-19 起 `record()` 会自动移出码，这个方法只用来
        **清理历史遗留数据**（启动时调一次）。

        ⚠️ 必须按账号过滤（2026-12-08 修）：已用记录是**所有账号共用**一个
        used_codes.json，而待兑换库是**每个账号一份**。早期实现拿全量已用
        记录去清当前账号的码库，会导致「A 号兑过的公共码，B 号刚粘贴进
        待兑换库，一重启就被静默删掉」—— 正好破坏账号隔离。
        """
        acc = self.account if account is None else (account or "")
        if not acc:
            return 0          # 当前账号刚被删除时不要动任何码库
        with self._lock:
            skip_lower = {u["code"].lower() for u in self.used
                          if u.get("skippable", True)
                          and (u.get("account") or "") == acc}
            if not skip_lower:
                return 0
            before = len(self.codes)
            self.codes = [c for c in self.codes
                          if c["code"].lower() not in skip_lower]
            removed = before - len(self.codes)
            if removed:
                self._save_codes()
            return removed

    def clear(self) -> None:
        with self._lock:
            self.codes = []
            self._save_codes()

    def all(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(c) for c in self.codes]

    # ---------- 已用记录 ----------
    def is_used(self, code: str, account: str | None = None) -> bool:
        """这个码在**指定账号**下是否已经出过结果（下次不用再试）。

        账号是核心（2026-12-08 修正）：前瞻兑换码**每个账号都能各兑一次**，
        所以判断必须按账号隔离 —— A 号兑过的码，B 号仍然要试。
        `account=None` 表示"任意账号"，只用于统计展示，不要用它做跳过判断。

        只有 skippable 的记录才算。SKIPPABLE_RESULTS 里五种结果全部算
        （成功 / 已使用 / 同类奖励 / 已过期 / 无效码）—— 这些码都已经
        出过结论，没必要再占一次每日尝试名额。
        """
        code = self.clean_code(code).lower()
        with self._lock:
            return any(
                u["code"].lower() == code
                and u.get("skippable", True)
                and (account is None or (u.get("account") or "") == (account or ""))
                for u in self.used)

    def _find_used(self, code: str, account: str | None = None) -> int:
        """按 (码, 账号) 定位记录 —— 同一个码在不同账号下各有一条。"""
        lower = code.lower()
        for i, u in enumerate(self.used):
            if u["code"].lower() == lower:
                if account is None or (u.get("account") or "") == (account or ""):
                    return i
        return -1

    def record(self, code: str, result: str = "success", account: str = "") -> None:
        """记录一次兑换结果。

        result 取值见 RESULT_LABELS。同一码重复记录会**更新**结果和时间，
        不会产生重复条目。

        ⚠️ 同时会把该码**从 codes.json 里移出**（2026-11-19 修正）：
        「待兑换库」的定义就是这个文件里的码 —— 每一个都还没出结果。
        以前只写已用记录、不删码库，导致成功兑换过的码一直堆在待兑换库里
        （界面上显示「0 个待兑换」但下面列着一堆已成功的码）。
        移出后：码库 = 真正待兑换的；已用记录 = 历史结果（含颜色）。
        """
        code = self.clean_code(code)
        if not code:
            return
        if result not in RESULT_LABELS:
            result = "success"
        with self._lock:
            # 没显式给账号就归到当前账号 —— 绝不能写出「没有归属」的孤儿记录，
            # 否则按账号过滤时它会凭空消失，purge_processed 也认不出来。
            owner = str(account or self.account or "")
            rec = {
                "code": code,
                "result": result,
                "at": datetime.now().isoformat(timespec="seconds"),
                "skippable": result in SKIPPABLE_RESULTS,
                "account": owner,
            }
            idx = self._find_used(code, owner)
            if idx >= 0:
                # 已有记录：保留「是否跳过」的语义（一旦可跳过就一直可跳过）
                rec["skippable"] = self.used[idx].get("skippable", True) or rec["skippable"]
                self.used[idx] = rec
            else:
                self.used.append(rec)
            self._save_used()
            # 出结果就从**本账号**的码库移出（每个账号一份码库，互不影响）
            self._drop_from_codes(code)

    def _drop_from_codes(self, code: str) -> bool:
        """把码从 codes.json（待兑换库）里删除。返回是否真的删掉了。"""
        lower = code.lower()
        before = len(self.codes)
        self.codes = [c for c in self.codes if c["code"].lower() != lower]
        if len(self.codes) != before:
            self._save_codes()
            return True
        return False

    def used_all(self, account: str | None = None) -> List[str]:
        """全部已用/已尝试过的码（只给码，兼容旧接口）。

        account 给了就只返回这个账号的（界面按账号展示用）。
        """
        with self._lock:
            return [u["code"] for u in self.used
                    if account is None
                    or (u.get("account") or "") == (account or "")]

    def used_records(self) -> List[Dict[str, Any]]:
        """带结果的已用记录（界面按结果着色用）。"""
        with self._lock:
            return [dict(u) for u in self.used]

    def purge_account(self, account: str) -> int:
        """删掉某账号的全部已用记录 + 它的码库文件，返回删掉的记录条数。

        删除账号要"连锅端"（2026-12-08 用户要求）：账号没了，记录留着只会
        变成孤儿（显示成别的账号的记录），越看越乱。
        """
        acc = (account or "").strip()
        removed = 0
        with self._lock:
            before = len(self.used)
            self.used = [u for u in self.used if (u.get("account") or "") != acc]
            removed = before - len(self.used)
            if removed:
                self._save_used()
            if acc and acc == self.account:
                # 当前账号被删：内存里的码库直接丢弃，且**不要写回**那个文件
                # （否则刚删掉的文件会被重新创建出来）
                self.codes = []
                self.account = ""
            try:
                p = codes_path_for(acc)
                if acc and p.exists():
                    p.unlink()
            except Exception:
                pass
        return removed

    def clear_used(self, account: str | None = None) -> None:
        """清空已用记录。

        account 给了就只清这个账号的 —— 「已用兑换码」页是按账号过滤的，
        清全部会把别的账号的记录一起删掉。None 才是清全部（兼容旧调用）。
        """
        with self._lock:
            if account is None:
                self.used = []
            else:
                acc = account or ""
                self.used = [u for u in self.used
                             if (u.get("account") or "") != acc]
            self._save_used()

    # ---------- 过滤 ----------
    @staticmethod
    def _expired(expires_at: str | None) -> bool:
        if not expires_at:
            return False
        try:
            exp = datetime.fromisoformat(expires_at)
            if exp.tzinfo is None:
                # 没带时区的时间按**本机时区**理解：用户填「2026-12-10 23:59」
                # 想的是自己这边的时间。以前一律当 UTC，会晚 8 小时才判过期，
                # 白白多占一天额度。
                exp = exp.astimezone()
            return exp < datetime.now(timezone.utc)
        except Exception:
            return False

    def pending(self, server: str = "cn", skip_used: bool = True,
                account: str | None = None) -> List[Dict[str, Any]]:
        """返回待兑换列表：匹配服务器、未过期、**当前账号**未出结果。

        account 为空串时只看「没有账号标签」的旧记录；None 表示不按账号过滤。
        """
        with self._lock:
            used_lower = {u["code"].lower() for u in self.used
                          if u.get("skippable", True)
                          and (account is None or (u.get("account") or "") == (account or ""))}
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

    def pending_all(self, account: str | None = None) -> List[Dict[str, Any]]:
        """全部待兑换码（不限服务器）—— 界面「待兑换库」卡片用这个。"""
        with self._lock:
            used_lower = {u["code"].lower() for u in self.used
                          if u.get("skippable", True)
                          and (account is None or (u.get("account") or "") == (account or ""))}
            return [dict(c) for c in self.codes
                    if not self._expired(c.get("expires_at"))
                    and c["code"].lower() not in used_lower]

    def library_view(self, account: str | None = None) -> List[Dict[str, Any]]:
        """待兑换库的视图 —— 界面「待兑换库」卡片直接渲染这个。

        ⚠️ 语义（2026-11-19 修正）：
        codes.json 里现在**只有还没出结果的码**（`record()` 会把出了结果的码移出）。
        所以这个列表 = 真正等着被兑换的码 + 已过期但还没试过的码。

        每个码带一个 status：
          pending —— 还没兑换，等着被兑换
          expired —— 已过期（还没试过，白占一个位置，可以删掉）
        """
        with self._lock:
            used_map: Dict[str, Dict[str, Any]] = {}
            for u in self.used:
                # 只收集**这个账号**的记录：别的账号兑过不影响我这边的待兑换
                if account is not None and (u.get("account") or "") != (account or ""):
                    continue
                used_map.setdefault(u["code"].lower(), u)
            out = []
            for c in self.codes:
                rec = used_map.get(c["code"].lower())
                if rec and rec.get("skippable", True):
                    # 理论上不该出现（record 已把码移出码库），
                    # 但兼容旧数据：已处理过的码不算待兑换
                    continue
                if self._expired(c.get("expires_at")):
                    status = "expired"
                else:
                    status = "pending"
                item = dict(c)
                item["status"] = status
                # RESULT_LABELS 里没有 pending/expired，以前两者都显示「待兑换」
                item["status_label"] = "已过期" if status == "expired" else "待兑换"
                item["used_at"] = (rec or {}).get("at")
                out.append(item)
            return out


def _current_account() -> str:
    try:
        from .accounts import accounts
        return str(accounts.current_account().get("id") or "default")
    except Exception:
        return "default"


codebook = CodeBook(account=_current_account())
