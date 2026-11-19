# -*- coding: utf-8 -*-
"""日志目录里「结果截图」的自动清理。

`logs/result_<兑换码>.png` 这类截图是每判完一个码存一张，撞墙 / 领奖 /
邮件页认不出来时也各存一张，单张 0.7~1.2 MB。不留上限的话跑几个月就能
攒到几百 MB，所以这里做「只留最近 N 张」。

几点取舍：
  - **按修改时间**排序，最老的先删。兑换码是随机 12 位字符串，
    按文件名排序毫无意义（那不是时间顺序）。
  - 只处理目录**第一层**的 .png，`_` 开头的临时文件跳过
    （`_preview.png` 之类归截图预览用，不算结果截图）。
  - 任何失败（文件正被图片查看器占用、权限不足）都静默跳过 ——
    清理是"顺手做的事"，绝不能因为它把兑换流程带崩。
  - keep <= 0 表示**不限制**（用户想全留着事后核对）。
"""
from __future__ import annotations

from pathlib import Path
from typing import List

DEFAULT_KEEP = 50


def _shot_files(directory: Path) -> List[Path]:
    """列出目录里可清理的截图，按修改时间从旧到新排序。"""
    try:
        candidates = [
            p for p in directory.glob("*.png")
            if p.is_file() and not p.name.startswith("_")
        ]
    except OSError:
        return []
    stamped = []
    for p in candidates:
        try:
            stamped.append((p.stat().st_mtime, p))
        except OSError:
            continue      # 刚好被删掉/挪走，跳过
    stamped.sort(key=lambda x: x[0])
    return [p for _, p in stamped]


def prune_shots(directory: Path, keep: int = DEFAULT_KEEP) -> int:
    """只保留最近 keep 张截图，返回实际删掉的张数。

    keep <= 0 表示不清理，返回 0。
    """
    try:
        keep = int(keep)
    except (TypeError, ValueError):
        keep = DEFAULT_KEEP
    if keep <= 0:
        return 0
    try:
        files = _shot_files(Path(directory))
    except OSError:
        return 0
    extra = len(files) - keep
    if extra <= 0:
        return 0
    removed = 0
    for p in files[:extra]:
        try:
            p.unlink()
            removed += 1
        except OSError:
            # 被占用（你正开着这张图看）就留着，下次再清
            continue
    return removed
