# -*- coding: utf-8 -*-
"""PySide6 + qfluentwidgets 可行性探针。

验证：本地 .vendor 目录里的 PySide6 能否在当前解释器下创建真正的
原生窗口（和 WWA / 三月七 同一路子），并确认 Python 回调能跨到 Qt 槽。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / ".vendor"
sys.path.insert(0, str(VENDOR))
os.environ["PATH"] = str(VENDOR / "PySide6") + os.pathsep + os.environ.get("PATH", "")

log = ROOT / "logs" / "_qt_probe.txt"
lines = []


def say(msg):
    lines.append(str(msg))
    log.write_text("\n".join(lines), encoding="utf-8")


try:
    import PySide6
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    say(f"PySide6 {PySide6.__version__} 导入成功")

    from qfluentwidgets import (FluentWindow, PushButton, SubtitleLabel,
                                BodyLabel, setTheme, Theme)
    say(f"qfluentwidgets 导入成功")

    class W(FluentWindow):
        def __init__(self):
            super().__init__()
            self.setWindowTitle("鸣潮自动兑换工具 · PySide6 探针")
            self.resize(900, 600)
            self.subtitleLabel = SubtitleLabel("这是 PySide6 + Fluent 渲染的原生窗口", self)
            self.subtitleLabel.move(40, 40)
            self.btn = PushButton("点我测试 Python 回调", self)
            self.btn.move(40, 100)
            self.btn.clicked.connect(self.on_click)
            self.hw = BodyLabel("回调未触发", self)
            self.hw.move(40, 160)

        def on_click(self):
            self.hw.setText("✅ Python 回调成功 → Qt 槽已连通")

    app = QApplication(sys.argv)
    setTheme(Theme.DARK)
    w = W()
    w.show()
    say("窗口已显示")
    # 3 秒后自动关，避免留下僵尸窗口
    QTimer.singleShot(3000, app.quit)
    app.exec()
    say("事件循环正常退出")
    print("PROBE_OK")
except Exception as e:
    import traceback
    say("FAIL: " + traceback.format_exc())
    print("PROBE_FAIL")
