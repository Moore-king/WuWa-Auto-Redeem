# -*- coding: utf-8 -*-
"""一次性审计脚本：核对历史所有写操作是否越出项目目录。审计完即删。"""
import io
import json
import os
import re

SESSION = r"C:\Users\wds\.workbuddy\projects\c-Users-wds-Desktop-wwautocode\f13c074e-68aa-4b8d-93d4-8cee146de4f6.jsonl"
PROJ = "c:\\users\\wds\\desktop\\wwautocode"


def inside(path: str) -> bool:
    q = path.lower().replace("/", "\\").rstrip("\\")
    return q == PROJ or q.startswith(PROJ + "\\")


writes = []
cmds = []
with io.open(SESSION, encoding="utf-8", errors="replace") as fh:
    for i, line in enumerate(fh):
        if '"function_call"' not in line:
            continue
        try:
            o = json.loads(line)
        except Exception:
            continue
        if o.get("type") != "function_call":
            continue
        nm = o.get("name")
        a = o.get("arguments")
        if isinstance(a, str):
            try:
                a = json.loads(a)
            except Exception:
                a = {}
        a = a or {}
        if nm in ("Write", "Edit", "MultiEdit"):
            fp = a.get("file_path")
            if fp:
                writes.append((nm, fp))
        if nm in ("Bash", "Power"):
            cmds.append((i, nm, a.get("command", "") or ""))

print("=== 1) Write/Edit 目标是否越出项目目录 ===")
bad = [(n, p) for n, p in writes if not inside(p)]
print("  总调用 %d | 越界 %d" % (len(writes), len(bad)))
for n, p in bad:
    print("   OUT ", n, p)

print()
print("=== 2) 命令中的写盘动作是否指向项目外 ===")
pat = re.compile(
    r">\s*[A-Za-z]:\\|Out-File|Set-Content|Add-Content|pip install|"
    r"Remove-Item|\brm\s+-|\bdel\s+|Move-Item|Copy-Item|robocopy|taskkill",
    re.I)
susp = []
for i, nm, c in cmds:
    if not pat.search(c):
        continue
    paths = re.findall(r"[A-Za-z]:\\[^\s\"'<>|;]+", c)
    out = [p for p in paths if not inside(p.rstrip(".,;"))]
    if out:
        susp.append((i, nm, c, out))
for i, nm, c, out in susp:
    print("   OUT line %d [%s] | %s" % (i, nm, c.replace("\n", " ")[:110]))
    for p in out[:6]:
        print("        ->", p)
print("  越界写盘命令数:", len(susp))
