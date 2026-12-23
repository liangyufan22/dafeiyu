"""第 5 批：`reply/` 包拆分（回复流水按语义分账本）—— 第一刀：时间说法只留一份。

阿明的诉求（第 5 批，风险最高但可回滚）：`brain_reply.py` 2,400 行、`_reply()` 970 行。
这里只做**只搬迁不改行为**：把"隔了多久"的人话说法人话集中到本模块，
`brain_util.human_gap` 改成转调它（所有老调用点行为完全不变），
再给 `brain_reply` 一个统一的 `history_line/gap_note`。

原则：只搬纯函数（无 self、不改 state），一族搬完立刻有单测。
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

# 时段词表（`part_of_day` 用）
TIME_WORDS = {
    "凌晨": (0, 5),
    "早上": (5, 9),
    "上午": (9, 11),
    "中午": (11, 13),
    "下午": (13, 18),
    "傍晚": (18, 19),
    "晚上": (19, 23),
    "深夜": (23, 24),
}

_ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def human_gap(then: datetime | None, now: datetime) -> str:
    """「刚刚 / 12 分钟前 / 3 小时前 / 2 天前」——全项目唯一的说法。

    以前这段写在 `brain_util.human_gap`，`brain_reply` 里又自己拼了一遍
    `【距上一句隔了 X】`；现在两边都走这里，改说法只改一处。
    """
    if not then:
        return "还没聊过"
    try:
        seconds = max(0, int((now - then).total_seconds()))
    except (TypeError, AttributeError):
        return "还没聊过"
    if seconds < 60:
        return "刚刚"
    if seconds < 3600:
        return f"{seconds // 60} 分钟前"
    if seconds < 86400:
        return f"{seconds // 3600} 小时前"
    return f"{seconds // 86400} 天前"


def parse_at(value: Any) -> datetime | None:
    """把 ISO 串 / datetime 统一成 datetime；拿不准就 None（宁可不标时间）。"""
    if isinstance(value, datetime):
        return value
    raw = str(value or "").strip().replace("/", "-")
    if not raw or not _ISO_RE.match(raw):
        return None
    try:
        return datetime.fromisoformat(raw[:19])
    except ValueError:
        return None


def gap_note(last_at: Any, now: datetime | None = None, *, floor_seconds: int = 1800) -> str:
    """`【距上一句隔了 3 小时】`；间隔太短（默认半小时内）就不标，别让她觉得在查考勤。"""
    then = parse_at(last_at)
    if then is None:
        return ""
    now = now or datetime.now()
    try:
        if (now - then).total_seconds() < max(0, int(floor_seconds)):
            return ""
    except TypeError:
        return ""
    text = human_gap(then, now).replace("前", "")
    return f"【距上一句隔了{text}】"


def part_of_day(hour: int) -> str:
    """几点属于哪一段（给"现在是晚上"这类话用）。"""
    try:
        h = int(hour) % 24
    except (TypeError, ValueError):
        h = 12
    for name, (start, end) in TIME_WORDS.items():
        if start <= h < end:
            return name
    return "深夜"


def stamp(text: str, at: Any, *, now: datetime | None = None) -> str:
    """给一条历史消息加"隔了多久"的标记；已经带标记的不重复加。"""
    body = str(text or "")
    if not body.strip() or body.lstrip().startswith("【距上一句"):
        return body
    note = gap_note(at, now)
    return f"{note}{body}" if note else body


def history_line(role: str, text: str, at: Any = None, *, now: datetime | None = None) -> str:
    """拼一行历史：`他：…` / `你：…`，带时间标记。"""
    who = "他" if str(role) in ("user", "owner", "human") else "你"
    body = str(text or "").strip()
    if not body:
        return ""
    return stamp(f"{who}：{body}", at, now=now)


def trim_history(lines: list[str], limit: int = 40) -> list[str]:
    """只留最近 N 行（空行扔掉）。"""
    kept = [str(x) for x in (lines or []) if str(x or "").strip()]
    if limit and len(kept) > int(limit):
        return kept[-int(limit):]
    return kept


def panel() -> dict[str, Any]:
    return {
        "ok": True,
        "module": "reply_text",
        "time_words": sorted(TIME_WORDS),
        "gap_note_floor_seconds": 1800,
    }
