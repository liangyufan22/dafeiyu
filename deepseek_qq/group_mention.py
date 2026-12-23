# -*- coding: utf-8 -*-
"""群聊点名自动 @（2026-11-18）。

根源问题：她在群里写「轻松望野 你是不是把我忘了」，光有名字没有 @，
别人不知道在说谁。只在 people_care 那条模板上打补丁没用——模型回复、
问候、面板发消息这些路径照样不 @。

这里把转换下沉成 OneBot.send_group 的统一出口能力：
文本里出现本群成员的名字 -> 换成 at 消息段。onebot 是纯网络层，不读数据，
由 Brain 在装配时注入 mention_resolver（返回 {名字: QQ}）。
"""
from __future__ import annotations

import re
from typing import Any, Callable

MIN_NAME_LEN = 2
MAX_AT_PER_MSG = 2


def _clean(name: Any) -> str:
    s = re.sub(r"\s+", " ", str(name or "")).strip().strip("@")
    if not s or s.isdigit() or len(s) < MIN_NAME_LEN:
        return ""
    if any(ch in s for ch in "\n\r\t[]{}()"):
        return ""
    return s[:20]


def name_map(people: dict[str, Any], group_id: int, *, self_qq: int = 0) -> dict[str, int]:
    """从 people.json 取本群的 {名字: QQ}。本群名片优先，历史昵称兜底。"""
    gid = str(int(group_id or 0))
    primary: dict[str, int] = {}
    secondary: dict[str, int] = {}
    for key, profile in (people or {}).items():
        if not isinstance(profile, dict):
            continue
        try:
            qq = int(profile.get("qq") or key)
        except (TypeError, ValueError):
            continue
        if not qq or qq == int(self_qq or 0):
            continue
        groups = profile.get("groups") or {}
        card = groups.get(gid) if isinstance(groups, dict) else None
        if not isinstance(card, dict):
            # 本群没说过话的人，不能拿他在别的群用过的昵称来 @ —— 会认错人
            continue
        card_name = _clean(card.get("name"))
        if card_name and card_name not in primary:
            primary[card_name] = qq
        # 历史名字只在够长（≥3）时兜底；两字以下的旧昵称太容易误伤
        for raw in (profile.get("names") or []):
            n = _clean(raw)
            if n and len(n) >= 3 and n not in primary and n not in secondary:
                secondary[n] = qq
    out = dict(secondary)
    out.update(primary)
    return out


def _append_text(
    segments: list[dict[str, Any]], text: str,
    splitter: Callable[[str], list[str]] | None,
) -> None:
    parts = (splitter(text) if splitter and text else ([text] if text else []))
    for part in parts:
        if part:
            segments.append({"type": "text", "data": {"text": part}})


def mentionize(
    text: str,
    names: dict[str, int],
    *,
    self_qq: int = 0,
    max_at: int = MAX_AT_PER_MSG,
    splitter: Callable[[str], list[str]] | None = None,
) -> list[dict[str, Any]]:
    """把文本里的群友名字换成 at 段，返回 OneBot 消息段数组。

    - 最长名字优先，避免「望野」抢在「轻松望野」前面；
    - 同一个 QQ 只 @ 一次，防刷屏；
    - 文本里已经写了 @名字 的不再重复 @；
    - 机器人自己的名字不 @。
    """
    body = str(text or "")
    if not body or not names:
        out: list[dict[str, Any]] = []
        _append_text(out, body, splitter)
        return out
    ordered = sorted(
        ((n, q) for n, q in names.items() if n and q and q != int(self_qq or 0)),
        key=lambda kv: -len(kv[0]),
    )
    if not ordered:
        out = []
        _append_text(out, body, splitter)
        return out
    by_name = dict(ordered)
    pattern = re.compile("|".join(re.escape(n) for n, _ in ordered))
    at_qqs: set[int] = set()
    segments: list[dict[str, Any]] = []
    cursor = 0
    for m in pattern.finditer(body):
        name, qq = m.group(0), by_name.get(m.group(0), 0)
        if not qq or qq in at_qqs or len(at_qqs) >= max_at:
            continue
        # 前面已经有 @，别重复 @ 同一个名字
        if body[max(0, m.start() - 1):m.start()] == "@":
            continue
        _append_text(segments, body[cursor:m.start()], splitter)
        segments.append({"type": "at", "data": {"qq": str(qq)}})
        at_qqs.add(qq)
        cursor = m.end()
    _append_text(segments, body[cursor:], splitter)
    return segments
