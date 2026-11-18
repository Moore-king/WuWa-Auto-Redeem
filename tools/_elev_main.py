# -*- coding: utf-8 -*-
"""提权启动 main.py 并把 stdout/stderr 收进 logs/_elev_main.log。

用途：诊断「以管理员身份启动后程序没起来」的问题。
提权本身由外层 ShellExecuteW(runas) 完成，本脚本只是拿到输出。
"""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "logs" / "_elev_main.log"
PY = sys.executable

with LOG.open("w", encoding="utf-8", buffering=1) as fp:
    fp.write(f"wrapper admin={__import__('ctypes').windll.shell32.IsUserAnAdmin()}\n")
    fp.write(f"exe={PY}\n")
    p = subprocess.Popen([PY, str(ROOT / "main.py")],
                         stdout=fp, stderr=subprocess.STDOUT,
                         cwd=str(ROOT))
    fp.write(f"child pid={p.pid}\n")
    fp.flush()
    time.sleep(12)
    fp.write(f"child alive after 12s = {p.poll() is None}\n")
