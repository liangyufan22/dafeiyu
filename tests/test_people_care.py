# -*- coding: utf-8 -*-
"""群友小档案主动关心（people_care）的守护测试。

钉住三件事：
1. 只挑"熟、但真的好久没在这个群说话"的人，owner 和生人都不算；
2. 额度与"同一个人多久内不重复念"说了算，不乱刷屏；
3. 发不出去就绝不记账（不能装着喊过了）。
"""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import people_care  # noqa: E402

NOW = datetime(2026, 10, 31, 20, 0, 0)

PASS = 0
FAIL = 0


def check(name, ok, extra=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat(timespec="seconds")


def profile(qq, *, name="张三", gid=111, days=20, count=9, owner=False, names=None):
    return {
        "qq": qq,
        "is_owner": owner,
        "names": names if names is not None else [name],
        "groups": {str(gid): {"name": name, "count": count, "last_seen": ago(days)}},
        "facts": [],
        "impression": "",
        "relation": "",
        "message_count": count,
        "last_seen": ago(days),
    }


def people_of(*items):
    return SimpleNamespace(people={str(p["qq"]): p for p in items})


print("[1] 挑人")
pool = people_of(
    profile(1001, name="老张", days=20, count=30),
    profile(1002, name="刚冒泡", days=2, count=30),
    profile(1003, name="生人", days=40, count=2),
    profile(1004, name="阿明", days=90, count=300, owner=True),
)
cands = people_care.candidates(pool, days=14, min_seen=3, now=NOW)
check("挑到好久没来的熟人", [c["qq"] for c in cands] == [1001], str(cands))
check("刚冒泡的不算", all(c["qq"] != 1002 for c in cands))
check("说话太少的不算", all(c["qq"] != 1003 for c in cands))
check("不念阿明", all(c["qq"] != 1004 for c in cands))
check("带群号", cands and cands[0]["group_id"] == 111)
check("带名字", cands and cands[0]["name"] == "老张")
check("带安静天数", cands and cands[0]["quiet_days"] >= 14)

print("[2] 相邻排序与最活跃的群")
two = {
    "qq": 2001,
    "names": ["阿明"],
    "groups": {
        "111": {"name": "阿明", "count": 3, "last_seen": ago(30)},
        "222": {"name": "小明明", "count": 40, "last_seen": ago(15)},
    },
    "message_count": 43,
    "last_seen": ago(15),
}
c = people_care.candidates(SimpleNamespace(people={"2001": two}), days=14, min_seen=3, now=NOW)
check("取话最多的那个群", c and c[0]["group_id"] == 222, str(c))
check("用那个群的最后发言算天数", c and 14 <= c[0]["quiet_days"] < 16, str(c))
check("名字优先用群名片", c and c[0]["name"] == "小明明", str(c))

older = people_of(profile(3001, name="很久了", days=41), profile(3002, name="比较久", days=20))
c = people_care.candidates(older, days=14, min_seen=3, now=NOW)
check("越久没来的排前面", [x["qq"] for x in c] == [3001, 3002], str(c))
check("limit 生效", len(people_care.candidates(older, days=14, min_seen=3, now=NOW, limit=1)) == 1)
check("skip 生效", not people_care.candidates(older, days=14, min_seen=3, now=NOW, skip=[3001, 3002]))

print("[3] 名字脏数据")
weird = {
    "qq": 4001,
    "names": ["1234567", "@阿花", ""],
    "groups": {"111": {"name": "", "count": 5, "last_seen": ago(20)}},
    "message_count": 5,
}
c = people_care.candidates(SimpleNamespace(people={"4001": weird}), days=14, min_seen=3, now=NOW)
check("群名片空就用记得的名字且去掉 @", c and c[0]["name"] == "阿花", str(c))
noname = {
    "qq": 4002,
    "names": [],
    "groups": {"111": {"name": "", "count": 5, "last_seen": ago(20)}},
    "message_count": 5,
}
check(
    "一个名字都没有就不念",
    not people_care.candidates(SimpleNamespace(people={"4002": noname}), days=14, min_seen=3, now=NOW),
)
check("people 传空也不炸", people_care.candidates(SimpleNamespace(people={}), now=NOW) == [])
check("people 是 dict 也认", people_care.candidates({"4001": weird}, days=14, min_seen=3, now=NOW)[0]["qq"] == 4001)

print("[4] 额度")
tmp = Path(tempfile.mkdtemp(prefix="care_"))
care = people_care.PeopleCare(pool, {"enabled": True, "per_day": 1, "gap_hours": 20}, tmp)
ok, why = care.rooms(NOW)
check("第一次可以去念", ok, why)

care.state["day"] = NOW.strftime("%Y-%m-%d")
care.state["count"] = 1
ok, why = care.rooms(NOW)
check("一天一次用完就不念", not ok and "今天" in why, why)

care2 = people_care.PeopleCare(pool, {"enabled": True, "per_day": 3, "gap_hours": 20}, tmp)
care2.state.update({"day": NOW.strftime("%Y-%m-%d"), "count": 1, "last_at": (NOW - timedelta(hours=2)).isoformat()})
ok, why = care2.rooms(NOW)
check("间隔太近不念", not ok and ("太近" in why or "近" in why), why)

care2.state["last_at"] = (NOW - timedelta(hours=30)).isoformat()
ok, _ = care2.rooms(NOW)
check("隔够了就可以", ok)

care3 = people_care.PeopleCare(pool, {"enabled": False}, tmp)
ok, why = care3.rooms(NOW)
check("关掉就不念", not ok and "关着" in why, why)

care4 = people_care.PeopleCare(pool, {"per_day": 0}, tmp)
ok, _ = care4.rooms(NOW)
check("一天 0 次等于不念", not ok)
check("默认值齐", set(people_care.DEFAULTS) <= set(people_care.PeopleCare(pool, None, tmp).conf()))
check("配置可以传 callable", people_care.PeopleCare(pool, lambda: {"per_day": 2}, tmp).conf()["per_day"] == 2)
check(
    "配置坏了不炸",
    people_care.PeopleCare(pool, lambda: 1 / 0, tmp).conf()["per_day"] == people_care.DEFAULTS["per_day"],
)

print("[5] 念的是人话")
care = people_care.PeopleCare(pool, {"enabled": True}, tmp)
cand = care.pick(NOW)
check("挑到了", cand is not None and cand["qq"] == 1001, str(cand))
line = care.line(cand, NOW)
check("带名字", "老张" in line, line)
check("没有占位符", "{name}" not in line and "{" not in line, line)
check("不长", len(line) <= 40, line)
check("同一人同一天同一句", line == care.line(cand, NOW))
mention_line = care.line(cand, NOW, mention=True)
check("at 版把名字抹掉了", "老张" not in mention_line and "{name}" not in mention_line, mention_line)
check("at 版还是一句人话", len(mention_line) >= 8 and "？" not in mention_line, mention_line)

print("[6] 真去喊人")
sent = []


def good_send(gid, text):
    sent.append((gid, text))
    return True


res = care.run(good_send, NOW)
check("发出去了", res.get("ok") is True, str(res))
check("发在老张那个群", sent and sent[0][0] == 111, str(sent))
check("发的是那句话", sent and "老张" in sent[0][1], str(sent))
check("记了次数", care.state["count"] == 1, str(care.state))
check("记了最后时间", bool(care.state["last_at"]))
check("记了这个人的账", str(1001) in care.state["sent"])
check("两参数回调保持老行为（带名字、不 @）",
      res.get("mentioned") is False and "老张" in sent[0][1], str(res))


at_sent = []


def at_send(gid, text, qq):
    at_sent.append((gid, text, qq))
    return True


care_at = people_care.PeopleCare(pool, {"enabled": True}, Path(tempfile.mkdtemp(prefix="careat_")))
res_at = care_at.run(at_send, NOW)
check("三参数回调走 @ 路径", res_at.get("mentioned") is True, str(res_at))
check("@ 回调拿到目标 QQ", at_sent and at_sent[0][2] == 1001, str(at_sent))
check("@ 回调的文本不带名字", at_sent and "老张" not in at_sent[0][1], str(at_sent))
check("账本里仍留带名字的话", "老张" in res_at.get("text", ""), str(res_at))
res2 = care.run(good_send, NOW)
check("同一天不重复念", res2.get("ok") is False and "今天" in res2.get("skipped", ""), str(res2))
check("没有多发一条", len(sent) == 1, str(sent))
check("stats 有数", care.stats(NOW)["count_today"] == 1, str(care.stats(NOW)))

print("[7] 发不出去不许记账")
care5 = people_care.PeopleCare(pool, {"enabled": True}, Path(tempfile.mkdtemp(prefix="care5_")))
r = care5.run(lambda gid, text: False, NOW)
check("发失败返回 False", r.get("ok") is False and "没发出去" in r.get("error", ""), str(r))
check("失败不记账", care5.state["count"] == 0, str(care5.state))
check("失败不记人", care5.state["sent"] == {}, str(care5.state))


def boom(gid, text):
    raise RuntimeError("网络挂了")


r = care5.run(boom, NOW)
check("接口抛异常不崩", r.get("ok") is False and "网络挂了" in str(r.get("error")), str(r))
check("异常也不记账", care5.state["count"] == 0)

print("[8] 同一个人不反复念")
care6 = people_care.PeopleCare(pool, {"enabled": True, "per_day": 5, "gap_hours": 0, "same_person_days": 30}, Path(tempfile.mkdtemp(prefix="care6_")))
care6.state["sent"] = {"1001": ago(5)}
check("五天内念过的人跳过", care6.pick(NOW) is None, str(care6.pick(NOW)))
care6.state["sent"] = {"1001": ago(40)}
check("过了 30 天又能念", (care6.pick(NOW) or {}).get("qq") == 1001)

print("[9] 账本重载")
book = Path(tempfile.mkdtemp(prefix="care7_"))
a = people_care.PeopleCare(pool, {"enabled": True}, book)
a.run(good_send, NOW)
b = people_care.PeopleCare(pool, {"enabled": True}, book)
check("重载后次数还在", b.state["count"] == 1, str(b.state))
check("重载后人也还在", str(1001) in b.state["sent"], str(b.state))

print("[10] tick：闸与真发")
import deepseek_qq.brain_ticks as bt  # noqa: E402


class StubStore:
    def __init__(self):
        self.people = pool
        self.state = {}
        self.appended = []

    def append_group(self, group_id, role, text, **kw):
        self.appended.append((group_id, role, text, kw))


class StubOneBot:
    def __init__(self, boom=False, boom_msg="发不出去"):
        self.calls = []
        self.boom = boom
        self.boom_msg = boom_msg
        self.attempts = 0

    def send_group(self, gid, text):
        self.attempts += 1
        if self.boom:
            from deepseek_qq.onebot import OneBotError

            raise OneBotError(self.boom_msg)
        self.calls.append((gid, text))
        return [{"message_id": "1"}]

    def send_group_reply(self, gid, qq, text):
        """带 @ 的发送：额外记下目标 QQ，供断言用。"""
        self.attempts += 1
        if self.boom:
            from deepseek_qq.onebot import OneBotError

            raise OneBotError(self.boom_msg)
        self.calls.append((gid, text, qq))
        return [{"message_id": "2"}]


class StubOutbound:
    def __init__(self, ok=True, why="她在睡"):
        self.ok = ok
        self.why = why

    def check(self, now=None, kind=""):
        return (self.ok, "" if self.ok else self.why)


def make_brain(**kw):
    store = StubStore()
    brain = SimpleNamespace(
        cfg=SimpleNamespace(
            data_dir=Path(tempfile.mkdtemp(prefix="caretick_")),
            get=lambda key, default=None: (
                kw.get("care_cfg", {"enabled": True, "per_day": 1})
                if key == "bot.people_care"
                else default
            ),
        ),
        store=store,
        onebot=kw.get("onebot") or StubOneBot(),
        outbound=kw.get("outbound") or StubOutbound(),
        persona={"name": "大肥鱼"},
        group_rate=[],
        _save_state=lambda: None,
    )

    def rate_ok(gid, now):
        return not kw.get("rate_blocked")

    def rate_note(gid, now):
        brain.group_rate.append(gid)

    brain._group_rate_allowed = rate_ok
    brain._note_group_rate = rate_note
    brain._group_left = lambda gid: str(gid) in (store.state.get("left_groups") or {})
    brain._note_group_left = lambda gid, reason="": store.state.setdefault("left_groups", {}).update(
        {str(gid): {"reason": reason}}
    )
    brain.people_care_tick = bt.BrainTicksMixin.people_care_tick.__get__(brain)
    return brain


brain = make_brain()
out = brain.people_care_tick(NOW)
check("tick 真发了群消息", out.get("ok") is True and len(brain.onebot.calls) == 1, str(out))
check("tick 发在对的群", brain.onebot.calls and brain.onebot.calls[0][0] == 111, str(brain.onebot.calls))
check("tick 走 @ 发送并带上对方 QQ",
      len(brain.onebot.calls[0]) == 3 and brain.onebot.calls[0][2] == 1001,
      str(brain.onebot.calls))
check("话术里不再重复写名字（@ 自己会显示）",
      "张三" not in brain.onebot.calls[0][1], str(brain.onebot.calls))
check("账本里仍留着带名字的话", out.get("text") and "老张" in out["text"], str(out))
check("tick 记了群历史", brain.store.appended and brain.store.appended[0][1] == "assistant", str(brain.store.appended))
check("tick 记了群频次", brain.group_rate == [111], str(brain.group_rate))
check("tick 落了账本", brain._people_care.state["count"] == 1, str(brain._people_care.state))
out = brain.people_care_tick(NOW + timedelta(hours=1))
check("tick 一天只喊一次", "今天" in out.get("skipped", "") and len(brain.onebot.calls) == 1, str(out))

brain_sleep = make_brain(outbound=StubOutbound(ok=False, why="她睡着了"))
out = brain_sleep.people_care_tick(NOW)
check("她睡着就不去喊人", out.get("ok") is True and out.get("skipped") == "她睡着了", str(out))
check("睡着时一条也没发", brain_sleep.onebot.calls == [], str(brain_sleep.onebot.calls))

brain_off = make_brain(care_cfg={"enabled": False})
out = brain_off.people_care_tick(NOW)
check("关掉就跳过", out.get("skipped") == "关心群友是关着的", str(out))
check("关掉不发", brain_off.onebot.calls == [])

brain_rate = make_brain(rate_blocked=True)
out = brain_rate.people_care_tick(NOW)
check("群频次满了就不念", out.get("ok") is False, str(out))
check("频次满了不发", brain_rate.onebot.calls == [], str(brain_rate.onebot.calls))
check("频次满了不记账", brain_rate._people_care.state["count"] == 0, str(brain_rate._people_care.state))

brain_err = make_brain(onebot=StubOneBot(boom=True))
out = brain_err.people_care_tick(NOW)
check("发不出去返回失败", out.get("ok") is False, str(out))
check("发不出去不记账", brain_err._people_care.state["count"] == 0, str(brain_err._people_care.state))

brain_kicked = make_brain(onebot=StubOneBot(boom=True, boom_msg='发送失败 EventRet: {"result": 110}'))
out = brain_kicked.people_care_tick(NOW)
check("被移出群会记下来", str(111) in (brain_kicked.store.state.get("left_groups") or {}), str(brain_kicked.store.state))
out2 = brain_kicked.people_care_tick(NOW + timedelta(hours=1))
check("移出后不再往这个群撞墙", brain_kicked.onebot.attempts == 1, str(brain_kicked.onebot.attempts))
check("移出后这轮不记账", brain_kicked._people_care.state["count"] == 0, str(brain_kicked._people_care.state))
check("移出后下一次跳过", out2.get("ok") is False, str(out2))

print(f"\nPASS {PASS} / FAIL {FAIL}")
sys.exit(1 if FAIL else 0)