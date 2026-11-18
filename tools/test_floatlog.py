# -*- coding: utf-8 -*-
"""悬浮日志窗自测：启动 -> 推日志 -> 截图 -> 关闭。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.floatlog import FloatingLog  # noqa: E402


def main():
    fl = FloatingLog()
    if not fl.start():
        print("start 失败")
        return 1
    print("start -> True hwnd=", fl.hwnd)

    fl.push("鸣潮兑换工具已启动，等待任务…", "info")
    fl.push("找到游戏窗口：Wuthering Waves", "ok")
    fl.push("兑换码 EFSHU6DKGNAU 提交中…", "info")
    fl.push("兑换成功：EFSHU6DKGNAU (+1600 全新武器箱)", "ok")
    fl.push("该兑换码已使用过", "warn")
    fl.push("兑换码已过期", "error")
    fl.push("无效兑换码", "error")
    fl.show()
    time.sleep(1.2)

    import win32gui
    hwnd = fl.hwnd
    print("alive:", win32gui.IsWindow(hwnd))
    print("标题:", win32gui.GetWindowText(hwnd))
    print("位置:", win32gui.GetWindowRect(hwnd))
    ex = win32gui.GetWindowLong(hwnd, -20)
    print("TOPMOST:", bool(ex & 0x8), "| 穿透:", bool(ex & 0x20),
          "| NOACT:", bool(ex & 0x08000000))

    # 截屏
    try:
        import mss
        with mss.mss() as sct:
            box = win32gui.GetWindowRect(hwnd)
            shot = sct.grab({"left": box[0] - 5, "top": box[1] - 5,
                             "width": box[2] - box[0] + 10,
                             "height": box[3] - box[1] + 10})
            import numpy as np
            from PIL import Image
            img = Image.frombytes("RGB", shot.size, shot.rgb)
            img.save("logs/_floatlog_screen.png")
            print("截图已保存 logs/_floatlog_screen.png")
    except Exception as e:
        print("截图失败:", e)

    fl.hide()
    time.sleep(0.3)
    fl.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
