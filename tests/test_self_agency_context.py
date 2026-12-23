# -*- coding: utf-8 -*-
"""还在进行中的事：普通聊天里自然提起，事情解决后及时翻篇。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.self_agency import SelfAgency  # noqa: E402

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


def make_agency() -> SelfAgency:
    store = SimpleNamespace(state={}, save_state=lambda: None)
    return SelfAgency(store)


def main() -> int:
    now = datetime.now().replace(microsecond=0)

    agency = make_agency()
    agency.observe_owner("明天面试，好紧张", "先睡一觉吧", now)
    # v5（2026-12-09）起挂念统一存在 LifeAgency 意图板上，SelfAgency 只是适配器。
    check("紧张的事会记成挂念", bool(agency._social_items()))
    check("刚说完不立刻复读", agency.context(now=now + timedelta(minutes=10)) == "")
    later = agency.context(now=now + timedelta(hours=2))
    check("隔一段时间才在普通聊天里提起", "面试" in later)
    check("提示词明确别每次都问", "别每次都问" in later)

    check("面试通过能翻篇", agency.resolve_owner("面试通过了", now=now + timedelta(hours=2)) == 1)
    check("翻篇后不再挂着", not agency.context(now=now + timedelta(hours=2)))
    agency.observe_owner("面试通过了", "太好了", now + timedelta(hours=2))
    check("解决的话不会再新建挂念", not agency._social_items())

    agency = make_agency()
    agency.observe_owner("明天面试，好紧张", "先睡一觉吧", now)
    agency.observe_owner("明天还要早起", "记得定闹钟", now)
    agency.resolve_owner("面试通过了", now=now + timedelta(hours=2))
    check("具体解决只关对应那条", len(agency._social_items()) == 1)
    agency.resolve_owner("没事了", now=now + timedelta(hours=2))
    check("模糊的“没事了”只关最近一条", len(agency._social_items()) == 0)

    agency = make_agency()
    agency.observe_owner("明天面试，好紧张", "嗯", now)
    check("70 分钟内不再立刻追问", not agency.due(now + timedelta(minutes=70)))
    loop = agency.due(now + timedelta(hours=20))
    check("隔足够久才到点", bool(loop))
    if loop:
        agency.consume(loop, sent=False, now=now + timedelta(hours=20))
        loop = agency.due(now + timedelta(hours=22))
        if loop:
            agency.consume(loop, sent=False, now=now + timedelta(hours=22))
    check("没送达最多重试一次，不追着问", len(agency._social_items()) == 0 and not agency.due(now + timedelta(hours=23)))

    agency = make_agency()
    agency.observe_owner("明天面试，好紧张", "先睡一觉吧", now, uid=111)
    agency.observe_owner("明天要交作业", "别忘了", now, uid=222)
    only_a = agency.context(now=now + timedelta(hours=2), uid=111)
    only_b = agency.context(now=now + timedelta(hours=2), uid=222)
    check("A 的窗口只看到 A 的事", "面试" in only_a and "作业" not in only_a)
    check("B 的窗口只看到 B 的事", "作业" in only_b and "面试" not in only_b)
    agency.resolve_owner("面试通过了", now=now + timedelta(hours=2), uid=111)
    remaining = agency._social_items()
    check("A 翻篇不影响 B", len(remaining) == 1 and remaining[0]["uid"] == 222)

    agency = make_agency()
    for i in range(5):
        agency.observe_owner(f"明天第{i}件要交的事，有点烦", "嗯", now, uid=111)
        agency.observe_owner(f"后天第{i}个面试，有点紧张", "嗯", now, uid=222)
    mine = [x for x in agency._social_items() if x["uid"] == 111]
    theirs = [x for x in agency._social_items() if x["uid"] == 222]
    # v5 用“同一类事合并”替代旧的“每人硬上限 3 条”。
    check("同一类事只留一条，不堆重复挂念", len(mine) == 1 and len(theirs) == 1, f"{len(mine)}/{len(theirs)}")
    rows = agency.list_owner(uid=111, limit=3)
    check("主人能看到自己还挂着什么", len(rows) == 1 and "第0件" in str(rows))

    agency = make_agency()
    agency.observe_owner("明天要交作业", "嗯", now, uid=111)
    agency.observe_owner("后天面试好紧张", "嗯", now, uid=111)
    agency.observe_owner("下周要考四级", "嗯", now, uid=222)
    forgotten = agency.forget_owner(uid=111, key="1")
    check("能手动翻篇一条", forgotten == 1 and len(agency._social_items(uid=111)) == 1)
    cleared = agency.forget_owner(uid=111)
    check("能一次清空自己那栏", cleared == 1 and not agency._social_items(uid=111))
    check("清空 A 不影响 B", len(agency._social_items(uid=222)) == 1)

    src = Path(ROOT / "deepseek_qq" / "brain_reply.py").read_text(encoding="utf-8")
    check("普通聊天注入了还在进行中的事", "agency.context(" in src and "query=query" in src)
    check("群聊不注入主人私事", "if is_owner and not event.is_group" in src)
    check("观察时按人记账", "agency.observe_owner(query, reply, now, uid=int(event.user_id or 0))" in src)
    proactive_src = Path(ROOT / "deepseek_qq" / "mind_parts" / "proactive.py").read_text(encoding="utf-8")
    check("主动回访不拿别人的挂念", "agency.due(now, uid=int(self.owner_qq or 0))" in proactive_src)
    commands_src = Path(ROOT / "deepseek_qq" / "brain_commands.py").read_text(encoding="utf-8")
    check("主人能查看挂念", "if command in (\"挂念\", \"惦记\", \"记挂\", \"concerns\")" in commands_src)
    check("主人能手动翻篇", "self.agency.forget_owner(uid" in commands_src)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
