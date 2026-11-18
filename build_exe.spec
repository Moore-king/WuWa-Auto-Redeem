# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置 —— 生成单文件「鸣潮自动兑换工具.exe」。

打包后目录结构：
    鸣潮自动兑换工具.exe          ← 双击即用（会自己提权）
    assets/templates/*.png         ← 可选：用户自己重裁的模板（没有就用 exe 内置的）
    config.yaml                    ← 首次运行自动生成
    data/  logs/                   ← 自动生成

用法：
    python -m PyInstaller --noconfirm build_exe.spec
"""
from pathlib import Path

ROOT = Path(SPECPATH)

datas = [
    (str(ROOT / "app" / "gui"), "app/gui"),
    (str(ROOT / "assets" / "templates"), "assets/templates"),
    (str(ROOT / "config.default.yaml"), "."),
]

hiddenimports = [
    # pywin32
    "win32api", "win32con", "win32gui", "win32ui", "win32clipboard",
    "win32process", "win32security", "win32event", "win32ts",
    "pythoncom", "pywintypes",
    # 截图 / 输入
    "mss", "dxcam", "pyautogui", "pyscreeze", "pymsgbox", "pyperclip",
    "pynput", "pynput.keyboard", "pynput.mouse",
    # 托盘 / 图像
    "pystray", "PIL", "PIL.Image", "PIL.ImageDraw",
    # 原生界面窗口（WebView2 / pywebview / pythonnet）
    "webview", "webview.platforms.winforms", "webview.platforms.edgechromium",
    "webview.platforms.edgechromium", "clr", "clr_loader",
    "pythonnet", "pythonnet.load",
    # 其它
    "yaml", "cv2", "numpy",
]

excludes = [
    # 只排除明确用不到、且体积大的东西。
    # 注意：http / email / xmlrpc 等看似"网络相关"的模块不能排除 ——
    # 标准库 http.server 会 import email 解析请求头，排除后 exe 直接起不来。
    "tkinter", "matplotlib", "scipy", "pandas", "IPython",
    "jupyter", "notebook", "pytest", "pytest_cov",
    "setuptools", "pip", "wheel", "pydoc_data", "lib2to3",
]

# WebView2 的 .NET 封装 DLL 必须一起打包，否则原生窗口起不来
_dlls = []
_webview_lib = ROOT / "site-packages" / "webview" / "lib"
if not _webview_lib.exists():
    try:
        import webview as _wv
        _webview_lib = Path(_wv.__file__).parent / "lib"
    except Exception:
        _webview_lib = None
if _webview_lib and _webview_lib.exists():
    for _dll in _webview_lib.glob("*.dll"):
        _dlls.append((str(_dll), "webview/lib"))
    for _sub in ("runtimes",):
        _p = _webview_lib / _sub
        if _p.exists():
            _dlls.append((str(_p), "webview/lib"))

binaries = _dlls

block_cipher = None

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="鸣潮自动兑换工具",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,          # 无黑色控制台窗口（窗口化）
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)
