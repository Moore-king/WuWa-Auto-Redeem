# -*- coding: utf-8 -*-
"""路径解析：源码运行与打包成 exe 两种形态都能找到正确的目录。

之前所有模块都写死 `Path(__file__).resolve().parent.parent`，
打包成 onefile exe 后 __file__ 指向临时解包目录，会导致找不到模板/配置，
所以统一改走这里。

区分两类根目录：
  - **可写目录**（app_root）：配置 config.yaml、data/、logs/、用户自备模板
    → 打包后是 **exe 所在目录**，用户把 exe 和 assets/ 放一起即可；
  - **只读资源**（res_root）：界面 html/css/js、打包内置模板
    → 打包后在 PyInstaller 的临时解包目录里（sys._MEIPASS）。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    """是否运行在 PyInstaller 打包后的 exe 里。"""
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    """可写根目录：配置 / 数据 / 日志 / 用户自备模板。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def res_root() -> Path:
    """只读资源根目录：界面文件、打包内置模板。"""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
    return Path(__file__).resolve().parent.parent


def capture_out_dir() -> Path:
    """截图落盘目录（可写）：exe 同级的 assets/templates。"""
    d = app_root() / "assets" / "templates"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def templates_dir() -> Path:
    """模板目录（读取用）。

    优先用 exe 同级的 assets/templates（用户可以自己重新裁图替换），
    但**必须真的有模板文件**才优先 —— 否则首次运行时程序新建的空目录
    会把打包内置的那份模板挡掉，导致"模板全都没了"。
    """
    local = app_root() / "assets" / "templates"
    try:
        if local.is_dir() and any(local.glob("*.png")):
            return local
    except OSError:
        pass
    return res_root() / "assets" / "templates"


def gui_dir() -> Path:
    """界面文件目录（只读）。"""
    return res_root() / "app" / "gui"


def default_config_path() -> Path | None:
    """`config.default.yaml` 的位置：先找 exe 同级（用户可改），再找包内。

    打包后 `config.default.yaml` 被打进 exe 里（只读），exe 同级默认没有这个
    文件；以前只认 `ROOT / "config.default.yaml"`，于是打包后永远读不到默认
    配置里的中文注释，生成出来的 `config.yaml` 就是一堆没有说明的键值对。
    现在两边都找，找不到返回 None（调用方退回代码内置的 DEFAULTS）。
    """
    for base in (app_root(), res_root()):
        p = base / "config.default.yaml"
        try:
            if p.is_file():
                return p
        except OSError:
            pass
    return None


def check_writable(root: Path | None = None) -> str:
    """检查数据目录能不能写文件。能写返回空串，不能写返回原因。

    为什么要查：把 exe 放在 `C:\\Program Files` 这类受保护目录时，
    写 config.yaml / logs / data 全部会被 Windows 拒绝，而各处的异常都是
    `except OSError: pass`，用户只会看到「设置保存不了 / 日志是空的」，
    完全猜不到是目录权限问题。
    """
    d = root if root is not None else app_root()
    probe = None
    try:
        d.mkdir(parents=True, exist_ok=True)
        (d / "logs").mkdir(parents=True, exist_ok=True)
        probe = d / f".write_probe_{os.getpid()}"
        probe.write_bytes(b"ok")
        return ""
    except OSError as e:
        return f"{d} 不可写（{e.__class__.__name__}: {e}）"
    finally:
        # 探测文件必须删掉，失败也无所谓（下次探测会覆盖同一个名字）
        if probe is not None:
            try:
                probe.unlink()
            except OSError:
                pass


ROOT = app_root()
RES_ROOT = res_root()
