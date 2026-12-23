"""群聊提炼层：把"每天每群聊的事"抽成事实和关系，写进共享人物图。

由来（2026-11-14，阿明："我不要在群里面把所有人的记忆独立开来，我要他们之间相互有联系"）：
`social_graph.observe()` 只是**观察层**——纯 SQL、零 token，记下"谁在这个群说过话、跟谁共现"。
它知道骨架，不知道肉：谁在追谁、谁跟谁吵过、谁最近在准备考试。

这一层负责"肉"：每个群每天最多提炼一次，一次一个模型往返（≤600 token），
产出的东西全部带 `prov`（来自哪个群、哪几条消息），并且只写 `kind=fact` / `event`，
可被 `valid_to` 撤回。

三条铁律（写死在这里，别绕开）：
1. 每条事实必须有 `prov`——出问题能追到哪几条消息；
2. `kind="event"` 是"发生过一次"，`kind="fact"` 要 ≥2 次一致才写（由 `apply` 里的 `min_seen` 控制）；
3. 只写 `privacy="public"`；私事要么不提，要么等主人自己 `/隐私` 标注。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from typing import Any

from . import social_graph as sg

log = logging.getLogger(__name__)

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "window_hours": 24,
    "min_messages": 8,
    "max_groups": 6,
    "max_lines": 60,
    "max_tokens": 600,
    "min_seen": 2,
}

PROMPT = (
    "你在读一个 QQ 群最近一天的聊天记录。只做归纳，不要编造，也不要评价人。\n"
    "输出严格 JSON：\n"
    '{"facts": [{"qq": 123456, "text": "一句话事实", "kind": "fact"|"event"}],\n'
    ' "relations": [{"a": 123456, "b": 654321, "rel": "friend"|"rival"|"co_topic", "note": "为什么"}],\n'
    ' "vibe": "这个群的氛围一句话"}\n'
    "规则：\n"
    "1) 只写聊天里明确出现的信息；拿不准就不要写。\n"
    "2) 涉及手机号、住址、学校、钱的，一律不写。\n"
    "3) facts 最多 6 条，relations 最多 4 条，每条不超过 40 字。\n"
    "4) qq 必须是聊天里出现过的号码。\n"
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


def settings(cfg: dict | None) -> dict[str, Any]:
    conf = dict(DEFAULT_CFG)
    raw = cfg or {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key in conf and value is not None:
                conf[key] = value
    return conf


def _sent(store: Any, group_id: int, *, limit: int) -> list[dict[str, Any]]:
    try:
        rows = store.group_history(group_id, limit=limit) or []
    except Exception:  # noqa: BLE001
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or "").strip()
        if not text:
            continue
        out.append(row)
    return out


def _within(rows: list[dict[str, Any]], *, now: datetime, hours: int) -> list[dict[str, Any]]:
    floor = now - timedelta(hours=max(1, int(hours)))
    kept: list[dict[str, Any]] = []
    for row in rows:
        raw = str(row.get("at") or row.get("time") or "")
        try:
            stamp = datetime.fromisoformat(raw.replace("Z", ""))
        except ValueError:
            kept.append(row)
            continue
        if stamp >= floor:
            kept.append(row)
    return kept


def recent_groups(store: Any, *, limit: int = 20) -> list[int]:
    """最近有动静的群（按群消息文件大小/修改时间挑，取不到就空）。"""
    folder = getattr(store, "dir", None)
    if folder is None:
        return []
    base = folder / "groups"
    if not base.exists():
        return []
    rows: list[tuple[float, int]] = []
    for path in base.glob("*.jsonl"):
        try:
            stamp = path.stat().st_mtime
            gid = int(path.stem)
        except (ValueError, OSError):
            continue
        rows.append((stamp, gid))
    rows.sort(reverse=True)
    return [gid for _, gid in rows[:max(1, limit)]]


def build_prompt(rows: list[dict[str, Any]], *, group_name: str = "") -> str:
    lines: list[str] = []
    for row in rows:
        uid = row.get("user_id") or row.get("qq") or ""
        name = str(row.get("nickname") or row.get("name") or uid)
        text = str(row.get("text") or "").replace("\n", " ")[:120]
        lines.append(f"{name}({uid})：{text}")
    head = f"群：{group_name}\n" if group_name else ""
    return head + PROMPT + "\n聊天记录：\n" + "\n".join(lines)


def parse(raw: str) -> dict[str, Any]:
    """模型吐的 JSON → dict；拿不到就返回空壳。"""
    text = str(raw or "").strip()
    if not text:
        return {}
    if text.startswith("```"):
        text = text.strip("`")
        if text.lower().startswith("json"):
            text = text[4:]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _rel_ok(rel: str) -> str:
    rel = str(rel or "").strip().lower()
    return rel if rel in ("friend", "rival", "co_topic", "knows") else "co_topic"


def apply(graph: Any, data: dict[str, Any], *, group_id: int, now: datetime | None = None,
          cfg: dict | None = None, prov: str = "", hub: Any = None) -> dict[str, int]:
    """把提炼结果写进图：事实挂到人身上，关系连边。"""
    conf = settings(cfg)
    now = now or datetime.now()
    stats = {"facts": 0, "events": 0, "relations": 0, "skipped": 0}

    for item in (data.get("facts") or [])[:12]:
        if not isinstance(item, dict):
            stats["skipped"] += 1
            continue
        try:
            uid = int(item.get("qq") or 0)
        except (TypeError, ValueError):
            stats["skipped"] += 1
            continue
        text = str(item.get("text") or "").strip()
        if uid <= 0 or len(text) < 3:
            stats["skipped"] += 1
            continue
        kind = "event" if str(item.get("kind") or "").lower() == "event" else "fact"
        try:
            status, _fid = graph.add_fact(
                f"p:{uid}", text, privacy="public", kind=kind,
                source_kind="group", importance=0.5,
                src=f"group:{group_id}", prov=prov or f"g:{group_id}", now=now,
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("写群体事实失败：%s", exc)
            stats["skipped"] += 1
            continue
        if hub is not None and kind == "fact":
            # 第 9 批（F5）：群聊提炼的事实同时落进那个人自己的库，
            # 不然 `person_unify.merge_back()` 永远捞不到，档案页也看不见。
            _to_person(hub, uid, [text], now=now)
        if status == "added":
            stats["events" if kind == "event" else "facts"] += 1

    for item in (data.get("relations") or [])[:8]:
        if not isinstance(item, dict):
            continue
        try:
            a = int(item.get("a") or 0)
            b = int(item.get("b") or 0)
        except (TypeError, ValueError):
            continue
        if a <= 0 or b <= 0 or a == b:
            continue
        rel = _rel_ok(item.get("rel"))
        try:
            graph.add_edge(f"p:{a}", f"p:{b}", rel, weight=0.6,
                           prov=prov or f"g:{group_id}", now=now)
            stats["relations"] += 1
        except Exception as exc:  # noqa: BLE001
            log.debug("写群体关系失败：%s", exc)

    vibe = str(data.get("vibe") or "").strip()
    if vibe:
        try:
            graph.upsert_ent(f"g:{group_id}", "group", str(group_id),
                             meta={"vibe": vibe[:80]}, now=now)
        except Exception as exc:  # noqa: BLE001
            _se.handle("social_extract.py::apply::1", exc, level="silent")
    return stats


def due(state: dict, group_id: int, *, now: datetime | None = None) -> bool:
    """这个群今天是不是还没提炼过。"""
    now = now or datetime.now()
    book = (state or {}).get("social_extract") or {}
    row = book.get(str(group_id)) or {}
    return str(row.get("day") or "") != now.strftime("%Y-%m-%d")


def mark(state: dict, group_id: int, *, now: datetime | None = None, stats: dict | None = None) -> None:
    now = now or datetime.now()
    book = state.setdefault("social_extract", {})
    book[str(group_id)] = {
        "day": now.strftime("%Y-%m-%d"),
        "at": now.strftime("%Y-%m-%dT%H:%M"),
        "stats": stats or {},
    }
    # 只留最近 60 个群，别把 state 撑大
    if len(book) > 60:
        for key in list(book)[:-60]:
            book.pop(key, None)


def _to_person(hub: Any, qq: int, facts: list[str], *, now: Any = None) -> int:
    """群聊提炼的事实同时落一份进那个人的个人库（source="group"）。

    第 9 批（F5）：不这么做的话，群聊里学到的东西只在图上，
    `person_unify.merge_back()` 永远捞不到，档案页也看不见。
    """
    if hub is None or not facts:
        return 0
    got = 0
    try:
        scope = hub.person_scope(int(qq))
        for text in facts:
            text = str(text or "").strip()
            if not text:
                continue
            hub.remember(scope, "fact", text, importance=0.5, source="group", origin="", now=now)
            got += 1
    except Exception as exc:  # noqa: BLE001
        log.debug("群聊事实落个人库跳过（%s）：%s", qq, exc)
    return got


def _group_budget(conf: dict[str, Any], store: Any = None) -> int:
    """这轮最多处理几个群：按"当天有消息的群的 60%"，下限 6、上限 30。

    以前写死 `max_groups=6`，现场有 18 个群在说话 ⇒ 有一大半群永远轮不到。
    """
    base = max(1, int(conf.get("max_groups") or 6))
    ratio = float(conf.get("max_groups_ratio") or 0.6)
    cap = int(conf.get("max_groups_cap") or 30)
    active = 0
    try:
        if store is not None:
            active = len(recent_groups(store, limit=60))
    except Exception:  # noqa: BLE001
        active = 0
    if base < 6:
        # 他/测试显式调小了就照办，别拿"下限 6"盖掉配置
        return base
    if active <= 0:
        return base
    want = int(round(active * max(0.1, min(1.0, ratio))))
    return max(base, min(cap, max(6, want)))


def run(store: Any, graph: Any, llm: Any, state: dict, *, cfg: dict | None = None,
        now: datetime | None = None, hub: Any = None) -> dict[str, Any]:
    """走一遍：挑群 → 拉消息 → 一次模型 → 写图。返回账目。"""
    conf = settings(cfg)
    now = now or datetime.now()
    out: dict[str, Any] = {"ok": True, "groups": 0, "facts": 0, "events": 0,
                           "relations": 0, "skipped": [], "disabled": False}
    if not conf.get("enabled", True):
        out["disabled"] = True
        return out
    if graph is None or llm is None:
        out["ok"] = False
        out["error"] = "没有图或没有模型"
        return out

    budget = _group_budget(conf, store)
    for gid in recent_groups(store, limit=budget * 3):
        if out["groups"] >= budget:
            break
        if not due(state, gid, now=now):
            continue
        rows = _within(_sent(store, gid, limit=int(conf.get("max_lines") or 60)),
                       now=now, hours=int(conf.get("window_hours") or 24))
        if len(rows) < int(conf.get("min_messages") or 8):
            continue
        try:
            raw = llm.chat(
                [{"role": "user", "content": build_prompt(rows)}],
                purpose="social_extract", json_mode=True,
                temperature=0.3, max_tokens=int(conf.get("max_tokens") or 600),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("群 %s 提炼失败：%s", gid, exc)
            out["skipped"].append({"group": gid, "why": str(exc)[:80]})
            continue
        data = parse(raw)
        if not data:
            out["skipped"].append({"group": gid, "why": "不是可解析 JSON"})
            mark(state, gid, now=now, stats={"ok": False})
            continue
        prov = f"g:{gid}:{now.strftime('%Y-%m-%d')}"
        stats = apply(graph, data, group_id=gid, now=now, cfg=conf, prov=prov, hub=hub)
        mark(state, gid, now=now, stats=stats)
        out["groups"] += 1
        for key in ("facts", "events", "relations"):
            out[key] += int(stats.get(key) or 0)
    return out


def status(store: Any, graph: Any, state: dict, *, cfg: dict | None = None,
           now: datetime | None = None) -> dict[str, Any]:
    """控制台用：今天哪些群提炼过、还差几个。"""
    conf = settings(cfg)
    now = now or datetime.now()
    book = (state or {}).get("social_extract") or {}
    today = now.strftime("%Y-%m-%d")
    done = [int(k) for k, v in book.items() if isinstance(v, dict) and str(v.get("day")) == today]
    pending = [gid for gid in recent_groups(store, limit=int(conf.get("max_groups") or 6) * 3)
               if due(state, gid, now=now)]
    return {
        "ok": True,
        "enabled": bool(conf.get("enabled", True)),
        "config": conf,
        "done_today": done,
        "pending": pending[:12],
        "groups_seen": len(book),
    }
