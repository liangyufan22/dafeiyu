# -*- coding: utf-8 -*-
"""她手边"真发生过的事"：主动开口时的候选由头。

为什么要有这个文件（2026-11-07 阿明的 B 方案）：
- 实测：她主动开口的 144 条里 **22% 在讲天气/心情/精力**，回话的 309 条只占 2.6%。
  病不是"生成得不好"，是 `mind._build_context()` 只给她时间/天气/状态/记忆，
  **手上没有任何具体的东西可讲**，于是只能报天气。
- 她其实有一堆料：B 站笔记/画面/听过的声音、日记、游戏账本、自己改的代码、
  在读的书、群里聊到的新鲜事、记忆里的约定——一个都没进过候选池。

这一层只做四件事，**零模型调用、不用外网**：
1. `collect()` 把上面那些散在各处的数据整理成 `Material` 卡片；
2. `pick()` 打分 + MMR 去冗余 + ε-greedy 轮换，挑出 2~3 张；
3. `prompt_block()` 拼成提示词里那一段【你今天真的接触过这些】；
4. `mark_used()` / `note_sent()` / `note_owner_reply()` / `stats()` 记账，
   用"他到底回没回"反过来调"哪类由头更好用"。

设计参考：IJCAI'23 主动对话综述（话题规划这一层）、Hinge 的数据（具体内容比空泛问候回复率高得多）。
"""
from __future__ import annotations

import json
import math
import random
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from . import voice_topics
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

# —— state 里的账本键 ——
USED_KEY = "talk_material_used"      # 用过的由头（anchor/kind/topics/at）
STAT_KEY = "talk_material_stats"     # {"items": [...], "pending": {...}}

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "k": 3,
    "fresh_hours": 72,
    "anchor_cooldown_hours": 24,
    "kind_cooldown_days": 3,
    "explore_eps": 0.15,
    "answer_minutes": 30,
    "sources": {
        "bili": True, "game": True, "diary": True, "code": True,
        "book": True, "group": True, "memory": True, "promise": True,
    },
    # 话题由头权重：数值越低越少被挑中。游戏只保留一点，不再霸占主动消息。
    "kind_weights": {"game": 0.20},
    # 按种类单独冷却：游戏用过一次后 7 天内不再当由头（全局冷却仍保留）。
    "kind_cooldowns": {"game": 7},
    # 同一条消息里最多带几张同一种由头；游戏最多 1 张。
    "max_per_kind": {"game": 1},
}

# 没统计之前每类由头的先验回复率（0~1）
KIND_PRIOR = {
    "bili": 0.50, "game": 0.45, "diary": 0.40, "code": 0.35,
    "book": 0.40, "group": 0.50, "memory": 0.55, "promise": 0.60,
}
KIND_LABEL = {
    "bili": "B站", "game": "游戏", "diary": "日记", "code": "自己改的代码",
    "book": "书", "group": "群里", "memory": "记着的事", "promise": "挂着的事",
}

MAX_USED = 200
MAX_ITEMS = 200
MAX_TEXT = 120
_WS = re.compile(r"\s+")


@dataclass(frozen=True)
class Material:
    """一张"她真经历过"的卡片。"""

    anchor: str
    kind: str
    text: str
    detail: str = ""
    ts: str = ""
    topics: tuple[str, ...] = ()
    private: bool = False

    def line(self, now: datetime | None = None) -> str:
        """写进提示词的一行：原文 + 一点补充（时间/来源）。"""
        body = _WS.sub(" ", self.text).strip()
        bits = [KIND_LABEL.get(self.kind, self.kind)]
        ago = _ago(self.ts, now)
        if ago:
            bits.append(ago)
        if self.detail:
            bits.append(_WS.sub(" ", self.detail).strip()[:40])
        return f"- {body[:MAX_TEXT]}（{'，'.join(bits)}）"


# ----------------------------------------------------------------- 小工具
def _parse(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value)[:19])
    except Exception:  # noqa: BLE001
        return None


def _ago(ts: str, now: datetime | None) -> str:
    at = _parse(ts)
    if at is None:
        return ""
    now = now or datetime.now()
    minutes = max(0.0, (now - at).total_seconds() / 60)
    if minutes < 60:
        return f"{int(minutes)} 分钟前"
    hours = minutes / 60
    if hours < 24:
        return f"{int(hours)} 小时前"
    return f"{int(hours // 24)} 天前"


def _hours_since(ts: Any, now: datetime) -> float:
    at = _parse(ts)
    if at is None:
        return 1e6
    return max(0.0, (now - at).total_seconds() / 3600)


def _cfg(raw: Any) -> dict[str, Any]:
    """读 bot.talk_material（Config 走点号路径，纯 dict 兼容旧写法）。"""
    sub = None
    if hasattr(raw, "get"):
        try:
            got = raw.get("bot.talk_material")
        except Exception:  # noqa: BLE001
            got = None
        if isinstance(got, dict):
            sub = got
    data = raw if isinstance(raw, dict) else {}
    if sub is None and isinstance(data.get("bot"), dict):
        sub = data["bot"].get("talk_material")
    if not isinstance(sub, dict):
        sub = data.get("talk_material") if isinstance(data.get("talk_material"), dict) else data
    out = dict(DEFAULT_CFG)
    out.update({k: v for k, v in (sub or {}).items() if k in DEFAULT_CFG})
    src = dict(DEFAULT_CFG["sources"])
    if isinstance((sub or {}).get("sources"), dict):
        src.update({k: bool(v) for k, v in sub["sources"].items() if k in src})
    out["sources"] = src
    # 配置里这些键允许写 "auto"；进入计算前换成稳定的默认值，避免
    # float("auto") 把整条挑由头链路打崩（以前会在 _material_cards 里静默变空）。
    for key in ("k", "fresh_hours", "anchor_cooldown_hours",
                "kind_cooldown_days", "explore_eps", "answer_minutes"):
        value = out.get(key)
        try:
            out[key] = int(value) if key == "k" else float(value)
        except (TypeError, ValueError):
            out[key] = DEFAULT_CFG[key]
    for name in ("kind_weights", "kind_cooldowns", "max_per_kind"):
        base = dict(DEFAULT_CFG[name])
        raw_map = (sub or {}).get(name)
        if isinstance(raw_map, dict):
            for key, value in raw_map.items():
                if key not in KIND_LABEL:
                    continue
                try:
                    base[key] = float(value) if name != "max_per_kind" else int(value)
                except (TypeError, ValueError):
                    continue
        out[name] = base
    return out


def _clip(text: str, limit: int = MAX_TEXT) -> str:
    body = _WS.sub(" ", str(text or "")).strip()
    return body[:limit]


def _first(row: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
        if isinstance(value, (int, float)) and value:
            return str(value)
    return ""



def _store_dir(store: Any) -> Path:
    """数据目录：优先 data_dir，其次 history_dir 的上一层，最后当前目录。"""
    direct = getattr(store, "data_dir", None)
    if direct:
        return Path(direct)
    hist = getattr(store, "history_dir", None)
    if hist:
        return Path(hist).parent
    return Path(".")

# ----------------------------------------------------------------- 采集器
def _from_bili(now: datetime, store: Any, hours: float) -> list[Material]:
    cards: list[Material] = []
    state = getattr(store, "state", {}) or {}
    rows = [r for r in (state.get("bili_learn_log") or []) if isinstance(r, dict)]
    for row in rows[-8:]:
        if _hours_since(row.get("at"), now) > hours:
            continue
        title = _first(row, "title", "topic")
        summary = _first(row, "summary", "idea")
        bvid = _first(row, "bvid")
        if not (title or summary):
            continue
        text = f"《{title}》{summary}" if title and summary else (title or summary)
        cards.append(
            Material(
                anchor=bvid or f"bili:{title[:20]}",
                kind="bili",
                text=_clip(text),
                detail="B站看的",
                ts=str(row.get("at") or ""),
                topics=voice_topics.topics_of(f"{title} {summary}", 6),
            )
        )
    return cards


def _from_diary(now: datetime, store: Any, hours: float) -> list[Material]:
    data_dir = _store_dir(store)
    folder = data_dir / "diary"
    if not folder.is_dir():
        return []
    cards: list[Material] = []
    for path in sorted(folder.glob("*.md"), reverse=True)[:3]:
        day = path.stem
        try:
            body = path.read_text(encoding="utf-8", errors="replace").strip()
        except Exception:  # noqa: BLE001
            continue
        if not body:
            continue
        line = ""
        for piece in body.splitlines():
            piece = piece.strip().lstrip("#").strip()
            if len(piece) >= 8:
                line = piece
                break
        if not line:
            continue
        when = f"{day}T12:00:00"
        if _hours_since(when, now) > max(hours, 96):
            continue
        cards.append(
            Material(
                anchor=f"diary:{day}",
                kind="diary",
                text=_clip(f"我在{day}的日记里写了：{line}", 110),
                detail="我自己写的日记",
                ts=when,
                topics=voice_topics.topics_of(line, 6),
                private=True,
            )
        )
    return cards


def _from_game(now: datetime, store: Any, hours: float) -> list[Material]:
    path = _store_dir(store) / "play.jsonl"
    if not path.is_file():
        return []
    cards: list[Material] = []
    rows: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(row, dict):
                rows.append(row)
    except Exception:  # noqa: BLE001
        return []
    for row in rows[-4:][::-1]:
        if _hours_since(row.get("at"), now) > max(hours, 48):
            continue
        # 真实浏览器没开成、退回本地引擎的那局，不能当“我真的玩了这局”说；
        # 否则会把 fallback 的模拟分数包装成真游戏经历。
        if str(row.get("mode") or "") == "local-fallback":
            continue
        game = _first(row, "game")
        if not game:
            continue
        detail = _first(row, "detail")
        score = row.get("score")
        text = f"刚才自己玩了局{game}，{detail or ('拿了 ' + str(score) + ' 分')}"
        cards.append(
            Material(
                anchor=f"game:{game}:{str(row.get('at') or '')[:10]}",
                kind="game",
                text=_clip(text, 90),
                detail=f"{score} 分" if score else "",
                ts=str(row.get("at") or ""),
                topics=voice_topics.topics_of(f"{game} {detail}", 5),
            )
        )
    return cards


def _from_code(now: datetime, store: Any, hours: float) -> list[Material]:
    path = _store_dir(store) / "self_dev" / "audit.jsonl"
    if not path.is_file():
        return []
    cards: list[Material] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
    except Exception:  # noqa: BLE001
        return []
    seen: set[str] = set()
    # 只有真正写进去的代码才算“我改了自己的程序”。
    # write_failed / rollback / tests / mood / persona / smoke 都不是成功改代码；
    # 以前 write_failed 也会被包装成“我自己动了自己的程序”，等于把失败说成做过。
    success_actions = {"write", "patch"}
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(row, dict):
            continue
        if _hours_since(row.get("at"), now) > max(hours, 96):
            continue
        action = _first(row, "action")
        reason = _first(row, "reason")
        if action not in success_actions or not reason:
            continue
        if action in seen:
            continue
        seen.add(action)
        cards.append(
            Material(
                anchor=f"code:{action}:{str(row.get('at') or '')[:10]}",
                kind="code",
                text=_clip(f"这两天我自己动了自己的程序：{reason}", 90),
                detail="我改的代码",
                ts=str(row.get("at") or ""),
                topics=voice_topics.topics_of(reason, 5),
                private=True,
            )
        )
        if len(cards) >= 2:
            break
    return cards


def _current_real_book(store: Any) -> dict[str, Any] | None:
    """书库里确实有文件、而且真正被打开过的当前书，才算“在读”。

    以前的版本只看 persona.reading.current：只要人设写着“重读《龙族》”，
    就会生成一张“我在重读《龙族》”的真经历卡；书库是空的也照发。
    2026-11-27 主人核实：没给她装过《龙族》电子版。所以这里只认
    data/books/index.json 里 current_id 指向的书，并且 chapters_path
    必须真实存在、非空，才算她手头真有书。
    """
    root = _store_dir(store) / "books"
    try:
        index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(index, dict):
        return None
    books = [b for b in (index.get("books") or []) if isinstance(b, dict)]
    if not books:
        return None
    current_id = str(index.get("current_id") or "")
    book = next((b for b in books if str(b.get("id") or "") == current_id), None)
    if book is None:
        return None
    rel = str(book.get("chapters_path") or "")
    if not rel:
        return None
    parsed = root / rel
    try:
        if not parsed.is_file() or parsed.stat().st_size <= 0:
            return None
    except OSError:
        return None
    return book


def _from_book(now: datetime, store: Any, hours: float, persona: Any = None) -> list[Material]:
    book = _current_real_book(store)
    if not book:
        return []
    title = str(book.get("title") or "").strip().replace("《", "").replace("》", "")
    if not title:
        return []
    last_read = str(book.get("last_read_at") or "").strip()
    # 没打开过、或早于素材新鲜期的书，不当成“今天在读”
    if not last_read or _hours_since(last_read, now) > hours:
        return []
    return [
        Material(
            anchor=f"book:{str(book.get('id') or title)[:16]}",
            kind="book",
            text=_clip(f"我在看《{title}》，看到一半还没缓过来", 90),
            detail="在读的书",
            ts=now.isoformat(timespec="seconds"),
            topics=voice_topics.topics_of(title, 5),
            private=True,
        )
    ]


def _from_group(now: datetime, store: Any, hours: float) -> list[Material]:
    folder = _store_dir(store) / "groups"
    if not folder.is_dir():
        return []
    cards: list[Material] = []
    span = min(hours, 6.0)
    for path in folder.glob("*.jsonl"):
        rows: list[dict[str, Any]] = []
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
        except Exception:  # noqa: BLE001
            continue
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(row, dict) and row.get("role") == "user":
                rows.append(row)
        for row in rows[::-1]:
            if _hours_since(row.get("ts"), now) > span:
                continue
            text = _first(row, "text")
            if len(text) < 12 or text.startswith("["):
                continue
            if any(k in text for k in ("哈哈哈", "草", "？", "?", "http")):
                continue
            cards.append(
                Material(
                    anchor=f"group:{path.stem}:{str(row.get('ts') or '')[:16]}",
                    kind="group",
                    text=_clip(f"群里有人提到：{text}", 100),
                    detail="群里聊到的",
                    ts=str(row.get("ts") or ""),
                    topics=voice_topics.topics_of(text, 5),
                    private=True,
                )
            )
            break
        if len(cards) >= 2:
            break
    return cards


def _from_memory(now: datetime, store: Any, hours: float, hub: Any = None) -> list[Material]:
    if hub is None:
        return []
    cards: list[Material] = []
    try:
        hits = hub.recall(
            hub.owner_scope(), "最近发生的事 说好的事 计划 一起做过", limit=6, reinforce=False
        )
    except Exception:  # noqa: BLE001
        return []
    for hit in hits:
        text = str(getattr(hit, "text", "") or "").strip()
        if len(text) < 12:
            continue
        # 只让经过准入的 verified/user_stated/legacy 记忆当由头；
        # unverified（模型编的经历）和 quarantined（已确认假）不进主动素材。
        try:
            from . import grounding
            item = (getattr(hit, "extra", {}) or {}).get("item") or {}
            if item and not grounding.memory_visible(item):
                continue
        except Exception as exc:  # noqa: BLE001
            _se.handle("talk_material.py::_from_memory::1", exc, level="silent")
        ts = str(getattr(hit, "ts", "") or "")
        if _hours_since(ts, now) > max(hours, 24 * 14):
            continue
        cards.append(
            Material(
                anchor=f"memory:{text[:16]}",
                kind="memory",
                text=_clip(f"我还记着：{text}", 100),
                detail="记忆里的事",
                ts=ts,
                topics=voice_topics.topics_of(text, 5),
                private=True,
            )
        )
    return cards


def _from_promise(now: datetime, store: Any, hours: float) -> list[Material]:
    state = getattr(store, "state", {}) or {}
    rows = state.get("reminders") or []
    cards: list[Material] = []
    if isinstance(rows, dict):
        rows = [{"text": k, "at": v} for k, v in rows.items()]
    for row in list(rows)[-6:]:
        if isinstance(row, str):
            text, at = row, ""
        elif isinstance(row, dict):
            text = _first(row, "text", "what", "title")
            at = str(row.get("at") or row.get("due") or "")
        else:
            continue
        if len(text) < 6:
            continue
        cards.append(
            Material(
                anchor=f"promise:{text[:14]}",
                kind="promise",
                text=_clip(f"我记着要提醒你：{text}", 100),
                detail="你交代的提醒",
                ts=at,
                topics=voice_topics.topics_of(text, 5),
                private=True,
            )
        )
    return cards


def collect(
    now: datetime | None = None,
    *,
    store: Any = None,
    cfg: Any = None,
    hub: Any = None,
    persona: Any = None,
    limit_hours: float | None = None,
) -> list[Material]:
    """把散落各处的"她真经历过的"收成卡片。任何一路出错都不影响别的路。"""
    now = now or datetime.now()
    conf = _cfg(cfg)
    if not conf.get("enabled", True):
        return []
    hours = float(limit_hours if limit_hours is not None else conf.get("fresh_hours", 72))
    src = conf.get("sources") or {}
    jobs: list[tuple[str, Any]] = [
        ("bili", lambda: _from_bili(now, store, hours)),
        ("game", lambda: _from_game(now, store, hours)),
        ("diary", lambda: _from_diary(now, store, hours)),
        ("code", lambda: _from_code(now, store, hours)),
        ("book", lambda: _from_book(now, store, hours, persona)),
        ("group", lambda: _from_group(now, store, hours)),
        ("memory", lambda: _from_memory(now, store, hours, hub)),
        ("promise", lambda: _from_promise(now, store, hours)),
    ]
    cards: list[Material] = []
    for name, job in jobs:
        if not src.get(name, True):
            continue
        try:
            cards.extend(job() or [])
        except Exception:  # noqa: BLE001
            continue
    out: list[Material] = []
    seen: set[str] = set()
    for card in cards:
        if not card.anchor or card.anchor in seen or len(card.text) < 6:
            continue
        seen.add(card.anchor)
        out.append(card)
    return out


# ----------------------------------------------------------------- 打分与挑选
def _used_rows(state: dict[str, Any], now: datetime, *, hours: float) -> list[dict[str, Any]]:
    rows = [r for r in (state.get(USED_KEY) or []) if isinstance(r, dict)]
    out = []
    for row in rows:
        if _hours_since(row.get("at"), now) <= hours:
            out.append(row)
    return out


def used_anchors(state: dict[str, Any], now: datetime, *, hours: float | None = None) -> set[str]:
    conf = _cfg(state.get("config") or {})
    span = float(hours if hours is not None else conf.get("anchor_cooldown_hours", 24))
    return {str(r.get("anchor") or "") for r in _used_rows(state, now, hours=span)}


def kind_recent(state: dict[str, Any], now: datetime, *, days: float = 3.0) -> set[str]:
    return {str(r.get("kind") or "") for r in _used_rows(state, now, hours=days * 24)}


def kind_rates(state: dict[str, Any], now: datetime | None = None, *, days: float = 30.0) -> dict[str, dict[str, float]]:
    """各类由头近 N 天的使用次数与回复率。"""
    now = now or datetime.now()
    stats = state.get(STAT_KEY) or {}
    items = [r for r in (stats.get("items") or []) if isinstance(r, dict)]
    out: dict[str, dict[str, float]] = {}
    for row in items:
        if _hours_since(row.get("at"), now) > days * 24:
            continue
        kind = str(row.get("kind") or "")
        if not kind:
            continue
        cell = out.setdefault(kind, {"used": 0.0, "replied": 0.0})
        cell["used"] += 1
        if row.get("replied"):
            cell["replied"] += 1
    for kind, cell in out.items():
        cell["rate"] = cell["replied"] / max(1.0, cell["used"]) if cell["used"] >= 2 else KIND_PRIOR.get(kind, 0.45)
    return out


def _score(card: Material, now: datetime, state: dict[str, Any], conf: dict[str, Any], rates: dict[str, dict[str, float]]) -> float:
    fresh = math.exp(-_hours_since(card.ts, now) / 48.0) if card.ts else 0.35
    used = _used_rows(state, now, hours=conf.get("kind_cooldown_days", 3) * 24)
    novel = 0.15 if card.anchor in {str(r.get("anchor") or "") for r in used} else 1.0
    topic_set = set(card.topics)
    relate = 0.0
    try:
        recent_texts = [str(i.get("text") or "") for i in (state.get("say_log") or [])[-6:]]
    except Exception:  # noqa: BLE001
        recent_texts = []
    for text in recent_texts:
        if not topic_set:
            break
        share = len(topic_set & set(voice_topics.topics_of(text, 12)))
        if share:
            relate = max(relate, min(1.0, share / 3.0))
    shareability = 1.0 if any(ch in card.text for ch in ("？", "?", "还差", "没缓过来", "居然", "才", "又")) else 0.55
    emo = 0.75 if any(w in card.text for w in ("笑", "气", "慌", "难受", "喜欢", "惊", "崩", "哭")) else 0.5
    rate = rates.get(card.kind, {}).get("rate", KIND_PRIOR.get(card.kind, 0.45))
    weight = float((conf.get("kind_weights") or {}).get(card.kind, 1.0))
    return weight * (
        0.28 * fresh
        + 0.26 * novel
        + 0.18 * relate
        + 0.16 * shareability
        + 0.12 * emo
        + 0.10 * float(rate)
    )


def pick(
    cards: Iterable[Material],
    now: datetime | None = None,
    *,
    state: dict[str, Any] | None = None,
    cfg: Any = None,
    k: int | None = None,
    rng: random.Random | None = None,
) -> list[Material]:
    """挑 2~3 张：打分 → 冷却过滤 → MMR 去冗余 → 偶尔探索没试过的种类。"""
    now = now or datetime.now()
    conf = _cfg(cfg)
    state = state if isinstance(state, dict) else {}
    rng = rng or random.Random()
    k = int(k if k is not None else conf.get("k", 3))
    pool = [c for c in cards if c and c.text]
    if not pool:
        return []

    used = used_anchors(state, now, hours=float(conf.get("anchor_cooldown_hours", 24)))
    cold = kind_recent(state, now, days=float(conf.get("kind_cooldown_days", 3)))
    for kind, days in (conf.get("kind_cooldowns") or {}).items():
        try:
            if kind_recent(state, now, days=float(days)):
                cold.add(str(kind))
        except (TypeError, ValueError):
            continue
    rates = kind_rates(state, now)

    fresh_pool = [c for c in pool if c.anchor not in used]
    if fresh_pool:
        pool = fresh_pool

    scored = sorted(
        ((_score(c, now, state, conf, rates), c) for c in pool), key=lambda x: x[0], reverse=True
    )
    # 冷却中的种类：降到后面，但不彻底排除（否则没料可说了）
    scored.sort(key=lambda x: (1 if x[1].kind in cold else 0, -x[0]))

    picked: list[Material] = []
    # ε-greedy：偶尔挑一个"近几天没当过由头"的种类，别总是 B 站
    if scored and float(conf.get("explore_eps", 0.15)) > 0:
        if rng.random() < float(conf.get("explore_eps", 0.15)):
            explore = [c for _, c in scored if c.kind not in cold]
            if explore:
                chosen = rng.choice(explore)
                picked.append(chosen)

    lam = 0.7
    max_per_kind = conf.get("max_per_kind") or {}
    while len(picked) < k:
        best: tuple[float, Material] | None = None
        for score, card in scored:
            if card in picked:
                continue
            cap = int(max_per_kind.get(card.kind, 10))
            if sum(1 for chosen in picked if chosen.kind == card.kind) >= cap:
                continue
            sim = 0.0
            for other in picked:
                sim = max(sim, voice_topics.overlap(card.text, other.text))
            value = lam * score - (1 - lam) * sim
            if best is None or value > best[0]:
                best = (value, card)
        if best is None:
            break
        picked.append(best[1])
    return picked


def prompt_block(cards: list[Material], now: datetime | None = None) -> str:
    """提示词里的那一段：【你今天真的接触过这些】。"""
    if not cards:
        return ""
    lines = [c.line(now) for c in cards]
    return (
        "【你今天真的接触过这些】\n"
        + "\n".join(lines)
        + "\n（这些是你手上真有的东西。想找他说点什么，就从这里面挑一件说清是什么，别报天气。"
        "注意：标着“记忆里的事/你交代的提醒”的，是你记着的事或待办，不是今天刚发生的；"
        "别把计划、提醒、想象说成刚刚经历。）"
    )


# ----------------------------------------------------------------- 记账
def mark_used(state: dict[str, Any], cards: list[Material], now: datetime | None = None) -> None:
    """记下这次拿哪些当了由头（供 24h 锚点冷却 / 3 天种类冷却）。"""
    now = now or datetime.now()
    rows = [r for r in (state.get(USED_KEY) or []) if isinstance(r, dict)]
    for card in cards:
        rows.append(
            {
                "anchor": card.anchor,
                "kind": card.kind,
                "topics": list(card.topics)[:6],
                "at": now.isoformat(timespec="seconds"),
            }
        )
    state[USED_KEY] = rows[-MAX_USED:]


def note_sent(
    state: dict[str, Any],
    text: str,
    cards: list[Material],
    now: datetime | None = None,
    *,
    where: str = "private",
) -> None:
    """她主动开口了：挂一条"等他回没回"。"""
    now = now or datetime.now()
    mark_used(state, cards, now)
    stats = state.get(STAT_KEY) if isinstance(state.get(STAT_KEY), dict) else {}
    items = [r for r in (stats.get("items") or []) if isinstance(r, dict)]
    items.append(
        {
            "at": now.isoformat(timespec="seconds"),
            "text": _clip(text, 100),
            "kind": cards[0].kind if cards else "",
            "anchor": cards[0].anchor if cards else "",
            "kinds": [c.kind for c in cards],
            "where": where,
            "replied": False,
            "reply_after_sec": None,
        }
    )
    stats["items"] = items[-MAX_ITEMS:]
    stats["pending"] = {
        "at": now.isoformat(timespec="seconds"),
        "text": _clip(text, 100),
        "kinds": [c.kind for c in cards],
        # 关键：不只记“她开了口”，还要记“她本来要讲哪一件”。
        # 对方回“你说”时，话轮逻辑靠这个锚点接下去，不能再去最近说说里随机抓。
        "material": _clip(cards[0].text, 160) if cards else "",
        "materials": [
            {
                "anchor": c.anchor,
                "kind": c.kind,
                "text": _clip(c.text, 160),
                "topics": list(c.topics)[:6],
            }
            for c in cards[:3]
        ],
    }
    state[STAT_KEY] = stats


def pending(
    state: dict[str, Any],
    now: datetime | None = None,
    *,
    max_age_minutes: float = 180.0,
) -> dict[str, Any]:
    """读取她最近一次主动开口留下的“待讲事项”。

    超过 TTL 就不返回：避免两天前一句“有空听我扯两句”突然被“你说”激活。
    """
    stats = state.get(STAT_KEY)
    if not isinstance(stats, dict):
        return {}
    row = stats.get("pending")
    if not isinstance(row, dict) or not row:
        return {}
    now = now or datetime.now()
    at = _parse(row.get("at"))
    if at is None:
        return {}
    if (now - at).total_seconds() > max(0.0, float(max_age_minutes)) * 60:
        return {}
    return dict(row)


def clear_pending(state: dict[str, Any]) -> None:
    """这一件已经讲完：清掉锚点，下一轮从她刚说出口的话继续。"""
    stats = state.get(STAT_KEY)
    if not isinstance(stats, dict):
        return
    stats.pop("pending", None)
    state[STAT_KEY] = stats


def note_owner_reply(
    state: dict[str, Any],
    now: datetime | None = None,
    *,
    cfg: Any = None,
    keep: bool = False,
) -> bool:
    """他回话了：把挂着的那条记成"回了"，回报率会进 kind 的权重。"""
    now = now or datetime.now()
    conf = _cfg(cfg)
    stats = state.get(STAT_KEY)
    if not isinstance(stats, dict):
        return False
    pending = stats.get("pending")
    if not isinstance(pending, dict):
        return False
    if keep:
        # “你说/啥事”只是把话头交回来，还没消费掉她本来要讲的事。
        # 这里不能 pop，否则下一轮就丢了主动开口时存的锚点。
        pending["last_ack_at"] = now.isoformat(timespec="seconds")
        stats["pending"] = pending
        state[STAT_KEY] = stats
        return False
    at = _parse(pending.get("at"))
    if at is None:
        stats.pop("pending", None)
        return False
    delta = (now - at).total_seconds()
    if delta > float(conf.get("answer_minutes", 30)) * 60:
        stats.pop("pending", None)
        return False
    for row in reversed([r for r in (stats.get("items") or []) if isinstance(r, dict)]):
        if row.get("at") == pending.get("at"):
            row["replied"] = True
            row["reply_after_sec"] = int(delta)
            break
    stats.pop("pending", None)
    return True


def stats(state: dict[str, Any], now: datetime | None = None, *, limit: int = 10) -> dict[str, Any]:
    """控制台面板要的东西。"""
    now = now or datetime.now()
    data = state.get(STAT_KEY) if isinstance(state.get(STAT_KEY), dict) else {}
    items = [r for r in (data.get("items") or []) if isinstance(r, dict)]
    recent = [
        {
            "at": r.get("at", ""),
            "text": r.get("text", ""),
            "kind": r.get("kind", ""),
            "kinds": r.get("kinds", []),
            "replied": bool(r.get("replied")),
            "reply_after_sec": r.get("reply_after_sec"),
        }
        for r in items[-int(limit):][::-1]
    ]
    rates = kind_rates(state, now)
    table = [
        {
            "kind": kind,
            "label": KIND_LABEL.get(kind, kind),
            "used": int(cell.get("used", 0)),
            "replied": int(cell.get("replied", 0)),
            "rate": round(float(cell.get("rate", 0)) * 100, 1),
        }
        for kind, cell in sorted(rates.items(), key=lambda kv: -kv[1].get("rate", 0))
    ]
    answered = [r for r in items if r.get("replied")]
    return {
        "ok": True,
        "total": len(items),
        "replied": len(answered),
        "reply_rate": round(100.0 * len(answered) / max(1, len(items)), 1),
        "recent": recent,
        "kinds": table,
        "pending": data.get("pending") or {},
        "used_recent": len(_used_rows(state, now, hours=24)),
    }