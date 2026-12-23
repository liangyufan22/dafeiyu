"""记忆库：常量与工具在 helpers_core.py，管理与拼提示词分在 memory_parts/。"""

from __future__ import annotations

from .affect_dynamics import tag as affect_tag

import json
import logging
import math
import re
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable
from .memory_parts.helpers_core import (  # noqa: F401
    log,
    FACT_CATEGORIES,
    MAX_FACTS,
    MAX_EPISODES,
    MAX_JOURNAL,
    MAX_CORE,
    MAX_KNOWLEDGE,
    _prune,
    CONTEXT_CAPS,
    CONTEXT_CORE_LIMIT,
    CONTEXT_MIN_MATCH,
    _TIMELINE_STOP,
    _MATCH_STOP,
    _MEMORY_ASK,
    CONTEXT_POOL,
    _CONTEXT_CONFIGURED,
    configure,
    context_settings,
    _CJK_RUN,
    _LATIN,
    normalize,
    tokens,
    SYNONYM_GROUPS,
    _TAG_INDEX,
    TAG_WEIGHT,
    GROUP_NOISE_PENALTY,
    EXTERNAL_ORIGINS,
    ORIGIN_LABEL,
    EXTERNAL_PENALTY,
    origin_of,
    origin_tag,
    _is_group_noise,
    tags_of,
    _similar,
    _recency,
    _new_id,
    _load_list,
    _write,
    _write_list,
    _why_line,
)


def _prompt_visible(item: dict[str, Any]) -> bool:
    """记忆是否允许进入提示词：unverified/quarantined 只存档，不注入。"""
    try:
        from . import grounding

        return grounding.memory_visible(item)
    except Exception:  # noqa: BLE001
        return True
from . import adaptive
from .memory_parts import helpers_core as _hc
from .memory_parts.manage import MemManage
from .memory_parts.prompt import MemPrompt


class MemoryBank(MemManage, MemPrompt):
    """记忆库：本文件留初始化/落盘/写入/检索，管理与拼提示词见 memory_parts/。"""

    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "memory"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.profile_path = self.dir / "profile.json"
        self.facts_path = self.dir / "facts.jsonl"
        self.episodes_path = self.dir / "episodes.jsonl"
        self.journal_path = self.dir / "journal.jsonl"
        self.knowledge_path = self.dir / "knowledge.jsonl"
        self.core_path = self.dir / "core.json"
        self.cursor_path = self.dir / "cursor.json"
        self.trash_path = self.dir / "trash.jsonl"
        self.lock = threading.RLock()

        self.profile: dict[str, Any] = self._load_profile()
        self.facts: list[dict[str, Any]] = _load_list(self.facts_path)
        self.episodes: list[dict[str, Any]] = _load_list(self.episodes_path)
        self.journal: list[dict[str, Any]] = _load_list(self.journal_path)
        self.knowledge: list[dict[str, Any]] = _load_list(self.knowledge_path)
        self.core: list[dict[str, Any]] = self._load_core()
        self.cursor: dict[str, int] = self._load_cursor()
        # 回收站：删掉/被合并掉的记忆先放这儿，面板上能一键撤销（以前是硬删，手一抖就没了）
        self._trash: list[dict[str, Any]] = _load_list(self.trash_path)
        # 检索索引缓存：以前 search() 每次都把全库 1000+ 条重新分词、重算 IDF，
        # 而每条消息要调它 2~4 次 —— 这就是"准备"阶段那 1~2 秒的来源。
        self._text_rev = 0
        self._idx_key: tuple | None = None
        self._idx_docs: list = []
        self._idx_tokens: list = []
        self._idx_idf: dict = {}
        self._idx_tags: list = []
        self._idx_tag_idf: dict = {}
        # 各 JSONL 上次由本实例写/读的时间戳：落盘前比一下，被别人改过就先合并再写
        self._mtimes: dict[Path, float] = {}
        self._remember_mtimes()
        self._migrate_legacy(Path(data_dir) / "memory.json")

    def _load_profile(self) -> dict[str, Any]:
        if not self.profile_path.exists():
            return {"items": {}, "updated_at": None}
        try:
            data = json.loads(self.profile_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("items", {})
                return data
        except json.JSONDecodeError:
            log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: memory_bank:L342 副路径，失败不影响本轮结果
        return {"items": {}, "updated_at": None}

    def _load_core(self) -> list[dict[str, Any]]:
        if not self.core_path.exists():
            return []
        try:
            data = json.loads(self.core_path.read_text(encoding="utf-8"))
            items = data.get("items") if isinstance(data, dict) else []
            return [i for i in (items or []) if isinstance(i, dict) and i.get("text")]
        except json.JSONDecodeError:
            return []

    def _load_cursor(self) -> dict[str, int]:
        if not self.cursor_path.exists():
            return {}
        try:
            data = json.loads(self.cursor_path.read_text(encoding="utf-8"))
            return {str(k): int(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except (json.JSONDecodeError, ValueError, TypeError):
            return {}

    def _migrate_legacy(self, legacy: Path) -> None:
        """旧版 data/memory.json 里的事实/片段，导入一次。"""
        if not legacy.exists() or self.facts or self.episodes:
            return
        try:
            data = json.loads(legacy.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        imported_facts = 0
        for fact in data.get("facts") or []:
            if isinstance(fact, dict) and fact.get("text"):
                self.add_fact(str(fact["text"]), importance=float(fact.get("importance", 0.6)))
                imported_facts += 1
        imported_eps = 0
        for ep in data.get("episodes") or []:
            if isinstance(ep, dict) and ep.get("summary"):
                self.add_episode(str(ep["summary"]), topics=ep.get("tags") or [])
                imported_eps += 1
        if imported_facts or imported_eps:
            self._save_all()
            legacy.rename(legacy.with_suffix(".migrated.json"))

    def _save_all(self) -> None:
        with self.lock:
            self._save_facts()
            self._save_episodes()
            self._save_journal()
            self._save_knowledge()
            self._save_core()
            self._save_profile()
            self._save_cursor()

    def _save_profile(self) -> None:
        _write(self.profile_path, self.profile)

    def _meta_paths(self) -> list[tuple[str, Path]]:
        return [
            ("facts", self.facts_path),
            ("episodes", self.episodes_path),
            ("journal", self.journal_path),
            ("knowledge", self.knowledge_path),
        ]

    def _remember_mtimes(self) -> None:
        for _, path in self._meta_paths():
            try:
                self._mtimes[path] = path.stat().st_mtime if path.exists() else 0.0
            except OSError:
                self._mtimes[path] = 0.0

    def _sync_from_disk(self, attr: str, path: Path) -> bool:
        """文件被别的实例（或别的进程）改过吗？改过就把两边合并进内存，返回 True。

        2026-11-06 修（审计②高危 §3.1）：以前保存是整文件重写、不 reload、没锁，
        两个 MemoryBank 同时开一个目录时，后写的把先写的整段覆盖掉 ——
        群聊摘要互通就是这么 0 落地的。这里按 id 求并集，谁的都不丢。
        """
        try:
            mtime = path.stat().st_mtime if path.exists() else 0.0
        except OSError:
            return False
        last = float(self._mtimes.get(path) or 0.0)
        if mtime <= last + 1e-6:
            return False
        disk = _load_list(path)
        mem = list(getattr(self, attr) or [])
        seen = {str((row or {}).get("id") or "") for row in disk}
        extra = [row for row in mem if str((row or {}).get("id") or "") not in seen]
        merged = disk + extra
        try:
            merged.sort(key=lambda row: str((row or {}).get("ts") or ""))
        except Exception:  # noqa: BLE001 - 没有 ts 的旧格式就保持原顺序
            log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: memory_bank:L438 副路径，失败不影响本轮结果
        setattr(self, attr, merged)
        self._text_rev = int(getattr(self, "_text_rev", 0) or 0) + 1
        self._mtimes[path] = mtime
        log.info(
            "记忆库 %s 被别的实例改过，已合并：磁盘 %d 条 + 本地新增 %d 条",
            path.name, len(disk), len(extra),
        )
        return True

    def _stamp(self, path: Path) -> None:
        try:
            self._mtimes[path] = path.stat().st_mtime if path.exists() else 0.0
        except OSError:
            self._mtimes[path] = 0.0

    def _save_facts(self, text_changed: bool = True) -> None:
        if text_changed:
            self._text_rev = int(getattr(self, "_text_rev", 0) or 0) + 1
        self._sync_from_disk("facts", self.facts_path)
        _write_list(self.facts_path, _prune(self.facts, _hc.MAX_FACTS))
        self._stamp(self.facts_path)

    def _save_episodes(self, text_changed: bool = True) -> None:
        if text_changed:
            self._text_rev = int(getattr(self, "_text_rev", 0) or 0) + 1
        self._sync_from_disk("episodes", self.episodes_path)
        _write_list(self.episodes_path, _prune(self.episodes, _hc.MAX_EPISODES))
        self._stamp(self.episodes_path)

    def _save_journal(self) -> None:
        self._text_rev = int(getattr(self, "_text_rev", 0) or 0) + 1
        self._sync_from_disk("journal", self.journal_path)
        _write_list(self.journal_path, self.journal[-_hc.MAX_JOURNAL:])
        self._stamp(self.journal_path)

    def _save_knowledge(self, text_changed: bool = True) -> None:
        if text_changed:
            self._text_rev = int(getattr(self, "_text_rev", 0) or 0) + 1
        self._sync_from_disk("knowledge", self.knowledge_path)
        _write_list(self.knowledge_path, self.knowledge[-_hc.MAX_KNOWLEDGE:])
        self._stamp(self.knowledge_path)

    def _save_core(self) -> None:
        _write(self.core_path, {"items": self.core})

    def _save_cursor(self) -> None:
        _write(self.cursor_path, self.cursor)

    def update_profile(self, updates: Any) -> int:
        if not isinstance(updates, dict):
            return 0
        changed = 0
        with self.lock:
            items = self.profile.setdefault("items", {})
            for key, value in updates.items():
                key = str(key).strip()[:20]
                value = str(value).strip()[:120]
                if not key or not value or value.lower() in ("未知", "不清楚", "none", "null"):
                    continue
                current = items.get(key)
                if isinstance(current, dict) and current.get("value") == value:
                    current["ts"] = datetime.now().isoformat(timespec="seconds")
                    continue
                items[key] = {
                    "value": value,
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "confidence": 0.8,
                }
                changed += 1
            if changed:
                self.profile["updated_at"] = datetime.now().isoformat(timespec="seconds")
                self._save_profile()
        return changed

    def profile_items(self) -> list[dict[str, Any]]:
        with self.lock:
            items = self.profile.get("items") or {}
            out = []
            for key, value in items.items():
                if isinstance(value, dict):
                    out.append({"key": key, "value": value.get("value", ""), "ts": value.get("ts")})
                elif value:
                    out.append({"key": key, "value": str(value), "ts": None})
            return out

    def add_core(self, text: str, reason: str = "") -> bool:
        text = (text or "").strip()[:160]
        if len(text) < 2:
            return False
        with self.lock:
            for item in self.core:
                if _similar(item["text"], text):
                    return False
            self.core.append(
                {"text": text, "reason": reason[:80], "ts": datetime.now().isoformat(timespec="seconds")}
            )
            self.core = self.core[-MAX_CORE:]
            self._save_core()
            return True

    def remove_core(self, keyword: str) -> int:
        key = normalize(keyword)
        if not key:
            return 0
        with self.lock:
            kept = [item for item in self.core if key not in normalize(item["text"])]
            removed = len(self.core) - len(kept)
            if removed:
                self.core = kept
                self._save_core()
            return removed

    def core_items(self) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.core)

    def add_fact(
        self,
        text: str,
        category: str = "其他",
        importance: float = 0.6,
        source: str = "chat",
        origin: str = "owner",
        verification: str | None = None,
    ) -> bool:
        text = re.sub(r"\s+", " ", (text or "").strip())[:180]
        if len(text) < 2:
            return False
        category = category if category in FACT_CATEGORIES else "其他"
        try:
            importance = max(0.0, min(1.0, float(importance)))
        except (TypeError, ValueError):
            importance = 0.6

        with self.lock:
            # 矛盾检测：新事实带否定/变化词时，把同类目的旧事实标为 superseded
            negative_markers = ("不喜欢", "讨厌", "戒了", "减肥", "以后不", "最近不", "不再", "变了", "改了")
            is_contradiction = any(m in text for m in negative_markers)
            stale: list[dict[str, Any]] = []
            for fact in self.facts:
                if fact.get("status") != "active":
                    continue
                if _similar(fact["text"], text):
                    fact["strength"] = min(4.0, float(fact.get("strength", 1.0)) + 0.35)
                    fact["importance"] = max(float(fact.get("importance", 0.5)), importance)
                    fact["last_recalled_at"] = datetime.now().isoformat(timespec="seconds")
                    if len(text) > len(fact["text"]):
                        fact["text"] = text
                    self._save_facts()
                    return False
                # 同类目且关键词重叠高，新的带否定词 → 旧的被取代
                if is_contradiction and fact.get("category") == category:
                    overlap = len(tokens(fact["text"]) & tokens(text))
                    if overlap >= 2:
                        stale.append(fact)
            # 被取代的记忆不删，只标 superseded 并记住"被哪条取代"（她以前怎么想的也值得留）
            fact_id = _new_id("f")
            stamp = datetime.now().isoformat(timespec="seconds")
            for fact in stale:
                fact["status"] = "superseded"
                fact["superseded_by"] = fact_id
                fact["superseded_at"] = stamp
            feeling = affect_tag(text)
            self.facts.append(
                {
                    "id": fact_id,
                    "text": text,
                    "category": category,
                    "importance": round(importance, 3),
                    "strength": 1.0,
                    "status": "active",
                    "source": source,
                    "origin": str(origin or "owner"),
                    "verification": str(verification or "legacy"),
                    "valence": feeling.get("valence", 0),
                    "arousal": feeling.get("arousal", 0),
                    "dominant": feeling.get("dominant", "neutral"),
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "last_recalled_at": None,
                    "recall_count": 0,
                }
            )
            self._save_facts()
            return True

    def forget(self, keyword: str) -> dict[str, int]:
        key = normalize(keyword)
        if not key:
            return {"facts": 0, "core": 0, "profile": 0, "knowledge": 0}
        with self.lock:
            kept = [f for f in self.facts if key not in normalize(f.get("text", ""))]
            removed_facts = len(self.facts) - len(kept)
            self.facts = kept
            kept_core = [c for c in self.core if key not in normalize(c.get("text", ""))]
            removed_core = len(self.core) - len(kept_core)
            self.core = kept_core
            kept_knowledge = [
                k
                for k in self.knowledge
                if key not in normalize(k.get("topic", "")) and key not in normalize(k.get("summary", ""))
            ]
            removed_knowledge = len(self.knowledge) - len(kept_knowledge)
            self.knowledge = kept_knowledge
            removed_profile = 0
            items = self.profile.get("items") or {}
            for k in list(items):
                value = items[k].get("value", "") if isinstance(items[k], dict) else str(items[k])
                if key in normalize(k) or key in normalize(value):
                    del items[k]
                    removed_profile += 1
            if removed_facts:
                self._save_facts()
            if removed_core:
                self._save_core()
            if removed_knowledge:
                self._save_knowledge()
            if removed_profile:
                self._save_profile()
            return {
                "facts": removed_facts,
                "core": removed_core,
                "profile": removed_profile,
                "knowledge": removed_knowledge,
            }

    def add_episode(
        self,
        summary: str,
        topics: Iterable[str] = (),
        importance: float = 0.6,
        kind: str = "session",
        mood: str = "",
        origin: str = "owner",
        verification: str | None = None,
    ) -> bool:
        summary = re.sub(r"\s+", " ", (summary or "").strip())[:400]
        if len(summary) < 4:
            return False
        with self.lock:
            for ep in self.episodes[-6:]:
                if _similar(ep.get("summary", ""), summary):
                    ep["strength"] = min(4.0, float(ep.get("strength", 1.0)) + 0.3)
                    return False
            # 检查 facts 里有没有相近的，有就不重复存 episode
            for fact in self.facts[-30:]:
                if fact.get("status") == "active" and _similar(fact.get("text", ""), summary):
                    fact["strength"] = min(4.0, float(fact.get("strength", 1.0)) + 0.2)
                    self._save_facts()
                    return False
            self.episodes.append(
                {
                    "id": _new_id("e"),
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "summary": summary,
                    "topics": [str(t)[:20] for t in (topics or [])][:6],
                    "importance": round(max(0.0, min(1.0, float(importance))), 3),
                    "strength": 1.0,
                    "kind": kind,
                    "mood": mood,
                    "origin": str(origin or "owner"),
                    "verification": str(verification or "legacy"),
                    "archived": False,
                    "recall_count": 0,
                    "last_recalled_at": None,
                }
            )
            self._save_episodes()
            return True

    def archive_episodes(self, ids: Iterable[str]) -> int:
        wanted = set(ids)
        count = 0
        with self.lock:
            for ep in self.episodes:
                if ep.get("id") in wanted:
                    ep["archived"] = True
                    count += 1
            if count:
                self._save_episodes()
        return count

    def active_episodes(self) -> list[dict[str, Any]]:
        with self.lock:
            return [e for e in self.episodes if not e.get("archived")]

    def add_journal(self, text: str, date: str | None = None,
                    verification: str | None = None) -> bool:
        text = (text or "").strip()[:500]
        if len(text) < 4:
            return False
        date = date or datetime.now().date().isoformat()
        with self.lock:
            for entry in self.journal[-8:]:
                if entry.get("date") == date and _similar(entry.get("text", ""), text):
                    return False
            self.journal.append(
                {
                    "id": _new_id("j"),
                    "date": date,
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "text": text,
                    "verification": str(verification or "legacy"),
                }
            )
            self._save_journal()
            return True

    def recent_journal(self, limit: int = 5) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.journal[-limit:])

    def add_knowledge(
        self,
        topic: str,
        summary: str,
        source: str = "",
        importance: float = 0.6,
    ) -> bool:
        topic = re.sub(r"\s+", " ", (topic or "").strip())[:80]
        summary = re.sub(r"\s+", " ", (summary or "").strip())[:600]
        if len(topic) < 2 or len(summary) < 10:
            return False
        with self.lock:
            for item in self.knowledge[-40:]:
                if _similar(item.get("topic", ""), topic):
                    item["summary"] = summary
                    item["source"] = source[:300]
                    item["ts"] = datetime.now().isoformat(timespec="seconds")
                    item["strength"] = min(4.0, float(item.get("strength", 1.0)) + 0.2)
                    self._save_knowledge()
                    return False
            self.knowledge.append(
                {
                    "id": _new_id("k"),
                    "topic": topic,
                    "summary": summary,
                    "source": source[:300],
                    "importance": round(max(0.0, min(1.0, float(importance))), 3),
                    "strength": 1.0,
                    "ts": datetime.now().isoformat(timespec="seconds"),
                    "recall_count": 0,
                    "last_recalled_at": None,
                }
            )
            self._save_knowledge()
            return True

    def recent_knowledge(self, limit: int = 5) -> list[dict[str, Any]]:
        with self.lock:
            return list(self.knowledge[-limit:])

    def knowledge_topics(self, limit: int = 12) -> list[str]:
        with self.lock:
            return [item.get("topic", "") for item in self.knowledge[-limit:]]

    def get_cursor(self, user_id: int) -> int:
        return int(self.cursor.get(str(user_id), 0))

    def set_cursor(self, user_id: int, value: int) -> None:
        with self.lock:
            self.cursor[str(user_id)] = max(0, int(value))
            self._save_cursor()

    def _documents(self) -> list[tuple[str, dict[str, Any], str]]:
        docs: list[tuple[str, dict[str, Any], str]] = []
        for fact in self.facts:
            if fact.get("status") == "active" and _prompt_visible(fact):
                docs.append(("fact", fact, f"{fact.get('text', '')} {fact.get('category', '')}"))
        for ep in self.episodes:
            if not ep.get("archived") and _prompt_visible(ep):
                docs.append(("episode", ep, f"{ep.get('summary', '')} {' '.join(ep.get('topics') or [])}"))
        for entry in self.journal:
            if _prompt_visible(entry):
                docs.append(("journal", entry, entry.get("text", "")))
        for item in self.knowledge:
            docs.append(("knowledge", item, f"{item.get('topic', '')} {item.get('summary', '')}"))
        return docs

    def recall_hits(
        self,
        query: str,
        now: datetime | None = None,
        limit: int = 24,
        *,
        reinforce: bool = True,
        kinds: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        """**唯一的检索实现**：同一个 query 只有一份命中集合。

        以前检索有两套（这里的 `search()` 和 `MemoryHub.recall()` 各算一遍 IDF），
        同一句话两条路径招回的记忆能不一样。现在 `context_for_prompt()` 拼提示词、
        `search()` 兼容老接口、`MemoryHub.recall()` 做分层，**全部走这里**。

        `kinds` 可以把候选收窄到某几类（hub 按 tier 取子集时用）；
        `reinforce=False` 只查不强化（面板/预览那类"看一眼"的调用）。
        每条命中都带 `item`（原始 dict），上层不用再去数组里翻。
        """
        now = now or datetime.now()
        wanted = None if kinds is None else set(kinds)
        with self.lock:
            docs = self._documents()
            if not docs:
                return []
            # 索引缓存：只要"文档集合/正文"没变就直接复用分词与 IDF
            key = (len(self.facts), len(self.episodes), len(self.knowledge),
                   len(self.journal), int(getattr(self, "_text_rev", 0) or 0))
            if self._idx_key == key and len(self._idx_tokens) == len(docs):
                doc_tokens, idf = self._idx_tokens, self._idx_idf
                doc_tags, tag_idf = self._idx_tags, self._idx_tag_idf
            else:
                doc_tokens = [tokens(text) for _, _, text in docs]
                doc_tags = [tags_of(text) for _, _, text in docs]
                df: Counter[str] = Counter()
                for ts in doc_tokens:
                    df.update(ts)
                total = len(docs)
                idf = {term: math.log((total + 1) / (count + 0.5)) for term, count in df.items()}
                tdf: Counter[str] = Counter()
                for tags in doc_tags:
                    tdf.update(tags)
                tag_idf = {tag: math.log((total + 1) / (count + 0.5)) for tag, count in tdf.items()}
                self._idx_key = key
                self._idx_tokens = doc_tokens
                self._idx_idf = idf
                self._idx_tags = doc_tags
                self._idx_tag_idf = tag_idf
            # 纯数字和口水词不参与"命中"判定（否则"12"能撞上所有带日期的记忆）
            q = {t for t in tokens(query) if not t.isdigit() and t not in _MATCH_STOP}
            q_tags = tags_of(query)
            weights = (adaptive.memory_score_weights() if adaptive.bound()
                       else {"overlap": 1.0, "cross": 1.0, "importance": 0.9,
                             "strength": 0.22, "freshness": 0.75,
                             "fallback_importance": 0.8, "fallback_freshness": 1.2,
                             "fallback_strength": 0.2})

            scored = []
            for (kind, item, text), dt, dtag in zip(docs, doc_tokens, doc_tags):
                if wanted is not None and kind not in wanted:
                    continue
                # 命中的实词按"词有多稀有"加权；长文按长度轻微折损，别让群聊长摘要通吃
                overlap = sum(idf.get(term, 0.0) for term in (q & dt)) if q else 0.0
                if overlap:
                    overlap /= 1.0 + max(0, len(dt) - 40) / 120.0
                # 同义 tag 命中：换一种说法也算想起来（"白米饭"↔"token"），越少见的 tag 越值钱
                cross = (
                    sum(tag_idf.get(tag, _hc.TAG_WEIGHT) for tag in (q_tags & dtag)) * _hc.TAG_WEIGHT
                    if q_tags else 0.0
                )
                importance = float(item.get("importance", 0.5))
                strength = min(4.0, float(item.get("strength", 1.0)))
                freshness = _recency(item.get("ts"), now)
                if q:
                    score = (overlap * weights["overlap"] + cross * weights["cross"]
                             + importance * weights["importance"]
                             + strength * weights["strength"] + freshness * weights["freshness"])
                    # 群聊摘要只是"当时的热闹"，问到她自己的事时不该排在最前
                    if _is_group_noise(text):
                        score *= _hc.GROUP_NOISE_PENALTY
                    # 外面听来的（B 站/别人空间）不该压过他自己说过的事
                    if str(item.get("origin") or "") in EXTERNAL_ORIGINS:
                        score *= _hc.EXTERNAL_PENALTY
                else:
                    score = (importance * weights["fallback_importance"]
                             + freshness * weights["fallback_freshness"]
                             + strength * weights["fallback_strength"])
                scored.append((score, kind, item, float(overlap or 0.0) + float(cross or 0.0)))

            if not scored:
                return []
            scored.sort(key=lambda x: (x[0], x[2].get("ts", "")), reverse=True)
            selected = scored[: max(1, limit)]
            if reinforce:
                touched = [item for _score, _kind, item, _m in selected if "id" in item]
                if touched:
                    stamp = now.isoformat(timespec="seconds")
                    for item in touched:
                        item["strength"] = min(4.0, float(item.get("strength", 1.0)) + 0.1)
                        item["recall_count"] = int(item.get("recall_count", 0)) + 1
                        item["last_recalled_at"] = stamp
                    # 只改了 strength/recall_count，正文没变 → 不作废索引缓存
                    self._save_facts(text_changed=False)
                    self._save_episodes(text_changed=False)
                    self._save_knowledge(text_changed=False)

            return [
                {
                    "kind": kind,
                    "text": (
                        f"{item.get('topic')}：{item.get('summary')}"
                        if kind == "knowledge"
                        else (item.get("text") or item.get("summary") or "")
                    ),
                    "ts": item.get("ts"),
                    "score": round(score, 3),
                    # 只有"词/标签真的撞上了"的那部分分数——提示词配额按这个筛，
                    # 免得重要度高但跟这句话无关的记忆也占名额（她老翻旧账的机制原因）。
                    "match": round(float(match_score or 0.0), 3),
                    "category": item.get("category"),
                    "topics": item.get("topics"),
                    "topic": item.get("topic"),
                    "importance": item.get("importance"),
                    "origin": str(item.get("origin") or "owner"),
                    "item": item,
                }
                for score, kind, item, match_score in selected
            ]

    def search(self, query: str, now: datetime | None = None, limit: int = 24) -> list[dict[str, Any]]:
        """返回带分数的相关记忆；同时给命中的记忆做一次「回忆强化」。

        兼容投影：老调用方只要 text/score，不需要内部 `item`。
        """
        hits = self.recall_hits(query, now=now, limit=limit)
        return [
            {
                "kind": hit["kind"],
                "text": hit["text"],
                "ts": hit["ts"],
                "score": hit["score"],
                "category": hit["category"],
                "topics": hit["topics"],
                "topic": hit["topic"],
                "importance": hit["importance"],
                "origin": hit.get("origin") or "owner",
            }
            for hit in hits
        ]

    def timeline_context(self, query: str, now: datetime | None = None, limit: int = 8) -> str:
        """按“昨天/前天/上周/上次/最近”取带日期的记忆，避免只靠关键词命中。"""
        now = now or datetime.now()
        today = now.date()
        q = query or ""
        if "昨天" in q:
            start = end = today - timedelta(days=1)
            label = "昨天"
        elif "前天" in q:
            start = end = today - timedelta(days=2)
            label = "前天"
        elif "上周" in q:
            start, end = today - timedelta(days=14), today - timedelta(days=7)
            label = "上周"
        elif any(word in q for word in ("上次", "之前", "那天", "以前")):
            start, end = today - timedelta(days=30), today
            label = "之前"
        else:
            start, end = today - timedelta(days=3), today
            label = "最近"

        rows: list[tuple[str, str]] = []
        with self.lock:
            for ep in self.episodes:
                if ep.get("archived") or not _prompt_visible(ep):
                    continue
                day = str(ep.get("ts") or "")[:10]
                text = str(ep.get("summary") or ep.get("text") or "").strip()
                if day and text:
                    rows.append((day, text))
            for entry in self.journal:
                if not _prompt_visible(entry):
                    continue
                day = str(entry.get("date") or entry.get("ts") or "")[:10]
                text = str(entry.get("text") or "").strip()
                if day and text:
                    rows.append((day, text))
            for fact in self.facts:
                if fact.get("status") != "active" or not _prompt_visible(fact):
                    continue
                day = str(fact.get("ts") or "")[:10]
                text = str(fact.get("text") or "").strip()
                if day and text:
                    rows.append((day, text))

        picked = []
        seen = set()
        for day, text in sorted(rows, key=lambda item: item[0], reverse=True):
            try:
                d = datetime.fromisoformat(day).date()
            except ValueError:
                continue
            if not (start <= d <= end):
                continue
            key = text[:60]
            if key in seen:
                continue
            seen.add(key)
            picked.append((day, text))
        if not picked and label != "最近":
            # 时间点没记忆就退回最近，但明确标成最近，不假装是昨天
            picked = [(day, text) for day, text in sorted(rows, key=lambda item: item[0], reverse=True)][:limit]
            label = "最近"
        # 没点明时间（"最近"）的时候，只有真跟这句话有交集的行才端上来。
        # 以前这里无条件把最近三天的记忆贴进提示词，于是她"每轮都在提以前随口说的事"。
        if label == "最近" and q:
            q_tokens = {t for t in tokens(q) if t not in _TIMELINE_STOP}
            if q_tokens:
                picked = [
                    (day, text) for day, text in picked
                    if len(q_tokens & {t for t in tokens(text) if t not in _TIMELINE_STOP}) >= 2
                ]
            else:
                picked = []
        if not picked:
            return ""
        lines = [f"- {day[5:]}：{text[:140]}" for day, text in picked[:limit]]
        return f"【时间线记忆·{label}】\n" + "\n".join(lines)
