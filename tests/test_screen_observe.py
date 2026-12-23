# -*- coding: utf-8 -*-
"""屏幕观察测试（2026-11-19，P0）。

全部用 fake：不碰真实鼠标、键盘、屏幕。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.screen_observe import ScreenObserver  # noqa: E402
from deepseek_qq.brain_pc import BrainPcMixin  # noqa: E402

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


class FakePolicy:
    def __init__(self):
        self.checks = []

    def can(self, cap):
        self.checks.append(cap)
        return True, ""


class FakeDesktop:
    def __init__(self, active="VS Code", screenshot_ok=True):
        self.policy = FakePolicy()
        self.active = active
        self.screenshot_ok = screenshot_ok
        self.shots = 0

    def screenshot(self):
        self.shots += 1
        if not self.screenshot_ok:
            return {"ok": False, "error": "截到的是黑屏（电脑可能锁屏或显示器休眠）"}
        return {"ok": True, "path": self.path}

    def inspect(self):
        return {"ok": True, "active": self.active, "windows": [
            {"title": self.active}, {"title": "另一个窗口"},
        ]}


class FakeLlm:
    def __init__(self):
        self.calls = []

    def describe_image(self, data, prompt, mime="image/jpeg"):
        self.calls.append(prompt)
        if "逐行" in prompt:
            return "第一行\n第二行"
        return "一个代码编辑器，左边是文件树。"


class E:
    def __init__(self, user_id=123, is_group=False):
        self.user_id = user_id
        self.is_group = is_group
        self.group_id = 999 if is_group else None


class FakeBrain(BrainPcMixin):
    def __init__(self, observer):
        self.owner_qq = 123
        self.screen_observer = observer


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="screen-observe-test-") as td:
        path = Path(td) / "screen.png"
        path.write_bytes(b"fake-image-bytes")
        desktop = FakeDesktop()
        desktop.path = str(path)
        llm = FakeLlm()
        observer = ScreenObserver(desktop, llm)

        result = observer.observe(mode="both")
        check("观察成功", result.get("ok") is True, str(result))
        check("读到了前台", result.get("active") == "VS Code", str(result))
        check("有画面摘要", bool(result.get("summary")), str(result))
        check("有 OCR 文字", bool(result.get("ocr")), str(result))
        check("视觉调用两次（摘要+OCR）", len(llm.calls) == 2, str(len(llm.calls)))
        check("权限检查走 ui.observe", desktop.policy.checks == ["ui.observe"], str(desktop.policy.checks))

        text = observer.render(result)
        check("回执有前台", "前台是「VS Code」" in text, text)
        check("回执有画面", "画面：" in text, text)
        check("回执有字", "屏幕上的字：" in text, text)
        check("回执不装连续盯屏", "没一直盯着" in text, text)

        sensitive = FakeDesktop(active="银行 - Chrome")
        sensitive.path = str(path)
        llm2 = FakeLlm()
        result2 = ScreenObserver(sensitive, llm2).observe(mode="both")
        check("敏感窗口不读画面", result2.get("sensitive") is True, str(result2))
        check("敏感窗口不调视觉模型", len(llm2.calls) == 0, str(len(llm2.calls)))
        check("敏感窗口回执不细看", "敏感窗口" in result2.get("summary", ""), str(result2))

        black = FakeDesktop(screenshot_ok=False)
        black.path = str(path)
        result3 = ScreenObserver(black, FakeLlm()).observe(mode="both")
        check("黑屏返回失败", result3.get("ok") is False, str(result3))
        check("黑屏错误带原因", "黑屏" in str(result3.get("error")), str(result3))
        check("黑屏不读图", "黑屏" in ScreenObserver(black, FakeLlm()).render(result3), "render")

        # 命令层：主人私聊 / 群里拒绝 / 非主人拒绝
        brain = FakeBrain(observer)
        owner = E()
        group = E(is_group=True)
        stranger = E(user_id=456)

        check("群里不截屏", "群里我不看屏幕" in brain.cmd_pc_screen("", group))
        check("群里不触发截图", desktop.shots == 1, str(desktop.shots))
        check("非主人不截屏", "只认主人" in brain.cmd_pc_screen("", stranger))
        check("非主人不触发截图", desktop.shots == 1, str(desktop.shots))
        owner_text = brain.cmd_pc_screen("看屏幕", owner)
        check("主人能看屏幕", "前台是「VS Code」" in owner_text, owner_text)
        check("主人触发截图", desktop.shots == 2, str(desktop.shots))

        check("普通聊天不抢", brain.pc_screen_intent("今天好累", owner) is None)
        check("第一人称看屏幕不抢", brain.pc_screen_intent("我看屏幕好累", owner) is None)
        check("看屏幕自然语言会接", "前台是「VS Code」" in brain.pc_screen_intent("你看下我屏幕", owner))
        check("群里自然语言不接", brain.pc_screen_intent("你看下我屏幕", group) is None)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
