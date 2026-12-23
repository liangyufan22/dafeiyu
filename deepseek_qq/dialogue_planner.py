"""对话逻辑规划：先判断这一句在上下文里要接什么，再生成回复。

参考：
- Clark & Brennan (1991) grounding：对话要先建立共同理解
- Grice (1975) 合作原则：数量、关联、方式
- Sacks et al. (1974) turn-taking：先接当前轮次，再决定是否延伸
- Searle (1969) 言语行为：先识别对方是在问、陈述、请求还是情绪表达
"""

from __future__ import annotations

import logging
import re
from typing import Any

from . import continuity
from . import turn_frame
from .llm import LLMError, parse_json

log = logging.getLogger(__name__)

QUESTION = re.compile(r"吗|呢|什么|怎么|为什么|为啥|哪|谁|几点|多少|是不是|能不能|可不可以|有没有|要不要|如何|咋")
CORRECTION = re.compile(r"不是|不对|错了|你搞错|我说的是|听错|不是这个|你理解错")

# 极短寒暄/确认：虽然带"吗/呢"，但根本不需要"规划"（本地兜底就够）。
# 踩过的坑：QUESTION 里有"吗|呢"，于是"在吗""吃了吗""睡了吗"这些最常见的QQ消息
# 每条都要多跑一次 2.6 秒的规划调用 —— 现在直接跳过。
TRIVIAL = re.compile(
    r"^[\s，,。.！!~～…、?？]*("
    r"在吗|在不在|在么|在没在|在干嘛|在干啥|干嘛呢|干啥呢|忙吗|忙不忙|累吗|困吗|"
    r"吃了吗|吃了么|吃了没|睡了吗|睡了么|睡了没|醒了吗|好了吗|好了没|"
    r"是吗|对吗|真的吗|真的假的|好吗|行吗|可以吗|能吗|会吗|"
    r"嗯+|哦+|噢+|好+|行+|是|对|在|收到|知道|知道啦|明白|懂了|"
    r"哈哈+|嘿嘿+|笑死|牛|厉害|绝了"
    r")[\s，,。.！!~～…、?？啊呀哦呢吧嘛啦哟哈]*$"
)


def _transcript(history: list[dict[str, Any]], limit: int = 16) -> str:
    lines = []
    for row in history[-limit:]:
        role = "我" if row.get("role") == "assistant" else str(row.get("name") or "对方")
        text = str(row.get("text") or "").replace("\n", " ")[:180]
        if text:
            lines.append(f"{role}：{text}")
    return "\n".join(lines)


def local_plan(
    query: str,
    history: list[dict[str, Any]],
    refs: dict[str, Any] | None = None,
    pending: dict[str, Any] | None = None,
    frame: dict[str, Any] | None = None,
) -> dict[str, Any]:
    last_user = ""
    last_assistant = ""
    last_role = ""
    for row in reversed(history):
        role = str(row.get("role") or "")
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        if not last_role:
            last_role = role
        if role == "assistant" and not last_assistant:
            last_assistant = text[:120]
        elif role == "user" and not last_user:
            last_user = text[:120]
        if last_user and last_assistant:
            break
    refs = refs or {}
    correction = bool(CORRECTION.search(query or ""))
    # 话轮判定只做一次，planner / 人脑 / 补话都读同一份 TurnFrame。
    frame = frame or turn_frame.resolve(
        query, history, pending, is_owner=bool(refs.get("is_owner"))
    )
    handed_back = bool(frame.get("hand_back"))
    source = ""
    if frame.get("mode") == "answer_offer":
        # 她主动问完“有空听我扯两句不”时，系统已经把她本来要讲的那件事
        # 存成 offer。这里优先接 offer，绝不能再从最近说说/空间里随机抓。
        topic = str(frame.get("topic") or continuity.pending_topic(pending, 60))
        source = "pending_talk"
        reply_goal = "接着你刚才主动问的那件事往下讲，只讲这一件，讲完就停"
        avoid = (
            "不要角色反转成听众，不要用「你说，我听着」；"
            "不要改讲最近说说、空间动态、别的挂念；不要一次说两件"
        )
        direct_answer = "先说清你刚才想讲的那一件事是什么"
        intent = "chat"
        is_question = False
    elif frame.get("mode") == "self_continue":
        topic = str(frame.get("topic") or last_assistant)
        source = "self_continue"
        reply_goal = "接住你自己上一句主动抛出的话，顺着自己的问题往下讲，别把话头推回去"
        avoid = "不要角色反转成听众，不要用「你说，我听着」，不要跳回更早的话题；一次只说一件"
        direct_answer = "这一轮该你接着自己刚才那句讲，不是等他提供新内容"
        intent = "chat"
        is_question = False
    elif frame.get("mode") == "ack_only":
        topic = last_user or (query or "")[:40]
        reply_goal = "对方只是应了一声；不要角色反转成听众，也不要硬开一个新话题"
        avoid = "不要用「你说，我听着」，不要翻旧账，不要一次说两件"
        direct_answer = ""
        intent = "chat"
        is_question = False
    else:
        topic = last_user or (query or "")[:40]
        reply_goal = "先承认自己理解偏了，再按对方纠正的内容接" if correction else "先接住当前这句话"
        avoid = "不要嘴硬，不要答非所问，不要重复上一句" if correction else "不要答非所问，不要重复上一句"
        direct_answer = ""
        intent = "correction" if correction else ("question" if QUESTION.search(query or "") else "chat")
        is_question = bool(QUESTION.search(query or ""))
    result = {
        "intent": intent,
        "topic": topic,
        "direct_answer": direct_answer,
        "context_ref": str(refs.get("pronoun_name") or refs.get("target_name") or ""),
        "reply_goal": reply_goal,
        "avoid": avoid,
        "is_question": is_question,
        "source": source,
        "mode": frame.get("mode") or "",
        "allow_background": bool(frame.get("allow_background")),
        "allow_memory_interject": bool(frame.get("allow_memory_interject")),
    }
    return result


def plan_block(plan: dict[str, Any]) -> str:
    if not plan:
        return ""
    lines = [
        "【这一轮先想清楚】",
        f"- 对方这句话的意图：{plan.get('intent', 'chat')}",
        f"- 当前话题/指代：{plan.get('topic', '')}",
    ]
    if plan.get("direct_answer"):
        lines.append(f"- 先直接回答/回应的核心：{plan.get('direct_answer')}")
    if plan.get("context_ref"):
        lines.append(f"- 群里这句指的人：{plan.get('context_ref')}")
    lines.append(f"- 这一轮目标：{plan.get('reply_goal', '先接住当前这句话')}")
    lines.append(f"- 避免：{plan.get('avoid', '答非所问，重复上一句')}")
    if plan.get("source") == "pending_talk":
        lines.append("这一轮只讲你刚才想讲的那一件，讲完就停；不要一次说两件。")
    elif plan.get("source") == "self_continue" or "接住你自己上一句" in str(plan.get("reply_goal") or ""):
        lines.append("这一轮不要反问对方要说什么；先顺着你自己上一句往下讲，只讲一件。")
    else:
        lines.append("先回答当前这句，再决定要不要延伸；不要跳题。")
    return "\n".join(lines)


class DialoguePlanner:
    def __init__(self, llm: Any):
        self.llm = llm

    def plan(
        self,
        query: str,
        history: list[dict[str, Any]],
        refs: dict[str, Any] | None = None,
        mode: str = "chat",
        memory: str = "",
        timeout: float = 15.0,
        pending: dict[str, Any] | None = None,
        frame: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        fallback = local_plan(query, history, refs, pending, frame=frame)
        refs_needed = bool(
            refs and (refs.get("target_qq") or refs.get("pronoun_name") or refs.get("addressed") == "bot")
        )
        # 短句、普通闲聊不必多花一次模型调用；问句/纠错/有明确群指代才规划
        # 另外：极短寒暄（在吗/吃了吗/睡了吗/嗯嗯/哈哈）即使带"吗/呢"也跳过 —— 本地兜底足够。
        q_text = str(query or "").strip()
        is_correction = bool(CORRECTION.search(q_text))
        plain_short = (
            len(q_text) < 24 and not QUESTION.search(q_text) and not is_correction
        )
        trivial = len(q_text) <= 12 and bool(TRIVIAL.match(q_text))
        if (plain_short or trivial) and not is_correction and not refs_needed:
            return fallback
        transcript = _transcript(history)
        refs_text = ""
        if refs:
            refs_text = str(refs.get("prompt") or "")
        pending_hint = (
            continuity.pending_note(pending)
            if pending and (frame is None or frame.get("mode") == "answer_offer")
            else ""
        )
        system = (
            "你是对话逻辑规划器，不负责写最终回复。\n"
            "先判断当前这句话在上下文里到底要接什么，只输出 JSON：\n"
            '{"intent":"question|statement|emotion|request|joke|command|chat",'
            '"topic":"当前真正在聊的事",'
            '"direct_answer":"如果对方在问，先用一句话给出核心答案；没问就写空",'
            '"context_ref":"群聊里他/她/对方指谁；没有就写空",'
            '"reply_goal":"这一轮回复只需要完成什么",'
            '"avoid":"最容易犯的答非所问/跑题/重复",'
            '"is_question":true/false}\n'
            "规则：\n"
            "- 先接当前这句话，不要复述整段历史。\n"
            "- 对方问问题：先直接回答，再补一句态度；不要先讲自己的日常。\n"
            "- 对方表达情绪：先接情绪，不要急着给方案。\n"
            "- 群聊：先看这句话在对谁说；如果在对别人说，不要抢答。\n"
            "- 如果对方在纠正你（不是/错了/我说的是）：先承认理解偏了，再按纠正后的内容接，不要嘴硬。\n"
            "- 如果对方只是「你说/继续/然后呢」这类把话头交回来的短句，而上一句是你自己主动问的"
            "或主动开的话题：这一轮该你顺着自己的话往下讲，不要反问对方要说什么，也不要把角色"
            "切成「我在听你说」。\n"
            "- 如果系统给了【你刚才主动开的口】，只接那一件；不要改讲最近说说、空间动态或别的挂念，"
            "更不要一次讲两件。\n"
            "- 不要预设对方已经知道/看到；不要用“你不是看到了嘛/你不是知道吗”这类反问。\n"
            "- 不确定就写空，不要编。\n"
        )
        user = (
            f"模式：{mode}\n"
            f"群聊指代：{refs_text or '无'}\n"
            f"最近对话：\n{transcript or '（无）'}\n\n"
            f"相关记忆：\n{memory[:1400] or '（无）'}\n\n"
            + (f"她刚才主动开的口：\n{pending_hint}\n\n" if pending_hint else "")
            + f"当前这句：{query}"
        )
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="logic_plan",
                json_mode=True,
                temperature=0.2,
                max_tokens=800,   # 输出是个小 JSON（7 个短字段），2500 只会纵容它长篇思考
                timeout=timeout,
            )
            data = parse_json(raw)
        except LLMError as exc:
            log.warning("逻辑规划失败，使用本地兜底：%s", exc)
            return fallback
        except Exception as exc:  # noqa: BLE001
            log.warning("逻辑规划异常，使用本地兜底：%s", exc)
            return fallback
        if not isinstance(data, dict):
            return fallback
        result = dict(fallback)
        for key in ("intent", "topic", "direct_answer", "context_ref", "reply_goal", "avoid"):
            if key in data:
                result[key] = data[key]
        result["is_question"] = bool(data.get("is_question", fallback["is_question"]))
        return result


def has_overlap(reply: str, expected: str) -> bool:
    """粗略检查回复有没有包含计划里的核心答案词。"""
    if not expected or not reply:
        return True
    words = re.findall(r"[\u4e00-\u9fa5]{2,6}", expected)
    return any(word in reply for word in words) or not words
