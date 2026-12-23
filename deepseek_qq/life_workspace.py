# -*- coding: utf-8 -*-
"""L1 全局工作区 v5：她此刻真正“注意到”的几件事。

v5 的改动（2026-12-09）：

- 工作区不再只收“消息”，而是把**外部世界**（B 站、日记、项目、空间、电脑、人物图）
  和**她刚做完的事**一起收进来；
- 每个候选带 privacy 档位，群聊渲染时 private 候选一律不可见；
- 旁听群消息按低 urgency 进入 percept，不再因为“没叫她”就完全看不见；
- 槽位从 6 个扩到 9 个：percept / world / memory / body / goal / social /
  question / project / identity，仍然只广播有限条，避免提示词膨胀。

依据仍然是 Global Workspace Theory / LIDA：认知不是把全部记忆摊开，
而是有限工作区里候选竞争、赢家广播。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any, Iterable

log = logging.getLogger(__name__)

MAX_SLOTS = {
    "percept": 4,
    "world": 3,
    "memory": 3,
    "body": 1,
    "goal": 1,
    "social": 1,
    "question": 2,
    "project": 1,
    "identity": 1,
}
TOTAL_MAX = 12
RECENT_LIMIT = 16

_WEIGHTS = {
    "urgency": 0.30,
    "relevance": 0.25,
    "novelty": 0.20,
    "confidence": 0.15,
    "relationship": 0.10,
}

# 这些是她自己的内部回声，不能当“新发生的事”再喂回工作区。
_ECHO_TYPES = ("thought", "reflection", "intention", "tick.", "note")


def _norm(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?~～…:：;；\"'“”‘’（）()\[\]【】]+", "", str(text or ""))


def _bigrams(text: str) -> set[str]:
    body = _norm(text)
    return {body[i:i + 2] for i in range(max(0, len(body) - 1))} or ({body} if body else set())


def _similar(a: str, b: str) -> float:
    ga, gb = _bigrams(a), _bigrams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def _num(value: Any, default: float = 0.5) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


class LifeWorkspace:
    """有限工作区：候选 → 竞争 → 每个槽位留赢家 → 全局最多 12 条广播。"""

    def __init__(self, store: Any, enabled: bool = True):
        self.store = store
        self.enabled = bool(enabled)
        self.data = store.state.setdefault("life", {})
        if not isinstance(self.data, dict):
            self.data = {}
            store.state["life"] = self.data
        self.ws = self.data.setdefault("workspace", {})
        if not isinstance(self.ws, dict):
            self.ws = {}
            self.data["workspace"] = self.ws
        self.ws.setdefault("slots", {})
        self.ws.setdefault("recent", [])
        self.ws.setdefault("updated_at", "")

    # ------------------------------------------------------------------ 候选
    def candidate(
        self,
        slot: str,
        content: str,
        *,
        source: str = "",
        evidence: Iterable[str] | None = None,
        urgency: float = 0.5,
        relevance: float = 0.5,
        novelty: float | None = None,
        confidence: float = 0.6,
        relationship: float = 0.5,
        privacy: str = "private",
        ts: str | None = None,
    ) -> dict[str, Any]:
        """构造一个候选；novelty 不给就按最近广播自动算。"""
        text = str(content or "").strip()
        if not text:
            return {}
        slot = str(slot or "percept")
        if slot not in MAX_SLOTS:
            slot = "percept"
        if novelty is None:
            recent_texts = [str(x.get("content") or "") for x in (self.ws.get("recent") or [])[-RECENT_LIMIT:]]
            novelty = 1.0 - max((_similar(text, x) for x in recent_texts), default=0.0)
        return {
            "slot": slot,
            "content": text[:700],
            "source": str(source or "")[:140],
            "evidence": [str(x)[:100] for x in (evidence or []) if str(x).strip()][:8],
            "urgency": round(_num(urgency), 3),
            "relevance": round(_num(relevance), 3),
            "novelty": round(_num(novelty), 3),
            "confidence": round(_num(confidence), 3),
            "relationship": round(_num(relationship), 3),
            "privacy": str(privacy or "private")[:20],
            "ts": str(ts or datetime.now().isoformat(timespec="seconds")),
        }

    @staticmethod
    def score(item: dict[str, Any]) -> float:
        return round(sum(_WEIGHTS[k] * _num(item.get(k)) for k in _WEIGHTS), 4)

    # ------------------------------------------------------------------ 输入
    def ingest_events(self, events: Iterable[dict[str, Any]], *, max_items: int = 6) -> int:
        """把最近事件变成 percept 候选；只收“世界发生的事”。"""
        if not self.enabled:
            return 0
        slots = self.ws.setdefault("slots", {})
        current = [x for x in (slots.get("percept") or []) if isinstance(x, dict)]
        seen = {str(x.get("source") or "") for x in current}
        added = 0
        for ev in events:
            if added >= max_items:
                break
            if not isinstance(ev, dict):
                continue
            kind = str(ev.get("type") or "")
            if kind.startswith(_ECHO_TYPES) or kind in ("tick.start", "tick.end", "note"):
                continue
            if kind == "message.out":
                continue
            text = str(ev.get("text") or "").strip()
            if not text:
                continue
            eid = str(ev.get("id") or "")
            source = f"{kind}:{eid}" if eid else kind
            if source in seen:
                continue
            meta = ev.get("meta") if isinstance(ev.get("meta"), dict) else {}
            ambient = bool(meta.get("ambient"))
            group_ev = str(ev.get("privacy") or "") == "group" or kind == "group.message"
            urgency = 0.62 if kind.startswith(("message", "group.message")) else 0.55
            relevance = 0.78 if kind.startswith(("message", "group.message")) else 0.55
            confidence = 0.9 if kind.startswith(("message", "action", "outcome")) else 0.7
            relationship = 0.78 if kind.startswith(("message", "group.message")) else 0.45
            if ambient:
                urgency = min(urgency, 0.42)
                relevance = min(relevance, 0.5)
                relationship = min(relationship, 0.5)
            if kind.startswith(("action", "outcome")):
                urgency = max(urgency, 0.68)
                relevance = max(relevance, 0.7)
            item = self.candidate(
                "percept",
                text,
                source=source,
                evidence=[eid] if eid else [],
                urgency=urgency,
                relevance=relevance,
                confidence=confidence,
                relationship=relationship,
                privacy="group" if group_ev else str(ev.get("privacy") or "private"),
                ts=str(ev.get("ts") or ""),
            )
            if item:
                current.append(item)
                seen.add(source)
                added += 1
        slots["percept"] = current[-MAX_SLOTS["percept"]:]
        return added

    def set_world(self, text: str, *, source: str = "world",
                  urgency: float = 0.55, privacy: str = "private") -> None:
        """外部世界卡：B 站/日记/项目/空间/电脑/人物，不是聊天原文。"""
        if not self.enabled or not str(text or "").strip():
            return
        rows = [x for x in (self.ws.get("slots", {}).get("world") or []) if isinstance(x, dict)]
        rows.append(self.candidate(
            "world", text, source=source, urgency=urgency,
            relevance=0.72, confidence=0.8, relationship=0.5, privacy=privacy,
        ))
        self._replace("world", rows[-MAX_SLOTS["world"]:])

    def set_body(self, drives: Any = None, mood: dict[str, Any] | None = None,
                 human: dict[str, Any] | None = None) -> None:
        if not self.enabled:
            return
        bits: list[str] = []
        if isinstance(mood, dict):
            label = str(mood.get("label") or "").strip()
            if label:
                bits.append(f"情绪 {label}")
        try:
            if drives is not None:
                levels = drives.levels()
                ranked = sorted(
                    ((str(k), float(v)) for k, v in levels.items()),
                    key=lambda x: x[1], reverse=True,
                )[:2]
                names = {
                    "affiliation": "想靠近", "curiosity": "好奇",
                    "expression": "想表达", "competence": "想做成事",
                    "rest": "想歇会儿",
                }
                if ranked:
                    bits.append("驱力 " + "、".join(f"{names.get(k, k)}{v:.2f}" for k, v in ranked))
        except Exception:  # noqa: BLE001
            pass
        if isinstance(human, dict):
            try:
                battery = float(human.get("social_battery") or 0)
                bits.append(f"社交电量 {battery:.2f}")
            except (TypeError, ValueError):
                pass
        text = "；".join(bits)
        if text:
            self._replace("body", [self.candidate(
                "body", text, source="body", urgency=0.6,
                relevance=0.9, confidence=0.95, relationship=0.7,
            )])

    def set_goal(self, item: dict[str, Any] | None) -> None:
        if not self.enabled or not isinstance(item, dict):
            return
        title = str(item.get("title") or "").strip()
        if not title:
            return
        nxt = str(item.get("next_action") or "").strip()
        content = title + (f"；下一步：{nxt}" if nxt else "")
        self._replace("goal", [self.candidate(
            "goal", content, source=f"intention:{item.get('id')}",
            evidence=[str(item.get("source_event") or "")],
            urgency=_num(item.get("priority"), 0.6), relevance=0.9,
            novelty=0.7, confidence=0.8, relationship=0.7,
        )])

    def set_project(self, text: str, *, source: str = "project") -> None:
        if not self.enabled or not str(text or "").strip():
            return
        self._replace("project", [self.candidate(
            "project", str(text), source=source, urgency=0.7,
            relevance=0.85, confidence=0.9, relationship=0.4,
        )])

    def set_identity(self, text: str) -> None:
        if not self.enabled or not str(text or "").strip():
            return
        self._replace("identity", [self.candidate(
            "identity", str(text), source="identity", urgency=0.45,
            relevance=0.8, confidence=0.8, relationship=0.5,
        )])

    def set_social(self, text: str, *, source: str = "relationship", urgency: float = 0.5,
                   relationship: float = 0.8) -> None:
        if not self.enabled or not str(text or "").strip():
            return
        self._replace("social", [self.candidate(
            "social", str(text), source=source, urgency=urgency,
            relevance=0.8, confidence=0.7, relationship=relationship,
        )])

    def set_questions(self, questions: Iterable[str]) -> None:
        if not self.enabled:
            return
        rows = []
        for q in questions:
            text = str(q or "").strip()
            if text:
                rows.append(self.candidate(
                    "question", text, source="open_question", urgency=0.5,
                    relevance=0.7, confidence=0.6, relationship=0.4,
                ))
        if rows:
            self._replace("question", rows[:MAX_SLOTS["question"]])

    def set_memory(self, memories: Iterable[str]) -> None:
        if not self.enabled:
            return
        rows = []
        for text in memories:
            text = str(text or "").strip()
            if text:
                rows.append(self.candidate(
                    "memory", text, source="memory.recall", urgency=0.45,
                    relevance=0.65, confidence=0.65, relationship=0.55,
                ))
        if rows:
            self._replace("memory", rows[:MAX_SLOTS["memory"]])

    def _replace(self, slot: str, items: list[dict[str, Any]]) -> None:
        slots = self.ws.setdefault("slots", {})
        slots[slot] = [x for x in items if isinstance(x, dict)][:MAX_SLOTS.get(slot, 1)]

    # ------------------------------------------------------------------ 竞争
    def compete(self) -> list[dict[str, Any]]:
        """每个槽位选分数最高的，再全局取前 12；持久化 recent 作为下次 novelty 基准。"""
        if not self.enabled:
            return []
        slots = self.ws.setdefault("slots", {})
        winners: list[dict[str, Any]] = []
        for slot, cap in MAX_SLOTS.items():
            rows = [x for x in (slots.get(slot) or []) if isinstance(x, dict)]
            if not rows:
                continue
            rows.sort(key=self.score, reverse=True)
            winners.extend(rows[:cap])
        winners.sort(key=self.score, reverse=True)
        winners = winners[:TOTAL_MAX]
        # 保证 body / goal 至少各有一条：它们解释“为什么此刻做/不做”
        for must in ("body", "goal"):
            if not any(x.get("slot") == must for x in winners):
                rows = [x for x in (slots.get(must) or []) if isinstance(x, dict)]
                if rows:
                    winners.append(max(rows, key=self.score))
        for item in winners:
            item["score"] = self.score(item)
        self.ws["recent"] = (list(self.ws.get("recent") or []) + winners)[-RECENT_LIMIT:]
        self.ws["updated_at"] = datetime.now().isoformat(timespec="seconds")
        self.store.state["life"] = self.data
        try:
            self.store.save_state()
        except Exception as exc:  # noqa: BLE001
            log.debug("工作区存盘失败（不影响本轮）：%s", exc)
        return winners

    # ------------------------------------------------------------------ 输出
    def render(self, winners: list[dict[str, Any]] | None = None,
               *, audience: str = "private", max_chars: int = 1800) -> str:
        rows = winners if winners is not None else self.compete()
        if not rows:
            return ""
        if audience == "group":
            rows = [x for x in rows if str(x.get("privacy") or "") != "private"]
        labels = {
            "percept": "刚发生", "world": "外面", "memory": "想起", "body": "身体",
            "goal": "正在推进", "social": "关系", "question": "还没想明白",
            "project": "手上的活", "identity": "我自己",
        }
        lines = ["【此刻工作区｜只关注这些，不是全部】"]
        for item in rows:
            label = labels.get(str(item.get("slot")), "注意")
            text = str(item.get("content") or "").strip()
            if text:
                lines.append(f"- {label}：{text}")
        lines.append("（这些是此刻的注意力，不要逐条播报；没新进展就承认没进展，别硬找话说。）")
        text = "\n".join(lines)
        return text[:max_chars]

    def snapshot(self) -> dict[str, Any]:
        winners = self.compete()
        return {
            "updated_at": self.ws.get("updated_at") or "",
            "winners": [
                {
                    "slot": x.get("slot"), "content": x.get("content"),
                    "score": x.get("score"), "source": x.get("source"),
                    "privacy": x.get("privacy"),
                }
                for x in winners
            ],
            "slots": {
                k: len([x for x in (v or []) if isinstance(x, dict)])
                for k, v in (self.ws.get("slots") or {}).items()
            },
        }
