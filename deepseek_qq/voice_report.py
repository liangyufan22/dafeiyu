# -*- coding: utf-8 -*-
"""说话体检：从真实历史里数“鱼八股”，不调模型、不改任何一句话。

用途：
- `/话术` 给主人看最近 200 句里有多少模板结构、多少问句收尾、最常重复的开头/尾巴；
- 开发时用 `python tests/test_voice_report.py` 固定输出格式，避免报告本身又写成套话。
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from . import voice_profile as vp

_ACTION = re.compile(r"[（(].{1,24}[)）]")
_QUESTION_TAIL = re.compile(r"(?:吗|呢|吧|么|呀|嘛)$")
_SYSTEM_LIKE = re.compile(r"^\s*(?:【[^】]{1,24}】|\[[^\]]{1,12}\]|【|\[)")


def _clean(text: Any) -> str:
    return " ".join(str(text or "").split()).strip()


def _is_speech(text: str) -> bool:
    """工具回执/系统标签/纯占位符不算她“说话”，别拿来评鱼八股。"""
    s = _clean(text)
    if not s or _SYSTEM_LIKE.search(s):
        return False
    if s in ("[表情]", "【表情】", "（图片）", "[图片]", "[语音]"):
        return False
    return True


def _prefix(text: str, size: int = 7) -> str:
    """取句首到第一个标点，最多 size 字；用来统计固定称呼/固定开场。"""
    s = _clean(text)
    if not s:
        return ""
    cut = re.split(r"[，,。！？!?、\s]", s, maxsplit=1)[0]
    return cut[:size]


def _tail(text: str, size: int = 6) -> str:
    s = _clean(text)
    return s[-size:] if s else ""


def summarize(rows: list[dict[str, Any]] | None, limit: int = 200,
              *, since: Any = None, only_proactive: bool = False) -> dict[str, Any]:
    """只统计 assistant 行；返回可直接给命令层拼的报告字典。

    `since` 可以传 datetime/ISO 字符串，只看这之后的消息；历史里的旧模板
    还在，但 `/话术 今天` 能看出新规之后有没有变。
    `only_proactive=True` 只看主动消息。
    """
    cutoff = None
    if since is not None:
        if hasattr(since, "isoformat"):
            cutoff = str(since.isoformat(timespec="seconds"))
        else:
            cutoff = str(since)
    msgs = []
    for row in (rows or [])[-max(1, int(limit)):]:
        if str((row or {}).get("role") or "") != "assistant":
            continue
        if only_proactive and not bool((row or {}).get("proactive")):
            continue
        if cutoff:
            ts = str((row or {}).get("ts") or "")
            if ts and ts < cutoff:
                continue
        text = _clean(row.get("text"))
        if _is_speech(text):
            msgs.append(text)
    total = len(msgs)
    if not total:
        return {"total": 0, "formula": 0, "proactive": 0, "question": 0,
                "action": 0, "avg_len": 0, "prefixes": [], "tails": [], "examples": []}
    formula = sum(1 for m in msgs if vp.needs_style_rewrite(m))
    proactive = sum(1 for m in msgs if vp.needs_proactive_rewrite(m))
    question = sum(
        1 for m in msgs
        if m.endswith(("？", "?")) or _QUESTION_TAIL.search(m)
    )
    action = sum(1 for m in msgs if _ACTION.search(m))
    prefixes = Counter(_prefix(m) for m in msgs if len(_prefix(m)) >= 2)
    tails = Counter(_tail(m) for m in msgs if len(_tail(m)) >= 2)
    examples = [m for m in msgs if vp.needs_proactive_rewrite(m) or vp.needs_style_rewrite(m)]
    return {
        "total": total,
        "formula": formula,
        "proactive": proactive,
        "question": question,
        "action": action,
        "avg_len": round(sum(len(m) for m in msgs) / total, 1),
        "prefixes": prefixes.most_common(4),
        "tails": tails.most_common(4),
        "examples": examples[:5],
    }


def format_report(data: dict[str, Any], examples: bool = False) -> str:
    total = int(data.get("total") or 0)
    if not total:
        return "最近还没有能统计的发言。"
    lines = [
        f"最近 {total} 句：结构模板 {int(data.get('formula') or 0)} 条"
        f"｜主动模板 {int(data.get('proactive') or 0)} 条"
        f"｜问句收尾 {int(data.get('question') or 0)} 条"
        f"｜括号动作 {int(data.get('action') or 0)} 条"
        f"｜平均 {data.get('avg_len')} 字"
    ]
    prefixes = data.get("prefixes") or []
    tails = data.get("tails") or []
    if prefixes:
        lines.append("最常重复开头：" + "、".join(f"{p}×{n}" for p, n in prefixes[:3]))
    if tails:
        lines.append("最常重复尾巴：" + "、".join(f"{t}×{n}" for t, n in tails[:3]))
    if examples and data.get("examples"):
        lines.append("最该改的几句：")
        lines.extend(f"- {str(m)[:90]}" for m in data["examples"][:3])
    if int(data.get("proactive") or 0) >= 2:
        lines.append("先把“姐姐～ + 汇报 + 你最近忙啥 + 蹭蹭”这个骨架拆了，主动消息别每条都问对方在干嘛。")
    elif int(data.get("formula") or 0) >= 2:
        lines.append("先把“接住—解释—反问”的尾巴收掉，一条只留一个反应或一个具体信息。")
    else:
        lines.append("这阵子说话没明显模板，继续按具体事说。")
    lines.append("（统计含历史旧消息；看新规后用 /话术 今天，或 /话术 主动 只看主动消息）")
    return "\n".join(lines)
