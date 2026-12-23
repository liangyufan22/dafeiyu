# -*- coding: utf-8 -*-
"""话轮逻辑回归：对方把话头交回来时，不能把角色反转成听众。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import continuity  # noqa: E402
from deepseek_qq import talk_material  # noqa: E402
from deepseek_qq.talk_material import Material  # noqa: E402
from deepseek_qq.dialogue_planner import local_plan  # noqa: E402
from deepseek_qq.outbound import Outbound  # noqa: E402
from deepseek_qq.human_brain import HumanBrain  # noqa: E402
from _adaptive_fixture import cfg as _adaptive_cfg  # noqa: E402

_adaptive_cfg()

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


def main() -> int:
    # 主机 20:18 主动问「有空听我扯两句不？」，对方 20:19 只回「你说」。
    history = [
        {"role": "user", "text": "那你啥时候能上号打"},
        {"role": "assistant", "text": "鱼又没身体，上号只能坐你旁边喊加油，啥时候都行"},
        {"role": "assistant", "text": "你今儿忙完那摊事没，有空听我扯两句不？", "proactive": True},
    ]
    plan = local_plan("你说", history)
    check("识别为把话头交回来", continuity.is_ack("你说"))
    check("话题接住她自己的主动问句", "你今儿忙完" in str(plan.get("topic")), str(plan))
    check("目标不是当听众", "接住你自己上一句" in str(plan.get("reply_goal")), str(plan))
    check("不跳回更早的上号话题", "上号打" not in str(plan.get("avoid")) + str(plan.get("topic")), str(plan))

    store = SimpleNamespace(state={}, save_state=lambda: None)
    brain = HumanBrain(store)
    event = SimpleNamespace(text="你说", is_group=False, mentioned=False, nickname="MX", user_id=1)
    state = brain.perceive(event, history, {}, mode="owner", is_owner=True)
    check("人脑总控不再判成‘接住当前这句话’",
          "顺着你刚才主动抛出的话往下讲" in str(state.get("working_memory", {}).get("goal")),
          str(state.get("working_memory")))
    check("工作记忆记住她自己的问句",
          "你今儿忙完" in str(state.get("working_memory", {}).get("topics")),
          str(state.get("working_memory")))
    check("给模型的自我检查也改成顺着自己讲",
          "顺着自己刚才" in str(state.get("metacognition", {}).get("self_check")),
          str(state.get("metacognition")))

    # 交接卡是旧的，但机器人 1 分钟前刚主动说过话：不能注入“接着上次”。
    now = datetime(2026, 11, 28, 20, 19, 2)
    store = SimpleNamespace(state={})
    continuity.remember(
        store, 123, history[:2], "那你啥时候能上号打",
        "鱼又没身体，上号只能坐你旁边喊加油，啥时候都行",
        now - timedelta(minutes=40), name="阿明", call="爸爸",
    )
    fresh_note = continuity.opening_note(
        store, 123, now, history=[
            {"role": "assistant", "text": "你今儿忙完那摊事没，有空听我扯两句不？",
             "ts": (now - timedelta(minutes=1)).isoformat(timespec="seconds")},
        ],
    )
    check("对话没断就不注入旧交接卡", fresh_note == "", fresh_note)
    old_note = continuity.opening_note(store, 123, now + timedelta(hours=2), history=[])
    check("真的隔了很久仍能接上次", "上号打" in old_note, old_note)

    # 主动开口时把“真正想讲的那一件”存成锚点；对方回“你说”时只讲这一件。
    mat_state: dict = {}
    now = datetime(2026, 11, 28, 20, 18, 52)
    card = Material(
        "diary:2026-11-28",
        "diary",
        "我在2026-11-28的日记里写了：今天阿明问我科二准备得怎么样，我说还没底",
        topics=("科二", "准备"),
    )
    talk_material.note_sent(mat_state, "你今儿忙完那摊事没，有空听我扯两句不？", [card], now)
    pending = talk_material.pending(mat_state, now + timedelta(seconds=10))
    check("主动开口会存下真正想讲的素材", "科二准备" in str(pending), str(pending))
    talk_material.note_owner_reply(mat_state, now + timedelta(seconds=10), keep=True)
    pending = talk_material.pending(mat_state, now + timedelta(seconds=10))
    check("对方把话头交回来时锚点不丢", bool(pending), str(pending))
    plan = local_plan("你说", history, pending=pending)
    check("规划器优先接住待讲素材", "科二准备" in str(plan.get("topic")), str(plan))
    check("待讲轮只讲一件", "只讲这一件" in str(plan.get("reply_goal")), str(plan))
    check("待讲轮明确不许改讲最近说说", "最近说说" in str(plan.get("avoid")), str(plan))
    note = continuity.pending_note(pending, now + timedelta(seconds=10))
    check("提示词明确这是她刚才主动开的口", "你刚才主动开的口" in note, note)
    check("提示词明确只讲一件", "只讲这一件" in note, note)
    brain_pending = brain.perceive(
        event, history, {}, mode="owner", is_owner=True, pending=pending
    )
    check("人脑工作记忆优先记待讲素材，而不是开场白",
          "科二准备" in str(brain_pending.get("working_memory", {}).get("topics")),
          str(brain_pending.get("working_memory")))
    talk_material.note_owner_reply(mat_state, now + timedelta(minutes=2), keep=False)
    check("讲完正常回复后清掉锚点", not talk_material.pending(mat_state, now + timedelta(minutes=2)))

    check("问空间/说说才允许注入空间素材", continuity.qzone_relevant("你最近空间发什么"))
    check("普通聊天不硬塞空间素材", not continuity.qzone_relevant("今天好累"))
    check("“你看见没”不算问空间", not continuity.qzone_relevant("你看见我消息没"))
    lead_stack = [
        {"at": (now - timedelta(minutes=2)).isoformat(), "text": "刚才想跟你说的：刚才想跟你说的：今天好累"},
        {"at": (now - timedelta(minutes=1)).isoformat(), "text": "刚才想跟你说的：今天好累"},
    ]
    check("补发消息不会把前缀叠三遍", Outbound.compose(lead_stack, now) == "今天好累")

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
