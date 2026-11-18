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
5. **每天最多兑换 15 个码，只有兑换成功才计入额度**，码间隔 5 秒。
6. 前台/后台两种模式都要能完整跑通。

## 关键模板裁图铁律（踩过的坑）
- `result_*`（成功/已使用/同类奖励/已过期/无效）**只裁末两字**。
  整句裁剪时「兑换码已使用」↔「兑换码已过期」互相匹配 **0.824**，超过阈值 0.82 会串味；
  改末两字后降到 0.522~0.750。
- `confirm` / `cancel_button` / `result_success_confirm` **只裁纯文字区**。
  整块黑色药丸时确认↔取消互相 **0.93**，会把确认点成取消；改纯文字后 0.520。
- 游戏中「兑换码」弹窗与「兑换提示」弹窗的确认按钮**完全同位置同样式**，
  模板无法区分 → `_close_success_dialog()` 先等 `input_box` 消失再点。

## Win32 / pywin32 踩坑备忘
- `win32gui.DrawTextW(hdc, text, cchText, rect, uFormat)`：第 3 个参数是**字符数**不是 flags；
  `PyCDC.DrawText` 是 ANSI 版，中文乱码，必须用 `DrawTextW`。
- `win32ui.CreateFont(dict)` 返回的 PyCFont 才能被 SelectObject。
- ctypes 拿到的 HDC/HBITMAP 句柄在 64 位下是**符号扩展**的 32 位值
  （0xFFFFFFFFxxxxxxxx），直接用会报 ERROR_INVALID_WINDOW_HANDLE。
- `PyCDC` 被 GC 可能连带 DeleteDC 掉内存 DC → 常驻实例属性。
- 分层窗口逐像素 alpha（UpdateLayeredWindow + 预乘 alpha DIB）在本机极难打通，
  **改用 `SetLayeredWindowAttributes` 全局透明度 + `SetWindowRgn` 圆角**，纯 pywin32 稳定。

## 打包（PyInstaller）
- `build_exe.spec`，onefile + windowed，产物 `dist/鸣潮自动兑换工具.exe`（约 71 MB）。
- **excludes 绝不能排除 `http` / `email`** —— 标准库 `http.server` 依赖 email 解析请求头，
  排除后 exe 启动即 `ModuleNotFoundError`。
- 路径分两类（见 `app/paths.py`）：可写根 = exe 同级；只读资源 = `sys._MEIPASS`。
- `templates_dir()` 只在本地真的有 png 时才优先，否则用打包内置那份。
- exe 需**先自提权（ShellExecuteW runas）再抢单实例锁**，否则提权实例会被锁挡住。

## 常用命令
```bash
python tools/verify_all.py        # 回归自检（语法/模板/交叉匹配/每日额度）
python -m PyInstaller --noconfirm --clean build_exe.spec
```

## 参考资料
- WWA 源码：`D:\wwa-cu129-xxx-full\src\util\keymouse_util.py`、`screenshot_util.py`
- 实测结论存档：`docs/实测结论.md`
