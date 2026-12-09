<div align="center">

<img src="docs/shots/logo.png" width="180" alt="WuWa Auto Redeem" />

# WuWa Auto Redeem

**鸣潮自动兑换工具**

把兑换码交给它，自己跑完 —— 不占用鼠标键盘，你可以继续看视频、刷网页。

</div>

---

![兑换页（浅色）](docs/shots/redeem-light.png)

## 这是什么

一个给《鸣潮》用的**兑换码自动化工具**。粘贴兑换码 → 点「立即兑换」→ 程序在后台打开游戏内的兑换页，逐个提交并识别结果。

和"按键精灵"那类工具的区别：

| | 本工具 | 常见宏工具 |
|---|---|---|
| 操作方式 | 向游戏窗口投递消息（`PostMessage`），**不移动真实鼠标** | 抢占你的鼠标键盘 |
| 游戏窗口 | 可以放后面，不用置顶 | 必须在前台 |
| 运行期间 | 你能正常用电脑 | 电脑被占用 |
| 结果判断 | 模板匹配识别游戏提示，分 5 类 | 多数只管点，不管结果 |

## 下载

**Windows 10 / 11**

1. 到 [Releases](https://github.com/Moore-king/WuWa-Auto-Redeem/releases) 下载最新的 `WuWa-Auto-Redeem-vX.X.X.zip`
2. 解压到任意目录（**别放在 C 盘 Program Files**，需要写权限）
3. 双击 `WuWa Auto Redeem.exe`（会请求管理员权限 —— 这是读写游戏窗口消息必需的）

解压即用，**不需要装 Python**。初始目录只有 `exe` 和 `_internal`；首次运行会生成你自己的 `config.yaml`、`data/` 和 `logs/`。结果截图默认只保留最近 50 张，浏览器缓存放在 `%LOCALAPPDATA%\WuWaAutoRedeem\`，不会堆在软件目录里。

想改代码或自己打包，见下方「从源码运行」。

## 如何手动更新

本工具**只检查并提示新版本，不自动下载或覆盖安装**。软件内「设置 → 关于 → 检查更新」发现新版后，会出现「下载新版」按钮，并展开同样的操作指引。

1. 点「下载新版」，从本项目官方 [Releases](https://github.com/Moore-king/WuWa-Auto-Redeem/releases) 下载最新的 `WuWa-Auto-Redeem-vX.X.X.zip`
2. 退出旧版，把新版解压到一个**新的空文件夹**，不要覆盖正在运行的程序
3. 需要保留设置和账号记录时，把旧目录的 `config.yaml` 和 `data/` 复制到新目录；结果截图在 `logs/`，按需复制
4. 如果你重截过识别模板，再复制自己改过的 `assets/templates/*.png`；没改过就不用管
5. 双击新目录的 `WuWa Auto Redeem.exe`，确认正常后再自行删除旧目录

GitHub 下载较慢时，可以换网络或稍后重试。**不建议使用来源不明的第三方镜像或所谓加速链接**，以免更新包被篡改。

## 三步上手

1. **打开游戏**，登录到想兑换的账号（停在哪个界面都行，**不要最小化**）
2. **打开软件**，在输入框里粘贴兑换码（一行一个），点「立即兑换」
3. **去干别的**，回来看日志。兑完会自动去邮箱点「全部领取」

想兑换**之前粘过、还没兑完**的码？输入框留空直接点「立即兑换」就行 —— 会从「待兑换库」里接着兑。

## 界面

![运行日志与悬浮窗](docs/shots/log-float.png)

![模板引导](docs/shots/templates.png)

![设置](docs/shots/settings.png)

![关于](docs/shots/about.png)

- **自动兑换**：主界面。粘贴码 → 跑；右侧是实时日志和五个统计（成功 / 失败 / 跳过 / 待兑换 / 今日次数）
- **已用兑换码**：兑过的码都在这，按结果着色，可搜索；**按账号分别记录**
- **模板引导**：列出全部识别模板及其配置状态，可实时截图预览；2K / 4K / 带鱼屏自动适配（模板按高度换算），特殊比例或游戏改版了，也能自己重截
- **账号管理**：多账号各记各的（前瞻码每个号能各兑一次，社区码一号一次）
- **设置**：延时、每日上限、识别阈值、端口、悬浮窗行为，支持「恢复默认」（主题在左下角切换，默认浅色）
- **关于**：版本号、检查更新、手动更新指引、项目主页与 Issues 反馈入口，附作者 QQ

## 亮点

**真后台，不抢你的鼠标**

全程不碰真实鼠标键盘 —— 用 `PostMessage` 向游戏窗口投递消息。你可以在它跑的时候看视频、打字、聊微信，游戏窗口放后面也不用置顶。`F10` 随时停止。

**五类结果都认得出来**

兑换成功 / 该码已使用 / 已兑换过同类奖励 / 已过期 / 无效码 —— 每一类都有独立模板，兑完准确归类，不会把"已使用"当成失败重试。

**撞墙不丢码**

识别到「今日尝试次数过于频繁」立刻暂停，**剩余的码不标记已用**，原样留在待兑换库，次日 04:00 后接着兑。这是很多人做这类工具会踩的坑 —— 码被吞了却没兑上。

**多账号各记各的**

每个账号一份独立的待兑换库、已用记录、今日次数。前瞻码每个号能各兑一次，社区码一号一次；切账号不会互相污染，删账号连记录一起清。

**分辨率不用改**

720p / 1080p / 2K / 4K / 21:9 带鱼屏全部实测通过。模板按画面高度自动换算，**不用把游戏改成 1080p**。游戏改版了也能在「模板引导」页自己重截。

**其它**

- **邮箱自动领取**：一批跑完自动去邮箱点「全部领取」，邮箱是空的就跳过
- **悬浮窗**：兑换时右上角显示半透明日志窗，可拖动、缩放、双击收起、右键菜单
- **深浅主题**：两套配色，默认浅色，左下角切换
- **兑换记录**：成功/失败/跳过分开统计，结果截图留档（默认保留 50 张，可调）
- **本地运行**：兑换功能只在你电脑上的 `127.0.0.1` 服务中运行，不上传个人或兑换数据；只有你主动点「检查更新」时才访问 GitHub API

## 常见问题

**会被封号吗？**
程序不读内存、不改游戏文件、不注入进程，只向窗口投递鼠标/键盘消息（和你在前台操作没有本质区别）。但**任何自动化都有风险**，请自行判断，风险自负。

**每天能兑多少个？**
游戏限制的是**尝试次数**（弹窗原话「今日尝试次数过于频繁」），成功、失败、无效都算。程序默认**不设上限**（`daily_limit: 0`），一直试到撞墙为止，实测大约 **15 次**。想留点余量就在设置里填个数字，填 `0` = 不限。

**为什么是 04:00 重置，不是零点？**
游戏服务器的一天是 `[04:00, 次日 04:00)`。凌晨 2 点兑换算**前一天**的额度。

**点「立即兑换」没反应？**
三个常见原因：① 没给管理员权限；② 游戏窗口被最小化了（最小化后抓不到画面）；③ 分辨率与模板差太多 —— 去「模板引导」页按提示重截。

**兑换码从哪来？**
官方前瞻直播、社区活动、官方社媒。工具不联网抓码，只处理你粘贴的。

**支持国际服吗？**
`redeem.server` 决定码库过滤与记录归属（`cn` = 国服 / `global` = 国际服）。识别走模板匹配，与语言无关，但**未在国际服实测**，模板可能要自己重截。

## 配置文件

程序目录下的 `config.yaml` 是**你自己的配置**：首次运行时自动生成，之后在「设置」页里改（或直接编辑文件）。

仓库里传的是 **`config.default.yaml`** —— 所有可配置项的模板，每一行都有中文注释，想手动调就照着它改。常用的几项：

```yaml
redeem:
  server: cn                    # cn=国服 / global=国际服
  interval_between_codes: 5.0   # 每个兑换码之间的间隔（游戏要求 5 秒，别改小于 5）
  daily_limit: 0                # 0 = 不限，一直试到「今日尝试次数过于频繁」
  recognition_threshold: 0.82   # 模板匹配阈值 0~1，误识别调高、识别不到调低
  auto_claim_mail: true         # 每批跑完去邮箱点「全部领取」
window:
  stop_hotkey: f10              # 全局停止热键（后台也能触发）
ui:
  theme: light                  # 首次打开的主题：light / dark（点左下角按钮切换后以你的选择为准）
  port: 8759                    # 本地服务端口，被占用可改
  close_action: quit            # 点窗口×的行为：quit=直接退出 / tray=隐藏到托盘
storage:
  keep_result_shots: 50         # logs/ 里最多保留多少张结果截图（一码一张，约 0.7~1.2MB）
```

> 为什么 `config.yaml` 本身不上传：里面是你的端口、延时、截图保留张数，每台机器都不一样。传上来别人 clone 下来会直接用你的设置，而且一提交就冲突。

## 从源码运行

需要 Python 3.11+（开发环境是 3.13）。

**最省事：双击 `启动工具.bat`** —— 它会自动检查依赖、缺失就 `pip install`，再提权启动，和 exe 的体验一样。

手动跑（调试用，能看 traceback）：

```bash
pip install -r requirements.txt
python main.py
```

> `python main.py` 不会自动提权，抓不到游戏画面时请用管理员身份打开终端。

打包成 exe：双击「打包exe.bat」，产物在 `dist/WuWa Auto Redeem/`（需要先 `pip install pyinstaller`）。

## 项目结构

```
WuWa Auto Redeem/
├── main.py                 入口：提权、起服务、开界面窗口、托盘
├── 启动工具.bat             源码运行（自动查依赖 + 提权）
├── 打包exe.bat              一键打包，自动产出 dist/*.zip
├── build_exe.spec          PyInstaller 配置
├── requirements.txt        运行依赖
├── config.default.yaml     配置模板（带中文注释）
├── app/
│   ├── core.py             兑换主流程：导航、提交、识别结果、领奖
│   ├── winctrl.py          窗口消息投递（PostMessage）与 PrintWindow 截图
│   ├── codes.py            码库与已用记录（按账号隔离）
│   ├── accounts.py         多账号管理
│   ├── daily.py            今日次数统计（04:00 切日）
│   ├── blocked.py          撞墙状态
│   ├── floatlog.py         悬浮日志窗
│   ├── server.py           本地 HTTP 服务（127.0.0.1:8759）
│   ├── config.py           配置读写（保留中文注释）
│   ├── paths.py            路径解析（源码 / 打包两种形态）
│   ├── version.py          版本号（全项目唯一来源）
│   └── gui/                界面：index.html / app.css / app.js / assets
├── assets/
│   ├── logo/app.ico        打包图标
│   └── templates/          19 张识别模板
├── docs/                   开发文档 + README 截图 + 识别样本图
└── tools/                  自检脚本（verify_all.py 等）
```

`data/`、`config.yaml`、`dist/`、`logs/` 是运行时产物，不进版本库。

## 技术实现

```
Python 3.13
├─ PyWin32       窗口消息投递（PostMessage）、PrintWindow 截图
├─ OpenCV        模板匹配，识别按钮与游戏提示
├─ 本地 HTTP 服务  127.0.0.1:8759，供界面读写状态
├─ 界面           HTML/CSS/JS，用 Edge 的 --app 模式打开（不依赖 Electron）
└─ PyInstaller   打包成 exe
```

开发细节（实测结论、数据格式、目录结构、踩过的坑）在 **[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)**。

## 版本

当前 **v0.11.3**（维护修复版）。完整逐条版本说明在 [`app/version.py`](app/version.py)，软件内「关于」页也能看到。

| 阶段 | 内容 |
|---|---|
| 0.1 – 0.4 | 跑通识别 + 点击 + 兑换；限流识别、待兑换库、邮箱自动领取 |
| 0.5 – 0.7 | 模板缓存、连续帧确认防误判、日志轮转、托盘菜单、悬浮窗可下滚 |
| 0.8 | 界面重做：深浅双主题、线性图标、守岸人头像做图标 |
| 0.9 | **多账号**：各账号独立码库与已用记录，修掉「A 兑过的码 B 直接跳过」 |
| 0.10 | 全量自检修 bug、默认浅色主题、**2K/4K/带鱼屏支持**、缓存目录挪出软件目录 |
| 0.11 | 首个公开发布版：GPL-3.0、对外 README；收尾版补 Issues 反馈入口与手动更新指引 |
| 0.11.2 | 终检加固：接口同源校验、双线程互斥、悬浮窗 CPU 空转、原子写入与损坏备份、日切点固定 UTC+8 |
| 0.11.3 | 维护修复：数据文件原子写入补齐（每日计数 / 撞墙状态）、单实例锁与同源校验修正、文档口径统一 |

## 借鉴与致谢

- [March7thAssistant](https://github.com/moesnow/March7thAssistant) —— 兑换流程与数据结构参考
- [WutheringWavesAssistant（WWA）](https://github.com/wakening/WutheringWavesAssistant) —— 真后台（窗口消息投递）方案参考

### 用到的开源项目

| 项目 | 用途 | 许可证 |
|---|---|---|
| [OpenCV](https://opencv.org/) | 模板匹配 | Apache-2.0 |
| [NumPy](https://numpy.org/) | 数组运算 | BSD-3-Clause |
| [pywin32](https://github.com/mhammond/pywin32) | 窗口消息、截图 | PSF |
| [pynput](https://github.com/moses-palmer/pynput) | 全局热键 F10 | LGPL-3.0 |
| [pystray](https://github.com/moses-palmer/pystray) | 系统托盘图标 | LGPL-3.0 |
| [dxcam](https://github.com/ra1nty/DXcam) | 截图回退（PrintWindow 失败时用 DXGI 抓屏） | MIT |
| [Pillow](https://python-pillow.org/) | 托盘图标图像（pystray 要求） | MIT-CMU |
| [PyYAML](https://pyyaml.org/) | 配置读写 | MIT |
| [PyInstaller](https://pyinstaller.org/) | 打包成 exe | GPL-2.0 + 打包例外条款 |

> `pynput` / `pystray` 是 LGPL-3.0，与本项目的 GPL-3.0 兼容。

## 开源许可

本项目采用 [GNU General Public License v3.0](LICENSE)。

## 免责声明

本项目仅供学习交流。使用本工具造成的一切后果（包括但不限于账号处罚、数据丢失）由使用者自行承担。请遵守《鸣潮》用户协议与相关法律法规。
