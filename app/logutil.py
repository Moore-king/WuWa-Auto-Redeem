# -*- coding: utf-8 -*-
"""日志文件工具：带体积上限的轮转追加写入。

pythonw.exe 没有控制台，stdout/stderr 全被重定向到 ``logs/app.log``
（启动信息、未捕获异常的堆栈都往里写）。以前用 ``open(..., "a")`` 纯追加，
程序用久了这个文件会一路涨到几十上百 MB，所以这里加一个轻量轮转：

    app.log  超过 max_bytes  →  依次改名 app.log.1、app.log.2 …
    最老的一份（app.log.N）直接丢弃

只实现 sys.stdout / sys.stderr 需要的接口（write / flush / fileno / isatty…），
其余属性转发给内部文件对象，``print``、``traceback``、第三方库写日志都能用。
"""
from __future__ import annotations

import threading
from pathlib import Path

DEFAULT_MAX_BYTES = 2 * 1024 * 1024   # 单份 app.log 上限 2 MB
DEFAULT_BACKUPS = 2                    # 历史份数：app.log.1 / app.log.2


class RotatingLog:
    """按体积轮转的文本日志写入器。"""

    encoding = "utf-8"
    errors = "replace"

    def __init__(self, path: Path, max_bytes: int = DEFAULT_MAX_BYTES,
                 backups: int = DEFAULT_BACKUPS):
        self.path = Path(path)
        self.max_bytes = max(1024, int(max_bytes))
        self.backups = max(1, int(backups))
        self._lock = threading.RLock()
        self._fp = None
        # 日志文件能不能写：放在 Program Files 这类受保护目录时会 False。
        # 不能写也**绝不能**让程序起不来 —— 主流程会检查这个标志并弹窗提示。
        self.ok = False
        self._rotate_failed = False
        self._writes_since_fail = 0
        self._open()

    # ---------- 内部 ----------
    def _open(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fp = open(self.path, "a", encoding=self.encoding, buffering=1)
            self.ok = True
        except OSError:
            self._fp = None
            self.ok = False

    def _rotate(self) -> None:
        """app.log → .1，旧的 .1 → .2 …（最老的删掉），然后重开新文件。"""
        try:
            self._fp.close()
        except Exception:
            pass
        rotated = False
        for i in range(self.backups, 0, -1):
            src = self.path if i == 1 else self.path.with_name(f"{self.path.name}.{i - 1}")
            dst = self.path.with_name(f"{self.path.name}.{i}")
            if not src.exists():
                continue
            try:
                if dst.exists():
                    dst.unlink()
                src.rename(dst)
                rotated = True
            except OSError:
                pass
        self._open()
        # 轮转失败（文件被编辑器/杀毒软件占用）时 _open() 会重开同一个大文件，
        # 于是每次写入都重试一次轮转、每次都失败，app.log 就无限涨下去。
        # 记一个标记，让 write() 在轮转恢复之前不再反复尝试。
        self._rotate_failed = not rotated

    def size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    # ---------- 文件接口 ----------
    def write(self, s: str) -> int:  # type: ignore[override]
        if not s:
            return 0
        with self._lock:
            if self._fp is None:
                return len(s)
            try:
                size = self._fp.tell()
                incoming = len(s.encode(self.encoding, "replace"))
                # 先把这一笔算进去：否则单份文件会超上限「一整个写块」
                if size > 0 and size + incoming > self.max_bytes:
                    # 上次轮转失败就先不重试（每写一行都重试一次既慢又没用），
                    # 改成每 200 次写再试一次，文件被释放后能自动恢复轮转。
                    if not self._rotate_failed or self._writes_since_fail >= 200:
                        self._rotate()
                        self._writes_since_fail = 0
                    else:
                        self._writes_since_fail += 1
            except Exception:
                pass
            try:
                if self._fp is None:
                    return len(s)
                return self._fp.write(s)
            except Exception:
                # 写日志失败绝不能把主流程带崩
                return len(s)

    def flush(self) -> None:
        with self._lock:
            try:
                if self._fp is not None:
                    self._fp.flush()
            except Exception:
                pass

    def fileno(self) -> int:
        if self._fp is None:
            raise OSError("日志文件不可写（目录权限不足）")
        return self._fp.fileno()

    def isatty(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def readable(self) -> bool:
        return False

    def close(self) -> None:
        with self._lock:
            try:
                self._fp.close()
            except Exception:
                pass

    def __getattr__(self, item):
        # 其余接口（name / mode / buffer …）一律转发
        try:
            fp = self.__dict__["_fp"]
        except KeyError:
            raise AttributeError(item) from None
        return getattr(fp, item)
