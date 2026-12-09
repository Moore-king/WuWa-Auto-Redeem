# 开发文档

> 面向想改代码、二次开发或排查问题的人。
> **使用说明看 [README](../README.md)。**

---

## 1. 架构

```
main.py
├── 启动本地 HTTP 服务（127.0.0.1:8759）
├── 用 Edge 的 --app 模式打开界面（app/gui/index.html）
├── 创建托盘图标（pystray）
└── 退出时清理
```

| 模块 | 职责 |
|---|---|
| `main.py` | 入口：服务、窗口、托盘、单实例锁 |
| `app/server.py` | HTTP API + 静态文件；`/api/events` SSE 推日志与统计（`/api/state` 为兜底轮询） |
| `app/core.py` | **兑换主流程**（`Redeemer`）：进页面 → 粘贴 → 提交 → 识别结果 |
| `app/winctrl.py` | 窗口查找、`PostMessage` 投递、`PrintWindow` 截图 |
| `app/codes.py` | 码库（**按账号分文件**）、已用记录、结果类型 |
| `app/accounts.py` | 多账号：增删改切换 |
| `app/daily.py` | 每日尝试次数，**04:00 日切** |
| `app/blocked.py` | 撞墙状态（常驻到次日 04:00） |
| `app/floatlog.py` | 悬浮日志窗（pywin32 纯 GDI 绘制，不依赖 tkinter/Qt） |
| `app/config.py` | 配置读写，`config.default.yaml` 为模板 |
| `app/logutil.py` | `RotatingLog`：app.log 按体积轮转（2MB × 3 份） |
| `app/housekeeping.py` | 结果截图清理：`logs/` 只留最近 N 张（可配，0=不限） |
| `app/paths.py` | 路径解析（源码运行 / 打包 exe 不同） |
| `app/version.py` | 版本号唯一来源 |

**数据流**：界面 → `/api/codes/redeem-now` → `state.start()`（AppState 建工作线程）→ 线程里跑 `Redeemer.run()` 逐步操作游戏窗口 → 日志进队列 → `/api/events` SSE 推给界面。

## 2. 数据文件（`data/`）

| 文件 | 结构 | 说明 |
|---|---|---|
| `accounts.json` | `{current, list:[{id,name,server,uid,note}]}` | 账号列表，首次运行自动建「默认账号」 |
| `codes.<账号id>.json` | `[{code, server, expires_at}]` | **每个账号一份**待兑换库 |
| `used_codes.json` | `[{code, result, at, skippable, account}]` | 已用记录，按 `account` 区分 |
| `daily_usage.json` | `{"2026-12-08": {count, codes, keys}}` | 每日尝试次数；`keys` 是 **(账号, 码)** 去重键，`codes` 是纯码列表 |
| `blocked_state.json` | `{blocked_at, reset_at, remaining}` | 撞墙状态，`reset_at` 是服务器 04:00 日切点 |
| `floatlog_state.json` | `{x, y, w, h, topmost}` | 悬浮窗位置与大小 |

`data/` 全部不进版本库。目录与其中的文件都是**用到时才创建**：新装一份解压后
`data/` 可能是空的，第一次兑换/第一次改账号才出现对应文件，这是正常的。

界面窗口用 Edge `--app` 模式，它的用户数据目录放在
`%LOCALAPPDATA%\WuWaAutoRedeem\browser-profile`，**不在软件目录里**——Edge 跑一次
会在这里写几百 MB 缓存，放在 exe 同级会让「解压即用」的文件夹一路变胖，程序装进
只读目录时也写不进去。旧版留在软件目录的 `.browser-profile` 会在启动时自动清掉。

## 3. 关键设计决策

| 决策 | 为什么 |
|---|---|
| **`PostMessage` 投递，不用真实鼠标** | 不抢占鼠标键盘，游戏窗口可以放后面。pyautogui 方案已彻底移除 |
| **剪贴板 + 点游戏自带的「粘贴」图标** | 整串一次进框，不受输入法/大小写影响。**不逐字符投递**；粘贴失败就中止当前码，不降级 |
| **`PrintWindow(PW_RENDERFULLCONTENT)` 截图，窗口不置顶** | 置顶会让游戏跳前台抢焦点 |
| **每个账号一份码库文件** | 「待兑换库」= **当前这批还没兑完的码**，不是历史池。A 号兑完就该空，B 号是另一批码 |
| **判重按账号隔离** | 前瞻码每个账号各能兑一次；共用判断会让 A 兑完的码在 B 直接跳过 |
| **启动清理也必须按账号过滤** | 已用记录是所有账号共用一个文件，待兑换库却是每个账号一份；拿全量记录清当前码库会把别的号刚粘贴的码删掉 |
| **界面用 Edge `--app` + 本地 HTTP，不引 Electron** | 体积小、改界面不用重打包 |
| **模板匹配 + 相对坐标降级** | 有模板走 OpenCV（阈值 0.82、连续 2 帧确认）；没模板按 1920×1080 换算 |

## 4. 游戏内的坑（2026-11-18 真机逐项验证）

| 环节 | 结论 |
|---|---|
| 进入终端页 | 右上角「终端」图标**点击无效**（真实鼠标 / PostMessage / 双击 / 四角偏移都不行）。**按一次 ESC 才能打开** |
| 点击 | `WM_MOUSEMOVE + WM_LBUTTONDOWN/UP` 有效，齿轮、其他设置、兑换码入口都能点开 |
| 滚动 | `WM_MOUSEWHEEL` 有效；兑换码入口在「其他设置」页底部，必须滚到底 |
| 输入 | 点游戏自带的「粘贴」图标，整串码一次进框；**不要点输入框**（会弹输入法） |
| 清空输入框 | 不用清：框里留着上个码时，**关掉弹窗重开**就是空的 |
| 成功 vs 失败 | 成功弹「兑换提示」**独立弹窗**，点右侧「确认」；失败时兑换码弹窗仍在，点左侧「取消」。两者不能混 |
| 日切 | 服务器时间 **04:00**，不是 00:00；凌晨 2 点算前一天 |
| 撞墙 | 识别「今日尝试次数过于频繁」红条 → 立即停止；红条**常驻到次日 04:00** |

> 早期版本「点完等 0.45 秒就判失败、拿兜底坐标盲点」已彻底移除 —— 那会让角色在世界里乱动。
> 现在每步都是「点完 → 等目标真的出现（最多重试 3 次）→ 没出现就报错中止」。

## 5. 目录结构

```
WuWa Auto Redeem/
├── main.py                 入口
├── 启动工具.bat             源码运行的启动器（依赖自检 + 提权）
├── 打包exe.bat              打包入口（调 build_exe.spec）
├── app/
│   ├── core.py             兑换主流程
│   ├── codes.py            码库与已用记录
│   ├── accounts.py         账号
│   ├── server.py           本地 HTTP 服务
│   ├── winctrl.py          窗口消息
│   ├── logutil.py          日志轮转 / housekeeping.py 截图清理
│   ├── daily.py / blocked.py / floatlog.py / config.py / paths.py / version.py
│   └── gui/                界面（html / css / js / assets）
├── assets/
│   ├── logo/app.ico        打包图标
│   └── templates/          19 张识别模板
├── data/                   运行时数据（不进版本库，首次运行自动建）
├── docs/                   本文档 + README 截图 + 识别样本图
├── tools/                  自检脚本
├── config.default.yaml     默认配置模板
└── build_exe.spec          打包配置
```

## 6. 打包

```bash
双击「打包exe.bat」    # 内部执行 pyinstaller build_exe.spec --noconfirm
```

| 配置项 | 值 | 说明 |
|---|---|---|
| 模式 | `COLLECT`（**目录**，非单文件） | 启动快；单文件每次解压到临时目录，慢 3~5 秒 |
| `console` | `False` | 不弹黑窗 |
| `uac_admin` | `True` | 读写游戏窗口消息需要管理员权限 |
| `upx` | `False` | UPX 压缩是杀软误报重灾区 |
| `icon` | `assets/logo/app.ico` | 方形圆角 |
| `datas` | `app/gui`、`assets/templates`、`config.default.yaml` | **不含 `data/`** |

产物：`dist/WuWa Auto Redeem/WuWa Auto Redeem.exe`（整个文件夹压成 zip 分发）。

## 7. 自检

```bash
python tools/verify_all.py
```

| 脚本 | 覆盖 |
|---|---|
| `verify_all.py` | 总入口：语法、识别、清理、打包、悬浮窗设置、**账号隔离** |
| `verify_blocked.py` | 撞墙判定 **126 项**（真机样本图） |
| `verify_input.py` | 兑换码输入与清洗 **46 项** |
| `verify_floatlog.py` | 悬浮窗交互 **38 项**（真实鼠标，需前台） |

> `verify_floatlog` 依赖真实鼠标，被别的窗口抢焦点时会偶发失败，单独重跑通常就过。

## 8. 版本约定

语义化版本，**只写在 `app/version.py` 一处**：

| 位 | 什么时候加 |
|---|---|
| 主版本 | 不兼容的大改（流程重写） |
| 次版本 | 新功能、数据模型变更 |
| 修订号 | 修 bug、改文案、清理 |
