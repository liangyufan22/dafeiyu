# -*- coding: utf-8 -*-
"""这一轮到底在接谁的话：唯一的话轮判定入口。

以前这件事被拆在四个地方各自猜：
- `continuity.is_ack()` 判“你说/继续”；
- `dialogue_planner.local_plan()` 从 history 最后一条 user 消息取话题；
- `human_brain.perceive()` 再判一次“是不是把话头交回来”；
- `reply/deliver.py` 回复完后另起一条“突然想起”的补话。

四处各判一次，就会出现“规划器知道该她讲、人脑却判成她在听、补话又翻旧账”
这种自相矛盾。这个模块把判定收成一份 `TurnFrame`，所有消费方只读同一个结果。

它只做判定，不写状态、不调模型。
"""

from __future__ import annotations

from typing import Any

from . import continuity


def _last_assistant(history: list[dict[str, Any]] | None) -> str:
    for row in reversed(history or []):
        if not isinstance(row, dict):
            continue
        if str(row.get("role") or "") != "assistant":
            continue
        text = str(row.get("text") or "").strip()
        if text:
            return text[:120]
    return ""


def _last_role(history: list[dict[str, Any]] | None) -> str:
    for row in reversed(history or []):
        if not isinstance(row, dict):
            continue
        if str(row.get("text") or "").strip():
            return str(row.get("role") or "")
    return ""


def resolve(
    query: str,
    history: list[dict[str, Any]] | None = None,
    offer: dict[str, Any] | None = None,
    *,
    is_owner: bool = False,
) -> dict[str, Any]:
    """返回这一轮的唯一判定。

    mode：
    - `answer_offer`：对方把话头交回来，而且她确实有一个待讲事项；
    - `self_continue`：对方把话头交回来，没有待讲事项，但上一句是她主动开的；
    - `ack_only`：对方只回了“嗯/好”，既没有待讲事项也没有可接的上一句；
    - `reply`：正常接对方的新话。

    背景权限也在这里一次定死：接话轮不许再塞空间/最近说说/旧挂念，
    也不许回复后再补一条“突然想起”。
    """
    text = str(query or "").strip()
    offer = offer if isinstance(offer, dict) else {}
    hand_back = bool(continuity.is_ack(text) or continuity.is_topic_probe(text))
    last_assistant = _last_assistant(history)
    last_role = _last_role(history)
    offer_topic = continuity.pending_topic(offer, 60) if offer else ""

    if hand_back and offer_topic:
        mode = "answer_offer"
        topic = offer_topic
        reply_goal = "接着你刚才主动问的那件事往下讲，只讲这一件，讲完就停"
    elif hand_back and last_assistant and last_role == "assistant":
        mode = "self_continue"
        topic = last_assistant[:60]
        reply_goal = "接住你自己上一句主动抛出的话，顺着自己的问题往下讲，别把话头推回去"
    elif hand_back:
        mode = "ack_only"
        topic = ""
        reply_goal = "对方只是应了一声；不要角色反转成听众，也不要硬开一个新话题"
    else:
        mode = "reply"
        topic = ""
        reply_goal = "先接住当前这句话"

    new_topic = mode == "reply"
    qzone = bool(continuity.qzone_relevant(text)) and new_topic
    return {
        "mode": mode,
        "hand_back": hand_back,
        "is_owner": bool(is_owner),
        "offer": bool(offer_topic),
        "offer_data": offer if offer_topic else {},
        "topic": topic,
        "reply_goal": reply_goal,
        "max_topics": 1 if hand_back else 2,
        "new_topic": new_topic,
        # 背景素材：只有接新话时才有资格出现。
        "allow_background": new_topic,
        "allow_agency": new_topic,
        "allow_qzone": qzone,
        "allow_recent_moments": qzone,
        # 回复后的“突然想起”是独立第二消息；接话轮绝不允许它插进来。
        "allow_memory_interject": bool(new_topic and is_owner),
    }
