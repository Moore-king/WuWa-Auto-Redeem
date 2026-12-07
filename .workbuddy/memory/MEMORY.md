# 鸣潮自动兑换工具 · 项目长期记忆

## 项目定位
《鸣潮》国服兑换码自动兑换工具。Python + 本地 Web GUI（http.server + Edge `--app` 模式），
核心是「游戏内截图 → OpenCV 模板匹配 → PostMessage 投递点击/输入 → 识别游戏提示」。

参考关系（README 需如实说明）：三月七小助手=兑换流程与数据结构；WWA=真后台 PostMessage 方案；
BetterGI AutoCode **未采用**（联网取码功能也没做，只支持手动粘贴）。

## 硬性约束（用户明确要求，改代码时必须遵守）
1. **只支持国服简体中文**。
2. **后台输入只有 PostMessage 消息投递一种**，绝不占用真实鼠标键盘。
   「鼠标借用」方案已于 2026-11-18 彻底删除，不要再引入。
3. **真后台不能把游戏切到前台**：截图用 `PrintWindow(PW_RENDERFULLCONTENT)`，**不要置顶**。
4. **模板存在但匹配不上时不许盲点** —— 盲点会让角色在游戏世界里乱动。
   正确做法：点完等目标出现（重试 3 次）→ 检测不到就报错中止。
5. **每天最多提交 15 次兑换（按「尝试次数」计，成功失败都算），码间隔 5 秒**。
   ⚠️ 2026-11-19 修正：旧版只在「兑换成功」时 +1，导致程序以为额度没用完
   一直兑换直到撞墙（游戏弹窗原话「今日尝试次数过于频繁」）。
   `daily.py` 用 `record_attempt()`；`record_success` 只是兼容别名。
   **15 是经验值**（官方未公开确切数字，作者曾有一天 15 个码连续成功），
   界面/README/代码注释都要如实写明，可在设置里改，0=不限。
   ⚠️⚠️ 2026-11-19 再修正：日切点必须是**服务器时间 04:00**，
   不是自然日 00:00！用户报「凌晨2点显示3，该4点刷新成0，第二天打开还是3」。
   `app/daily.py` 的 `server_day()`：本地小时 < 4 → 算**前一天**的服务器日。
   `blocked.py` 和 `daily.py` **共用**同一套 `next_reset_at`/`server_day`
   （blocked.py 从 daily.py import，不要各写一份）。
5b. **待兑换库 = 还没出结果的码**（2026-11-19 用户报「成功兑换的码怎么还在库里」）：
   `codes.json` 里**只放还没出结果的码** —— `CodeBook.record()` 出结果时
   **会把码从 codes.json 移出**（`_drop_from_codes`）。
   以前只写 `used_codes.json` 不删码库 → 界面显示「0 个待兑换」但下面列一堆
   已成功的码。历史遗留用 `purge_processed()` 清（启动时调一次）。
   `library_view()` 里只可能有两种 status：`pending` / `expired`。
6. **运行模式只有真后台一种**（⚠️ 2026-11-20 / v0.4.0 起，旧规则作废）：
   「前台模式」已**彻底删除**——用户证实前台/后台是同一套代码
   （都是 PrintWindow 截图 + PostMessage 点击，前台只多切一次窗口，
   从未移动过真实鼠标），留着徒增维护成本还埋雷
   （activate_before_start=false 时 hwnd 为空会退回 pyautogui **真实鼠标**）。
   **不要把前台模式、background_mode/activate_before_start 配置键、
   pyautogui 分支加回来**。`Input` 无真实鼠标退路（`_require_hwnd()` 抛错），
   `Screen.grab()` 窗口未初始化时拒绝整屏截图。想"看着跑"用观察开关：
   `window.foreground_when_running`（任务开始切前台，只动焦点）+
   兑换页顶部「切到鸣潮窗口」按钮（`POST /api/window/foreground`）。
   流程代码不分叉、找不到窗口一律终止，这两点不变。
7. **撞墙即暂停**：识别到「今日尝试次数过于频繁」→ 整个任务停下，
   剩余码**不标记已用**、原样留在待兑换库，界面顶部弹醒目横幅。
   该红条与普通失败红条**都是红底白字**，`_judge_result` 里**必须先判撞墙**。
8. **撞墙提示必须常驻到次日 04:00**（2026-11-19 用户明确要求）：
   状态持久化在 `data/blocked_state.json`（`app/blocked.py`），
   **关掉软件再打开红条还在**，到 04:00 日切点自动消失。
   04:00 算法 = 该时刻之后的**第一个 04:00**（服务器一天是 [04:00, 次日04:00)）。
   `begin_batch()` **不许清**这个状态（换批码照样撞）。
   横幅要显示**精确恢复时刻**，并提供「仍要尝试」手动忽略按钮。
9. **待兑换库必须能在界面上看到**（2026-11-19 用户要求）：
   自动兑换页有「待兑换库」卡片（数量/搜索/单个移除/清空），
   数据来自 `codebook.library_view()`，每个码带 status + status_label。
   ⚠️ **粘贴新码必须走 `codebook.merge()` 而不是 `replace()`**（2026-11-19 修正）：
   撞墙后剩余的码要留在库里等明天继续，replace 会把它们冲掉，
   直接违背「剩余码保留」这条硬性要求。merge 保留旧码 + 新码去重追加。
   `replace()` 保留但只用于「清空重建」，服务端已不再调用。
   ⚠️ **「立即兑换」输入框可以留空**（2026-11-19 修正）：
   用户报「库里明明有码，点立即兑换却弹『请先粘贴兑换码』」——
   原来前端 `if (!codes.length) return` 直接拦掉了。
   现在前端不拦，后端看库里真正待兑换的码（`pending_now`）决定要不要开跑。
   前端那句拦截代码**不要加回去**。
10. **奖励必须真的领到**（2026-11-19 用户两次澄清，最终规则）：
   - **奖励邮件是立刻就下发到邮箱的**，不存在「邮件还在路上」（用户实测确认，
     之前我误判成服务器异步下发，做错了等待逻辑，已推翻重写）。
   - 用户原话：「每次一批兑换码任务兑换完都要在邮箱点击『全部领取』，
     邮箱里什么都没有的话『全部领取』就不点」。
   - 现行实现：`claim_rewards()` → ESC 回终端页 → 点 `mail_entry` →
     `_claim_in_mail_page()`：识别到 `claim_all` 就点；识别到 `mail_empty`
     （邮箱空）就**不点**，等 `redeem.claim_settle_delay`（默认 3 秒）复查一次后收工；
     两个模板都不中 → 超时（`redeem.claim_wait_timeout`，默认 15 秒）放弃并存
     `logs/mail_page.png`。
   - **每批跑完都去邮箱**，不再受「本次是否有兑换成功」限制（否则上一批遗留的
     奖励永远领不到）。停止/撞墙中断时也去领。
   - ⚠️ 旧的 `_wait_and_claim()`（等邮件到达）已**彻底删除**，不要重新引入。
11. **版本号唯一来源 = `app/version.py`**（2026-11-19 用户问起 v1.2）：
   语义化版本 `v主.次.修`，开发期用 0.x，当前 `v0.4.0`
   （0.4 = 删前台模式 / 今日次数手动重置 ↺ / 观察开关）。
   界面侧边栏 / 关于区块走 `/api/version`，**不要在 html 里硬编码版本号**
   （之前那个 `v1.2` 就是写死在 index.html 的，跟实际版本毫无关系）。
   联系方式：QQ 2132661428，GitHub 打算叫 `Moore-king`（账号还没注册，
   链接先占位，注册后改 `GITHUB_USER`）。
12. **今日次数手动重置**（v0.4.0 新增）：统计框进度条下方「↺ 重置」→
   `POST /api/daily/reset` → `daily_limiter.reset()`。**只清本地计数**，
   不动 `blocked_state`（撞墙红条常驻规则独立，别把两件事搅在一起）；
   confirm 弹窗里必须写明「服务器限流不受影响」。
13. **识别必须走「模板缓存 + 多帧确认」**（v0.4.0 补强，别再退回去）：
   - 模板图像只在 `Vision.load_template()` 里读一次并缓存（键 = 路径 + mtime），
     **不要在别处再写 `cv2.imread`**。重新裁剪模板靠 mtime 自愈，不用重启。
   - 判定"目标出现了"要用 `find_stable()` / `wait_template()`，默认
     **连续 2 帧命中**（配置 `redeem.confirm_frames`，1=关闭）。
     单帧匹配只用来**筛候选**（如 `_judge_result` 的 5 张结果模板），
     筛中后再补帧确认，避免每轮多抓 5×N 张图。
   - `_locate()`（点击前定位）也必须多帧 —— 点错位置比多点一次危险。
14. **app.log 必须带轮转**（v0.4.0）：`app/logutil.py` 的 `RotatingLog`，
   2MB / 保留 2 份。main.py **不要**改回 `open(..., "a")`。
   `logs/` 下的结果截图（`result_<码>.png` / `blocked.png` / `claimed.png` /
   `mail_page.png`）**不属于日志**，走另一条清扫线（见第 17 条）。
15. **未捕获异常必须落盘**（v0.6.0）：main.py `_install_excepthooks()` 装了
   `sys.excepthook` + `threading.excepthook`，堆栈带时间戳写 app.log。
   pythonw 没有控制台，删了这层钩子 = 崩溃静默（用户只看到"点了没反应"）。
   注意 `sys.stderr is _log_fp` 时不要重复调 `sys.__excepthook__`。
16. **前端靠 SSE 推送，不是轮询**（v0.6.0）：`/api/events?since=<lastId>`，
   chunked 流；内容没变不发（空闲零流量），15s 一个 ping 注释帧。
   ⚠️ 必须每轮 `select` + `MSG_PEEK` 检测对端关闭，否则空闲时线程会白占 1 小时。
   前端 `EventSource` + 3 秒看门狗兜底轮询；`appendLogs` 按 id 去重（重连会重发）。
17. **结果截图只留最近 N 张**（v0.6.1）：`app/housekeeping.py` 的 `prune_shots()`，
   默认 50（`storage.keep_result_shots`，0=不清理）。
   - **按 mtime 排序**删最旧的 —— 兑换码是随机 12 位，按文件名排序毫无意义。
   - 只扫 logs **第一层** `*.png`，`_` 开头的不动（`_preview.png` 之类）。
   - 删除失败（文件被图片查看器占用）**必须静默跳过**，绝不能中断兑换。
   - 调用点：`Redeemer._save_result_shot()` 存完顺手清一次（不要在任何循环里调用）。
   - 新增截图落盘点时，记得走 `_save_result_shot()`，别自己 `screen.save()`，
     否则那张图不受清理管辖。
18. **检查更新 = GitHub Releases API**（v0.6.0）：`check_update()` 6s 超时、
   失败返回人话 message 不抛异常；界面按钮和托盘菜单共用这一份。
   仓库还没发 Release 时返回 ok=False 是**正常状态**，不要当成 bug。
19. **git 版本纪律**（2026-11-20 用户要求）：**每个版本号一个提交 + 一个 tag**。
   教训：0.4.0 做完没有提交，导致后来只能和 0.5.0 合并成一个 `b60bcd6`
   （tag `v0.5.0`）——历史里没有独立的 0.4.0。以后改完一个版本立刻 commit + tag。
19b. **悬浮窗滚轮要用「真实滚轮」测，不能用 PostMessage**（v0.7.0 血的教训）：
   - 现象：只能上滚、不能下滚。根因：下滚时 wParam 高 16 位符号位为 1，
     pywin32 按**无符号** 32 位传入（-120 → 4287102976），
     `win32api.HIWORD()` 入参是 C long → OverflowError → 被 except 吞掉。
   - 解析一律用 `FloatingLog._wheel_delta()`（纯 Python 位运算），
     **不要再用 `win32api.HIWORD`**。
   - 测试：`PostMessage(WM_MOUSEWHEEL, signed32(delta<<16))` 传的是有符号值，
     永远测不出这个 bug；verify_floatlog 已补真实 `mouse_event(WHEEL)` 上/下滚断言。
     本机**可以**注入滚轮（旧注释「沙箱禁止」是错的）。
   - 通用原则：**涉及「消息能不能到 / 参数是什么编码」的验证，必须走真实输入**。
20. **打包纪律**（v0.6.2，`build_exe.spec` + `打包exe.bat`）：
   - **一次性发布配置**：onedir（`COLLECT`）+ `uac_admin=True` + `console=False`
     + `upx=False`。别改回 onefile（冷启动 5~10 秒、招杀软）。
   - **依赖清单必须干净**：`pyautogui` / `mss` 已彻底移除，**不要再加回来**；
     它们会拖进 pyscreeze/pymsgbox/mouseinfo 等误报常客。
   - **资源三件套必须进 datas**：`config.default.yaml`、`app/gui`、
     `assets/templates`。漏一个 → exe 界面空白 / 模板全没。
   - **`win32ui` 依赖 MFC**：它在 `site-packages/pythonwin/`，PyInstaller 不收集
     `mfc140u.dll` → 换机器就 `DLL load failed`（截图/悬浮窗全废）。
     spec 里的 `binaries` 必须保留 System32 的 mfc140u/mfc140/msvcp140。
   - **路径一律走 `app/paths.py`**：`app_root()` 可写、`res_root()` 只读，
     默认配置用 `default_config_path()`（exe 同级 → 包内）。
     **不要在任何模块写 `Path(__file__).parent` 当数据目录**。
   - **首次运行必须生成带注释的 config.yaml**（`config.ensure_config_file()`，
     文本复制；`yaml.safe_dump` 会丢注释）。
   - **打包后必须再验一轮**（源码跑通 ≠ exe 跑通）；验证技巧：另做一个
     `console=True`、不带 UAC 的临时探针 exe 跑 import/路径检查，用完即删。
     探针的 hiddenimports 要和正式 spec 对齐，否则验的是假安全。

## 关键模板裁图铁律（踩过的坑）
- `result_*`（成功/已使用/同类奖励/已过期/无效）**只裁末两字**。
  整句裁剪时「兑换码已使用」↔「兑换码已过期」互相匹配 **0.824**，超过阈值 0.82 会串味；
  改末两字后降到 0.522~0.750。
- `confirm` / `cancel_button` / `result_success_confirm` **只裁纯文字区**。
  整块黑色药丸时确认↔取消互相 **0.93**，会把确认点成取消；改纯文字后 0.520。
- 游戏中「兑换码」弹窗与「兑换提示」弹窗的确认按钮**完全同位置同样式**，
  模板无法区分 → `_close_success_dialog()` 先等 `input_box` 消失再点。
- `result_too_frequent`（撞墙）**只裁「尝试次数过于频繁」这一段**（189×30）。
  它比其它模板大，`verify_all.match_score()` 会因尺寸不符返回 0 → **假安全**，
  所以它不放进 RESULT_SET，改用真实截图在 `tools/verify_blocked.py` 里验。
  样本图存 `docs/samples/blocked_notice.jpg`。
- **CSS 的 `display:flex` 会盖掉 HTML 的 `hidden` 属性**（UA 的
  `[hidden]{display:none}` 优先级更低）→ 横幅要显式写 `.x[hidden]{display:none}`。
- `mail_empty`（暂无邮件，130×45）：**从真实截图裁**，裁完必须双向验：
  空邮箱页 1.000 / 有邮件页 0.476。含义是「邮箱里什么都没有，没有可领的东西」。
- `claim_all`（全部领取，347×63）：有邮件页 **0.997** / 空邮箱页 0.362。
  它的位置是邮件页**左下角**，模板左上角在 (85,959) → 中心约 (145,984)。
  ⚠️ 旧代码里 FALLBACK 写的是 (258,990)，**是错的**，已修正为 (145,984)。

## 兑换结果类型与着色（2026-11-19 引入）
- `used_codes.json` 从**纯字符串数组**升级为对象数组
  `{code, result, at, skippable}`；`_normalize_used()` **兼容旧格式**（旧串当 success）。
- `CodeBook.record(code, result)` 取代 `mark_used`；`RESULT_LABELS` 定义 5 种：
  `success` 绿 / `used` 蓝 / `typeused` 紫 / `expired` 橙 / `invalid` 红。
- **过期/无效也自动跳过**（`SKIPPABLE_RESULTS` 含全部 5 种）——每日只有 15 次额度，
  明知无效的码再试就是浪费名额。万一漏判，待兑换库面板能一眼看到、删掉重加。
- 统计框映射：成功=success；失败=expired+invalid；跳过=used+typeused。
  界面必须有**常驻说明行**（`.stat-legend`）+ 悬停小提示（`.stat-tip`）。
- 前端轮询时用统计值做签名（`lastLibSig`），统计没变就不拉码库。

## Win32 / pywin32 踩坑备忘
- **权限不足（UIPI）**：游戏以管理员运行、工具不是 → `PostMessage` 报
  `pywintypes.error(5, 'PostMessage', '拒绝访问。')`。
  `winctrl._permission_error()` 把错误码 5 转成 `PermissionError` + 人话提示，
  `core.run()` 单独捕获它（只显示提示，不打堆栈）。
  ⚠️ `post_scroll` 以前用 `except: pass` **静默吞掉**了它 →
  滚不动 → 找不到兑换码入口 → 报一个完全不相干的错。**已改成抛出**。
- `win32gui.DrawTextW(hdc, text, cchText, rect, uFormat)`：第 3 个参数是**字符数**不是 flags；
  `PyCDC.DrawText` 是 ANSI 版，中文乱码，必须用 `DrawTextW`。
- `win32ui.CreateFont(dict)` 返回的 PyCFont 才能被 SelectObject。
- ctypes 拿到的 HDC/HBITMAP 句柄在 64 位下是**符号扩展**的 32 位值
  （0xFFFFFFFFxxxxxxxx），直接用会报 ERROR_INVALID_WINDOW_HANDLE。
- `PyCDC` 被 GC 可能连带 DeleteDC 掉内存 DC → 常驻实例属性。
- 分层窗口逐像素 alpha（UpdateLayeredWindow + 预乘 alpha DIB）在本机极难打通，
  **改用 `SetLayeredWindowAttributes` 全局透明度 + `SetWindowRgn` 圆角**，纯 pywin32 稳定。
- **`win32gui.SetWindowLong` 在 64 位下会硬崩溃**（无 Python 异常）→ 用 ctypes
  `SetWindowLongPtrW`（`app/floatlog.py` 的 `_set_ex_style`）。
- 窗口过程**必须返回 int**，返回 None 报 "WNDPROC return value cannot be
  converted to LRESULT"。

## 兑换码输入方式（2026-11-18 改，用户实测截图驱动）
- **绝对不能用 Ctrl+A 清空输入框**。游戏（Unity/uGUI）判断组合键看的是
  **物理键盘状态**（GetKeyState），我们只投递窗口消息 → 物理 Ctrl 没按 →
  Ctrl+A 被当成普通字母 A，**兑换码前面凭空多一个 "a"**（用户实测截图证实：
  `aBXSZGHTFW7Q4`）。清空一律用**退格** `VK_BACK` ×40（`winctrl.post_clear_field`）。
- 主路径 = **写系统剪贴板 + 点游戏自带的「粘贴」小图标**（输入框右端，
  框里有字时那个位置显示的是 ✕，清空后才可能是剪贴板图标）→ 整串一次进框。
  ⚠️ 2026-11-19 更新：粘贴不生效时**不再退回逐字符投递**（用户原话
  「不要用逐字符投递，何必这么麻烦」）→ 直接跳过这个码并写日志说明原因。
  `_fill_code()` 里的 `Input.type_text()` / `Input.clear_field()` /
  `_focus_input_box()` 都已删除，**不要重新引入**。
- `input_box.png` 是**占位文字「请输入兑换码」**，一输入就消失：
  - 不能用它判断「兑换码弹窗是否还开着」→ 改用 **`cancel_button`（「取消」）**，
    只有兑换码弹窗有「取消」，兑换提示弹窗只有「确认」。
  - 框里已有文字时模板必然匹配不到 → 用固定坐标点输入框，
    **前提是先用「取消」确认弹窗确实开着**（模态弹窗里点不到游戏世界）。
- 失败收尾要点「取消」关掉弹窗后，**下一个码要先重新点开「兑换码」入口**
  （`_ensure_redeem_dialog`），否则没有输入框可填。
- 借剪贴板前先备份用户原剪贴板，任务结束原样还回去。

## 悬浮日志窗（app/floatlog.py）关键铁律
- **`WM_NCHITTEST` 必须一律返回 `HTCLIENT`**。返回 `HTCAPTION`/`HTBOTTOMRIGHT`
  会让真实点击走**非客户区消息**（`WM_NCLBUTTONDOWN`/`WM_NCRBUTTONUP`），
  而处理器都注册在客户区消息上 → 双击收起、右键菜单、边框缩放**全部失效**。
  PostMessage 自检绕过消息分派，测出来是**假阳性**。
- **右键菜单会「闪现即逝」**：`TrackPopupMenu` 内部跑模态循环，弹出的菜单窗口
  让本窗立刻收到 `WM_MOUSELEAVE` → 触发「焦点归还」切走前台 → 菜单当场消失。
  修法：`_menu_open` 标志，菜单期间禁止归还焦点，关掉后再还。
- 焦点记账：`WM_MOUSEACTIVATE` 触发时 Windows **已经**把本窗设为前台，
  在那里取 `GetForegroundWindow()` 只会拿到自己 → 要在 `WM_MOUSEMOVE` 阶段记。
- 查键盘焦点用 `GetGUIThreadInfo`；`win32gui.GetFocus()` 只返回**调用线程**的
  焦点，跨线程永远 None。
- 拖拽用消息 `lParam` 反算，**不要 `GetCursorPos()`**（会跳动）；
  双击序列会触发两次拖拽开始 → 要有「未真正移动就不动窗口」的保护。
- 收起/展开用独立 `_expanded_height`（`SetWindowPos` 触发 `WM_SIZE` 会覆盖 `_height`）。
- 滚轮 delta 是**有符号 16 位**，`win32api.HIWORD` 返回无符号，要手动转符号。

## 前端布局要点（app/gui）
- 侧边栏占 230px，**视口宽度 ≠ 内容宽度** → 响应式要用 **容器查询**
  （`.page{container:page / inline-size}` + `@container page (max-width:820px)`），
  用 media query 会误判导致布局莫名堆叠。
- 无头 Edge 截图要按真实窗口尺寸：
  `msedge --headless=new --window-size=W,H --screenshot="绝对Windows路径" URL`
  （相对路径会写失败）。
- 同源策略：`file://` 页面**访问不了** `http://` iframe 的 DOM；
  做端到端点击测试要把测试页临时放进 `app/gui/` 用同源 URL 打开，用完删除。

## 打包（PyInstaller）
- `build_exe.spec`，onefile + windowed，产物 `dist/鸣潮自动兑换工具.exe`（约 71 MB）。
- **excludes 绝不能排除 `http` / `email`** —— 标准库 `http.server` 依赖 email 解析请求头，
  排除后 exe 启动即 `ModuleNotFoundError`。
- 路径分两类（见 `app/paths.py`）：可写根 = exe 同级；只读资源 = `sys._MEIPASS`。
- `templates_dir()` 只在本地真的有 png 时才优先，否则用打包内置那份。
- exe 需**先自提权（ShellExecuteW runas）再抢单实例锁**，否则提权实例会被锁挡住。

## 架构取舍：本地 Web GUI（http.server + Edge --app）
用户 2026-11-20 明确问过「和三月七/WWA 的原生 Qt 比有什么缺陷」。结论（现状取舍，不是要改）：
- 两者都用 **PySide6（Qt）**；本项目用 Web GUI 换来的是零 GUI 依赖、CSS 快速迭代、
  界面可远程打开；代价是**进程外嵌浏览器**（内存/冷启动更高、无原生托盘菜单联动、
  拖文件进窗口这类交互弱、窗口标题/图标受浏览器控制、多屏 DPI 跟随 Edge）。
- 真正的功能短板不在 GUI 层：**没有全局异常钩子把堆栈写进 app.log**、
  **单实例/退出路径依赖窗口句柄**、**前端轮询而非事件推送**（1s 级延迟，够用）。
- 若要长期加功能（战斗、多开、托盘菜单），Qt 会更顺；但现阶段不建议重写 UI。

## 常用命令
```bash
python tools/verify_all.py        # 全量回归（4c识别13 / 4d工程16 / 4e清理10 / 4f打包21 / 输入46 / 悬浮窗37 / 撞墙126）
python tools/verify_input.py      # 兑换码输入方式自检（剪贴板/粘贴图标，46 项）
python tools/verify_floatlog.py   # 悬浮窗交互自检（真实鼠标驱动，37 项）
python tools/verify_blocked.py    # 撞墙处理 & 每日次数 & 待兑换库自检（70 项）
python -m PyInstaller build_exe.spec --noconfirm --clean   # 打包（或双击 打包exe.bat）
```

## 参考资料
- WWA 源码：`D:\wwa-cu129-xxx-full\src\util\keymouse_util.py`、`screenshot_util.py`
- 实测结论存档：`docs/实测结论.md`
21. **WorkBuddy 升级会清空内置 Python 的 site-packages**（2026-12-05 实际踩到）：
   - 现象：双击 `启动工具.bat` **毫无反应**；`logs/app.log` 末尾是
     `ModuleNotFoundError: No module named 'yaml'`（0.6.0 的异常钩子留下的证据）。
   - 排查顺序：先看 app.log 末尾 → 再 `python -c "import cv2,yaml,win32gui"`。
   - 修复：`python -m pip install -r requirements.txt`（约 1~2 分钟）。
   - 已内置防线：`启动工具.bat` 启动前 try import，缺了自动装。**别删这段**。
   - 根本解法：**用 dist 里的 exe**（自带 Python 运行环境），与 WorkBuddy 完全解耦。
   - ⚠️ **bat 里的提示必须是纯 ASCII**：实测 cmd.exe 在 `chcp 65001` 下解析
     含中文/全角标点的行会误当命令（`'大约' is not recognized`）；
     加 UTF-8 BOM 更糟（首行 `@echo off` 被 BOM 污染）。中文说明一律放 README。
   - 2026-12-07 重装后版本：opencv-python-headless 5.1.0 / numpy 2.5.5 /
     pywin32 312 / pillow 13.0.0，**全量回归全绿**（CV5 兼容）。
22. **界面设计规范（v0.8.0 起，别改回去）**：
   - 层次靠**底色分层**，不要用亮色描边；边框一律 `rgba(255,255,255,.07)`。
   - 标题大而细：页面标题 28px / 字重 300；正文 13px；小字 12px。
   - **单一强调色**（青 `#4fd1c5`）；绿/红/黄只作语义色且降饱和。
   - 深/浅双主题：颜色一律走 `--bg/--card/--field/--txt/--muted/--line` 等变量，
     **禁止再写死 `#0c1320` 这类深色字面量**（浅色主题会留深块）。
   - 长说明收进 `details.help-details`，不要一屏铺 5 段文字。
   - 首屏不加淡入动画（`firstPaint` / `.no-anim`）。
   - logo 源文件在 `assets/logo/`，界面用 `app/gui/assets/logo.svg`。
23. **浅色主题必须逐元素检查"三处颜色"**（v0.8.2 反复踩）：
   - **数字/大字号**：`.stat-num`、`.stat-num` 的语义色（成功绿/失败红/跳过黄/待兑换蓝）
   - **小标签**：`.stat-label.ok/.err/.warn/.pending`（与数字分开定义，只改数字会漏）
   - **小徽章**：`.fg-key`（悬浮窗面板的鼠标按键标签，是青色渐变实底）
   排查手段：`PIL` 取色统计（`np.all(abs(im-rgb)<tol)`）确认目标色是否真的出现，
   不要靠肉眼判断截图——缩略图会把 #0f7a58 看成浅绿。
24. **HTML 里 id 不能重复**（v0.8.2 踩到）：banner 和关于行都用了
   `id="btnCheckUpdate"`，`$("#btnCheckUpdate")` 只会绑到第一个，另一个看起来"点了没反应"。
   改版面时要 `grep -c 'id="xxx"'` 数一遍。
25. **banner 构图**：人物用**完整立绘**（不要为了塞进高度裁头顶），
   贴右侧 + 左边缘 200px 羽化 + 整图再叠一层左暗右亮渐变（先羽化后压暗才无缝）；
   文字和按钮一律放左侧，按钮放在描述下方（放右上角会压到人物脸）。
