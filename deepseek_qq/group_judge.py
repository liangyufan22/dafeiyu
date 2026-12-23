# -*- coding: utf-8 -*-
"""群聊判断交给模型，不靠关键词。

以前 `group_context.is_stop_talking()` 是一张词表：认得出「一边玩去」，
但认不出「行了行了」「你歇会儿吧」「谁问你了」的变体，也认不出「这句其实是跟我说的」。
词表永远追不上人说话的方式。

这里做一件事：**问模型**。给一句群消息 + 最近几条上下文，让它回答四个问题：

    speak       这句要不要我接
    addressed   这句在跟谁说（me / someone / group）
    tone        对方此刻的语气（正常 / 不耐烦 / 生气 / 玩笑 / 认真）
    why         一句话理由（方便日志里复盘，也便于调）

成本控制：`no-think`、max_tokens≈120、按"消息+上下文"做短时缓存（同一句不重复问），
模型不可用时**才**退回词表兜底（`fallback_keywords`），并在返回值里标明 used_model=False。

另外提供 `resolve_group()`：把「金铲铲交流群」这种名字解析成群号（含模糊匹配），
配合 `[[GROUP: 群名 | 要发的话]]` 让她能按阿明的吩咐去别的群说话。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

# 模型不可用时的兜底词表（只当保险，正常走模型）
_FALLBACK_STOP = re.compile(
    r"(一边玩去|别插嘴|少插嘴|别bb|别BB|闭嘴|别吵|安静点|烦不烦|凑什么热闹|"
    r"你谁啊|关你什么|没问你|不用你管|滚|爬|退群|别刷屏|刷屏了|别冒泡|你话真多|别说话)"
)

_cache: dict[str, tuple[float, dict[str, Any]]] = {}
CACHE_TTL = 180.0          # 同一句 3 分钟内不重复问模型


def _cache_key(text: str, ctx: str, user_id: int = 0) -> str:
    return f"{int(user_id or 0)}|{text[:120]}|{ctx[-300:]}"


def _transcript(history: list[dict[str, Any]], limit: int = 14) -> str:
    lines = []
    for row in history[-limit:]:
        who = "我" if row.get("role") == "assistant" else str(row.get("name") or row.get("user_id") or "?")
        body = str(row.get("text") or "").replace("\n", " ")[:60]
        if body:
            lines.append(f"{who}：{body}")
    return "\n".join(lines)


def judge(
    llm: Any,
    text: str,
    history: list[dict[str, Any]] | None = None,
    *,
    self_name: str = "大肥鱼",
    is_mentioned: bool = False,
    timeout_default: dict[str, Any] | None = None,
    user_id: int = 0,
) -> dict[str, Any]:
    """让模型判断这句群消息要不要接、在跟谁说、语气如何。

    返回 {speak, addressed, tone, why, used_model}；模型失败时退回词表并标 used_model=False。
    `user_id` 只用于缓存隔离：同一句“在吗”从不同人嘴里说出来，判断可能不一样。
    """
    raw_text = str(text or "").strip()
    ctx = _transcript(history or [])
    fallback = timeout_default or {
        "speak": not _FALLBACK_STOP.search(raw_text),
        "addressed": "me" if is_mentioned else "group",
        "tone": "不耐烦" if _FALLBACK_STOP.search(raw_text) else "正常",
        "why": "模型不可用，按词表兜底",
        "used_model": False,
    }
    if not raw_text:
        return {**fallback, "speak": False, "why": "空消息"}

    key = _cache_key(raw_text, ctx, user_id)
    hit = _cache.get(key)
    now = datetime.now().timestamp()
    if hit and now - hit[0] < CACHE_TTL:
        return dict(hit[1])

    prompt = (
        "你在帮她判断一条群消息。她是群成员，有自己的脾气，不端着。\n"
        f"她的名字：{self_name}；这条消息{'@了她' if is_mentioned else '没有@她'}。\n\n"
        f"最近群里的对话：\n{ctx or '（没有上下文）'}\n\n"
        f"现在这条：{raw_text}\n\n"
        "只回一个 JSON，不要解释：\n"
        '{"speak": true/false, "addressed": "me|someone|group", '
        '"tone": "正常|玩笑|不耐烦|生气|认真|难过", "why": "不超过20字的理由"}\n'
        "判断标准（按人的直觉，不是按词）：\n"
        "- 如果这条只是 @ 了她、没有别的话：这是明确在叫她，speak=true，addressed=me，"
        "短促应一声就行（例如“在”“我在”），不用长篇；确实不想接也可以 false。\n"
        "- 对方明显在赶她、嫌她吵、让她别插话 → speak=false，tone=不耐烦/生气\n"
        "- 这句是在跟别人说（对别人提问、两人私聊式对话）且没叫她 → speak=false，addressed=someone\n"
        "- @了她、点了她名字、或在接她上一句 → speak=true，addressed=me\n"
        "- 群里在聊她懂的话题、气氛轻松、插一句不突兀 → speak=true\n"
        "- 拿不准就 speak=false（少说一句，比说错强）"
    )
    try:
        raw = llm.chat(
            [{"role": "user", "content": prompt}],
            purpose="group_judge",
            json_mode=True,
            temperature=0.2,
            max_tokens=160,
            reasoning_effort="off",
        )
        data = json.loads(str(raw or "").strip().strip("`").replace("json", "", 1) or "{}")
        speak = data.get("speak")
        if not isinstance(speak, bool):
            speak = str(speak).lower() in ("true", "1", "yes", "是")
        addr = str(data.get("addressed") or ("me" if is_mentioned else "group")).lower()
        if addr not in ("me", "someone", "group"):
            addr = "me" if is_mentioned else "group"
        out = {
            "speak": bool(speak),
            "addressed": addr,
            "tone": str(data.get("tone") or "正常")[:8],
            "why": str(data.get("why") or "")[:60],
            "used_model": True,
        }
    except Exception as exc:  # noqa: BLE001
        log.debug("群聊模型判断失败，退回词表：%s", exc)
        out = dict(fallback)

    _cache[key] = (now, out)
    if len(_cache) > 400:
        for k, _ in sorted(_cache.items(), key=lambda kv: kv[1][0])[:150]:
            _cache.pop(k, None)
    return out


def resolve_group(name: str, groups: list[dict[str, Any]]) -> dict[str, Any] | None:
    """把「金铲铲交流群」/「128」解析成 {group_id, group_name}。"""
    raw = str(name or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        for item in groups:
            if int(item.get("group_id") or 0) == int(raw):
                return item
        return {"group_id": int(raw), "group_name": f"群{raw}"}

    def norm(s: str) -> str:
        return re.sub(r"[\s（）()【】\[\]·\-_]+", "", str(s or "")).lower()

    target = norm(raw)
    # 先把"他说/去/那个群/里"这类废话剥掉，留下群名主干（"他说洛克王国那个群" → "洛克王国"）
    core = re.sub(
        r"(他说|她说|去|到|在|那个|这个|群里|群里头|里面|那儿|那里|说句话|说一句|说话|一句|一下|帮我|替我|给我|让他|让她)",
        "", target,
    )
    core = re.sub(r"群$", "", core)          # "洛克王国群" → "洛克王国"
    for candidate in (target, core):
        if not candidate:
            continue
        exact = [g for g in groups if norm(g.get("group_name")) == candidate]
        if exact:
            return exact[0]
        # 包含匹配：他说「金铲铲」，群名是「金铲铲之战糕手交流群」
        partial = [g for g in groups if candidate in norm(g.get("group_name"))]
        if partial:
            return sorted(partial, key=lambda g: len(str(g.get("group_name") or "")))[0]
        # 反包含：群名（或群名去掉"交流群/群"这类后缀）出现在他说的话里
        for g in groups:
            gname = norm(g.get("group_name"))
            if not gname:
                continue
            if gname in candidate or re.sub(r"(交流群|群)$", "", gname) in candidate:
                return g
    return None
