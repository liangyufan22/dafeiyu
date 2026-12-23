# -*- coding: utf-8 -*-
"""出书：把她的日记凑成一本 docx（"写过的日子"变成长得能翻的东西）。

为什么不直接让模型写一本：模型的字是要花钱的（token），而**日记本来就已经在硬盘上了**。
出书这件事只该花排版和几行标题的力气，所以这里不调模型，只把真日记排好版——
她写过什么就是什么，一个字都不编。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import office

log = logging.getLogger(__name__)

DEFAULTS = {
    "enabled": True,
    "max_days": 60,        # 一本书最多收多少天（多了就不是"书"是"盘"了）
    "min_days": 1,
}

_RANGE_WORDS = {
    "本月": "month", "这个月": "month", "这月": "month", "月": "month",
    "上月": "last_month", "上个月": "last_month",
    "今年": "year", "本年": "year", "年": "year",
    "全部": "all", "所有": "all", "一直": "all",
    "这周": "week", "本周": "week", "上周": "last_week",
}


def _conf(cfg: Any) -> dict[str, Any]:
    data = DEFAULTS.copy()
    raw: Any = {}
    if cfg is not None:
        try:
            if callable(cfg):
                raw = cfg()
            elif isinstance(cfg, dict):
                raw = cfg
            else:
                raw = cfg.get("bot.books", {}) or {}
        except Exception:  # noqa: BLE001 - 配置坏了也得能出书
            raw = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key in data:
                try:
                    data[key] = int(value) if isinstance(data[key], int) else bool(value)
                except (TypeError, ValueError):
                    continue
    return data


def parse_range(arg: str, now: datetime | None = None) -> tuple[date, date, str]:
    """把"本月/上月/今年/全部/最近30天/10月"翻译成一个日期区间。"""
    now = now or datetime.now()
    today = now.date()
    text = str(arg or "").strip().lower().replace(" ", "")
    text = text.lstrip("看写做生成出书日记")
    kind = _RANGE_WORDS.get(text, "")
    if not text:
        kind = "month"
    if kind == "month":
        start = today.replace(day=1)
        return start, today, "这个月"
    if kind == "last_month":
        first = today.replace(day=1)
        end = first - timedelta(days=1)
        return end.replace(day=1), end, "上个月"
    if kind == "week":
        start = today - timedelta(days=today.weekday())
        return start, today, "这周"
    if kind == "last_week":
        start = today - timedelta(days=today.weekday() + 7)
        return start, start + timedelta(days=6), "上周"
    if kind == "year":
        return today.replace(month=1, day=1), today, "今年"
    if kind == "all":
        return date(1970, 1, 1), today, "从会写字到现在"
    digits = "".join(ch for ch in text if ch.isdigit())
    if text.endswith("天") and digits:
        days = max(1, int(digits))
        return today - timedelta(days=days - 1), today, f"最近{days}天"
    if "月" in text and digits:
        month = min(12, max(1, int(digits)))
        start = date(today.year, month, 1)
        if month == 12:
            end = date(today.year, 12, 31)
        else:
            end = date(today.year, month + 1, 1) - timedelta(days=1)
        return start, min(end, today) if start <= today else end, f"{month}月"
    return today.replace(day=1), today, "这个月"


def _weekday_cn(day: date) -> str:
    return "周" + "一二三四五六日"[day.weekday()]


def collect(diary: Any, start: date, end: date, *, max_days: int = 60) -> list[dict[str, Any]]:
    """把区间里的日记捞出来（新的在前，最多 max_days 天）。"""
    rows: list[dict[str, Any]] = []
    day = end
    while day >= start and len(rows) < max(1, int(max_days)):
        entry = diary.get(day)
        if entry and str(entry.get("text") or "").strip():
            rows.append(entry)
        day -= timedelta(days=1)
    return rows


def _sections(rows: list[dict[str, Any]], label: str, start: date, end: date) -> list[dict[str, Any]]:
    head = f"这本记的是 {start.month} 月 {start.day} 日到 {end.month} 月 {end.day} 日，一共 {len(rows)} 天。"
    sections: list[dict[str, Any]] = [
        {"heading": "开卷", "paragraphs": [head, "都是我自己写的，没有一句是后来补的。"]}
    ]
    for entry in rows:
        try:
            day = date.fromisoformat(str(entry.get("date")))
        except (TypeError, ValueError):
            continue
        mood = str(entry.get("mood") or "").strip()
        title = f"{day.month} 月 {day.day} 日 · {_weekday_cn(day)}"
        if mood:
            title += f"（{mood}）"
        lines = [x.strip() for x in str(entry.get("text") or "").splitlines() if x.strip()]
        sections.append({"heading": title, "paragraphs": lines or ["（这天只写了个开头）"]})
    return sections


def build(
    diary: Any,
    out_dir: str | Path,
    *,
    arg: str = "",
    now: datetime | None = None,
    cfg: Any = None,
) -> dict[str, Any]:
    """生成一本 docx。返回 {ok, path, days, label, chars} 或 {ok: False, error}。"""
    conf = _conf(cfg)
    if not conf.get("enabled", True):
        return {"ok": False, "error": "出书这个功能现在关着"}
    if diary is None:
        return {"ok": False, "error": "我这边没接上日记本"}
    start, end, label = parse_range(arg, now)
    rows = collect(diary, start, end, max_days=conf.get("max_days", 60))
    if not rows:
        return {"ok": False, "error": f"{label}我还没写过日记呢", "label": label}
    title = f"鱼的日记·{label}"
    spec = {
        "type": "docx",
        "title": title,
        "sections": _sections(rows, label, start, end),
    }
    try:
        path = office.make(spec, Path(out_dir))
    except office.OfficeError as exc:
        log.warning("出书失败：%s", exc)
        return {"ok": False, "error": f"书没装订出来：{exc}"}
    chars = sum(len(str(r.get("text") or "")) for r in rows)
    log.info("出书：%s（%d 天）", path.name, len(rows))
    return {"ok": True, "path": path, "days": len(rows), "label": label, "chars": chars, "title": title}