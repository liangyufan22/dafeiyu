# -*- coding: utf-8 -*-
"""她说话的"话题词表"：哪些词是天气/自我状态，哪些词能当话题标签。

为什么单独一个文件：
- 2026-11-07 实测——她主动开口的 144 条里，22% 在讲天气/心情/精力；
  回话的 309 条里只有 2.6%。病在"主动找话题"这条路。
- 要在三个地方用同一张词表：`talk_material`（挑由头）、`variety`（出口去重）、
  `voice_guard`（外发闸）。词表抄三份迟早互相不一致。

原则：
- 这里的判断**只用于"她主动开口的第一句"**，不用于正常回话
  （"外面下雨了"在他问天气时完全正常）。
- 宁可漏判，不可误伤：命中只是"值得重写一次"的软信号，不是拦截。
"""
from __future__ import annotations

import re

# —— 天气词：她拿天气当开场白的标志
WEATHER_WORDS = (
    "天气", "下雨", "毛毛雨", "雨点", "雨声", "下雪", "晴", "阴天", "出太阳",
    "日头", "雷", "台风", "气温", "降温", "升温", "闷热", "潮", "湿漉漉",
    "热得", "冷得", "好热", "好冷", "风大", "刮风",
)

# —— 自我状态词：报时间/心情/精力/身体位置
STATE_WORDS = (
    "我困", "好困", "困死", "犯困", "睡意", "想睡", "打哈欠",
    "我饿", "好饿", "饿了", "吃饱了", "吃太饱",
    "心情", "情绪", "精力", "电量", "社交电量", "状态",
    "我有点累", "累了", "疲惫", "走神", "发呆", "闲得", "没事干",
    "几点了", "这个点", "刚下课", "刚下班", "刚醒",
)

# 话题标签要滤掉的口水词（做 2-gram 时用）
_STOP = frozenset(
    "的了是我你他她在有和就不都一个也很还要会说着过看这那什么怎么然后其实因为所以但是"
    "如果可能现在时候真的就是有点一点感觉觉得应该可以应该知道想想要这么那么自己这个那个"
)
_SPLIT = re.compile(r"[\s，。、！？!?,.~～…—\-—（）()\[\]【】\"'“”《》]+")
_ASCII = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+\-\.]{2,}")
_TITLE = re.compile(r"《([^《》]{2,24})》")


def weather_hits(text: str) -> list[str]:
    body = str(text or "")
    return [w for w in WEATHER_WORDS if w in body]


def state_hits(text: str) -> list[str]:
    body = str(text or "")
    return [w for w in STATE_WORDS if w in body]


def first_clause(text: str, limit: int = 24) -> str:
    """第一句/第一个句读之前那一段（开场白就在这儿）。"""
    body = str(text or "").strip()
    for i, ch in enumerate(body):
        if ch in "。！？!?，,；;…\n":
            return body[:i]
        if i >= limit:
            return body[:limit]
    return body


def is_state_opener(text: str) -> bool:
    """她主动开口的第一句是不是在报天气/自己的状态。"""
    head = first_clause(text)
    if not head:
        return False
    return bool(weather_hits(head) or state_hits(head))


def is_weather_only(text: str) -> bool:
    """整句除了天气没别的内容（这种最敷衍）。"""
    hits = weather_hits(text)
    if not hits:
        return False
    rest = str(text or "")
    for w in hits:
        rest = rest.replace(w, "")
    return len(re.sub(r"[\s，。、！？!?,.~～…—\-]", "", rest)) < 10


def topics_of(text: str, limit: int = 6) -> tuple[str, ...]:
    """抽话题标签：书名号里的标题、英文/数字词、中文 2-gram（去口水词）。"""
    body = str(text or "")
    out: list[str] = []

    def _add(tag: str) -> None:
        tag = tag.strip().lower()
        if not tag or tag in out:
            return
        out.append(tag)

    for title in _TITLE.findall(body):
        _add(title)
    for word in _ASCII.findall(body):
        _add(word)
    for chunk in _SPLIT.split(body):
        chunk = "".join(ch for ch in chunk if not ch.isascii())
        if len(chunk) < 2:
            continue
        for i in range(len(chunk) - 1):
            gram = chunk[i : i + 2]
            if all(ch in _STOP for ch in gram):
                continue
            if gram[0] in _STOP and gram[1] in _STOP:
                continue
            _add(gram)
            if len(out) >= limit:
                return tuple(out)
    return tuple(out[:limit])


def overlap(a: str, b: str) -> float:
    """两句话的主题重合度（0~1）：2-gram 交集 / 小集合。"""
    ga, gb = set(topics_of(a, 24)), set(topics_of(b, 24))
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / max(1, min(len(ga), len(gb)))


def same_topic(a: str, b: str, *, threshold: float = 0.42, min_shared: int = 3) -> bool:
    """是不是在讲"同一件事"（不是同一句话）。

    两个条件同时满足才算：重合度够高 **且** 至少共用 3 个 2-gram。
    只看重合度会误伤短句（"下雨"和"下毛毛雨"重合 100% 但什么都不是）。
    """
    ga, gb = set(topics_of(a, 24)), set(topics_of(b, 24))
    if not ga or not gb:
        return False
    shared = ga & gb
    if len(shared) < int(min_shared):
        return False
    return len(shared) / max(1, min(len(ga), len(gb))) >= float(threshold)