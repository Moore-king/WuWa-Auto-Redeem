# -*- coding: utf-8 -*-
"""最小提权探针：验证 ShellExecuteW runas 在本机是否真的能拉起提权进程。

只写一个文本文件到 logs/，不碰其它任何东西。
"""
import ctypes
import os
import sys
from pathlib import Path

out = Path(__file__).resolve().parent.parent / "logs" / "_elev_test.txt"
try:
    admin = ctypes.windll.shell32.IsUserAnAdmin()
    out.write_text(
        f"admin={bool(admin)}\npid={os.getpid()}\nexe={sys.executable}\n",
        encoding="utf-8")
except Exception as e:
    try:
        out.write_text(f"ERROR {e}", encoding="utf-8")
    except Exception:
        pass
