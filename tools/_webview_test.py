# -*- coding: utf-8 -*-
"""临时诊断：pywebview(WebView2) 能否开原生窗口，绕开 Edge 浏览器进程。"""
import sys
import time
import traceback

try:
    import webview
except Exception:
    print("import webview 失败")
    traceback.print_exc()
    sys.exit(1)

print("pywebview 模块:", webview.__file__)
try:
    from webview.platforms import edgechromium
    print("edgechromium 后端可用")
except Exception as e:
    print("edgechromium 导入失败:", e)

try:
    webview.create_window(
        "鸣潮自动兑换工具",
        "http://127.0.0.1:8759/",
        width=1180, height=780,
    )
    print("create_window 成功，开始事件循环…")
    webview.start()
except Exception:
    print("pywebview 失败：")
    traceback.print_exc()
