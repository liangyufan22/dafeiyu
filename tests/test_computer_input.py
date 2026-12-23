# -*- coding: utf-8 -*-
"""Computer 鼠标/键盘底层测试：用假 pyautogui，不碰真实输入设备。"""
from __future__ import annotations

import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PASS = 0
FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


class FakeGui:
    FAILSAFE = False
    PAUSE = 0.0

    def __init__(self):
        self.calls = []

    def size(self):
        return 1920, 1080

    def click(self, **kwargs):
        self.calls.append(("click", kwargs))

    def moveTo(self, **kwargs):
        self.calls.append(("moveTo", kwargs))

    def dragTo(self, **kwargs):
        self.calls.append(("dragTo", kwargs))

    def scroll(self, amount):
        self.calls.append(("scroll", amount))

    def hotkey(self, *keys):
        self.calls.append(("hotkey", keys))


def main() -> int:
    fake = FakeGui()
    sys.modules["pyautogui"] = fake
    from PIL import Image, ImageDraw
    from deepseek_qq.computer import Computer, frame_is_black

    # 黑屏上残留一小行白字：不能被当成正常截图发出去。
    black = Image.new("RGB", (640, 360), (0, 0, 0))
    ImageDraw.Draw(black).text((280, 170), "上一页 下一页", fill=(255, 255, 255))
    check("黑屏带少量白字仍判黑", frame_is_black(black))
    # 暗色主题 + 图标/文字：不应被误判成黑屏。
    dark = Image.new("RGB", (640, 360), (24, 24, 32))
    draw = ImageDraw.Draw(dark)
    for x in range(20, 620, 60):
        for y in range(20, 340, 60):
            draw.rectangle((x, y, x + 26, y + 18), fill=(190, 190, 200))
    check("暗色正常画面不误判", not frame_is_black(dark))

    with tempfile.TemporaryDirectory(prefix="computer-input-test-") as td:
        comp = Computer(Path(td))
        check("默认左键单击", comp.click(100, 200)["ok"]
              and fake.calls[-1][1].get("button") == "left"
              and fake.calls[-1][1].get("clicks") == 1)
        check("右键双击参数", comp.click(100, 200, button="right", clicks=2)["ok"]
              and fake.calls[-1][1].get("button") == "right"
              and fake.calls[-1][1].get("clicks") == 2)
        check("非法鼠标键被拒", not comp.click(100, 200, button="side")["ok"])
        check("越界点击被拒", not comp.click(5000, 5000)["ok"])
        check("鼠标移动参数", comp.move(300, 400)["ok"]
              and fake.calls[-1][0] == "moveTo"
              and fake.calls[-1][1].get("x") == 300
              and fake.calls[-1][1].get("y") == 400)
        check("越界移动被拒", not comp.move(-1, 10)["ok"])
        check("拖拽起终点参数", comp.drag(10, 10, 300, 300)["ok"]
              and fake.calls[-2][0] == "moveTo"
              and fake.calls[-1][0] == "dragTo"
              and fake.calls[-1][1].get("x") == 300
              and fake.calls[-1][1].get("y") == 300)
        check("越界拖拽被拒", not comp.drag(10, 10, 5000, 300)["ok"])
        check("回车快捷键白名单", comp.hotkey(["enter"])["ok"]
              and fake.calls[-1] == ("hotkey", ("enter",)))
        check("空格快捷键白名单", comp.hotkey(["space"])["ok"])
        check("未登记快捷键被拒", not comp.hotkey(["ctrl", "q"])["ok"])

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
