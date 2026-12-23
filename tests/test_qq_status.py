# -*- coding: utf-8 -*-
"""qq_status 单元测试：不联网。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import qq_status  # noqa: E402
from deepseek_qq.onebot import OneBotClient  # noqa: E402


class FakeOneBot:
    def __init__(self, nickname="大肥鱼", retcode=0):
        self.calls = []
        self.nickname = nickname
        self.retcode = retcode

    def call(self, action, params=None, timeout=None):
        self.calls.append((action, dict(params or {})))
        if action == "get_login_info":
            return {"retcode": 0, "data": {"nickname": self.nickname}}
        if self.retcode:
            return {"retcode": self.retcode, "message": "接口炸了"}
        return {"retcode": 0, "data": None}

    set_online_status = OneBotClient.set_online_status
    set_diy_online_status = OneBotClient.set_diy_online_status
    set_profile = OneBotClient.set_profile
    get_current_nickname = OneBotClient.get_current_nickname


def last(bot):
    assert bot.calls, "一个接口都没调"
    return bot.calls[-1]


def check(bot, action, **expect):
    act, params = last(bot)
    assert act == action, (act, action)
    for k, v in expect.items():
        assert params.get(k) == v, (k, params)


def test_map():
    r = qq_status.resolve_status
    assert (r("忙碌"), r("忙"), r("在线")) == (50, 50, 10)
    assert (r("请勿打扰"), r("听歌中"), r("睡觉")) == (70, 80, 90)
    assert (r("隐身"), r(50), r("50")) == (40, 50, 50)
    assert r("乱七八糟的") == qq_status.DEFAULT_STATUS
    assert r(None) == qq_status.DEFAULT_STATUS
    assert r(True) == qq_status.DEFAULT_STATUS


def test_payloads():
    bot = FakeOneBot()
    qq_status.apply_online(bot, "忙碌")
    check(bot, "set_online_status", status=50)

    bot = FakeOneBot()
    qq_status.apply_diy(bot, "太阳挺好")
    check(bot, "set_diy_online_status", wording="太阳挺好", face_id=0)

    bot = FakeOneBot(nickname="老鱼")
    qq_status.handle_command(bot, "名片 大肥鱼不肥")
    check(bot, "set_qq_profile", nickname="大肥鱼不肥")

    # 只改签名：自动带当前昵称
    bot = FakeOneBot(nickname="老鱼")
    qq_status.handle_command(bot, "签名 慢慢来")
    assert bot.calls[0][0] == "get_login_info", bot.calls
    check(bot, "set_qq_profile", nickname="老鱼", personal_note="慢慢来")


def test_fallback():
    bot = FakeOneBot()
    msg = qq_status.apply_online(bot, "不认识的状态")
    check(bot, "set_online_status", status=qq_status.DEFAULT_STATUS)
    assert "在线" in msg, msg

    bot = FakeOneBot(retcode=1400)
    msg = qq_status.apply_online(bot, "忙碌")
    assert "没改成" in msg and "接口炸了" in msg, msg

    bot = FakeOneBot()
    msg = qq_status.handle_command(bot, "")
    assert not bot.calls and "自定义" in msg, (bot.calls, msg)


def test_natural():
    bot = FakeOneBot()
    out = qq_status.handle_natural(bot, "换个状态 忙碌")
    check(bot, "set_online_status", status=50)
    assert out and "忙碌" in out, out

    bot = FakeOneBot()
    assert qq_status.handle_natural(bot, "今天天气不错") is None
    assert not bot.calls


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("PASS", name)
    print("OK")
