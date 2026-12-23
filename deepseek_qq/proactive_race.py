# -*- coding: utf-8 -*-
"""主动开口前的「主人刚说话」竞态保护。

参考 `Pancakes-Labs/astrbot_plugin_proactive_chat` 的 review 阶段：
消息生成完、还没发出去时，如果对方在这几秒里又说话了，这条主动消息
就不该再插进去。否则会出现「他刚回你，你又自顾自抛一句」的怪感。
"""

from __future__ import annotations

from datetime import datetime


def _parse(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value or ""))
    except (TypeError, ValueError):
        return None


def owner_spoke_since(start_mark: str, current_mark: str) -> bool:
    """`last_user_at` 从 start 变成 current，说明生成期间主人又开口了。"""
    start_text = str(start_mark or "")
    current_text = str(current_mark or "")
    if not current_text:
        return False
    if not start_text:
        return True
    if current_text != start_text:
        return True
    start = _parse(start_text)
    current = _parse(current_text)
    if start is None or current is None:
        return False
    return current > start
