"""2026-12-08：群里“喊你主人”不能 @ 传话人；2026-12-17：只是聊到“你爹”也不能乱 @ 主人。

事故一：群友说“那你喊喊你主人，看你主人答应不”，她回“爸爸”，
结果 @ 落在传话人头上；对方回“我又不是你主人”。
事故二（12-17）：阿诺 @ 她问“你爹给你多少生活费”，她回“这个不方便说哦”，
结果 @ 到了阿明头上——旧规则只看入站关键词“你爹/你爸”，不看这轮回复在跟谁说话。
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.onebot import MessageEvent, OneBotClient  # noqa: E402
import deepseek_qq.brain  # noqa: F401,E402  # 先走正常装配顺序，避免 deliver 循环导入
from deepseek_qq.reply.deliver import ReplyDeliver  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  OK   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {detail}")


class FakeOneBot:
    def __init__(self, members: set[int] | None = None, boom: bool = False) -> None:
        self.members = set(members or [])
        self.boom = boom

    def get_group_member_info(self, group_id: int, user_id: int):
        if self.boom:
            raise RuntimeError("napcat timeout")
        return {"user_id": user_id, "group_id": group_id} if user_id in self.members else {}


def make_deliver(owner: int, members: set[int] | None = None, boom: bool = False):
    obj = ReplyDeliver()
    obj.owner_qq = owner
    obj.onebot = FakeOneBot(members, boom)
    return obj


def event(uid: int, text: str) -> MessageEvent:
    return MessageEvent(user_id=uid, text=text, group_id=900100010, self_id=100000000, mentioned=True)


print("[1] 回复 @ 谁")
OWNER = 100010001
TALKER = 900100012
NUO = 900100013
ASK_CALL = "那你喊喊你主人，看你主人答应不"
d = make_deliver(OWNER, {OWNER, TALKER, NUO})
check("普通群聊仍 @ 当前说话人", d._group_reply_at(event(TALKER, "今天好冷"), "嗯") == TALKER)
check("‘喊你主人’+ 她真喊了 → @ 主人",
      d._group_reply_at(event(TALKER, ASK_CALL), "爸爸") == OWNER)
check("‘喊你主人’但她没喊（回的是别的话）→ 仍 @ 说话人",
      d._group_reply_at(event(TALKER, ASK_CALL), "他在忙，等会儿再说") == TALKER)
# 2026-12-17 事故：阿诺 @ 大肥鱼「你爹给你多少生活费」，她回「这个不方便说哦」，
# 旧规则看到“你爹”就把 @ 改成主人，群里显示成 @25-软件工程-MX。
check("只是问到/聊到她爹 → @ 当前说话人（12-17 阿诺事故）",
      d._group_reply_at(event(NUO, "你爹给你多少生活费"), "这个不方便说哦") == NUO)
check("只是问到爸爸 → @ 当前说话人",
      d._group_reply_at(event(TALKER, "你爸爸在不在"), "在呀") == TALKER)
check("主人自己说话仍 @ 主人自己",
      d._group_reply_at(event(OWNER, "你主人来了"), "来啦") == OWNER)

d2 = make_deliver(OWNER, {TALKER})
check("主人不在本群就不 @ 人",
      d2._group_reply_at(event(TALKER, ASK_CALL), "爸爸") == 0)
d3 = make_deliver(OWNER, {OWNER, TALKER}, boom=True)
check("查成员失败也不 @ 传话人",
      d3._group_reply_at(event(TALKER, ASK_CALL), "爸爸") == 0)
check("没提主人就不查成员（boom 也不影响）",
      d3._group_reply_at(event(TALKER, "今天好冷"), "嗯") == TALKER)

print("[2] OneBot 消息段")
sent: list[dict] = []


def make_client() -> OneBotClient:
    c = OneBotClient()
    c._prepared = lambda text, *a, **k: text  # type: ignore[assignment]
    c._call_retry = lambda action, params=None, retries=2: (  # type: ignore[assignment]
        sent.append({"action": action, "params": params}),
        {"message_id": len(sent)},
    )[1]
    return c


c = make_client()
c.send_group_reply(1, TALKER, "爸爸", at_qq=OWNER)
segs = sent[-1]["params"]["message"]
check("指定 at_qq 时 @ 主人", segs[0]["type"] == "at" and segs[0]["data"]["qq"] == str(OWNER), str(segs))

sent.clear()
c.send_group_reply(1, TALKER, "爸爸", at_qq=0)
segs = sent[-1]["params"]["message"]
check("at_qq=0 时一个 at 都不带", all(s.get("type") != "at" for s in segs), str(segs))
check("不 @ 时文本不丢", any(s.get("type") == "text" and "爸爸" in s["data"]["text"] for s in segs), str(segs))

sent.clear()
c.send_group_reply(1, TALKER, "普通回复")
segs = sent[-1]["params"]["message"]
check("不传 at_qq 维持老行为", segs[0]["type"] == "at" and segs[0]["data"]["qq"] == str(TALKER), str(segs))

print(f"\nPASS {PASS} / FAIL {FAIL}")
if FAIL:
    raise SystemExit(1)
