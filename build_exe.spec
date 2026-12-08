# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置 —— onedir + 自动请求管理员权限。

用法（在项目根目录执行，或直接双击 `打包exe.bat`）：

    python -m PyInstaller build_exe.spec --noconfirm --clean

产物：`dist/WuWa Auto Redeem/`（整个文件夹就是成品，压缩成 zip 即可发布）。

--------------------------------------------------------------------------
几个关键选择，都是踩过坑才这么定的：

1. **onedir，不是 onefile**
   onefile 每次启动都要把 200MB+ 解压到 %TEMP%，冷启动 5~10 秒，而且
   解压行为很招杀软怀疑。onedir 启动 1~2 秒，整个文件夹压缩后一样好发。

2. **uac_admin=True**
   鸣潮通常「以管理员身份运行」，本程序若用普通权限启动，Windows 的 UIPI
   会拦掉 PrintWindow 截图和 PostMessage 投递 —— 表现为「找不到窗口 /
   点了没反应」。把提权写进 exe 清单，双击就弹 UAC，一步到位。

3. **config.default.yaml / app/gui / assets/templates 必须打进包里**
   这些是只读资源，打包后由 sys._MEIPASS 定位（见 app/paths.py 的 res_root）。
   漏了任何一个，exe 都会「界面空白」或「模板全没了」。

4. **upx=False**
   UPX 压缩能减体积，但压缩过的 exe 是杀软误报的重灾区，不值得。
"""
import os
import sys
from pathlib import Path

# SPECPATH 是 PyInstaller 注入的「spec 所在目录」
ROOT = Path(SPECPATH).resolve()
sys.path.insert(0, str(ROOT))

from app.version import APP_NAME, AUTHOR, COPYRIGHT_YEAR, VERSION  # noqa: E402

APP_EXE_NAME = "WuWa Auto Redeem"

# ---------------------------------------------------------------- MFC 运行库
# `win32ui`（截图 PrintWindow、悬浮窗绘制都要用）是 MFC 扩展模块，
# 它依赖 mfc140u.dll —— PyInstaller 既不会自动收集，也不会报警告。
# 在开发机上因为系统里已有这个 DLL 所以能跑，换台机器就是
# 「DLL load failed」→ 截图全废。这里显式带上。
_MFC_DLLS = ("mfc140u.dll", "mfc140.dll", "msvcp140.dll")
_sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
binaries = [(str(_sys32 / n), ".") for n in _MFC_DLLS if (_sys32 / n).is_file()]


# ---------------------------------------------------------------- 只读资源
datas = [
    # 默认配置：打包后用于「首次运行生成 config.yaml（带中文注释）」
    (str(ROOT / "config.default.yaml"), "."),
    # 界面三件套（html / css / js）
    (str(ROOT / "app" / "gui"), "app/gui"),
]

# 19 张模板图 + 目录说明。逐个文件列出来（而不是打包整个目录），
# 是为了排掉 `_preview.png`：它是「模板引导」页截图预览的临时产物，
# 里面是**游戏实时画面**，不该跟着 exe 发出去。
_tpl_dir = ROOT / "assets" / "templates"
datas += [
    (str(p), "assets/templates")
    for p in sorted(_tpl_dir.iterdir())
    if p.is_file() and not p.name.startswith("_")
]

# ---------------------------------------------------------------- 隐式依赖
# 这些都是「在函数里才 import」或用动态方式加载的模块，打包器有时看不到，
# 漏了就会在 exe 里报 ImportError（源码运行完全正常，最难查的那种）。
hiddenimports = [
    "win32gui", "win32con", "win32api", "win32clipboard",
    "win32process", "win32ui", "pywintypes",
    "pystray._win32",          # 托盘后端按平台动态选择
    "dxcam",                   # 窗口直抓（PrintWindow 失败时的回退）
    "pynput.keyboard",         # 全局停止热键
    "PIL.Image", "PIL.ImageDraw",
]

# 明确排除：这些库一个都没用到，留着只是白白变大、招杀软
excludes = [
    "tkinter", "matplotlib", "scipy", "pandas", "IPython", "pytest",
    "PyQt5", "PyQt6", "PySide2", "PySide6",
    "pyautogui", "mss",        # 0.4.0 起已无引用（见 requirements.txt）
]


# ---------------------------------------------------------------- 版本资源
def _write_version_file():
    """生成 exe 的版本信息（右键 → 属性 → 详细信息里能看到）。

    失败就返回 None：版本资源只是锦上添花，绝不能因为它让打包失败。
    """
    try:
        nums = [int(x) for x in VERSION.split(".")[:3]]
        while len(nums) < 3:
            nums.append(0)
        tup = tuple(nums) + (0,)
        text = f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={tup}, prodvers={tup},
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('080404B0', [
        StringStruct('CompanyName', '{AUTHOR}'),
        StringStruct('FileDescription', '{APP_NAME}'),
        StringStruct('FileVersion', '{VERSION}'),
        StringStruct('InternalName', '{APP_EXE_NAME}'),
        StringStruct('LegalCopyright', 'Copyright (C) {COPYRIGHT_YEAR} {AUTHOR}'),
        StringStruct('OriginalFilename', '{APP_EXE_NAME}.exe'),
        StringStruct('ProductName', '{APP_NAME}'),
        StringStruct('ProductVersion', '{VERSION}')])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""
        out = ROOT / "build" / "version_info.txt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text, encoding="utf-8")
        return str(out)
    except Exception as e:  # noqa: BLE001
        print(f"[build_exe.spec] 版本资源生成失败，跳过：{e}")
        return None


version_file = _write_version_file()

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
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_EXE_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,              # UPX 压缩是杀软误报重灾区，不用
    console=False,          # 不要黑窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=version_file,
    icon=str(ROOT / 'assets' / 'logo' / 'app.ico'),
    uac_admin=True,         # ← 关键：双击自动请求管理员权限
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_EXE_NAME,
)
