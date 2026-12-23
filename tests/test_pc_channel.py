# -*- coding: utf-8 -*-
"""P0 回归：电脑回执必须绕开聊天出口闸；睡眠时显式 / 命令不能被吞。"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import speech_out  # noqa: E402
from deepseek_qq.brain_care import BrainCareMixin  # noqa: E402
from deepseek_qq.brain_pc import BrainPcMixin, is_pc_command  # noqa: E402
from deepseek_qq.onebot import OneBotClient  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ok] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


PC_TEXT = (
    "【电脑任务】整理desktop（预演，还没动文件）\n"
    "影响：10 个文件（文档 2 / 图片 4 / 视频 4），共 1.2GB\n"
    "目标：C:\\Users\\User\\Desktop\\大肥鱼归档\\2026-11\\<分类>\\\n"
    "跳过：24 个（文件夹：不动；快捷方式：不动）\n"
    "回复 /确认电脑 执行；/取消电脑 取消（5 分钟内有效）"
)


def test_speech_out_pc():
    res = speech_out.run(PC_TEXT, object(), channel="pc", cfg={"max_chars": 220})
    check("PC 通道不丢回执", bool(res.text) and not res.dropped, res.reason)
    check("PC 通道保留路径", "C:\\Users\\User\\Desktop" in res.text)
    check("PC 通道保留确认提示", "/确认电脑" in res.text and "/取消电脑" in res.text)


def test_onebot_pc():
    body = OneBotClient._prepared(PC_TEXT, "private", channel="pc")
    check("onebot PC 闸保留多行", "影响：10 个文件" in body and "跳过：24 个" in body)
    check("onebot PC 闸保留路径", "C:\\Users\\User\\Desktop" in body)
    check("onebot PC 闸保留确认提示", "/确认电脑" in body)

    # 同一段走 chat 闸时会被当施工腔/路径处理；这里只断言 PC 与 chat 不同，
    # 避免把具体文案（可能随规则变）写死。
    chat_body = OneBotClient._prepared(PC_TEXT, "private", channel="chat")
    check("PC 闸与 chat 闸确实分流", body != chat_body)


def test_command_detection():
    for text in ("/管家", "／管家 权限", "/整理桌面 预览", "/隔离 桌面/a.txt", "/确认电脑", "/确认",
                 "/截图", "/截屏", "/screenshot"):
        check(f"识别为 PC 命令：{text}", is_pc_command(text) is True)
    for text in ("/状态", "/帮助", "今天好累"):
        check(f"不算 PC 命令：{text}", is_pc_command(text) is False)


class SleepStub:
    owner_qq = 10001
    SLEEP_MENTION = BrainCareMixin.SLEEP_MENTION

    def __init__(self):
        self.store = SimpleNamespace(state={"sleep": {"active": True}})
        self.cfg = SimpleNamespace(get=lambda _k, d=None: d)
        self.sent: list[str] = []

    def _is_owner(self, uid):
        return int(uid) == self.owner_qq

    def _sleep_active(self, now=None):
        return True

    def _send(self, event, text, record=False, voice=False):
        self.sent.append(text)


class Ev:
    def __init__(self, text: str, is_private: bool = True, user_id: int = 10001):
        self.text = text
        self.is_private = is_private
        self.is_group = not is_private
        self.user_id = user_id
        self.group_id = None


class ShotDesktop:
    def screenshot(self):
        return {"ok": True, "message": "截好了", "path": "data/computer/shot.png"}


class ShotOneBot:
    def __init__(self):
        self.images = []

    def send_private_image(self, uid, path):
        self.images.append((int(uid), str(path)))
        return {"ok": True}


class BlackShotDesktop:
    def screenshot(self):
        return {"ok": False, "message": "截到的是黑屏（电脑可能锁屏或显示器休眠）。"}


class ShotBrain(BrainPcMixin):
    def __init__(self):
        self.pc_desktop = ShotDesktop()
        self.onebot = ShotOneBot()


def test_screenshot_really_sends_image():
    brain = ShotBrain()
    event = Ev("/电脑 截图")
    reply = brain._cmd_pc_desktop("截图", event)
    check("截图文字回执", "截好了" in reply, reply)
    check("截图真的发图", brain.onebot.images == [(10001, "data/computer/shot.png")],
          str(brain.onebot.images))
    # 没有 event 的纯命令层测试不硬塞图
    no_event = brain._cmd_pc_desktop("截图")
    check("无 event 不发图", "截好了" in no_event and len(brain.onebot.images) == 1)


def test_black_screenshot_not_sent():
    brain = ShotBrain()
    brain.pc_desktop = BlackShotDesktop()
    event = Ev("/电脑 截图")
    reply = brain._cmd_pc_desktop("截图", event)
    check("黑屏给可读提示", "黑屏" in reply, reply)
    check("黑屏不发黑图", brain.onebot.images == [], str(brain.onebot.images))


def test_sleep_explicit_command():
    stub = SleepStub()
    handled = BrainCareMixin._sleep_nag(stub, Ev("/管家"))
    check("睡眠中 /管家 不被 _sleep_nag 吞", handled is False, str(handled))
    check("睡眠中 /管家 没有触发睡眠回复", not stub.sent, str(stub.sent))


def main() -> int:
    test_speech_out_pc()
    test_onebot_pc()
    test_command_detection()
    test_screenshot_really_sends_image()
    test_black_screenshot_not_sent()
    test_sleep_explicit_command()
    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
