# -*- coding: utf-8 -*-
"""鸣潮自动兑换工具 - 应用入口（单窗口版）。

用 pythonw.exe 启动，无黑色控制台窗口：
  - 只有一个界面窗口（Edge/Chrome --app 模式）+ 系统托盘图标
  - 运行日志在界面里查看，启动信息写入 logs/app.log
  - 固定 Edge 用户目录 + 单实例锁，杜绝多开
  - 托盘「退出」彻底结束进程；「显示界面」复用已有窗口，绝不新建
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from ctypes import wintypes
from pathlib import Path

from app.paths import ROOT, check_writable, is_frozen, res_root  # noqa: E402

sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

# pythonw.exe 没有控制台，stdout/stderr 为 None；重定向到日志文件，避免 print 报错
# app.log 带体积上限（默认 2MB），超了自动轮转成 app.log.1 / .2，不会无限长大
from app.logutil import RotatingLog  # noqa: E402

LOG_PATH = ROOT / "logs" / "app.log"
_log_fp = RotatingLog(LOG_PATH)
if sys.stdout is None:
    sys.stdout = _log_fp
if sys.stderr is None:
    sys.stderr = _log_fp

from app.config import DEFAULTS, config, ensure_config_file  # noqa: E402
from app.server import check_update, serve  # noqa: E402
from app.version import GITHUB_URL, VERSION_DISPLAY  # noqa: E402


# ---------------------------------------------------------------- 全局异常兜底
def _install_excepthooks() -> None:
    """把"没人接住"的异常写进 logs/app.log。

    为什么必须有：pythonw.exe 没有控制台，`sys.stderr` 是 None（下面虽然
    重定向到了日志文件，但**未捕获异常走的是 excepthook**，不会自动落盘）。
    以前主线程/子线程里漏掉的异常会让程序**悄无声息地停住或半死**
    ——用户只看到"点了没反应"，日志里什么都没有。

    现在统一记成：

        [2026-11-20 01:30:00] 未捕获异常（MainThread）:
        Traceback (most recent call last):
        ...

    主线程和子线程都装（`threading.excepthook` 是 3.8+ 才有，失败就跳过）。
    """

    def _write(exc_type, exc, tb, thread_name: str = "MainThread") -> None:
        try:
            from datetime import datetime
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            _log_fp.write(f"\n[{ts}] 未捕获异常（{thread_name}）:\n")
            traceback.print_exception(exc_type, exc, tb, file=_log_fp)
            _log_fp.flush()
        except Exception:
            pass

    def _main_hook(exc_type, exc, tb):
        _write(exc_type, exc, tb)
        # sys.stderr 已经被指到 _log_fp 时不要再让默认钩子写一遍（会重复）
        if sys.stderr is not _log_fp:
            try:
                sys.__excepthook__(exc_type, exc, tb)
            except Exception:
                pass

    sys.excepthook = _main_hook

    def _thread_hook(args):
        # 线程里 SystemExit 是正常退出，不算异常
        if args.exc_type is SystemExit:
            return
        name = getattr(getattr(args, "thread", None), "name", "线程")
        _write(args.exc_type, args.exc_value, args.exc_traceback, f"线程 {name}")

    try:
        threading.excepthook = _thread_hook
    except Exception:
        pass

    _log_fp.write(
        f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] 全局异常钩子已安装，"
        f"未捕获异常将写入 {LOG_PATH}\n")
    _log_fp.flush()


_install_excepthooks()

# 全局退出信号：托盘回调用它通知主线程真正退出
EXIT_EVENT = threading.Event()
# 由 --app 启动的浏览器进程，退出时一并结束
_browser_procs: list = []
# 窗口标题关键字（= index.html 的 <title>）
WINDOW_TITLE = "WuWa Auto Redeem · 鸣潮自动兑换"
# 固定浏览器用户目录：保证所有 --app 窗口归属同一实例，避免多开
# 放在 %LOCALAPPDATA% 而不是 exe 同级 —— Edge 跑一次会在这里写几百 MB 缓存，
# 放在软件目录会让「解压即用」的文件夹从 230MB 一路涨到 800MB+，
# 而且程序放进只读目录（如 Program Files）时就写不进去、直接开不了窗口。
def _profile_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        p = Path(base) / "WuWaAutoRedeem" / "browser-profile"
        try:
            p.mkdir(parents=True, exist_ok=True)
            return p
        except OSError:
            pass
    # 环境变量异常时才退回软件目录，保证极端情况下还能开窗
    return ROOT / ".browser-profile"


PROFILE_DIR = _profile_dir()


def _drop_legacy_profile() -> None:
    """旧版本把浏览器缓存写在 exe 同级，换到 LOCALAPPDATA 后把旧的清掉。

    只认「软件根目录下、名字是 .browser-profile、里面有 Edge 的 Local State」
    这三个条件同时成立的目录，避免误删同名文件夹；删不掉（还被占用）就跳过。
    """
    legacy = ROOT / ".browser-profile"
    try:
        if legacy.resolve() == PROFILE_DIR.resolve():
            return
        if not legacy.is_dir() or not (legacy / "Local State").exists():
            return
        shutil.rmtree(legacy, ignore_errors=True)
    except Exception:
        pass
# 窗口操作锁：防止并发调用导致重复开窗
_WINDOW_LOCK = threading.RLock()
_app_hwnd = None
# 界面窗口是否曾被成功打开过（用于判断"用户点了×关闭"）
_window_ever_opened = False
# 单实例互斥锁句柄（保持引用，防止被 GC 释放）
_MUTEX_HANDLE = None


# ---------------------------------------------------------------- 管理员提权
def _is_admin() -> bool:
    try:
        return ctypes.windll.shell32.IsUserAnAdmin() != 0
    except Exception:
        return False


def _elevate_self() -> bool:
    """把自己以管理员身份重新拉起。返回 True 表示提权实例已启动。

    为什么 exe 必须自己提权：原来 .bat 负责弹 UAC，打包成 exe 之后没有
    .bat 了。而游戏通常是「以管理员身份运行」的，如果本进程不是管理员，
    Windows 的 UIPI 会拦掉后台截图和消息投递（表现为识别一直失败）。
    """
    try:
        exe = sys.executable
        params = subprocess.list2cmdline(sys.argv[1:])
        rc = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, params, str(ROOT), 1)
        return rc > 32
    except Exception:
        return False


def _ensure_admin() -> bool:
    """确保以管理员身份运行。

    返回 True = 可以继续；False = 已拉起提权实例，本实例应立即退出。
    源码运行（.bat）时 .bat 已经提过权，这里直接放行。
    """
    if not is_frozen():
        return True
    if _is_admin():
        return True
    print("需要管理员权限，正在请求提权…", flush=True)
    if _elevate_self():
        return False
    print("提权未获批准：后台截图和点击可能被 Windows 拦截", flush=True)
    return True


# ---------------------------------------------------------------- 目录可写检测
def _msgbox(text: str, title: str = "WuWa Auto Redeem") -> None:
    """弹一个原生 Windows 消息框。

    pythonw 没有控制台，出了「程序起不来」这种事只能靠弹窗告诉用户，
    否则双击之后就是**什么都不发生**，完全没法自查。
    """
    try:
        # 0x10 = 错误图标，0x40000 = 置顶（防止被其他窗口盖住）
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 | 0x40000)
    except Exception:
        print(f"{title}: {text}", flush=True)


def _check_writable() -> bool:
    """检查程序所在目录能不能写文件，不能写就弹窗说明原因并退出。

    背景：把程序放到 `C:\\Program Files` 这类受保护目录时，config.yaml /
    logs / data 全都写不进去。以前这些写入都是 `except OSError: pass`，
    用户只看到「设置保存不了」「日志是空的」，根本猜不到是权限问题。
    现在提前检测，一次说清楚怎么解决。
    """
    problem = check_writable()
    if not problem:
        if not getattr(_log_fp, "ok", True):
            print(f"警告：日志文件写不进去（{LOG_PATH}），但不影响兑换", flush=True)
        return True

    text = (
        "程序所在目录不能写文件，无法保存设置、日志和兑换记录。\n\n"
        f"{problem}\n\n"
        "解决办法（任选一个）：\n"
        "1) 把整个程序文件夹移到桌面或 D 盘（推荐，例如 D:\\WuWa Auto Redeem），"
        "再双击启动；\n"
        "2) 右键程序 →「以管理员身份运行」。\n\n"
        "请勿把程序放在 C:\\Program Files 这类受保护目录下运行。"
    )
    _msgbox(text)
    print(text, flush=True)
    return False


# ---------------------------------------------------------------- 单实例
def acquire_single_instance() -> bool:
    """成功获取锁返回 True；已有实例在运行返回 False。"""
    global _MUTEX_HANDLE
    try:
        # use_last_error=True + ctypes.get_last_error() 是 ctypes 文档指定的
        # 读取 Win32 last-error 的方式。以前用 ctypes.windll.kernel32
        # .GetLastError()：windll 的每次外呼之间，last error 可能被 ctypes
        # 内部的转换操作冲掉 —— 极端情况下首个实例被误判成「已有实例」
        # 直接退出，或反过来第二个实例没被拦住（双开）。
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        k32.CreateMutexW.restype = wintypes.HANDLE
        handle = k32.CreateMutexW(None, True, "Local\\WuWaAutoRedeem_SingleInstance")
        if not handle:
            return True
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            return False
        _MUTEX_HANDLE = handle
        return True
    except Exception:
        return True  # 异常时放行，避免完全无法启动


def _ensure_defaults():
    """确保默认配置与数据文件存在。

    配置这块有两个坑，都在 0.6.2 修掉：

    1. 打包后 `config.default.yaml` 在 exe 包内（只读），exe 同级没有，
       旧代码只认 `ROOT / "config.default.yaml"` → 永远读不到 → 生成出来的
       `config.yaml` 没有中文注释。现在走 `ensure_config_file()`，
       它会自动找到包内那份并**按原文**抄成 config.yaml。
    2. 以前只生成 `config.default.yaml`，`config.yaml` 要等用户改过一次设置才
       出现 —— 打开文件夹找不到配置文件，很容易以为程序没装好。
    """
    # 一句话搞定：找到默认配置（包内或同级）→ 原样抄成 config.yaml（带注释）
    if ensure_config_file():
        print("已生成 config.yaml（含中文注释），可直接用记事本修改", flush=True)
    elif not (ROOT / "config.yaml").exists():
        # 连默认配置都没有（极少见）：用代码里内置的 DEFAULTS 兜底，保证能跑
        try:
            import yaml
            (ROOT / "config.yaml").write_text(
                yaml.safe_dump(DEFAULTS, allow_unicode=True, sort_keys=False),
                encoding="utf-8")
        except Exception:
            pass
    # data/ 下的码库文件不预建：它们是**按账号**命名的（codes.<账号>.json），
    # 由 CodeBook 在第一次保存时创建（_save_codes 会自己 mkdir）。
    # 以前这里会写两个空的 codes.json / used_codes.json，结果第一次打开软件
    # 目录里就凭空多出两个用不上的文件 —— 用户会以为那就是码库，删错了才发现
    # 真正的码库叫 codes.acc_default.json。
    # 模板目录：打包成 exe 时，把内置模板释放到 exe 同级，
    # 这样用户可以直接替换成自己重新裁的图。
    #
    # ⚠️ 这里必须是「逐张补齐」，不能是「目录里有任意一张就跳过」：
    # 旧写法是 `if not any(tpl_dir.glob("*.png"))` 才复制，于是只要目录里
    # 已经存在一张 png（上次复制中途失败留下的、用户手动删剩的、
    # 甚至只是一张 _preview.png），内置模板就**永远不会再补**——
    # 结果目录长期只剩一两张模板，兑换流程走到对应步骤就报「缺少模板」
    # 并中止，用户完全不知道只要删掉目录重来就能好。
    # 另外旧写法把整个 for 循环包在一个 try 里，中途一张复制失败会让
    # 后面十几张全部不复制。
    #
    # 现在：逐张判断 dest 是否存在，缺哪张补哪张，每张单独 try。
    #   - 已存在的不覆盖 —— 用户自己重裁过的图不会被冲掉
    #   - 缺的自动补回 —— 目录不完整时下次启动自愈
    tpl_dir = ROOT / "assets" / "templates"
    tpl_dir.mkdir(parents=True, exist_ok=True)
    bundled = res_root() / "assets" / "templates"
    if bundled.is_dir():
        restored = 0
        for png in sorted(bundled.glob("*.png")):
            dest = tpl_dir / png.name
            if dest.exists():
                continue
            try:
                shutil.copy2(str(png), str(dest))
                restored += 1
            except Exception:
                # 单张失败（被占用/权限不足）不影响其余模板
                pass
        if restored:
            print(f"已补齐 {restored} 张缺失的识别模板", flush=True)


def _is_hwnd_alive(hwnd) -> bool:
    try:
        import win32gui
        return bool(hwnd and win32gui.IsWindow(hwnd))
    except Exception:
        return False


def _find_window_by_title(keyword: str):
    """按标题关键字查找可见窗口，返回 hwnd（找不到返回 None）。"""
    try:
        import win32gui
        found = []

        def cb(hwnd, _):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if title and keyword in title:
                    found.append(hwnd)

        win32gui.EnumWindows(cb, None)
        return found[0] if found else None
    except Exception:
        return None


def _bring_to_front(hwnd) -> bool:
    """把已存在的窗口还原并置前。"""
    try:
        import win32gui
        import win32con
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            # Windows 焦点限制：退而求其次，短暂置顶再取消，把窗口顶上来
            try:
                win32gui.SetWindowPos(
                    hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
                    win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
                )
                win32gui.SetWindowPos(
                    hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
                    win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
                )
            except Exception:
                pass
        return True
    except Exception:
        return False


def _browser_candidates():
    """按优先级列出可用的 Chromium 浏览器（用于 --app 独立窗口）。

    只写死四个默认安装路径会漏掉三种常见情况：用户级安装（无管理员权限，
    装到 %LOCALAPPDATA%）、改过安装目录、以及加进 PATH 的便携版。
    一旦全都找不到就退化成普通浏览器标签页，窗口标题对不上，
    FindWindow 找不到窗口，单实例复用与托盘跟随都会失效 —— 所以多兜几层。
    """
    paths = [
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    ]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        paths += [
            Path(local) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            Path(local) / "Google" / "Chrome" / "Application" / "chrome.exe",
        ]
    # 注册表 App Paths：安装时写入，改过安装目录也能找到
    try:
        import winreg
        for name in ("msedge.exe", "chrome.exe"):
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(
                            hive,
                            rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}") as k:
                        val = winreg.QueryValue(k, "")
                        if val:
                            paths.append(Path(val.strip('"')))
                except OSError:
                    pass
    except ImportError:
        pass
    # PATH 里的便携版 / 自定义目录
    for name in ("msedge", "msedge.exe", "chrome", "chrome.exe"):
        found = shutil.which(name)
        if found:
            paths.append(Path(found))
    seen, out = set(), []
    for p in paths:
        key = str(p).lower()
        if key not in seen:
            seen.add(key)
            if p.exists():
                out.append(p)
    return out


def _open_window(url: str, wait_for_hwnd: bool = True):
    """显示界面窗口。已存在则置前复用；不存在才新建。全程加锁防并发多开。"""
    global _app_hwnd, _window_ever_opened
    with _WINDOW_LOCK:
        # 1) 缓存的窗口仍存活 -> 直接置前
        if _is_hwnd_alive(_app_hwnd) and _bring_to_front(_app_hwnd):
            _window_ever_opened = True
            return
        # 2) 按标题查找已有窗口 -> 记住并置前
        existing = _find_window_by_title(WINDOW_TITLE)
        if existing:
            _app_hwnd = existing
            _window_ever_opened = True
            _bring_to_front(existing)
            return
        # 3) 确实没有窗口了，才新建；固定 user-data-dir 保证单实例复用
        PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        candidates = [(p, "--app") for p in _browser_candidates()]
        for exe, flag in candidates:
            if exe.exists():
                try:
                    proc = subprocess.Popen([
                        str(exe),
                        f"{flag}={url}",
                        f"--user-data-dir={PROFILE_DIR}",
                        "--window-size=1180,760",
                        "--no-first-run",
                        "--no-default-browser-check",
                        # 关掉账号同步：否则 Edge 首次用这个独立 profile 时
                        # 会弹「正在你的所有设备上同步你的浏览器数据」气泡，
                        # 它是独立顶层窗口，还会抢焦点。
                        # --no-first-run 管不到同步引导，只有 --disable-sync 有效。
                        "--disable-sync",
                    ])
                    _browser_procs.append(proc)
                    break
                except Exception:
                    pass
        else:
            print("[WARN] 没找到 Edge/Chrome 的安装位置，界面改用普通浏览器标签页打开"
                  "（窗口标题不匹配，单实例复用与托盘跟随可能失效）。"
                  "装一个 Edge 即可恢复独立窗口。", flush=True)
            webbrowser.open(url)
            return
        # 4) 等待窗口真正出现，记录句柄；期间不再新建，避免"有概率多开"
        if wait_for_hwnd:
            for _ in range(30):
                time.sleep(0.15)
                h = _find_window_by_title(WINDOW_TITLE)
                if h:
                    _app_hwnd = h
                    _window_ever_opened = True
                    # 标题栏跟着界面主题走（这里先按深色刷一次；页面加载完会按
                    # 实际主题再调 /api/window/theme 覆盖，config.yaml 默认是浅色）
                    try:
                        from app import winctrl as _wc
                        _wc.set_dark_title_bar(h, True)
                    except Exception:
                        pass
                    break


def _kill_tree(pid: int) -> None:
    """终止整棵进程树。

    Edge 是多进程架构（gpu-process / renderer / utility / crashpad…），
    `Popen.terminate()` 只结束启动的那个进程，子进程会全部活下来 ——
    实测正常退出后仍有 8 个 msedge 进程残留，继续占着 `.browser-profile`：
    目录删不掉、重新打包失败，下次启动还可能复用旧 profile。
    所以这里用 taskkill /T 连子进程一起收掉。

    动手前先确认这个 PID 还叫 msedge.exe：Windows 会回收 PID，万一原来的
    Edge 早就退出了、号码被别的程序捡走，直接 /F 杀就会误伤无关进程。
    """
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {int(pid)}", "/NH", "/FO", "CSV"],
            capture_output=True, creationflags=flags, timeout=5,
        ).stdout.decode("mbcs", "ignore").lower()
        # 以前只认 msedge.exe：只装 Chrome 的机器上 _browser_candidates()
        # 会选 chrome.exe，结果退出后整棵 Chrome 进程树全部残留，
        # 继续占着 .browser-profile（目录删不掉、下次启动还可能复用旧 profile）。
        if not any(n in out for n in ("msedge.exe", "chrome.exe")):
            return
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(int(pid))],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=flags, timeout=5,
        )
    except Exception:
        pass


def _shutdown(reason: str = "退出"):
    """彻底关闭：先让任务收尾 -> 浏览器窗口 -> 托盘图标 -> 控制台进程。

    以前直接 os._exit(0)，任务进行中退出时会跳过所有清理：
      - 剪贴板停在兑换码上，用户原来复制的内容丢了；
      - 悬浮窗位置/大小没保存，下次打开回到默认位置；
      - 游戏里的兑换弹窗还开着。
    """
    # 1) 让兑换任务先停并收尾（还原剪贴板、关游戏弹窗），最多等 5 秒
    try:
        from app.server import state as _state
        _state.stop()
        worker = getattr(_state, "_worker", None)
        if worker is not None and worker.is_alive():
            worker.join(timeout=5.0)
        # 2) 悬浮窗保存位置并关闭
        fl = getattr(_state, "_float", None)
        if fl is not None:
            fl.close()
    except Exception:
        pass

    for proc in _browser_procs:
        try:
            # 不看 proc.poll()：Edge 有时把实际渲染进程交给另一个 PID，
            # 父进程自己先退出，poll() 已经返回了，但子树还活着。
            _kill_tree(proc.pid)
        except Exception:
            pass
    hwnd = _find_window_by_title(WINDOW_TITLE)
    if hwnd:
        try:
            import win32gui
            import win32con
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        except Exception:
            pass
    print(f"\n程序已{reason}", flush=True)
    os._exit(0)

# 让 server 的自动更新退出路径能走同一套收尾（任务/浏览器/悬浮窗）
try:
    from app import server as _server_mod
    _server_mod._shutdown_hook = _shutdown
except Exception:
    pass


def _make_tray_icon(url: str):
    """创建系统托盘图标：双击显示界面，右键菜单含显示/看日志/查更新/退出。"""
    try:
        import pystray
        from PIL import Image, ImageDraw
        # 托盘图标用界面同一张守岸人头像（打包后它随 app/gui 一起进 _internal）
        img = None
        try:
            from app.paths import res_root
            p = res_root() / "app" / "gui" / "assets" / "avatar-square.png"
            if p.is_file():
                img = Image.open(p).convert("RGBA").resize((64, 64), Image.LANCZOS)
        except Exception:
            img = None
        if img is None:                       # 兜底：程序化画一个"潮"字圆标
            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.ellipse((4, 4, 60, 60), fill=(79, 209, 197, 255))
            d.text((22, 18), "潮", fill=(6, 32, 42, 255))

        def show(icon, item):
            _open_window(url)

        def open_logs(icon, item):
            """打开 logs 目录：排查问题时让用户直接找到 app.log / 结果截图。"""
            try:
                os.startfile(str(ROOT / "logs"))  # noqa: S606 (Windows 专用)
            except Exception:
                try:
                    subprocess.Popen(["explorer", str(ROOT / "logs")])
                except Exception:
                    pass

        def check_update_clicked(icon, item):
            """检查更新：查 GitHub 最新 Release，结果用托盘气泡提示。"""
            def _work():
                r = check_update()
                if r.get("ok") and r.get("has_update"):
                    msg = f"发现新版本 {r.get('latest')}，当前 {r.get('current')}；请手动下载并解压"
                elif r.get("ok"):
                    msg = f"已是最新版本 {r.get('current')}"
                else:
                    msg = r.get("message") or "检查更新失败"
                try:
                    icon.notify(msg, "鸣潮自动兑换工具")
                except Exception:
                    print(f"[托盘] {msg}", flush=True)
                # 有新版本就直接打开下载页，省一步
                if r.get("ok") and r.get("has_update") and r.get("url"):
                    try:
                        webbrowser.open(str(r["url"]))
                    except Exception:
                        pass
            threading.Thread(target=_work, daemon=True).start()

        def quit_app(icon, item):
            try:
                icon.stop()
            except Exception:
                pass
            EXIT_EVENT.set()

        menu = pystray.Menu(
            pystray.MenuItem("显示界面", show, default=True),
            pystray.MenuItem("打开日志目录", open_logs),
            pystray.MenuItem(f"检查更新（当前 {VERSION_DISPLAY}）", check_update_clicked),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出程序", quit_app),
        )
        return pystray.Icon("wuwa_redeem", img, "鸣潮自动兑换", menu)
    except Exception:
        return None


def _print_banner(url: str):
    lines = [
        "=" * 50,
        " 鸣潮自动兑换工具已启动",
        f" 访问地址: {url}",
        " 界面只有一个窗口；日志请在界面里查看",
        " 退出：右键托盘图标 -> 退出程序",
        "=" * 50,
    ]
    for line in lines:
        print(line, flush=True)


def main():
    # 先提权再抢单实例锁：否则提权实例会被锁挡住、提权失败
    if not _ensure_admin():
        return

    # 目录不可写就别往下走了：写不进配置和日志，跑起来也是一堆怪毛病
    if not _check_writable():
        return

    # 单实例：已有程序在运行
    if not acquire_single_instance():
        # 新进程没有托盘回调可用，用配置文件里的端口拼 URL
        tmp_port = config.get_int("ui.port", 8759)
        tmp_url = f"http://127.0.0.1:{tmp_port}/index.html"
        existing = _find_window_by_title(WINDOW_TITLE)
        if existing:
            _bring_to_front(existing)
        else:
            # 窗口被隐藏到托盘了（tray 模式）：重新打开界面，而不是什么都不做
            _open_window(tmp_url)
        return

    _ensure_defaults()
    config.load()
    # 浏览器缓存已改到 %LOCALAPPDATA%，把旧版留在软件目录的那份清掉
    _drop_legacy_profile()
    port = config.get_int("ui.port", 8759)
    url = f"http://127.0.0.1:{port}/index.html"

    threading.Thread(target=serve, daemon=True).start()
    time.sleep(0.8)
    if config.get("ui.open_browser", True):
        _open_window(url)

    _print_banner(url)

    icon = _make_tray_icon(url)
    if icon is not None:
        threading.Thread(target=icon.run, daemon=True).start()

    # 主线程循环：响应退出信号 + 检测用户点了界面窗口的 × 关闭按钮
    action = str(config.get("ui.close_action", "quit")).lower()
    print(f"关闭窗口行为: {'直接退出程序' if action != 'tray' else '隐藏到托盘'}", flush=True)
    exit_reason = ""
    try:
        while not EXIT_EVENT.is_set():
            # 每次循环读配置，改设置后无需重启即可生效
            action = str(config.get("ui.close_action", "quit")).lower()
            # 检测界面窗口是否被用户关闭（句柄曾存在、如今失效）
            if action != "tray" and _window_ever_opened and not _is_hwnd_alive(_app_hwnd):
                print("检测到界面窗口已关闭，退出程序", flush=True)
                exit_reason = "（窗口关闭）"
                break
            # 兜底：窗口压根没开成（浏览器没找到/4.5 秒内没等到窗口），
            # 而托盘也创建失败 —— 这时用户既看不到窗口也点不到托盘，
            # 进程会一直挂着只能任务管理器杀。没有可见入口就直接退出。
            if not _window_ever_opened and icon is None:
                print("[WARN] 界面窗口和托盘都没开成，用户没有任何可操作的入口，"
                      "程序自动退出（请检查浏览器是否安装、目录是否可写）", flush=True)
                exit_reason = "（无可用界面）"
                break
            EXIT_EVENT.wait(0.5)
    except KeyboardInterrupt:
        print("\n收到中断", flush=True)
    finally:
        try:
            if icon is not None:
                icon.stop()
        except Exception:
            pass
    _shutdown(exit_reason)


if __name__ == "__main__":
    main()
