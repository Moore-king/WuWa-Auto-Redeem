# -*- coding: utf-8 -*-
"""Windows 后台操作支持（参考 March7thAssistant 的 background 模式）。

能力：
  - 按标题关键字查找游戏窗口句柄
  - PrintWindow 截取窗口内容（窗口在别的窗口后面也能截到）
  - 消息投递输入：PostMessage 点击/按键/输入，完全不碰真实鼠标键盘
  - 窗口状态检测：最小化 / 锁屏 / 未找到
  - 全局热键：F10 停止任务（在后台也能触发）

注意（与三月七一致的限制）：
  - 游戏窗口不能最小化，否则无法截图/点击
  - 系统不能锁屏（安全桌面无法投递消息）
"""
from __future__ import annotations

import threading
import time
from typing import Optional, Tuple

import numpy as np

HAS_WIN32 = False
try:
    import win32gui
    import win32ui
    import win32api
    import win32con
    import win32process
    HAS_WIN32 = True
except Exception:
    HAS_WIN32 = False


class WindowInfo:
    def __init__(self, hwnd: int, title: str, rect: Tuple[int, int, int, int]):
        self.hwnd = hwnd
        self.title = title
        self.rect = rect  # (left, top, right, bottom)

    @property
    def size(self) -> Tuple[int, int]:
        """**客户区**尺寸 (w, h)。

        ⚠️ 必须是客户区，不能用窗口矩形。整套坐标系都以客户区为准：
          - 截图：_printwindow_capture 走 GetClientRect，抓的就是客户区
          - 点击：post_click 的 lParam 是客户区相对坐标
        以前这里用 GetWindowRect 的 (r-l, b-t) —— 那是**含标题栏和边框**的
        窗口尺寸。无边框全屏时两者几乎相等，所以一直没暴露；窗口化运行时
        窗口比客户区大一圈，「兜底坐标」按比例换算会整体偏右下，
        越靠窗口底部偏得越多，点「粘贴」图标这类就可能点空。
        只有在模板缺失/失配、走了兜底坐标时才会走这条路径，所以是潜伏问题。
        """
        try:
            l, t, r, b = win32gui.GetClientRect(self.hwnd)
            if r - l > 0 and b - t > 0:
                return (r - l, b - t)
        except Exception:
            pass
        l, t, r, b = self.rect          # 取不到客户区时退回窗口矩形
        return (r - l, b - t)


# 工具自身的窗口 / 浏览器 / 系统窗口，绝不能被当成游戏窗口。
# 尤其「鸣潮自动兑换工具」本身包含关键字「鸣潮」，早期版本 EnumWindows
# 取第一个匹配，结果截屏截到自己、PostMessage 也发给了自己。
_EXCLUDE_TITLE_WORDS = (
    "自动兑换工具", "auto redeem", "microsoft edge",
    "google chrome", "program manager", "设置", "qqpctray",
)
_GAME_CLASSES = ("UnrealWindow", "UnityContainerWndClass", "UnityWndClass")


def find_window(keyword: str) -> Optional[WindowInfo]:
    """按标题关键字找【游戏】窗口，返回评分最高的候选。

    支持逗号分隔的多个关键字，例如 "鸣潮,Wuthering Waves"。
    匹配规则（按优先级打分）：
      - 标题去掉空格后与关键字完全相同  +100
      - 类名是已知游戏窗口类            +60
      - 窗口足够大（>=800x500）         +10
    明确排除工具自身窗口，避免"截图拍到软件界面、点击点回软件"的 bug。
    """
    if not HAS_WIN32 or not keyword:
        return None
    keys = [k.strip().lower() for k in str(keyword).split(",") if k.strip()]
    if not keys:
        keys = ["鸣潮"]
    candidates = []

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if not title:
            return
        low = title.lower()
        if any(w in low for w in _EXCLUDE_TITLE_WORDS):
            return
        cls = win32gui.GetClassName(hwnd)
        plain = "".join(title.split()).lower()  # 去掉「鸣潮  」这类尾部空格
        score = 0
        exact = any(plain == k.replace(" ", "") for k in keys)
        if exact:
            score += 100
        elif any(k in low for k in keys):
            # 只是「标题里带关键字」：可能是浏览器标签页、记事本、聊天窗口。
            # 这类窗口不是游戏，对它截图+点击毫无意义还可能误点，
            # 所以只有同时命中已知游戏窗口类名才给分，否则直接跳过。
            if cls not in _GAME_CLASSES:
                return
            score += 20
        if cls in _GAME_CLASSES:
            score += 60
        try:
            l, t, r, b = win32gui.GetWindowRect(hwnd)
            if (r - l) >= 800 and (b - t) >= 500:
                score += 10
        except Exception:
            l, t, r, b = (0, 0, 0, 0)
        if score > 0:
            candidates.append((score, WindowInfo(hwnd, title.strip(), (l, t, r, b))))

    try:
        win32gui.EnumWindows(cb, None)
    except Exception:
        return None
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def find_own_window(keyword: str) -> Optional[WindowInfo]:
    """按标题关键字找【本工具自己的】窗口（**不做**「排除自身」过滤）。

    为什么单独提供一个：`find_window()` 会主动排除工具自身窗口
    （否则截图会拍到自己、点击会点回自己）。但「标题栏跟随界面主题」
    这类**要操作自己窗口**的场景必须能找到它 —— 之前 `/api/window/theme`
    用 `find_window(APP_NAME)`，而 APP_NAME（鸣潮自动兑换工具）根本不是
    窗口标题（WuWa Auto Redeem · 鸣潮自动兑换）的子串，还会被排除规则
    挡掉，于是这个接口永远返回 ok=False，浅色主题下标题栏一直是深色。
    """
    if not HAS_WIN32 or not keyword:
        return None
    key = str(keyword).strip().lower()
    if not key:
        return None
    found: Optional[WindowInfo] = None

    def cb(hwnd, _):
        nonlocal found
        if found is not None or not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if not title or key not in title.lower():
            return
        try:
            l, t, r, b = win32gui.GetWindowRect(hwnd)
        except Exception:
            l, t, r, b = (0, 0, 0, 0)
        found = WindowInfo(hwnd, title.strip(), (l, t, r, b))

    try:
        win32gui.EnumWindows(cb, None)
    except Exception:
        return None
    return found


def list_candidates(keyword: str) -> list:
    """诊断用：列出所有命中关键字的窗口（含被排除的），供截图失败时提示。"""
    out = []
    if not HAS_WIN32:
        return out
    keys = [k.strip().lower() for k in str(keyword).split(",") if k.strip()] or ["鸣潮"]

    def cb(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if title and any(k in title.lower() for k in keys):
            out.append({"hwnd": hwnd, "title": title.strip(),
                        "class": win32gui.GetClassName(hwnd)})

    try:
        win32gui.EnumWindows(cb, None)
    except Exception:
        pass
    return out


def is_minimized(hwnd: int) -> bool:
    if not HAS_WIN32:
        return False
    try:
        return bool(win32gui.IsIconic(hwnd))
    except Exception:
        return False


def get_foreground_window() -> int:
    """当前前台窗口句柄（诊断用，不会改变任何窗口状态）。"""
    if not HAS_WIN32:
        return 0
    try:
        return int(win32gui.GetForegroundWindow() or 0)
    except Exception:
        return 0


def get_cursor_pos() -> Tuple[int, int]:
    """当前鼠标光标的屏幕坐标（诊断用，**不移动鼠标**）。"""
    if not HAS_WIN32:
        return (-1, -1)
    try:
        return win32api.GetCursorPos()
    except Exception:
        return (-1, -1)


def get_window_rect(hwnd: int) -> Tuple[int, int, int, int]:
    """窗口在屏幕上的矩形 (左, 上, 右, 下)。失败返回全 0。"""
    if not HAS_WIN32:
        return (0, 0, 0, 0)
    try:
        return win32gui.GetWindowRect(hwnd)
    except Exception:
        return (0, 0, 0, 0)


def is_locked() -> bool:
    """粗略判断系统是否处于锁屏/安全桌面。

    判据：能打开输入桌面、且它的名字是「Default」才算没锁屏。
    锁屏时 OpenInputDesktop 会失败或拿到 Winlogon 桌面。
    （以前这里写着 `if False else None` 的占位代码，恒返回 False，
    等于这个函数从来没生效过。）
    """
    if not HAS_WIN32:
        return False
    try:
        hdesk = win32api.OpenInputDesktop(0, True, win32con.DESKTOP_READOBJECTS)
        if not hdesk:
            return True
        try:
            name = _desktop_name(hdesk)
            return bool(name) and name.lower() != "default"
        finally:
            win32api.CloseDesktop(hdesk)
    except Exception:
        # 无法打开输入桌面通常意味着锁屏
        return True


def _desktop_name(hdesk) -> str:
    """取桌面对象的名字（pywin32 没有直接封装，走 ctypes）。"""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        need = wintypes.DWORD(0)
        # UOI_NAME = 2
        user32.GetUserObjectInformationW(
            wintypes.HANDLE(int(hdesk)), 2, None, 0, ctypes.byref(need))
        if not need.value:
            return ""
        buf = ctypes.create_unicode_buffer(need.value)
        if not user32.GetUserObjectInformationW(
                wintypes.HANDLE(int(hdesk)), 2, buf, need, ctypes.byref(need)):
            return ""
        return buf.value
    except Exception:
        return ""


_DXCAM = None


def _get_dxcam():
    """惰性创建并复用 dxcam 实例（DXGI 桌面复制，对 DirectX/GPU 游戏稳定）。"""
    global _DXCAM
    if _DXCAM is None:
        try:
            import dxcam
            _DXCAM = dxcam.create(output_color="BGR")
        except Exception:
            _DXCAM = False
    return _DXCAM if _DXCAM else None


# 标记当前是否使用 dxcam（Screen 据此决定坐标换算方式）
USE_DXGI = False
# 诊断：上一次 capture_window 实际用了哪种方式
LAST_CAPTURE_METHOD = "none"  # printwindow / dxcam / failed


def set_topmost(hwnd: int) -> bool:
    """临时把窗口设为置顶（不移动、不改变大小）。参考 WWA hwnd_util。"""
    if not HAS_WIN32:
        return False
    try:
        win32gui.SetWindowPos(
            hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
        )
        return True
    except Exception:
        return False


def set_not_topmost(hwnd: int) -> None:
    """取消窗口置顶。"""
    if not HAS_WIN32:
        return
    try:
        win32gui.SetWindowPos(
            hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE,
        )
    except Exception:
        pass


def _printwindow_capture(hwnd: int) -> Optional[np.ndarray]:
    """用 PrintWindow(flag=3, PW_RENDERFULLCONTENT) 截取窗口客户区，返回 BGR。

    这是 WWA 后台截图的核心：即使窗口被其他程序遮挡，只要能拿到窗口 DC，
    就能抓到 DirectX 游戏画面（前提是窗口在渲染、且进程权限足够）。
    """
    if not HAS_WIN32:
        return None
    hwnd_dc = None
    mfc_dc = None
    save_dc = None
    bmp = None
    try:
        import ctypes
        l, t, r, b = win32gui.GetClientRect(hwnd)
        w, h = r - l, b - t
        if w <= 0 or h <= 0:
            return None
        hwnd_dc = win32gui.GetWindowDC(hwnd)
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(mfc_dc, w, h)
        save_dc.SelectObject(bmp)
        try:
            ctypes.windll.user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), 3)
        finally:
            bits = bmp.GetBitmapBits(True)
            info = bmp.GetInfo()
        img = np.frombuffer(bits, dtype=np.uint8)
        bpp = info["bmBitsPixel"] // 8
        img = img.reshape(info["bmHeight"], info["bmWidthBytes"] // bpp, bpp)
        img = img[:, :w, :3]  # BGRA/BGR -> BGR，去掉行填充
        if img.size == 0 or float(img.std()) < 2:  # 纯色（黑屏）判定为失败
            return None
        return np.ascontiguousarray(img)
    except Exception:
        return None
    finally:
        # 整段兜底释放：以前 GetWindowDC / CreateDCFromHandle 都在 try 之外，
        # CreateCompatibleBitmap 一抛异常，两个 DC 就全泄漏了；截图是热循环，
        # 泄漏累积起来会让整个进程句柄耗尽。
        # 位图交给 PyCBitmap 析构（它持有所有权），不能再显式 DeleteObject，
        # 否则同一个句柄会被删两次，可能误删无关的 GDI 对象。
        try:
            if bmp is not None:
                bmp.DeleteObject()
        except Exception:
            pass
        for dc in (save_dc, mfc_dc):
            try:
                if dc is not None:
                    dc.DeleteDC()
            except Exception:
                pass
        try:
            if hwnd_dc is not None:
                win32gui.ReleaseDC(hwnd, hwnd_dc)
        except Exception:
            pass


def capture_window(hwnd: int, try_topmost: bool = False) -> Optional[np.ndarray]:
    """截取游戏【客户区】画面，返回 BGR ndarray，坐标为客户区相对坐标。

    截图策略（与 WWA 的 screenshot_util.py 一致）：
      1) PrintWindow(PW_RENDERFULLCONTENT) 直接抓窗口自身画面；
         实测（管理员权限下）不置顶也能抓到真实游戏画面，且**不会抢焦点**。
      2) 若 PrintWindow 失败，回退 dxcam(DXGI) 抓客户区屏幕区域（可能被遮挡）。

    注意：早期版本这里会先把窗口置顶（HWND_TOPMOST），导致"真后台"模式下
    每次识别都把游戏顶到前台——这是错的，WWA 抓图并不置顶，已移除。
    """
    global USE_DXGI, LAST_CAPTURE_METHOD
    if not HAS_WIN32:
        LAST_CAPTURE_METHOD = "failed"
        return None

    topmost_set = False
    was_topmost = False
    if try_topmost:
        # 仅在显式要求时才置顶（默认关闭，避免后台模式抢焦点）
        try:
            was_topmost = bool(win32gui.GetWindowLong(
                hwnd, -20) & 0x8)  # GWL_EXSTYLE & WS_EX_TOPMOST
        except Exception:
            was_topmost = False
        topmost_set = set_topmost(hwnd)
        if topmost_set:
            time.sleep(0.06)  # 给窗口一点时间进入前台渲染

    try:
        img = _printwindow_capture(hwnd)
        if img is not None:
            USE_DXGI = False  # PrintWindow：坐标本就是客户区相对，无需换算
            LAST_CAPTURE_METHOD = "printwindow"
            return img

        # 回退：dxcam 抓客户区屏幕区域
        left, top = win32gui.ClientToScreen(hwnd, (0, 0))
        cw, ch = win32gui.GetClientRect(hwnd)[2], win32gui.GetClientRect(hwnd)[3]
        region = (int(left), int(top), int(left + cw), int(top + ch))
        cam = _get_dxcam()
        if cam is not None:
            frame = cam.grab(region=region, new_frame_only=False)
            if frame is not None and frame.size:
                USE_DXGI = False  # grab(region=客户区) 返回的也是客户区相对坐标
                LAST_CAPTURE_METHOD = "dxcam"
                return frame
        LAST_CAPTURE_METHOD = "failed"
        return None
    finally:
        # 只有原本不是置顶窗口时才恢复，避免误改用户自己的置顶设置
        if topmost_set and not was_topmost:
            set_not_topmost(hwnd)


def window_point_to_screen(hwnd: int, x: int, y: int) -> Tuple[int, int]:
    """把截图内的坐标转成屏幕绝对坐标。

    - DXGI 整屏截图：坐标已是屏幕坐标，直接返回
    - PrintWindow 窗口截图：需加窗口左上角偏移
    """
    if not HAS_WIN32 or USE_DXGI:
        return (x, y)
    try:
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        return (l + x, t + y)
    except Exception:
        return (x, y)


class HotkeyManager:
    """全局热键监听（后台可用）。用 pynput，失败时静默降级。"""
    def __init__(self, on_stop, key: str = "f10"):
        self.on_stop = on_stop
        self.key = key.lower()
        self._listener = None
        self._started = False

    def _on_press(self, k) -> None:
        try:
            name = k.char.lower() if hasattr(k, "char") and k.char else (
                k.name.lower() if hasattr(k, "name") and k.name else ""
            )
            if name == self.key:
                self.on_stop()
        except Exception:
            pass

    def start(self) -> bool:
        if self._started:
            return True
        try:
            from pynput import keyboard
            self._listener = keyboard.Listener(on_press=self._on_press)
            self._listener.daemon = True
            self._listener.start()
            self._started = True
            return True
        except Exception:
            return False

    def stop(self) -> None:
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
        self._started = False


# ---------------------------------------------------------------- PostMessage 真后台输入
# 参考 WWA（March7thAssistant 系）的 keymouse_util.py 消息投递方案：
# 直接把鼠标/键盘消息投递到游戏窗口，完全不碰真实光标，
# 因此前台开浏览器、看视频、全屏都不受影响 —— 这是真正的后台操作。

KEYBOARD_VK = {
    "0": 48, "1": 49, "2": 50, "3": 51, "4": 52,
    "5": 53, "6": 54, "7": 55, "8": 56, "9": 57,
    "A": 65, "B": 66, "C": 67, "D": 68, "E": 69, "F": 70, "G": 71,
    "H": 72, "I": 73, "J": 74, "K": 75, "L": 76, "M": 77, "N": 78,
    "O": 79, "P": 80, "Q": 81, "R": 82, "S": 83, "T": 84, "U": 85,
    "V": 86, "W": 87, "X": 88, "Y": 89, "Z": 90,
    "LSHIFT": 16, "SHIFT": 16, "CTRL": 17, "ALT": 18,
    "ESC": 27, "SPACE": 32, "ENTER": 13, "RETURN": 13, "TAB": 9,
    "BACKSPACE": 8, "DELETE": 46,
    **{f"F{i}": (112 + i - 1) for i in range(1, 13)},
}


def _vk(key) -> int:
    if isinstance(key, int):
        return key
    return KEYBOARD_VK.get(str(key).upper(), 0)


def _permission_error(exc: Exception) -> Exception:
    """把 Windows 的「拒绝访问」(错误码 5) 转成一句人话。

    典型场景：鸣潮以管理员身份运行，而本工具不是 → Windows 的 UIPI
    机制禁止低权限进程向高权限窗口投递消息。此时报的是
    pywintypes.error(5, 'PostMessage', '拒绝访问。')，用户完全看不懂。

    转成内置的 PermissionError，上层可以单独捕获它，给出针对性的提示，
    而不是打一大段看不懂的堆栈。
    """
    code = getattr(exc, "winerror", None)
    if code is None:
        args = getattr(exc, "args", ())
        code = args[0] if args else None
    if code == 5:
        return PermissionError(
            "权限不足：无法向游戏窗口投递消息。\n"
            "原因多半是鸣潮以【管理员身份】运行，而这个工具不是。\n"
            "解决办法：关掉本工具再重新启动 —— 打包的 exe 会自动弹 UAC 提权窗口"
            "（选择「是」即可）；源码运行则右键「启动工具.bat」→ 以管理员身份运行。"
        )
    return exc


def post_click(hwnd: int, x: int, y: int, seconds: float = 0.05) -> None:
    """向窗口投递一次左键点击。(x,y) 为【客户区相对坐标】。

    先补一个 WM_MOUSEMOVE：有些 UI 只有在"鼠标移到过"时才认这次点击，
    真人操作也是这样（先移过去再点）。

    ⚠️ 权限不足时（游戏以管理员运行、工具不是）PostMessage 会抛
    pywintypes.error(5, '拒绝访问')。以前这个异常会一路冒泡到任务最外层，
    把整个兑换任务打断成「任务异常」+一大段堆栈，很难看懂。
    现在改成：抛出前先检测，把权限问题转成一条清晰的 RuntimeError，
    由上层给出「请以管理员身份运行」的提示。
    """
    if not HAS_WIN32:
        return
    x, y = int(x), int(y)
    lp = win32api.MAKELONG(x, y)
    try:
        win32gui.PostMessage(hwnd, win32con.WM_MOUSEMOVE, 0, lp)
        time.sleep(0.05)
    except Exception:
        pass
    try:
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, lp)
        if seconds:
            time.sleep(seconds)
        win32gui.PostMessage(hwnd, win32con.WM_LBUTTONUP, 0, lp)
    except Exception as e:
        raise _permission_error(e) from e


def post_key(hwnd: int, key, seconds: float = 0.05) -> None:
    """向窗口投递一次按键（按下+抬起）。"""
    if not HAS_WIN32:
        return
    vk = _vk(key)
    if not vk:
        return
    try:
        win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, vk, 0)
        if seconds:
            time.sleep(seconds)
        win32gui.PostMessage(hwnd, win32con.WM_KEYUP, vk, 0)
    except Exception as e:
        raise _permission_error(e) from e


def post_hotkey(hwnd: int, *keys) -> None:
    """向窗口投递组合键，如 post_hotkey(hwnd, 'CTRL', 'A')。"""
    if not HAS_WIN32:
        return
    vks = [_vk(k) for k in keys]
    try:
        for vk in vks:
            win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, vk, 0)
        time.sleep(0.05)
        for vk in reversed(vks):
            win32gui.PostMessage(hwnd, win32con.WM_KEYUP, vk, 0)
    except Exception as e:
        raise _permission_error(e) from e


def set_clipboard_text(text: str) -> bool:
    """把文本写进 Windows 剪贴板（CF_UNICODETEXT）。成功返回 True。

    用途：把兑换码放进剪贴板后，点游戏输入框右端的「粘贴」小图标，
    游戏自己会从系统剪贴板读取 —— 这样整串码一次进框，
    不用一个字母一个数字地敲，也不会漏字/多字。
    """
    try:
        import win32clipboard
    except Exception:
        return False
    payload = str(text or "")
    if not payload:
        return False
    for attempt in range(5):
        try:
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32clipboard.CF_UNICODETEXT, payload)
                return True
            finally:
                try:
                    win32clipboard.CloseClipboard()
                except Exception:
                    pass
        except Exception:
            # 剪贴板可能被别的程序占用，稍等一下再试
            time.sleep(0.12)
    return False


def get_clipboard_text() -> str:
    """读取剪贴板文本（自检用）。"""
    try:
        import win32clipboard
    except Exception:
        return ""
    for _ in range(5):
        try:
            win32clipboard.OpenClipboard()
            try:
                return str(win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) or "")
            finally:
                try:
                    win32clipboard.CloseClipboard()
                except Exception:
                    pass
        except Exception:
            time.sleep(0.12)
    return ""


def post_activate(hwnd: int) -> None:
    """向窗口投递 WM_ACTIVATE（不真正抢前台焦点）。"""
    if not HAS_WIN32:
        return
    try:
        win32gui.PostMessage(hwnd, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
    except Exception as e:
        raise _permission_error(e) from e
    time.sleep(0.05)


def post_scroll(hwnd: int, x: int, y: int, amount: int) -> None:
    """真后台滚动：向窗口投递 WM_MOUSEWHEEL（参考 WWA 消息投递方案）。

    amount < 0 向下滚，> 0 向上滚。 Unity 界面靠滚轮翻页（其他设置页
    兑换码入口在底部）时需要它。x,y 为客户区相对坐标。

    ⚠️ 权限不足（错误码 5）以前被 `except: pass` 静默吞掉了 ——
    结果就是「滚不动 → 找不到兑换码入口 → 报一个完全不相干的错」，
    根本看不出是权限问题。现在改成抛出带人话的 RuntimeError。
    """
    if not HAS_WIN32:
        return
    import ctypes
    WHEEL_DELTA = 120
    # WM_MOUSEWHEEL 的 lParam 按 MSDN 必须是**屏幕坐标**（不是客户区坐标），
    # 游戏按它定位光标。传客户区坐标时游戏会以为光标在窗口外，
    # 表现为「滚了好几次都找不到兑换码入口」。
    try:
        sx, sy = win32gui.ClientToScreen(hwnd, (int(x), int(y)))
    except Exception:
        sx, sy = int(x), int(y)
    lp = win32api.MAKELONG(int(sx), int(sy))
    steps = abs(int(amount)) if amount else 0
    direction = -1 if amount < 0 else 1
    for _ in range(steps):
        delta = direction * WHEEL_DELTA
        wp = ctypes.c_ulong((delta & 0xFFFF) << 16).value
        try:
            win32gui.PostMessage(hwnd, win32con.WM_MOUSEWHEEL, wp, lp)
        except Exception as e:
            raise _permission_error(e) from e
        time.sleep(0.12)


def set_foreground(hwnd: int) -> bool:
    """把游戏窗口可靠地切到前台（参考三月七 set_foreground_window_with_retry）。

    0.4.0 起只用于**观察场景**：设置里的「运行时把鸣潮窗口切到前台」、
    兑换页的「切到鸣潮窗口」按钮。它只动窗口焦点，不影响后台流程
    （截图/点击仍走窗口消息）。直接 SetForegroundWindow 常被 Windows
    焦点策略拒绝，失败时用 AttachThreadInput 挂接前台线程后重试——
    这是三月七验证可行的做法。
    """
    if not HAS_WIN32:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        # 必须声明 argtypes/restype：HWND 在 64 位上是 64 位指针，
        # 不声明的话 ctypes 按 c_int 传参/返回，句柄值超过 2^31 时
        # GetForegroundWindow() == hwnd 永远为假，前台切换就"看起来没生效"。
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.IsIconic.restype = wintypes.BOOL
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.ShowWindow.restype = wintypes.BOOL
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.BringWindowToTop.restype = wintypes.BOOL
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [
            wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        user32.AttachThreadInput.restype = wintypes.BOOL
        kernel32.GetCurrentThreadId.restype = wintypes.DWORD
        SW_RESTORE = 9
        if not hwnd or not user32.IsWindow(hwnd):
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.1)
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
        if user32.GetForegroundWindow() == hwnd:
            return True
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None)
        this_tid = kernel32.GetCurrentThreadId()
        attached = user32.AttachThreadInput(this_tid, fg_tid, True)
        try:
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
            time.sleep(0.05)
        finally:
            if attached:
                user32.AttachThreadInput(this_tid, fg_tid, False)
        return user32.GetForegroundWindow() == hwnd
    except Exception:
        return False


def set_dark_title_bar(hwnd: int, dark: bool) -> bool:
    """把窗口的**系统标题栏**刷成深色或浅色（Win10 1809+）。

    为什么需要：界面是 Edge 的 `--app` 窗口，标题栏由 Windows 绘制、跟随
    **系统**主题。用户系统是深色而软件切了浅色主题时，顶上就挂着一条黑条，
    非常割裂。`DWMWA_USE_IMMERSIVE_DARK_MODE` 能让标题栏跟随页面主题。

    hwnd 可以是**别的进程**的窗口（DWM 属性是全局可设的），不需要 attach。
    属性号 19/20 在不同 Windows 版本上不同：20 用于 1809+，19 是更早的预览值，
    两个都设一遍，失败无副作用。
    """
    if not HAS_WIN32:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = int(hwnd)
        if not hwnd:
            return False
        dwm = ctypes.WinDLL("dwmapi")
        value = ctypes.c_int(1 if dark else 0)
        ok = False
        for attr in (20, 19):
            hr = dwm.DwmSetWindowAttribute(
                wintypes.HWND(hwnd), ctypes.c_uint(attr),
                ctypes.byref(value), ctypes.sizeof(value))
            ok = ok or (hr == 0)
        # Win11 还支持把标题栏/边框颜色设成具体颜色，深色下顺手设成页面背景色
        if dark:
            color = ctypes.c_uint(0x0017100D)   # COLORREF 0x00BBGGRR: #0D1017
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), ctypes.c_uint(34),
                                      ctypes.byref(color), ctypes.sizeof(color))
        return ok
    except Exception:
        return False
