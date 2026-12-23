# -*- coding: utf-8 -*-
"""Offer + TurnFrame 回归：话轮只能有一套状态、一套判定。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import continuity, turn_frame  # noqa: E402
from deepseek_qq.dialogue_planner import local_plan  # noqa: E402
from deepseek_qq.human_brain import HumanBrain  # noqa: E402
from deepseek_qq.persona import build_system_prompt, load_persona  # noqa: E402

PASS = 0
FAIL = 0
NOW = datetime(2026, 11, 28, 20, 18, 52)


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {extra}")


def main() -> int:
    store = SimpleNamespace(state={}, save_state=lambda: None)
    continuity.note_proactive(
        store,
        100010001,
        "你今儿忙完那摊事没，有空听我扯两句不？",
        "今天科二练车又压线了",
        now=NOW,
        name="阿明",
        materials=[{
            "anchor": "game:2048:2026-11-28",
            "kind": "game",
            "text": "今天科二练车又压线了",
            "topics": ["科二"],
        }],
    )
    offer = continuity.active_offer(store, 100010001, NOW + timedelta(seconds=10))
    check("主动开口会生成 offer", bool(offer), str(offer))
    check("offer 里是真正要讲的事", "科二" in str(offer.get("material")), str(offer))
    check("offer 带上了素材锚点", "game:2048" in str(offer.get("materials")), str(offer))

    history = [
        {"role": "user", "text": "那你啥时候能上号打"},
        {"role": "assistant", "text": "鱼又没身体，上号只能坐你旁边喊加油，啥时候都行"},
        {"role": "assistant", "text": "你今儿忙完那摊事没，有空听我扯两句不？", "proactive": True},
    ]
    frame = turn_frame.resolve("你说", history, offer, is_owner=True)
    check("「你说」+ offer = answer_offer", frame.get("mode") == "answer_offer", str(frame))
    check("answer_offer 只允许讲一件", frame.get("max_topics") == 1, str(frame))
    check("answer_offer 不允许回复后补第二条",
          frame.get("allow_memory_interject") is False, str(frame))
    check("answer_offer 不允许背景素材", frame.get("allow_background") is False, str(frame))

    no_offer = turn_frame.resolve("你说", history, {}, is_owner=True)
    check("没有 offer 但上一句是主动开口 = self_continue",
          no_offer.get("mode") == "self_continue", str(no_offer))

    # 旧 bug 的根因之一：pending 绑在「history 最后一条必须是 assistant」上。
    # 现在 offer 是权威状态，历史最后一条是 user 也能接。
    last_user_history = history + [{"role": "user", "text": "先别睡，我问你个事"}]
    offer_wins = turn_frame.resolve("你说", last_user_history, offer, is_owner=True)
    check("offer 存在时不再被 history 最后一条 user 截断",
          offer_wins.get("mode") == "answer_offer", str(offer_wins))
    no_context = turn_frame.resolve("你说", last_user_history, {}, is_owner=True)
    check("没有 offer 且最后一条是 user = ack_only",
          no_context.get("mode") == "ack_only", str(no_context))

    normal = turn_frame.resolve("今天好累", history, {}, is_owner=True)
    check("正常新话 = reply", normal.get("mode") == "reply", str(normal))
    check("正常新话允许补一句", normal.get("allow_memory_interject") is True, str(normal))

    old = continuity.active_offer(store, 100010001, NOW + timedelta(hours=4))
    check("超过 3 小时的 offer 自动失效", not old, str(old))

    continuity.clear_offer(store, 100010001, reason="owner moved on", now=NOW + timedelta(seconds=10))
    closed = continuity.active_offer(store, 100010001, NOW + timedelta(seconds=10))
    check("clear_offer 后旧 offer 不能再复活", not closed, str(closed))

    plan = local_plan(
        "你说", history, pending=offer,
        frame=turn_frame.resolve("你说", history, offer, is_owner=True),
    )
    check("planner 只读 frame 的 offer 话题", "科二" in str(plan.get("topic")), str(plan))
    check("planner 的 source 与 frame 一致", plan.get("source") == "pending_talk", str(plan))
    check("planner 不再要求 history 最后一条是 assistant",
          plan.get("mode") == "answer_offer", str(plan))

    brain_store = SimpleNamespace(state={}, save_state=lambda: None)
    brain = HumanBrain(brain_store)
    event = SimpleNamespace(text="你说", is_group=False, mentioned=False, nickname="MX", user_id=1)
    brain_state = brain.perceive(
        event, history, {}, mode="owner", is_owner=True, pending=offer,
        frame=turn_frame.resolve("你说", history, offer, is_owner=True),
    )
    check("人脑与 planner 读同一个 frame",
          "顺着你刚才主动抛出的话往下讲" in str(brain_state.get("working_memory", {}).get("goal")),
          str(brain_state.get("working_memory")))

    persona = load_persona((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json"))
    state = {
        "owner_name": "阿明", "owner_qq": 100010001,
        "recent_moments": ["旧说说：今天在教室趴屏幕等鼠标动"],
    }
    denied = build_system_prompt(
        persona, state, None, NOW, query="今天好累", allow_recent_moments=False
    )
    check("frame 不允许时，最近说说进不了提示词", "旧说说" not in denied, denied[-200:])
    allowed = build_system_prompt(
        persona, state, None, NOW, query="你最近空间发什么", allow_recent_moments=True
    )
    check("frame 允许时，最近说说才进提示词", "旧说说" in allowed, allowed[-200:])

    root = ROOT / "deepseek_qq"
    brain_src = (root / "brain_reply.py").read_text(encoding="utf-8")
    deliver_src = (root / "reply" / "deliver.py").read_text(encoding="utf-8")
    context_src = (root / "reply" / "context.py").read_text(encoding="utf-8")
    check("主回复不再从 talk_material.pending 取话轮状态",
          "talk_material.pending(" not in brain_src, "still reading talk_material.pending")
    check("主回复读 continuity.active_offer",
          "continuity.active_offer(" in brain_src, "missing active_offer")
    check("投递层按 frame 决定是否补第二条",
          "allow_memory_interject" in deliver_src, "deliver missing gate")
    check("补话层不再自己判 is_ack",
          "is_ack(query)" not in context_src, "context still re-judges ack")

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
