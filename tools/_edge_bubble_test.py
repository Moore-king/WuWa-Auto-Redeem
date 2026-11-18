# -*- coding: utf-8 -*-
"""临时诊断：Edge --app 启动时那个「同步浏览器数据」气泡能不能用命令行参数消掉。

只在本项目目录内建临时 profile，绝不碰用户默认 Edge 配置。
"""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
URL = "http://127.0.0.1:8759/"

VARIANTS = {
    "A_baseline": ["--no-first-run", "--no-default-browser-check"],
    "B_disable_sync": [
        "--no-first-run", "--no-default-browser-check",
        "--disable-sync",
        "--disable-features=msEdgeSync,msEdgeSignin,msEdgeSSO,msEdgeFirstRunExperience",
        "--disable-session-crashed-bubble",
    ],
    "C_guest": [
        "--guest", "--no-first-run", "--no-default-browser-check", "--disable-sync",
    ],
}


def enum_windows(pid_holder):
    """列出所有 Edge 相关顶层窗口（标题/类名/矩形）。"""
    import win32gui
    out = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        cls = win32gui.GetClassName(hwnd)
        if title or "bubble" in cls.lower() or "WebView" in cls:
            out.append((hwnd, cls, title, win32gui.GetWindowRect(hwnd)))
    win32gui.EnumWindows(cb, None)
    return out


def main():
    variant = sys.argv[1] if len(sys.argv) > 1 else "B_disable_sync"
    args = VARIANTS[variant]
    prof = ROOT / f".edge_test_{variant}"
    prof.mkdir(parents=True, exist_ok=True)
    cmd = [EDGE, f"--app={URL}", f"--user-data-dir={prof}",
           "--window-size=1180,760"] + args
    print(f"--- 变体 {variant} ---")
    print(" ".join(cmd))
    proc = subprocess.Popen(cmd)
    time.sleep(12)
    wins = enum_windows(proc)
    print(f"\n可见窗口 {len(wins)} 个：")
    for hwnd, cls, title, rect in wins:
        print(f"  hwnd={hwnd} class={cls!r} title={title!r} rect={rect}")
    # 截整个屏幕左上 1400x900，看气泡是否出现
    try:
        import mss
        from PIL import Image
        with mss.mss() as sct:
            s = sct.grab({"left": 0, "top": 0, "width": 1600, "height": 1000})
            out = ROOT / "logs" / f"_edge_{variant}.png"
            Image.frombytes("RGB", s.size, s.rgb).save(out)
        print("截图:", out)
    except Exception as e:
        print("截图失败:", e)
    try:
        proc.terminate()
    except Exception:
        pass


if __name__ == "__main__":
    main()
