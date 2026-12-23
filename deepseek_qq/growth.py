# -*- coding: utf-8 -*-
"""养成系统：关系里程碑、每日快照、每周回顾。

不依赖任何插件，也不需要额外模型调用——全部从已有的 state / 记忆库里算。
数据落两处：
    data/growth.jsonl   每天一行快照（消息数、记忆数、关系深度、心情均值、主动次数）
    data/state.json     growth.milestones 记录已经达成过的里程碑，避免重复庆祝
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

# 里程碑：key -> (中文名, 需要达到的数值)
MILESTONES: dict[str, tuple[str, float]] = {
    "days_1": ("认识第 1 天", 1),
    "days_7": ("认识一周", 7),
    "days_30": ("认识一个月", 30),
    "days_100": ("认识一百天", 100),
    "days_300": ("认识三百天", 300),
    "days_365": ("认识一周年", 365),
    "msgs_100": ("聊满 100 条", 100),
    "msgs_500": ("聊满 500 条", 500),
    "msgs_1000": ("聊满 1000 条", 1000),
    "msgs_5000": ("聊满 5000 条", 5000),
    "mem_50": ("记忆攒到 50 条", 50),
    "mem_200": ("记忆攒到 200 条", 200),
    "mem_500": ("记忆攒到 500 条", 500),
    "depth_20": ("关系深度 0.2", 0.2),
    "depth_40": ("关系深度 0.4", 0.4),
    "depth_60": ("关系深度 0.6", 0.6),
    "depth_80": ("关系深度 0.8", 0.8),
}


def _start_date(store: Any, persona: dict[str, Any] | None = None) -> date | None:
    """她和他认识的那天：优先 state，其次 persona 里的时间线，最后用最早记忆兜底。"""
    raw = str((store.state.get("relationship_start") or "")).strip()
    if raw:
        try:
            return datetime.fromisoformat(raw[:10]).date()
        except ValueError as exc:
            _se.handle("growth.py::_start_date::1", exc, level="log")
    for item in ((persona or {}).get("life") or {}).get("timeline") or []:
        year = str(item.get("year") or "")
        event = str(item.get("event") or "")
        if "认识" in event or "在一起" in event:
            try:
                return date(int(year[:4]), 7, 1)
            except (ValueError, TypeError):
                continue
    bank = getattr(store, "bank", None)
    days = [
        str(ep.get("ts") or "")[:10]
        for ep in (getattr(bank, "episodes", []) or [])
        if str(ep.get("ts") or "")
    ]
    if days:
        try:
            return datetime.fromisoformat(min(days)).date()
        except ValueError:
            return None
    return None


def counters(store: Any) -> dict[str, float]:
    """当前的关键数值，既是里程碑的输入，也是周报/成长页的数据。"""
    bank = getattr(store, "bank", None)
    human = store.state.get("human") or {}
    facts = [f for f in (getattr(bank, "facts", []) or []) if f.get("status") == "active"]
    episodes = [e for e in (getattr(bank, "episodes", []) or []) if not e.get("archived")]
    journal = list(getattr(bank, "journal", []) or [])
    core = list(getattr(bank, "core", []) or [])
    start = _start_date(store)
    days = (date.today() - start).days + 1 if start else 0
    return {
        "days": float(max(0, days)),
        "messages": float(human.get("relationship_messages") or 0),
        "memories": float(len(facts) + len(episodes) + len(journal) + len(core)),
        "facts": float(len(facts)),
        "episodes": float(len(episodes)),
        "journal": float(len(journal)),
        "depth": float(human.get("relationship_depth") or 0),
        "start": start.isoformat() if start else "",
    }


def check_milestones(store: Any, persona: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """返回这一次新达成的里程碑（并写进 state，避免重复庆祝）。"""
    values = counters(store)
    growth = store.state.setdefault("growth", {})
    done: list[str] = list(growth.get("milestones") or [])
    fresh: list[dict[str, Any]] = []
    field_of = {
        "days": "days",
        "msgs": "messages",
        "mem": "memories",
        "depth": "depth",
    }
    for key, (label, need) in MILESTONES.items():
        if key in done:
            continue
        prefix = key.split("_")[0]
        value = values.get(field_of.get(prefix, ""), 0)
        if value >= need:
            done.append(key)
            fresh.append({"key": key, "label": label, "value": round(value, 3)})
    if fresh:
        growth["milestones"] = done
        growth["last_unlock_at"] = datetime.now().isoformat(timespec="seconds")
        try:
            store.save_state()
        except Exception as exc:  # noqa: BLE001
            log.warning("保存里程碑失败：%s", exc)
        log.info("新达成里程碑：%s", "、".join(item["label"] for item in fresh))
    return fresh


def snapshot_path(data_dir: Path) -> Path:
    return Path(data_dir) / "growth.jsonl"


def take_snapshot(store: Any, data_dir: Path, now: datetime | None = None) -> dict[str, Any]:
    """每天记一行快照；同一天重复调用只更新最后一行。"""
    now = now or datetime.now()
    today = now.date().isoformat()
    mood = store.state.get("mood") or {}
    values = counters(store)
    row = {
        "date": today,
        "at": now.isoformat(timespec="seconds"),
        "messages": int(values["messages"]),
        "memories": int(values["memories"]),
        "depth": round(values["depth"], 3),
        "valence": round(float(mood.get("valence") or 0), 3),
        "energy": round(float(mood.get("energy") or 0), 3),
        "proactive": int((store.state.get("daily") or {}).get("proactive") or 0),
        "days": int(values["days"]),
    }
    path = snapshot_path(data_dir)
    rows: list[dict[str, Any]] = []
    try:
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict) and item.get("date") != today:
                    rows.append(item)
    except OSError:
        rows = []
    rows.append(row)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows[-400:]) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        log.warning("写成长快照失败：%s", exc)
    return row


def history(data_dir: Path, days: int = 30) -> list[dict[str, Any]]:
    path = snapshot_path(data_dir)
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            rows.append(item)
    return rows[-max(1, days):]


def _week_range(now: datetime) -> tuple[date, date]:
    """最近 7 天（含今天）。"""
    end = now.date()
    return end - timedelta(days=6), end


def weekly_report(store: Any, data_dir: Path, now: datetime | None = None) -> str:
    """她自己这一周的回顾，纯本地统计，不花 token。"""
    now = now or datetime.now()
    start, end = _week_range(now)
    rows = [r for r in history(data_dir, 60) if str(r.get("date") or "") >= start.isoformat()]
    values = counters(store)
    today_msgs = int(values["messages"])

    if rows:
        first, last = rows[0], rows[-1]
        msg_delta = int(last.get("messages") or 0) - int(first.get("messages") or 0)
        mem_delta = int(last.get("memories") or 0) - int(first.get("memories") or 0)
        depth_delta = round(float(last.get("depth") or 0) - float(first.get("depth") or 0), 3)
        valences = [float(r.get("valence") or 0) for r in rows]
    else:
        msg_delta = mem_delta = 0
        depth_delta = 0.0
        valences = []

    bank = getattr(store, "bank", None)
    recent_eps = [
        ep
        for ep in (getattr(bank, "episodes", []) or [])
        if not ep.get("archived") and str(ep.get("ts") or "")[:10] >= start.isoformat()
    ]
    topics: dict[str, int] = {}
    for ep in recent_eps:
        for topic in (ep.get("topics") or [])[:3]:
            name = str(topic).strip()
            if name:
                topics[name] = topics.get(name, 0) + 1
    top_topics = [k for k, _ in sorted(topics.items(), key=lambda kv: -kv[1])[:4]]

    lines = [
        f"【这周回顾】{start.strftime('%m-%d')} ~ {end.strftime('%m-%d')}",
        f"- 我们认识第 {int(values['days'])} 天",
        f"- 这周多了 {max(0, msg_delta)} 条对话，记忆攒到 {int(values['memories'])} 条（+{max(0, mem_delta)}）",
        f"- 一共发生 {len(recent_eps)} 件记下来的事",
    ]
    if valences:
        avg = sum(valences) / len(valences)
        trend = "比之前开心" if avg > 0.15 else "有点闷" if avg < -0.15 else "还算平稳"
        lines.append(f"- 我的心情：平均 {avg:+.2f}，{trend}")
    if depth_delta:
        lines.append(f"- 关系深度 {values['depth']:.2f}（这周 {depth_delta:+.2f}）")
    if top_topics:
        lines.append("- 聊得最多：" + "、".join(top_topics))
    growth = store.state.get("growth") or {}
    done = [MILESTONES[k][0] for k in (growth.get("milestones") or []) if k in MILESTONES]
    if done:
        lines.append("- 已经攒下的里程碑：" + "、".join(done[-4:]))
    lines.append(f"- 到现在一共 {today_msgs} 条消息")
    return "\n".join(lines)


def summary_text(store: Any, persona: dict[str, Any] | None = None) -> str:
    """`/成长` 用的简短版。"""
    values = counters(store)
    growth = store.state.get("growth") or {}
    done = [MILESTONES[k][0] for k in (growth.get("milestones") or []) if k in MILESTONES]
    lines = [
        f"认识 {int(values['days'])} 天（{values['start'] or '日子忘了问'}）",
        f"聊了 {int(values['messages'])} 条消息",
        f"记着 {int(values['memories'])} 条事（事实 {int(values['facts'])} · 经历 {int(values['episodes'])} · 日记 {int(values['journal'])}）",
        f"关系深度 {values['depth']:.2f}",
    ]
    if done:
        lines.append("里程碑：" + "、".join(done[-6:]))
    return "\n".join(lines)


def next_target(store: Any) -> dict[str, Any] | None:
    """下一个最近的里程碑，用来说“再聊 xx 条就到 xxx”。"""
    values = counters(store)
    growth = store.state.get("growth") or {}
    done = set(growth.get("milestones") or [])
    field_of = {"days": "days", "msgs": "messages", "mem": "memories", "depth": "depth"}
    best: dict[str, Any] | None = None
    for key, (label, need) in MILESTONES.items():
        if key in done:
            continue
        prefix = key.split("_")[0]
        value = float(values.get(field_of.get(prefix, ""), 0) or 0)
        remain = need - value
        if remain <= 0:
            continue
        if best is None or remain < best["remain"]:
            best = {"key": key, "label": label, "remain": remain, "need": need, "now": value}
    return best
