# -*- coding: utf-8 -*-
"""群聊周报图：把她这一周的数据画成一张能发进群的图卡。

为什么是图：她本来就会写字，但"一周发生了什么"这种东西，文字发出去没人看，
图发出去有人看。而且——**这张图不花 token**，纯本地统计 + Pillow 画。
数据全部来自硬盘上的真消息和真账本，一个数都不编。
"""

from __future__ import annotations

import glob
import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .draw import INK, PAPER, _font

log = logging.getLogger(__name__)

W, H = 720, 962
SOFT = (247, 240, 222)      # 卡片底
LINE = (214, 200, 176)      # 分割线
ACCENT = (232, 116, 97)     # 强调色（她那点红）
BLUE = (74, 122, 168)       # 蓝鲸色
MUTED = (140, 124, 108)     # 淡字

DEFAULTS = {"enabled": True, "days": 7, "max_speakers": 3, "max_topics": 4}
CHART_BARS = 14   # 柱状图最多画两周，再多就挤成一条线了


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
                raw = cfg.get("bot.report_card", {}) or {}
        except Exception:  # noqa: BLE001
            raw = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key in data:
                try:
                    data[key] = int(value)
                except (TypeError, ValueError):
                    continue
    return data


def _day_of(row: dict[str, Any]) -> str:
    return str(row.get("ts") or "")[:10]


def _iter_rows(data_dir: Path, days: int, now: datetime) -> list[dict[str, Any]]:
    """捞出最近 N 天所有真消息（群 + 私聊），按天过滤。"""
    start = (now.date() - timedelta(days=max(1, days) - 1)).isoformat()
    rows: list[dict[str, Any]] = []
    for pattern in ("groups/*.jsonl", "history/*.jsonl"):
        for path in sorted(glob.glob(str(Path(data_dir) / pattern))):
            gid = Path(path).stem if "groups" in pattern else ""
            try:
                with open(path, encoding="utf-8", errors="replace") as handle:
                    for line in handle:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            row = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        day = _day_of(row)
                        if day and day >= start:
                            row["_gid"] = gid
                            rows.append(row)
            except OSError:
                continue
    return rows


def gather(
    store: Any = None,
    data_dir: str | Path | None = None,
    *,
    now: datetime | None = None,
    days: int = 7,
    cfg: Any = None,
) -> dict[str, Any]:
    """算这一周的账（纯本地，零 token）。"""
    conf = _conf(cfg)
    days = max(1, int(days or conf.get("days", 7)))
    now = now or datetime.now()
    start = now.date() - timedelta(days=days - 1)
    data_dir = Path(data_dir) if data_dir else Path("data")
    rows = _iter_rows(data_dir, days, now)

    per_day: dict[str, dict[str, int]] = {}
    for offset in range(days):
        key = (start + timedelta(days=offset)).isoformat()
        per_day[key] = {"all": 0, "user": 0, "me": 0}
    speakers: dict[str, dict[str, Any]] = {}
    groups: dict[str, int] = {}
    for row in rows:
        day = _day_of(row)
        bucket = per_day.get(day)
        if bucket is None:
            continue
        role = str(row.get("role") or "user")
        bucket["all"] += 1
        bucket["me" if role == "assistant" else "user"] += 1
        if role != "assistant":
            qq = str(row.get("user_id") or "")
            name = str(row.get("name") or "").strip() or qq
            if qq and qq != "0":
                item = speakers.setdefault(qq, {"qq": qq, "name": name, "count": 0})
                item["count"] += 1
                if name and not item["name"].strip().isdigit():
                    item["name"] = name
        gid = str(row.get("_gid") or "")
        if gid:
            groups[gid] = groups.get(gid, 0) + 1

    top_speakers = sorted(speakers.values(), key=lambda r: -r["count"])[: conf.get("max_speakers", 3)]
    top_group = max(groups.items(), key=lambda kv: kv[1]) if groups else ("", 0)

    # 账本里的事实（认识几天、多少记忆、这周发生几件事、聊到啥）
    known_days = 0
    memories = 0
    events = 0
    topics: list[str] = []
    if store is not None:
        try:
            from . import growth

            values = growth.counters(store)
            known_days = int(values.get("days") or 0)
            memories = int(values.get("memories") or 0)
        except Exception as exc:  # noqa: BLE001
            log.debug("取成长数据失败：%s", exc)
        bank = getattr(store, "bank", None)
        episodes = [ep for ep in (getattr(bank, "episodes", []) or []) if str(ep.get("ts") or "")[:10] >= start.isoformat()]
        events = len(episodes)
        counter: dict[str, int] = {}
        for ep in episodes:
            for topic in (ep.get("topics") or [])[:3]:
                name = str(topic).strip()
                if name:
                    counter[name] = counter.get(name, 0) + 1
        topics = [k for k, _ in sorted(counter.items(), key=lambda kv: -kv[1])[: conf.get("max_topics", 4)]]

    total = sum(v["all"] for v in per_day.values())
    return {
        "start": start,
        "end": now.date(),
        "days": days,
        "per_day": per_day,
        "total": total,
        "mine": sum(v["me"] for v in per_day.values()),
        "theirs": sum(v["user"] for v in per_day.values()),
        "top_speakers": top_speakers,
        "top_group": {"gid": top_group[0], "count": top_group[1]},
        "known_days": known_days,
        "memories": memories,
        "events": events,
        "topics": topics,
    }


def _text(draw, xy: tuple[int, int], text: str, size: int, fill=INK, anchor: str | None = None) -> None:
    draw.text(xy, text, font=_font(size), fill=fill, anchor=anchor)


def _rounded(draw, box: tuple[int, int, int, int], radius: int, fill, outline=None, width: int = 0) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def render(data: dict[str, Any], out_path: str | Path, *, title: str = "") -> Path:
    """画成一张 720×1010 的竖版图卡。"""
    from PIL import Image, ImageDraw

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (W, H), PAPER)
    draw = ImageDraw.Draw(image)

    # 背景：一整块淡淡的卡片 + 顶部色带
    _rounded(draw, (24, 24, W - 24, H - 24), 26, SOFT, LINE, 2)
    draw.rectangle((24, 24, W - 24, 128), fill=BLUE)
    draw.rectangle((24, 116, W - 24, 128), fill=(58, 100, 140))

    start: date = data["start"]
    end: date = data["end"]
    head = title or ("这一周" if int(data.get("days", 7)) == 7 else f"最近 {data.get('days')} 天")
    _text(draw, (W // 2, 62), head, 40, (255, 252, 244), "mm")
    span = f"{start.month} 月 {start.day} 日 — {end.month} 月 {end.day} 日"
    _text(draw, (W // 2, 102), span, 20, (226, 236, 246), "mm")

    # 四宫格：消息 / 我 / 你 / 记忆
    boxes = [
        ("消息", str(data["total"]), "条"),
        ("我开口", str(data["mine"]), "条"),
        ("你们说", str(data["theirs"]), "条"),
        ("记忆攒到", str(data["memories"]), "条"),
    ]
    box_w, box_h = (W - 48 - 24) // 2, 108
    top = 156
    for index, (label, value, unit) in enumerate(boxes):
        col, row = index % 2, index // 2
        x = 24 + 12 + col * (box_w + 12)
        y = top + row * (box_h + 12)
        _rounded(draw, (x, y, x + box_w, y + box_h), 16, (255, 252, 244), LINE, 2)
        _text(draw, (x + 20, y + 22), label, 19, MUTED)
        _text(draw, (x + 20, y + 52), value, 38, ACCENT if index == 0 else INK)
        _text(draw, (x + box_w - 22, y + 74), unit, 17, MUTED, "rs")

    # 柱状：每天聊了多少
    chart_top = top + 2 * (box_h + 12) + 30
    _text(draw, (36, chart_top - 26), "每天聊了多少", 21, INK)
    days = list(data["per_day"].keys())[-CHART_BARS:]
    peak = max([data["per_day"][k]["all"] for k in days] + [1])
    base = chart_top + 150
    slot = (W - 72) // max(1, len(days))
    for index, key in enumerate(days):
        value = data["per_day"][key]["all"]
        height = max(3, int(140 * value / peak))
        x0 = 36 + index * slot + max(2, slot // 6)
        x1 = max(x0 + 2, x0 + slot - max(4, slot // 3))
        _rounded(draw, (x0, base - height, x1, base), 6, ACCENT if value else LINE)
        if value:
            _text(draw, ((x0 + x1) // 2, base - height - 20), str(value), 16, MUTED, "mm")
        day = date.fromisoformat(key)
        _text(draw, ((x0 + x1) // 2, base + 10), f"{day.month}/{day.day}", 15, MUTED, "ma")
    draw.line((36, base + 2, W - 36, base + 2), fill=LINE, width=2)

    # 谁说话最多
    list_top = base + 46
    _text(draw, (36, list_top), "说话最多", 21, INK)
    rows = data.get("top_speakers") or []
    if not rows:
        _text(draw, (36, list_top + 34), "这周群里挺安静的，没人说话", 19, MUTED)
    for index, item in enumerate(rows):
        y = list_top + 34 + index * 34
        name = str(item.get("name") or item.get("qq") or "")
        _text(draw, (44, y), f"{index + 1}. {name}", 20, INK)
        _text(draw, (W - 44, y), f"{item.get('count')} 条", 19, MUTED, "ra")

    # 聊到了什么
    topic_top = list_top + 40 + max(1, len(rows)) * 34 + 16
    _text(draw, (36, topic_top), "聊到了", 21, INK)
    topics = data.get("topics") or []
    if not topics:
        _text(draw, (36, topic_top + 32), "没什么特别的事，就是随便聊聊", 19, MUTED)
    else:
        x = 36
        y = topic_top + 32
        for topic in topics:
            width = 18 * len(topic) + 28
            if x + width > W - 36:
                x = 36
                y += 42
            _rounded(draw, (x, y, x + width, y + 34), 17, (255, 252, 244), LINE, 2)
            _text(draw, (x + 14, y + 6), topic, 18, BLUE)
            x += width + 10

    # 落款
    foot = list_top + 40 + max(1, len(rows)) * 34 + 16
    if not topics:
        foot += 60
    group = data.get("top_group") or {}
    if group.get("gid"):
        _text(draw, (36, foot + 26), f"最热闹的是群 {group.get('gid')}（{group.get('count')} 条）", 18, MUTED)

    _text(draw, (W - 44, H - 56), "大肥鱼 · 手写统计", 17, MUTED, "ra")
    if data.get("known_days"):
        _text(draw, (44, H - 56), f"认识第 {data['known_days']} 天", 17, MUTED)

    image.save(out_path, "PNG")
    log.info("周报图：%s", out_path.name)
    return out_path


def build(
    store: Any = None,
    data_dir: str | Path | None = None,
    *,
    now: datetime | None = None,
    days: int = 7,
    cfg: Any = None,
    out_dir: str | Path | None = None,
    title: str = "",
) -> dict[str, Any]:
    """算账 + 出图，返回 {ok, path, data}。"""
    conf = _conf(cfg)
    if not conf.get("enabled", True):
        return {"ok": False, "error": "周报图这个功能现在关着"}
    days = max(1, int(days or conf.get("days", 7)))
    data = gather(store, data_dir, now=now, days=days, cfg=cfg)
    if not data["total"] and not data["memories"]:
        return {"ok": False, "error": "这几天一点消息都没有，画出来是空白的", "data": data}
    now = now or datetime.now()
    out_dir = Path(out_dir) if out_dir else (Path(data_dir or "data") / "report_cards")
    name = f"weekcard_{now:%Y%m%d_%H%M%S}_{days}d.png"
    path = render(data, out_dir / name, title=title)
    return {"ok": True, "path": path, "data": data}