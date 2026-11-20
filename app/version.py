# -*- coding: utf-8 -*-
"""软件版本号 —— 全项目唯一来源。

之前侧边栏那个 "v1.2" 是直接写死在 index.html 里的字符串，没有任何含义，
也跟打包出来的 exe 无关。这里把它收敛成一个常量：

  - 界面（侧边栏、关于区块）从 /api/version 拿
  - 打包（build_exe.spec）从这里读，给 exe 写版本资源
  - README / 更新日志引用同一份

版本号规则（语义化版本 SemVer）：
    v主版本.次版本.修订号
    主版本 —— 不兼容的大改动（比如流程整个重写）
    次版本 —— 新功能（新增模板、新增界面区块）
    修订号 —— 修 bug、改文案这类不影响使用的小改动

当前处于**开发期**，还没发过正式版，所以用 0.x：
    0.1 = 第一个能跑通的版本
    0.2 = 加了限流识别 / 待兑换库
    0.3 = 加了邮件自动领取
    0.4 = 彻底删除前台模式（只保留真后台）、今日次数手动重置、
          观察开关（运行时把鸣潮窗口切到前台）
    0.5 = 识别稳定性三件套：模板内存缓存、多帧确认（默认连续 2 帧）、
          app.log 按体积轮转（2MB × 3 份）
    0.6 = 工程健壮性三件套：全局异常钩子写入 app.log、
          SSE 实时推送替代 1 秒轮询、托盘菜单加「打开日志目录 / 检查更新」
    0.6.1 = 结果截图自动清理：logs/ 只留最近 50 张（可配，0=不限），
            避免一个码一张 0.7~1.2MB 的图攒到几百 MB
    0.6.2 = 打包前修四个坑：移除死依赖（pyautogui/mss）、默认配置打进包内
            且首次运行自动生成带注释的 config.yaml、exe 加 UAC 提权清单、
            程序目录不可写时弹窗说清原因（新增 build_exe.spec / 打包exe.bat）
    0.7 = 悬浮窗三件事：修「只能往上滚、不能往下滚」（wParam 无符号导致
          HIWORD 溢出，异常被吞）、任务开始/停止自动显隐改成可配开关、
          运行日志旁新增「日志目录」按钮
等流程稳定、模板齐全、你自己用顺了，再提到 1.0 正式版。
"""
from __future__ import annotations

# 纯数字版本，给 exe 的 VERSIONINFO 用（不能带 "v"）
VERSION = "0.7.0"
# 带前缀的显示版本，给界面用
VERSION_DISPLAY = f"v{VERSION}"
# 软件全名
APP_NAME = "鸣潮自动兑换工具"
# 一句话简介
APP_SUBTITLE = "WuWa Auto Redeem"
# 作者 / 版权署名
AUTHOR = "Moore-king"
COPYRIGHT_YEAR = "2026"
# 反馈联系方式（QQ）
CONTACT_QQ = "2132661428"
# GitHub 主页（还没注册账号，先占位；以后注册了把用户名换掉即可）
GITHUB_USER = "Moore-king"
GITHUB_REPO = "wwautocode"
GITHUB_URL = f"https://github.com/{GITHUB_USER}/{GITHUB_REPO}"
