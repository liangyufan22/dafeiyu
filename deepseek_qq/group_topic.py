# -*- coding: utf-8 -*-
"""群聊话题线：只做轻量提示，不替她判断，也不生成。

群聊里最常出的错不是“不回”，是“回得没头没尾”：别人正在聊一个话题，
她突然插一句昨晚看的视频。这里从最近 10 条里数重复出现的短词，
给判断/回复提示一句“这个群刚才在聊什么”，不改变任何规则。
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

_STOP = {
    "这个", "那个", "什么", "怎么", "我们", "你们", "他们", "现在", "刚才",
    "真的", "就是", "不是", "还是", "可以", "已经", "感觉", "觉得", "知道",
    "一下", "一句", "群里", "今天", "昨天", "明天", "有点", "东西", "时候",
    "自己", "别人", "然后", "因为", "所以", "但是", "如果", "没有", "一个",
    "两个", "这么", "那么", "哈哈", "笑死", "不是", "还是", "就是", "这个",
    "你们", "他们", "我们", "什么", "怎么", "现在", "刚才", "可以", "已经",
    "不是", "没有", "感觉", "觉得", "知道", "然后", "因为", "所以", "但是",
}
_WORD = re.compile(r"[\u4e00-\u9fff]{2,4}")


def topic_hint(history: list[dict[str, Any]] | None, limit: int = 10) -> str:
    """返回一句“最近在聊什么”；没有足够重复就返回空串。"""
    texts: list[str] = []
    for row in (history or [])[-max(1, int(limit)):]:
        if str((row or {}).get("role") or "") == "assistant":
            continue
        text = str((row or {}).get("text") or "").strip()
        if text:
            texts.append(text)
    if not texts:
        return ""
    counts: Counter[str] = Counter()
    for text in texts:
        # 标点和表情切开；中文没有空格，用 2～4 字滑窗找反复出现的片段。
        for chunk in re.split(r"[，,。！？!?、\s\[\]（）()]+", text):
            chunk = re.sub(r"[^\u4e00-\u9fff]", "", chunk)
            for size in (2, 3, 4):
                for start in range(0, max(0, len(chunk) - size + 1)):
                    word = chunk[start:start + size]
                    if word and word not in _STOP:
                        counts[word] += 1
    common = sorted(
        [(word, n) for word, n in counts.items() if n >= 3],
        key=lambda item: (-item[1], -len(item[0])),
    )
    picked: list[tuple[str, int]] = []
    for word, n in common:
        if any(word in kept or kept in word for kept, _ in picked):
            continue
        picked.append((word, n))
        if len(picked) >= 2:
            break
    if not picked:
        return ""
    words = "、".join(word for word, _ in picked)
    return f"最近这个群反复提到：{words}。要接就接这个话题，别突然换到自己的事。"
