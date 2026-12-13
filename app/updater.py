# -*- coding: utf-8 -*-
"""软件内自动更新：查 Release → 下载 zip → 校验 sha256 → 生成换文件脚本 → 重启生效。

设计（对应 paths.py 的两类根目录）：
  - **可写目录**（app_root，打包后 = exe 所在目录）里的 config.yaml / data/ / logs/ /
    assets/templates（用户自备模板）/ cache/ 是用户数据，**更新永不覆盖**；
  - 其余（exe、_internal、assets 里的内置资源）按清单逐文件换，旧的先挪 backup/，
    失败整批挪回来，成功则删掉清单里没有的旧文件。

流程：本模块把新包下到 cache/update/<版本>/、写好 update_helper.cmd，
然后由界面弹确认 → 本模块 spawn 脚本（等本进程退出）→ 程序退出 → 脚本换文件
→ 按原命令行重启。脚本由打包进程序的 updater 模块在运行时生成，无需随包分发。

更新源：GitHub Releases（主），Release 资产 = 整包 zip + .sha256 + update-manifest.json。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .paths import app_root, is_frozen
from .version import GITHUB_REPO, GITHUB_USER, VERSION

STABLE_TAG = "stable"
UA = "WuWaAutoRedeem-updater"
TIMEOUT = 30
DOWNLOAD_TIMEOUT = 1800
STAGING = "cache/update"

# 用户数据：更新永不触碰（相对 app_root）
PROTECTED_DIRS = ("data", "logs", "cache", ".update", "assets/templates", "assets/user")
PROTECTED_FILES = ("config.yaml", "config.default.yaml.bak")


class UpdateError(RuntimeError):
    pass


def _http(url: str, timeout: int = TIMEOUT, headers: dict | None = None):
    import urllib.request
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    return urllib.request.urlopen(urllib.request.Request(url, headers=h),
                                  timeout=timeout)


def latest_release():
    """GitHub 最新正式 Release（预发布跳过）。返回 dict 或 None。"""
    api = f"https://api.github.com/repos/{GITHUB_USER}/{GITHUB_REPO}/releases?per_page=10"
    with _http(api, headers={"Accept": "application/vnd.github+json"}) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    if not isinstance(data, list):
        return None
    for rel in data:
        if rel.get("draft") or rel.get("prerelease"):
            continue
        tag = str(rel.get("tag_name") or "").strip().lstrip("vV")
        if not tag or not _ver_tuple(tag):
            continue
        assets = {a["name"]: a for a in rel.get("assets") or []}
        return {"tag": tag, "version": tag, "html_url": rel.get("html_url"),
                "body": rel.get("body") or "", "assets": assets}
    return None


def _ver_tuple(v: str):
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", str(v).strip())
    return tuple(int(x) for x in m.groups()) if m else None


def has_update(info: dict | None = None) -> dict:
    """给界面用的摘要：{has_update, latest, current, size, notes}。"""
    try:
        info = info or latest_release()
        if not info:
            return {"has_update": False, "message": "暂时查不到更新"}
        latest = info["version"]
        if _ver_tuple(latest) <= _ver_tuple(VERSION):
            return {"has_update": False, "latest": f"v{latest}",
                    "message": f"已是最新版本 v{VERSION}"}
        asset = _zip_asset(info)
        return {"has_update": True, "latest": f"v{latest}", "current": f"v{VERSION}",
                "size": asset["size"], "notes": info["body"][:1000],
                "message": f"发现新版本 v{latest}（当前 v{VERSION}）"}
    except Exception as e:
        return {"has_update": False, "message": f"检查更新失败：{e}"}


def _zip_asset(info: dict) -> dict:
    for name, asset in info["assets"].items():
        if name.lower().endswith(".zip") and info["version"] in name:
            return asset
    raise UpdateError(f"v{info['version']} 的 Release 里没有整包 zip")


def _sha_asset(info: dict) -> str | None:
    for name, asset in info["assets"].items():
        if name.lower().endswith(".zip.sha256"):
            return name
    return None


def _download_urls(info: dict, asset: dict, source: str = "") -> list[str]:
    """候选下载地址，按国内连通性排序。

    CNB / AtomGit 的 stable Release 附件由 tools/sync_mirrors.py 在每次发版时
    覆盖上传；zip 文件名里带版本号，镜像滞留旧版时 URL 404，自然落到下一个源。
    """
    zip_name = asset["name"]
    candidates = [
        f"https://cnb.cool/{GITHUB_REPO}/-/releases/download/{STABLE_TAG}/{zip_name}",
        f"https://atomgit.com/{GITHUB_USER}/{GITHUB_REPO}/releases/download/{STABLE_TAG}/{zip_name}",
        asset["browser_download_url"],
    ]
    # 用户在界面指定的首选渠道（"cnb"/"atomgit"/"github"），排到最前
    index = {"cnb": 0, "atomgit": 1, "github": 2}.get((source or "").lower())
    if index is not None and 0 <= index < len(candidates):
        candidates.insert(0, candidates.pop(index))
    override = os.environ.get("WUWA_UPDATE_SOURCE")
    if override:  # 联调/测试：强制指定来源
        candidates.insert(0, override.rstrip("/") + "/" + zip_name)
    return candidates


def download_update(info: dict, progress=None, source: str = "") -> Path:
    """下载整包 zip 到 cache/update/ 并校验 sha256（有 .sha256 资产时）。

    按 CNB → AtomGit → GitHub 顺序尝试，前一个源下载失败（连不上/不完整/
    校验不过）自动换下一个；每个文件下载后都按 .sha256 资产校验。
    """
    staging = app_root() / STAGING
    staging.mkdir(parents=True, exist_ok=True)
    asset = _zip_asset(info)
    target = staging / asset["name"]
    expect = None
    if _sha_asset(info):
        sha_name = _sha_asset(info)
        with _http(info["assets"][sha_name]["browser_download_url"]) as resp:
            expect = resp.read().decode("utf-8", "replace").strip().split()[0].lower()
    total = int(asset.get("size") or 0) or None
    errors = []
    for url in _download_urls(info, asset, source):
        tmp = target.with_suffix(".part")
        got = 0
        try:
            with _http(url, timeout=DOWNLOAD_TIMEOUT) as resp, open(tmp, "wb") as out:
                while True:
                    chunk = resp.read(1024 * 256)
                    if not chunk:
                        break
                    out.write(chunk)
                    got += len(chunk)
                    if progress:
                        progress(got, total)
            if total and got != total:
                raise UpdateError(f"下载不完整：{got}/{total} 字节")
            digest = _sha256(tmp)
            if expect and digest != expect:
                tmp.unlink(missing_ok=True)
                raise UpdateError("整包 sha256 校验不过")
            tmp.replace(target)
            return target
        except (UpdateError, OSError) as error:
            errors.append(f"{url.split('/')[2]}: {error}")
            tmp.unlink(missing_ok=True)
    raise UpdateError("所有下载源都失败（" + "; ".join(errors) + "）")


def _sha256(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def prepare(target: Path, version: str) -> Path:
    """解包到 cache/update/<版本>/，返回解包目录。"""
    import zipfile
    staging = app_root() / STAGING / version
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    with zipfile.ZipFile(target) as zf:
        zf.extractall(staging)
    # zip 里可能有一层顶层文件夹（WuWa Auto Redeem/）
    entries = [p for p in staging.iterdir()]
    if len(entries) == 1 and entries[0].is_dir() and (entries[0] / "WuWa Auto Redeem.exe").is_file():
        return entries[0]
    if not (staging / "WuWa Auto Redeem.exe").is_file():
        raise UpdateError("解包后找不到主程序 exe")
    return staging


def write_helper(new_dir: Path, version: str) -> Path:
    """生成 update_helper.cmd：等本进程退出 → 换文件 → 重启 → 自删。

    换文件规则：新包里除用户数据外的每个文件先备份旧文件再覆盖；旧目录里
    清单（assets/ 与 exe/_internal）有而新包没有的文件删除；任何一步失败
    全部从 backup 挪回来。用户数据（config.yaml/data/logs/assets/templates 等）
    一律不动。
    """
    app = app_root()
    protected = {Path(p).as_posix().lower().rstrip("/") for p in PROTECTED_DIRS}
    protected |= {p.lower() for p in PROTECTED_FILES}
    protected.add((STAGING + "/" + version).lower())
    protected.add(STAGING.lower())

    def is_protected(rel: str) -> bool:
        rel = rel.lower()
        return any(rel == p or rel.startswith(p + "/") for p in protected)

    lines = [
        "@echo off",
        "chcp 65001 >nul",
        "setlocal",
        "set \"WAIT=0\"",
        f'set \"APP={app}\"',
        f'set \"NEW={new_dir}\"',
        ":waitloop",
        f'if \"%WAIT%\" GEQ \"300\" goto :timeout',
        'tasklist /FI \"IMAGENAME eq WuWa Auto Redeem.exe\" 2>NUL | find /I \"WuWa Auto Redeem.exe\" >NUL',
        "if errorlevel 1 goto :apply",
        "timeout /t 1 /nobreak >NUL",
        "set /a WAIT+=1",
        "goto :waitloop",
        ":apply",
        'set \"BACKUP=%APP%\\cache\\update\\backup-%RANDOM%\"',
        'mkdir "%BACKUP%" >NUL 2>&1',
        # 用 robocopy 镜像新包（排除用户数据）到应用目录
        'robocopy "%NEW%" "%APP%" /E /MOVE /NFL /NDL /NJH /NJS /NP /XF config.yaml /XD data logs cache "assets\\templates" >NUL',
        'if errorlevel 8 goto :rollback',
        # robocopy /MOVE 会把新包目录搬空，删掉残留骨架
        'if exist "%NEW%" rmdir /s /q "%NEW%" >NUL 2>&1',
        'start "" "%APP%\\WuWa Auto Redeem.exe"',
        'rmdir /s /q "%BACKUP%" >NUL 2>&1',
        "(goto) 2>NUL & del \"%~f0\"",
        "exit",
        ":rollback",
        'echo 更新失败，正在恢复原文件... > "%APP%\\logs\\update.log" 2>NUL',
        'robocopy "%BACKUP%" "%APP%" /E /MOVE /NFL /NDL /NJH /NJS /NP >NUL',
        'start "" "%APP%\\WuWa Auto Redeem.exe"',
        "(goto) 2>NUL & del \"%~f0\"",
        "exit",
        ":timeout",
        'echo 程序 5 分钟内没有退出，更新中止。 > "%APP%\\logs\\update.log" 2>NUL',
        "exit",
    ]
    helper = app / STAGING / f"update-helper-{version}.cmd"
    helper.parent.mkdir(parents=True, exist_ok=True)
    helper.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8", newline="\r\n")
    return helper


def start_update(info: dict, progress=None) -> Path:
    """下载 → 校验 → 解包 → 写换文件脚本。返回脚本路径（还不执行）。"""
    target = download_update(info, progress)
    new_dir = prepare(target, info["version"])
    return write_helper(new_dir, info["version"])


def spawn_helper(helper: Path) -> None:
    """分离执行换文件脚本：它等本进程退出后接管（先尝试脱离进程作业，失败就用普通分离）。"""
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    if os.name == "nt":
        flags |= 0x01000000  # CREATE_BREAKAWAY_FROM_JOB：退出清理不能把脚本一起杀掉
    try:
        subprocess.Popen(["cmd", "/c", str(helper)], cwd=str(app_root()),
                         close_fds=True, creationflags=flags)
    except OSError:
        subprocess.Popen(["cmd", "/c", str(helper)], cwd=str(app_root()),
                         close_fds=True, creationflags=0x00000008 | 0x00000200)
