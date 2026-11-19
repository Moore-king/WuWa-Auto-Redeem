# -*- coding: utf-8 -*-
"""PySide6 + qfluentwidgets 界面样张（只看效果，不动真格代码）。

按 WWA 的观感做「兑换」页并存成 PNG，方便先看样式再决定要不要换 GUI 方案。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENDOR = ROOT / ".vendor"
sys.path.insert(0, str(VENDOR))
os.environ["PATH"] = str(VENDOR / "PySide6") + os.pathsep + os.environ.get("PATH", "")

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QTextEdit, QFrame)
from qfluentwidgets import (FluentWindow, PushButton, SubtitleLabel, CaptionLabel,
                            StrongBodyLabel, setTheme, Theme, ProgressBar,
                            setThemeColor, FluentIcon)

setThemeColor("#4FD1C5")


class StatCard(QFrame):
    def __init__(self, title, value, color, parent=None):
        super().__init__(parent)
        self.setStyleSheet("""
            QFrame {
                background: rgba(255,255,255,0.045);
                border: 1px solid rgba(255,255,255,0.09);
                border-radius: 10px;
            }
        """)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(2)
        v = StrongBodyLabel(value, self)
        v.setStyleSheet(f"font-size: 25px; font-weight: 700; color: {color};")
        t = CaptionLabel(title, self)
        t.setStyleSheet("color: rgba(255,255,255,0.55); font-size: 12px;")
        lay.addWidget(v)
        lay.addWidget(t)


class Sample(FluentWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("鸣潮自动兑换工具 · 界面样张")
        self.resize(1060, 700)

        # ---------------- 兑换页 ----------------
        page = QWidget(self)
        page.setObjectName("redeemInterface")
        bl = QVBoxLayout(page)
        bl.setContentsMargins(26, 22, 26, 22)
        bl.setSpacing(14)

        title = SubtitleLabel("鸣潮自动兑换工具", page)
        title.setStyleSheet("font-size: 21px; font-weight: 700;")
        sub = CaptionLabel("国服简体中文 · 真后台消息投递 · 完全不占用你的鼠标键盘", page)
        sub.setStyleSheet("color: rgba(255,255,255,0.5); font-size: 12.5px;")
        bl.addWidget(title)
        bl.addWidget(sub)

        health = QLabel(
            "✓ 真后台就绪：可直接抓取游戏窗口画面（1920×1080），不占用鼠标键盘",
            page)
        health.setStyleSheet("""
            background: rgba(79,209,197,0.10);
            border: 1px solid rgba(79,209,197,0.28);
            border-left: 3px solid #4FD1C5;
            border-radius: 8px; padding: 10px 14px;
            color: #8EF0D8; font-size: 12.5px;
        """)
        bl.addWidget(health)

        stats = QHBoxLayout()
        stats.setSpacing(12)
        for t, v, c in [("兑换成功", "12", "#4ADE80"), ("兑换失败", "1", "#FF6B6B"),
                        ("已跳过", "3", "#FFA657"), ("待兑换", "9", "#5B8CFF"),
                        ("今日额度", "12/15", "#4FD1C5")]:
            stats.addWidget(StatCard(t, v, c, page))
        bl.addLayout(stats)

        pb = ProgressBar(page)
        pb.setValue(80)
        bl.addWidget(pb)

        edit = QTextEdit(page)
        edit.setPlainText("WUTHERINGGIFT\nABC123XYZ")
        edit.setFixedHeight(72)
        edit.setStyleSheet("""
            QTextEdit {
                background: rgba(255,255,255,0.04);
                border: 1px solid rgba(255,255,255,0.10);
                border-radius: 8px; padding: 8px;
                color: #E6EDF3; font-size: 13px;
            }
        """)
        bl.addWidget(edit)

        btns = QHBoxLayout()
        btns.addWidget(PushButton("开始兑换", page))
        btns.addWidget(PushButton("停止 (F10)", page))
        btns.addStretch(1)
        btns.addWidget(PushButton("清空日志", page))
        bl.addLayout(btns)

        log = QTextEdit(page)
        log.setReadOnly(True)
        log.setStyleSheet("""
            QTextEdit {
                background: rgba(0,0,0,0.28);
                border: 1px solid rgba(255,255,255,0.07);
                border-radius: 8px; padding: 10px;
                color: #C9D1D9; font-family: Consolas, monospace; font-size: 12px;
            }
        """)
        log.setPlainText(
            "[19:02:11] ===== 开始兑换任务 =====\n"
            "[19:02:11] 今日已成功兑换 12/15 个（每天最多 15 个，只有兑换成功才计入）\n"
            "[19:02:12] 截图自检通过（printwindow，画面尺寸 1920x1080）\n"
            "[19:02:12] 真后台模式已启用（消息投递）：鸣潮\n"
            "[19:02:13] 正在兑换: WUTHERINGGIFT\n"
            "[19:02:16] 兑换成功: WUTHERINGGIFT\n"
            "[19:02:16] 今日已成功兑换 13/15 个\n"
            "[19:02:21] 等待 5 秒后兑换下一个…")
        bl.addWidget(log, 1)

        # ---------------- 其它页（空壳，只为看侧边栏） ----------------
        pages = {}
        for name, objname in [("log", "logInterface"), ("tpl", "tplInterface"),
                              ("set", "setInterface")]:
            p = QWidget(self)
            p.setObjectName(objname)
            p.setLayout(QVBoxLayout())
            pages[name] = p

        self.addSubInterface(page, FluentIcon.PLAY, "兑换")
        self.addSubInterface(pages["log"], FluentIcon.DOCUMENT, "日志")
        self.addSubInterface(pages["tpl"], FluentIcon.BRUSH, "模板")
        self.addSubInterface(pages["set"], FluentIcon.SETTING, "设置")
        self.navigationInterface.setExpandWidth(210)
        self.navigationInterface.expand(useAni=False)


def main():
    app = QApplication(sys.argv)
    setTheme(Theme.DARK)
    w = Sample()

    def shot():
        p = ROOT / "logs" / "_qt_sample.png"
        w.grab().save(str(p))
        print("样张已保存:", p)
        app.quit()

    QTimer.singleShot(1500, shot)
    w.show()
    app.exec()


if __name__ == "__main__":
    main()
