"""MemoryBank 分片（机械拆出，逻辑未改）。"""

from __future__ import annotations

from ..affect_dynamics import tag as affect_tag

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


from . import helpers_core as hc
from .helpers_core import (  # noqa: F401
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


class MemPrompt:
    def context_for_prompt(
        self,
        query: str,
        now: datetime | None = None,
        include_personal: bool = True,
        *,
        budget: int | None = None,
        caps: dict[str, int] | None = None,
        core_limit: int | None = None,
        timeline_limit: int = 3,
        extra_blocks: Iterable[tuple[str, Iterable[str]]] | None = None,
        tail_title: str = "",
        line_guard: Callable[[str], bool] | None = None,
    ) -> str:
        """拼成给模型的记忆段落：**全项目唯一的记忆注入入口**。

        以前这里和 `MemoryHub.build_context()` 各切一份（这边 facts[:8] / episodes[:5]，
        那边 facts[:9] / eps[:6]），同一个 query 两条路召回的不是同一批记忆。
        现在配额只在 `hc.CONTEXT_CAPS` 里定义一次，hub 那边改成调这个方法、只把
        hub 独有的层（外部知识、技能、链接邻居）当 `extra_blocks` 传进来，
        `tail_title` 让它能把"最相关"补在最下面。

        `budget` 给了才按字符数截断（hub 带预算，bank 老调用方不带，行为不变）；
        `line_guard(row)` 返回 True 的行会整行丢掉（hub 对非主人 scope 脱敏用）。
        """
        now = now or datetime.now()
        cap = dict(hc.CONTEXT_CAPS)
        if caps:
            cap.update({str(k): int(v) for k, v in dict(caps).items()})
        with self.lock:
            core = self.core_items() if include_personal else []
            profile = self.profile_items() if include_personal else []

        # 候选池要大：池子小了常常被经历/日记挤占，最后只剩两条事实进提示词
        found = self.recall_hits(query, now=now, limit=48)
        # 相关度门槛：`match` 是"真的和这句话有词/标签交集"的那部分分数（不含重要性/新鲜度）。
        # 没有交集就整条丢掉——宁可这一轮不给记忆，也别念清单（阿明："几乎每一次都提到"）。
        min_match = float(getattr(self, "context_min_match", hc.CONTEXT_MIN_MATCH) or 0.0)
        if query and min_match > 0:
            found = [m for m in found if float(m.get("match", 0.0)) >= min_match]
        facts = [m for m in found if m["kind"] == "fact"][: cap["facts"]] if include_personal else []
        episodes = (
            [m for m in found if m["kind"] == "episode"][: cap["episodes"]] if include_personal else []
        )
        journals = (
            [m for m in found if m["kind"] == "journal"][: cap["journals"]] if include_personal else []
        )
        knowledge = [m for m in found if m["kind"] == "knowledge"][: cap["knowledge"]]

        # 模糊回忆：他这句话明显在"提旧事"、又一条都没检索到时，才从最近一周挑一条。
        # 按 query 的哈希定，不用 random —— 同一句话问两次召回不一样，她就"记不住事"了。
        asks_memory = bool(_MEMORY_ASK.search(normalize(query or ""))) or bool(
            _MEMORY_ASK.search(query or "")
        )
        if include_personal and asks_memory and not facts and not episodes:
            recent = [e for e in self.episodes if not e.get("archived")]
            if recent:
                from datetime import timedelta as _td

                cutoff = (now - _td(days=7)).date().isoformat()
                fresh = [e for e in recent if (e.get("ts") or "")[:10] >= cutoff]
                pool = fresh or recent[-20:]
                key = normalize(query or "")
                if key:
                    pick = pool[sum(ord(ch) for ch in key) % len(pool)]
                else:
                    pick = pool[-1]
                episodes.append({"text": pick.get("summary", ""), "ts": pick.get("ts"),
                                 "kind": "episode", "_fuzzy": True})

        blocks: list[str] = []
        emitted: set[str] = set()
        used = 0
        # 尾部（【最相关】）要先留位置，否则前面把预算吃满、最相关那三行永远进不来
        reserve_tail = 260

        def add(title: str, rows: Iterable[str], reserve: int = 0) -> None:
            nonlocal used
            kept: list[str] = []
            seen_now: set[str] = set()
            spent = 0
            head = len(title) + 2
            if budget is not None and used + reserve + head >= budget:
                return
            for raw in rows:
                row = str(raw).strip()
                if not row:
                    continue
                key = row.replace(" ", "")[:24]
                if key in emitted or key in seen_now:
                    continue
                if line_guard is not None and line_guard(row):
                    continue
                if budget is not None and used + reserve + head + spent + len(row) + 3 > budget:
                    break
                kept.append(row)
                seen_now.add(key)
                spent += len(row) + 3
            if not kept:
                return
            emitted.update(seen_now)
            used += head + spent
            blocks.append(title + "\n" + "\n".join(f"- {row}" for row in kept))

        if core:
            want = int(core_limit if core_limit is not None else hc.CONTEXT_CORE_LIMIT)
            want = max(1, min(want, hc.CONTEXT_CORE_LIMIT))
            kept = core[-want:]
            add("【我记得的几件小事】", (str(c["text"]) for c in kept), reserve=reserve_tail)
        if profile:
            add("【你记得的他】",
                (f"{p['key']}：{p['value']}" for p in profile[:8]), reserve=reserve_tail)
        if facts:
            # 2026-11-06：在外面学来的东西不能混进"关于他"的事实里，
            # 不然她会把 UP 主的观点当成他的喜好讲。分成两块 + 带出处标签。
            own_facts = [m for m in facts if origin_of(m) not in EXTERNAL_ORIGINS]
            heard = [m for m in facts if origin_of(m) in EXTERNAL_ORIGINS]
            if own_facts:
                add("【相关的事实】",
                    (str(m["text"])[:160] for m in own_facts), reserve=reserve_tail)
            if heard:
                add("【我从外面听来的（不是他说的）】",
                    (origin_tag(m) + str(m["text"])[:150] for m in heard),
                    reserve=reserve_tail)
        if episodes:
            add("【你们一起经历的】",
                (f"{(m.get('ts') or '')[:10]}：{origin_tag(m)}{str(m['text'])[:160]}"
                 for m in episodes),
                reserve=reserve_tail)
        if journals:
            add("【你写过的日记】",
                (f"{(m.get('ts') or '')[:10]}：{str(m['text'])[:160]}" for m in journals),
                reserve=reserve_tail)
        timeline = self.timeline_context(query, now, limit=max(1, int(timeline_limit) + 1))
        if timeline:
            head, _, body = timeline.partition("\n")
            rows = [ln[2:] if ln.startswith("- ") else ln for ln in body.split("\n") if ln.strip()]
            add(head.strip() or "【时间线记忆】", rows[: max(1, int(timeline_limit))], reserve=260)
        if knowledge:
            add("【你最近自己查到的】", (str(m["text"])[:120] for m in knowledge), reserve=reserve_tail)
        for title, rows in (extra_blocks or ()):
            if not title:
                continue
            add(str(title), rows, reserve=reserve_tail)
        if tail_title:
            # 兜底：前面各块都没装下的记忆，挑最相关的几行补在最下面
            add(str(tail_title), (str(m["text"])[:140] for m in found[:8]))

        if not blocks:
            return ""
        text = "\n\n".join(blocks)
        if budget is not None and len(text) > int(budget):
            text = text[: max(0, int(budget))]
        return text

    def stats(self) -> dict[str, Any]:
        with self.lock:
            active_facts = [f for f in self.facts if f.get("status") == "active"]
            active_eps = [e for e in self.episodes if not e.get("archived")]
            return {
                "facts": len(active_facts),
                "episodes": len(active_eps),
                "journal": len(self.journal),
                "knowledge": len(self.knowledge),
                "core": len(self.core),
                "profile": len(self.profile.get("items") or {}),
                "archived_episodes": len(self.episodes) - len(active_eps),
                "avg_strength": round(
                    sum(float(f.get("strength", 1.0)) for f in active_facts) / len(active_facts), 2
                )
                if active_facts
                else 0,
                "dir": str(self.dir),
            }

    def export(self) -> dict[str, Any]:
        with self.lock:
            facts = sorted(
                [f for f in self.facts if f.get("status") == "active"],
                key=lambda f: (float(f.get("importance", 0)), f.get("ts", "")),
                reverse=True,
            )[:150]
            episodes = sorted(
                [e for e in self.episodes if not e.get("archived")],
                key=lambda e: e.get("ts", ""),
                reverse=True,
            )[:100]
            return {
                "stats": self.stats(),
                "profile": self.profile_items(),
                "core": list(self.core),
                "facts": facts,
                "episodes": episodes,
                "journal": list(reversed(self.journal[-30:])),
                "knowledge": list(reversed(self.knowledge[-40:])),
            }

    def consolidation_candidates(self, count: int = 60) -> list[dict[str, Any]]:
        with self.lock:
            active = [e for e in self.episodes if not e.get("archived")]
            active.sort(key=lambda e: e.get("ts", ""))
            return active[:count]

    def known_texts(self, limit: int = 14) -> list[str]:
        with self.lock:
            core = [c["text"] for c in self.core]
            facts = sorted(
                [f for f in self.facts if f.get("status") == "active"],
                key=lambda f: (float(f.get("importance", 0)), f.get("ts", "")),
                reverse=True,
            )[:limit]
            return core + [f["text"] for f in facts]
