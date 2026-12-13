"""把 WuWa Auto Redeem 的源码与更新产物同步到镜像（CNB / AtomGit）。

用法
----

    python tools\\sync_mirrors.py              # 推 main/tag + 上传 stable 附件
    python tools\\sync_mirrors.py --git-only
    python tools\\sync_mirrors.py --assets-only
    python tools\\sync_mirrors.py --dry-run

更新器（app/updater.py）按 GitHub Release 判定新版本，下载则按
CNB → AtomGit → GitHub 顺序尝试；两镜像的 stable Release 附件必须与
GitHub 最新正式版保持一致（本脚本负责覆盖上传）。

凭据读工作区根 ``.tokens/令牌填这里.txt``（不入库、不打印）。
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
import ssl
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKEN_FILE = ROOT.parent / ".tokens" / "令牌填这里.txt"

REPO = "Moore-king/WuWa-Auto-Redeem"
CNB_REPO = "Moore-king/WuWa-Auto-Redeem"
CNB_API = "https://api.cnb.cool"
ATOMGIT_NS = "Moore-king"
ATOMGIT_API = "https://api.atomgit.com/api/v5"

STABLE_TAG = "stable"
STABLE_BODY = "软件内自动更新专用源：此处附件永远指向最新版，请勿手动下载本页，去 Releases 列表挑版本。"
BRANCH = "main"

ctx = ssl._create_unverified_context()


def read_tokens() -> dict[str, str]:
    if not TOKEN_FILE.is_file():
        raise SystemExit(f"找不到令牌文件：{TOKEN_FILE}")
    tokens: dict[str, str] = {}
    for line in TOKEN_FILE.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^(CNB_TOKEN|CNB_USER|ATOMGIT_TOKEN|ATOMGIT_USER)=(\S+)", line.strip())
        if m:
            tokens[m.group(1)] = m.group(2)
    missing = [k for k in ("CNB_TOKEN", "ATOMGIT_TOKEN") if k not in tokens]
    if missing:
        raise SystemExit(f"令牌文件缺 {missing}")
    return tokens


def request(method: str, url: str, *, token: str = "", headers: dict | None = None,
            payload: dict | None = None, data: bytes | None = None,
            content_type: str = "application/json") -> tuple[int, bytes]:
    head = {"User-Agent": "wuwa-mirror-sync", "Accept": "application/vnd.cnb.api+json"}
    if token:
        head["Authorization"] = f"Bearer {token}"
    if headers:
        head.update(headers)
    body = data
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    # OBS 等对象存储用回调头里的 Content-Type 参与签名，不能被默认值覆盖
    if body is not None and "Content-Type" not in head:
        head["Content-Type"] = content_type
    req = urllib.request.Request(url, data=body, headers=head, method=method)
    try:
        with urllib.request.urlopen(req, timeout=1800, context=ctx) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace").encode("utf-8", "replace")
    except OSError as error:
        return 0, str(error).encode()


def current_version() -> str:
    text = (ROOT / "app" / "version.py").read_text(encoding="utf-8")
    return re.search(r'^VERSION\s*=\s*"([^"]+)"', text, re.M).group(1)


def git_push(url: str, what: list[str], label: str) -> bool:
    proc = subprocess.run(["git", "-c", "http.sslVerify=false", "push", url, *what],
                          capture_output=True, text=True, cwd=str(ROOT),
                          env={**__import__("os").environ, "GIT_TERMINAL_PROMPT": "0"})
    ok = proc.returncode == 0
    print(f"  [{'OK' if ok else 'FAIL'}] {label}")
    if not ok:
        print("    " + (proc.stderr or proc.stdout).strip()[-400:])
    return ok


# ------------------------------- CNB ---------------------------------------


def cnb_release(token: str, tag: str) -> dict | None:
    status, body = request("GET", f"{CNB_API}/{CNB_REPO}/-/releases/tags/{tag}", token=token)
    return json.loads(body) if status == 200 else None


def cnb_upload_asset(token: str, release_id: str, path: Path) -> bool:
    status, body = request(
        "POST", f"{CNB_API}/{CNB_REPO}/-/releases/{release_id}/asset-upload-url", token=token,
        payload={"asset_name": path.name, "overwrite": True, "size": path.stat().st_size, "ttl": 180})
    if status not in (200, 201):  # 成功创建上传会话返回 201
        print(f"  [FAIL] CNB 取上传地址 {path.name}: HTTP {status} {body[:150]!r}")
        return False
    info = json.loads(body)
    upload_url = info.get("upload_url") or info.get("url")
    verify_url = info.get("verify_url") or ""
    headers = {"Content-Type": mimetypes.guess_type(path.name)[0] or "application/octet-stream"}
    if info.get("headers"):
        headers.update(info["headers"])
    status, _ = request("PUT", upload_url, headers=headers, data=path.read_bytes())
    if status not in (200, 201):
        print(f"  [FAIL] CNB PUT {path.name}: HTTP {status}")
        return False
    if verify_url:
        s3, b3 = request("POST", verify_url, token=token)  # 确认必须 POST
        if s3 not in (200, 201):
            print(f"  [FAIL] CNB 确认 {path.name}: HTTP {s3} {b3[:150]!r}")
            return False
    return True


def cnb_ensure_stable(token: str) -> str | None:
    release = cnb_release(token, STABLE_TAG)
    if release:
        return str(release["id"])
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                          cwd=str(ROOT)).stdout.strip()
    status, body = request("POST", f"{CNB_API}/{CNB_REPO}/-/releases", token=token,
                           payload={"tag_name": STABLE_TAG, "name": STABLE_TAG,
                                    "body": STABLE_BODY, "target_commitish": head})
    if status not in (200, 201):
        print(f"  [FAIL] CNB 创建 stable Release: HTTP {status} {body[:200]!r}")
        return None
    return str(json.loads(body)["id"])


# ------------------------------ AtomGit ------------------------------------


def _atomgit_assets(token: str, tag: str) -> dict[str, int]:
    status, body = request("GET", f"{ATOMGIT_API}/repos/{ATOMGIT_NS}/{REPO.split('/')[-1]}"
                                  f"/releases/tags/{tag}?access_token={token}")
    if status != 200:
        return {}
    return {a.get("name", ""): int(a.get("size") or 0)
            for a in json.loads(body).get("assets", []) if isinstance(a, dict)}


def atomgit_upload_asset(token: str, tag: str, path: Path, retries: int = 3) -> bool:
    # 幂等：同名同大小已在 → 跳过（覆盖上传的回调会回 203，不可靠）
    existing = _atomgit_assets(token, tag)
    if existing.get(path.name) == path.stat().st_size:
        return True
    if path.name in existing:
        # 同名不同内容：AtomGit 的覆盖上传回调会回 203 且内容可能没换，
        # 先删旧附件再当新附件传（DELETE /releases/{tag}/attach_files/{id}）
        s_del, b_del = request("GET", f"{ATOMGIT_API}/repos/{ATOMGIT_NS}/{REPO.split('/')[-1]}"
                                      f"/releases/tags/{tag}?access_token={token}")
        if s_del == 200:
            for a in json.loads(b_del).get("assets", []):
                if a.get("name") == path.name and a.get("id"):
                    request("DELETE", f"{ATOMGIT_API}/repos/{ATOMGIT_NS}/{REPO.split('/')[-1]}"
                                      f"/releases/{tag}/attach_files/{a['id']}?access_token={token}")
                    break
    for attempt in range(1, retries + 1):
        status, body = request("GET", f"{ATOMGIT_API}/repos/{ATOMGIT_NS}/{REPO.split('/')[-1]}"
                                      f"/releases/{tag}/upload_url?access_token={token}"
                                      f"&file_name={path.name}")
        if status != 200:
            print(f"  [FAIL] AtomGit 取上传地址 {path.name}: HTTP {status} {body[:150]!r}")
            return False
        info = json.loads(body)
        status, resp = request("PUT", info["url"], headers=info.get("headers") or {},
                               data=path.read_bytes())
        # 203 = OBS 已收到、平台回调确认失败：以资产列表实查为准
        if status in (200, 201, 203):
            if _atomgit_assets(token, tag).get(path.name) == path.stat().st_size:
                return True
        print(f"  [重试 {attempt}/{retries}] AtomGit PUT {path.name}: HTTP {status} {resp[:120]!r}")
    return False


def atomgit_ensure_stable(token: str) -> bool:
    status, body = request("GET", f"{ATOMGIT_API}/repos/{ATOMGIT_NS}/{REPO.split('/')[-1]}"
                                  f"/releases/tags/{STABLE_TAG}?access_token={token}")
    if status == 200:
        return True
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True,
                          cwd=str(ROOT)).stdout.strip()
    status, body = request("POST", f"{ATOMGIT_API}/repos/{ATOMGIT_NS}/{REPO.split('/')[-1]}"
                                   f"/releases?access_token={token}",
                           payload={"tag_name": STABLE_TAG, "name": STABLE_TAG,
                                    "body": STABLE_BODY, "target_commitish": head,
                                    "release_status": "latest"})
    if status not in (200, 201):
        print(f"  [FAIL] AtomGit 创建 stable Release: HTTP {status} {body[:200]!r}")
        return False
    return True


# -------------------------------- main --------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description="同步 WuWa 源码与更新产物到 CNB / AtomGit")
    parser.add_argument("--git-only", action="store_true")
    parser.add_argument("--assets-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    tokens = read_tokens()
    version = current_version()
    zip_path = ROOT / "dist" / f"WuWa-Auto-Redeem-v{version}.zip"
    assets = []
    if zip_path.is_file():
        assets.append(zip_path)
        sha = zip_path.with_suffix(".zip.sha256")
        if sha.is_file():
            assets.append(sha)
    else:
        print(f"注意：{zip_path.name} 不存在，无附件可传")

    git_url_cnb = f"https://cnb:{tokens['CNB_TOKEN']}@cnb.cool/{CNB_REPO}.git"
    git_url_ag = (f"https://{tokens['ATOMGIT_USER']}:{tokens['ATOMGIT_TOKEN']}"
                  f"@atomgit.com/{ATOMGIT_NS}/{REPO.split('/')[-1]}.git")

    print("计划：")
    if not args.assets_only:
        print(f"  - push {BRANCH} 与 v{version} -> CNB / AtomGit")
    if not args.git_only:
        for a in assets:
            print(f"  - 上传 {a.name} ({a.stat().st_size/1024/1024:.1f} MB) -> 两镜像 stable Release")
    if args.dry_run:
        print("--dry-run：没有执行")
        return 0

    rc = 0
    if not args.assets_only:
        print("\n== 推送源码 ==")
        for url, label in [(git_url_cnb, "CNB"), (git_url_ag, "AtomGit")]:
            # tag 允许强推：开发期 tag 随发版前移，镜像只是本仓库的影子
            if not git_push(url, [BRANCH, f"+refs/tags/v{version}"], label):
                rc = 1
    if not args.git_only and assets:
        print("\n== 上传更新产物到 stable ==")
        print("-- CNB --")
        release_id = cnb_ensure_stable(tokens["CNB_TOKEN"])
        if release_id:
            for path in assets:
                ok = cnb_upload_asset(tokens["CNB_TOKEN"], release_id, path)
                print(f"  [{'OK' if ok else 'FAIL'}] {path.name}")
                rc = rc or (0 if ok else 1)
        else:
            rc = 1
        print("-- AtomGit --")
        if atomgit_ensure_stable(tokens["ATOMGIT_TOKEN"]):
            for path in assets:
                ok = atomgit_upload_asset(tokens["ATOMGIT_TOKEN"], STABLE_TAG, path)
                print(f"  [{'OK' if ok else 'FAIL'}] {path.name}")
                rc = rc or (0 if ok else 1)
        else:
            rc = 1
    print("\n完成" if rc == 0 else "\n有失败项")
    return rc


if __name__ == "__main__":
    sys.exit(main())
