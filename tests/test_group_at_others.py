# -*- coding: utf-8 -*-
"""群聊「他在跟别人说话」的闸：阿明 2026-11-06 晚「我 @ 别人讲话，她也插一句进来」。

管三件事：
1. @ 了别人 / 引用别人的话 → 认为不是叫她（`addressed=False`），默认不接；
2. 主人自己的消息也一样——以前那道闸只挡群友（`brain_reply.py` 里的 `and not is_owner`）；
3. 主人对她的直接指令（去喷他…）不受影响；`bot.group_third_party.chance` 可以让她偶尔插一句。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import group_context  # noqa: E402
from deepseek_qq.onebot import MessageEvent  # noqa: E402

PASS = 0
FAIL = 0
FAILED: list[str] = []

SELF_ID = 100000000
OWNER = 100010001
OTHER = 111111111


def ok(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        FAILED.append(f"{name} {detail}".strip())
        print(f"  [FAIL] {name} {detail}")


def src(rel):
    # 2026-11-15：入口方法拆进 handlers/ 了，读源码要连拆出去的包一起看
    import _srchelper

    return _srchelper.combine(ROOT / rel)


def make_event(text, *, user_id=OWNER, at=(), reply_id="", message_id="m1", nickname="阿明"):
    segs = [{"type": "text", "data": {"text": text}}]
    for qq in at:
        segs.append({"type": "at", "data": {"qq": str(qq)}})
    return MessageEvent(
        user_id=user_id,
        text=text,
        message_id=message_id,
        nickname=nickname,
        group_id=900100008,
        self_id=SELF_ID,
        reply_id=reply_id,
        raw={"message": segs, "raw_message": text},
    )


def history(*rows):
    return list(rows)


def main():
    text = src("deepseek_qq/brain_handlers.py")

    # ---- 代码层：闸存在、位置对、默认不接 ----
    ok("闸方法存在", "def _group_talked_to_other" in text)
    ok("有记流水的辅助方法", "def _record_group_chat" in text)
    ok("闸在群分支里被调用", "to_others, other_name = self._group_talked_to_other(" in text)
    # 2026-11-06 之后：命中"在跟别人说话"不再掷 third_party 骰子，而是交给
    # group_turn 台阶制（旁听 → 轻搭腔 → 补一句 → 正式聊）决定要不要插一句。
    ok("命中就交给台阶制（默认旁听）", "_group_turn_allow(" in text and "group_turn.decide(" in text)
    ok("命中时关掉续聊", "event.mentioned = False" in text and "engaged_reply = False" in text)
    ok("主人直接指令有豁免", "GROUP_ORDER = re.compile(" in text and "去喷" in text)
    ok("命中也会记进流水", "_record_group_chat(event)" in text)
    ok("主人还算醒着", 'self.store.state["last_user_at"] = datetime.now()' in text)

    # ---- 行为层：group_context 真的能把"说给别人"认出来 ----
    hist = history(
        {"role": "user", "user_id": OTHER, "name": "小明", "text": "今天好热", "message_id": "a1"},
        {"role": "assistant", "user_id": SELF_ID, "name": "大肥鱼", "text": "热死鱼了", "message_id": "a2"},
    )
    ev_at_other = make_event("你那个作业交了没", at=[OTHER])
    refs = group_context.analyze(ev_at_other, hist, SELF_ID, OWNER)
    ok("@ 别人 → addressed=someone", refs.get("addressed") == "someone", str(refs.get("addressed")))
    ok("@ 别人 → 目标是他", int(refs.get("target_qq") or 0) == OTHER)

    ev_at_me = make_event("在吗", at=[SELF_ID])
    refs_me = group_context.analyze(ev_at_me, hist, SELF_ID, OWNER)
    ok("@ 她自己 → addressed=bot", refs_me.get("addressed") == "bot", str(refs_me.get("addressed")))

    ev_at_both = make_event("在吗", at=[SELF_ID, OTHER])
    refs_both = group_context.analyze(ev_at_both, hist, SELF_ID, OWNER)
    ok("同时 @ 她和别人 → 优先当作在叫她", refs_both.get("addressed") == "bot",
       str(refs_both.get("addressed")))

    ev_reply_other = make_event("这个我知道", reply_id="a1")
    refs_reply = group_context.analyze(ev_reply_other, hist, SELF_ID, OWNER)
    ok("引用别人的话 → someone", refs_reply.get("addressed") == "someone",
       str(refs_reply.get("addressed")))

    ev_plain = make_event("随便说一句")
    refs_plain = group_context.analyze(ev_plain, hist, SELF_ID, OWNER)
    ok("没指定对象 → 不算在跟别人说", refs_plain.get("addressed") != "someone",
       str(refs_plain.get("addressed")))

    # ---- 行为层：真的调那个方法 ----
    from deepseek_qq.brain_handlers import BrainHandlersMixin

    class _Store:
        def __init__(self, rows):
            self._rows = rows

        def group_history(self, gid, limit=20):
            return list(self._rows)

    class _Fake:
        owner_qq = OWNER

        def __init__(self, rows):
            self.store = _Store(rows)

    def to_others(ev):
        return BrainHandlersMixin._group_talked_to_other(_Fake(hist), ev, 900100008, SELF_ID, False)

    hit, who = to_others(make_event("作业交了没", at=[OTHER]))
    ok("@ 别人 → 认出是在跟别人说", hit is True, f"hit={hit}")
    ok("@ 别人 → 有对象名字", bool(who))

    ok("@ 她 → 不算跟别人说", to_others(make_event("在吗", at=[SELF_ID]))[0] is False)
    ok("点名别人 → 不误伤", to_others(make_event("小明今天没来啊"))[0] is False)
    ok("代词回指 → 不误伤", to_others(make_event("他怎么回事"))[0] is False)
    ok("引用别人的话 → 算", to_others(make_event("这个我知道", reply_id="a1"))[0] is True)
    ok("已经 @ 了她 → 一律不算", to_others(make_event("作业交了没", at=[OTHER]))[0] is True
       and BrainHandlersMixin._group_talked_to_other(_Fake(hist), make_event("在吗", at=[OTHER]), 900100008, SELF_ID, True)[0] is False)

    # ---- 配置层 ----
    import _adaptive_fixture
    cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
    third = cfg["bot"].get("group_third_party") or {}
    live = _adaptive_fixture.cfg("config.json")
    ok("配置项存在", third != {})
    ok("默认关闭（不插话）", third.get("enabled") is False)
    ok("概率交给自适应", third.get("chance") == "auto"
       and float(live.get("bot.group_third_party.chance")) > 0,
       str(third.get("chance")))
    ex = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    ok("示例文件也有", "group_third_party" in (ex["bot"] or {}))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    if FAILED:
        for name in FAILED:
            print("  -", name)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())