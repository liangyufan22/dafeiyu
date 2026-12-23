# -*- coding: utf-8 -*-
"""L6 结构化反思：把“发生过的事”变成下一次能用的 belief / lesson / question。

依据 Reflexion（Shinn 2023）与 Generative Agents（Park 2023）：
反思不是写日记，而是把结果写回记忆，改变下一次决策。

这里不更新模型权重，只维护三类可检索的自我修订：
- belief：我现在相信什么（必须带证据，低置信不注入）；
- lesson：下次遇到类似情况怎么做；
- open_question：我还没想明白什么。

反思文本只进 `life` 状态与事件流，不直接当事实写入长期记忆，避免“自己编自己信”。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Iterable

from .llm import LLMError, parse_json

log = logging.getLogger(__name__)

MAX_BELIEFS = 60
MAX_LESSONS = 40
MAX_QUESTIONS = 20


def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def _clean(value: Any, limit: int = 300) -> str:
    return str(value or "").replace("\x00", "").strip()[:limit]


class LifeReflector:
    """微反思 + 每日反思；LLM 失败时退回确定性摘要，不阻塞主循环。"""

    def __init__(
        self,
        store: Any,
        *,
        llm: Any = None,
        memory_hub: Any = None,
        events: Any = None,
        agency: Any = None,
        identity: Any = None,
        enabled: bool = True,
    ):
        self.store = store
        self.llm = llm
        self.memory_hub = memory_hub
        self.events = events
        self.agency = agency
        self.identity = identity
        self.enabled = bool(enabled)
        self.data = store.state.setdefault("life", {})
        if not isinstance(self.data, dict):
            self.data = {}
            store.state["life"] = self.data
        self.data.setdefault("beliefs", [])
        self.data.setdefault("lessons", [])
        self.data.setdefault("open_questions", [])
        self.data.setdefault("reflections", [])
        self.data.setdefault("last_daily_at", "")
        # v9 修旧账：2026-12-09 之前 learned/searched/progress 被误写成“这次先没做”。
        # 这是措辞 bug，不是事实变更；把旧行改成同一件事的准确说法。
        for row in self.data.get("reflections") or []:
            if not isinstance(row, dict):
                continue
            status = str(row.get("status") or "").lower()
            if status in ("learned", "searched", "researched", "progress", "partial"):
                text = str(row.get("text") or "")
                if "这次先没做" in text:
                    row["text"] = text.replace("这次先没做", "往前挪了一步")

    # ------------------------------------------------------------------ 存取
    def beliefs(self, limit: int = 8, min_confidence: float = 0.0) -> list[dict[str, Any]]:
        rows = [x for x in (self.data.get("beliefs") or []) if isinstance(x, dict)]
        rows = [x for x in rows if float(x.get("confidence") or 0) >= min_confidence]
        return rows[-max(1, int(limit or 8)):]

    def lessons(self, limit: int = 5) -> list[dict[str, Any]]:
        return [x for x in (self.data.get("lessons") or []) if isinstance(x, dict)][-max(1, int(limit or 5)):]

    def questions(self, limit: int = 5) -> list[str]:
        return [str(x) for x in (self.data.get("open_questions") or []) if str(x).strip()][-max(1, int(limit or 5)):]

    def _save(self) -> None:
        self.store.state["life"] = self.data
        try:
            self.store.save_state()
        except Exception as exc:  # noqa: BLE001
            log.debug("反思存盘失败（不影响本轮）：%s", exc)

    def _event(self, text: str, *, evidence: Iterable[str] | None = None,
               meta: dict[str, Any] | None = None) -> None:
        if self.events is None:
            return
        try:
            self.events.append(
                "reflection", source="life_reflect", actor="self",
                text=text, evidence=evidence, meta=meta or {},
            )
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ 微反思
    def micro(
        self,
        *,
        action: str,
        item: dict[str, Any] | None,
        status: str,
        detail: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """每次行动后 1~3 句：发生了什么 / 学到什么 / 下次怎么改。"""
        if not self.enabled:
            return {}
        now = now or datetime.now()
        title = str((item or {}).get("title") or action or "这件事")[:80]
        status = str(status or "").lower()
        if status in ("done", "completed", "replied", "resolved"):
            text = f"「{title}」有结果了：{_clean(detail) or '完成了'}。这件事可以翻篇。"
        elif status in ("sent", "waiting", "no_response", "ignored"):
            text = f"「{title}」已经做过一次：{_clean(detail) or '发出去了'}。先等，不追着问。"
        elif status in ("learned", "searched", "researched", "progress", "partial"):
            text = f"「{title}」往前挪了一步：{_clean(detail) or '做了一小步'}。还没到翻篇的时候。"
        elif status in ("failed", "blocked", "error"):
            text = f"「{title}」没做成：{_clean(detail) or '被拦下/失败'}。下次换一个更小的下一步。"
        else:
            text = f"「{title}」这次先没做：{_clean(detail) or '时机不对'}。"
        row = {
            "ts": _now_iso(now),
            "action": _clean(action, 40),
            "item": _clean(title, 120),
            "status": status or "none",
            "text": text,
        }
        self.data["reflections"] = (list(self.data.get("reflections") or []) + [row])[-80:]
        if status in ("failed", "blocked", "error"):
            lesson = {
                "ts": row["ts"],
                "text": f"「{title}」这类事，下次先把下一步拆小，再决定要不要开口/动手。",
                "applies_to": "proactive",
                "evidence": [str((item or {}).get("id") or "")],
            }
            self.data["lessons"] = (list(self.data.get("lessons") or []) + [lesson])[-MAX_LESSONS:]
        self.data["last_micro_at"] = row["ts"]
        self._event(text, evidence=[str((item or {}).get("id") or "")], meta={"status": status})
        self._save()
        return row

    # ------------------------------------------------------------------ 每日反思
    def daily(
        self,
        now: datetime | None = None,
        *,
        context: str = "",
    ) -> dict[str, Any]:
        """每日/每 8 小时一次：叙事 + belief + lesson + open question。"""
        if not self.enabled:
            return {}
        now = now or datetime.now()
        recent = []
        if self.events is not None:
            try:
                # v5：反思要接真实发生的事，不再只吃念头/上一次反思。
                recent = self.events.recent(
                    limit=80,
                    types=(
                        "message.*", "group.message", "action.*", "outcome.*",
                        "percept.*", "reflection",
                    ),
                )
            except Exception:  # noqa: BLE001
                recent = []
        # 如果事件流暂时为空，退回最近 30 条（兼容旧数据/测试）
        if not recent and self.events is not None:
            try:
                recent = self.events.recent(limit=30)
            except Exception:  # noqa: BLE001
                recent = []
        event_lines = "\n".join(
            f"- [{e.get('type')}] {str(e.get('text') or '')[:120]}"
            for e in recent[:24]
            if str(e.get("text") or "").strip()
        )
        agency_lines = ""
        if self.agency is not None:
            try:
                snap = self.agency.snapshot()
                agency_lines = json.dumps(snap, ensure_ascii=False)[:2500]
            except Exception:  # noqa: BLE001
                agency_lines = ""
        prompt = (
            "你在给自己写一段复盘。不要演给人看，也不要写作文；只依据下面的事实，"
            "承认不知道的，不要把猜测写成经历。\n\n"
            f"时间：{now:%Y-%m-%d %H:%M}\n"
            f"最近的上下文：\n{context[:3000]}\n\n"
            f"最近事件：\n{event_lines or '（没有新事件）'}\n\n"
            f"意图板：\n{agency_lines or '（空）'}\n\n"
            "只输出 JSON：\n"
            "{\n"
            '  "narrative": "今天我是怎么过的/我现在的状态（第一人称，120字内）",\n'
            '  "beliefs": [{"text": "我现在相信的一件事", "confidence": 0.0, "evidence": ["事件id或短句"]}],\n'
            '  "lessons": [{"text": "下次遇到类似情况怎么做", "applies_to": "proactive|reply|learning"}],\n'
            '  "open_questions": ["我还没想明白的一件事"]\n'
            "}\n"
            "beliefs 最多 3 条，lessons 最多 2 条，open_questions 最多 2 条；没有就给空数组。"
        )
        data: dict[str, Any] = {}
        if self.llm is not None:
            try:
                raw = self.llm.chat(
                    [{"role": "user", "content": prompt}],
                    purpose="life_reflect",
                    json_mode=True,
                    temperature=0.7,
                    max_tokens=900,
                    timeout=60,
                )
                parsed = parse_json(raw)
                if isinstance(parsed, dict):
                    data = parsed
            except (LLMError, Exception) as exc:  # noqa: BLE001
                log.debug("每日反思 LLM 失败，退回本地摘要：%s", exc)
        narrative = _clean(data.get("narrative") or "", 240)
        if not narrative:
            done = [x for x in (self.data.get("reflections") or []) if isinstance(x, dict)][-5:]
            narrative = "今天我记得的事：" + "；".join(str(x.get("text") or "")[:60] for x in done) if done else "今天没有特别的事，先把手里的事收一收。"
        beliefs = []
        for item in (data.get("beliefs") or [])[:3]:
            if not isinstance(item, dict):
                continue
            text = _clean(item.get("text"), 160)
            if not text:
                continue
            try:
                confidence = max(0.0, min(1.0, float(item.get("confidence") or 0.5)))
            except (TypeError, ValueError):
                confidence = 0.5
            evidence = [str(x)[:80] for x in (item.get("evidence") or []) if str(x).strip()][:5]
            beliefs.append({
                "text": text, "confidence": confidence, "evidence": evidence,
                "created_at": _now_iso(now), "last_confirmed_at": _now_iso(now),
            })
        lessons = []
        for item in (data.get("lessons") or [])[:2]:
            if isinstance(item, dict) and _clean(item.get("text")):
                lessons.append({
                    "ts": _now_iso(now), "text": _clean(item.get("text"), 200),
                    "applies_to": _clean(item.get("applies_to") or "proactive", 20),
                    "evidence": [],
                })
        questions = [_clean(x, 160) for x in (data.get("open_questions") or [])[:2] if _clean(x)]
        if beliefs:
            self.data["beliefs"] = (list(self.data.get("beliefs") or []) + beliefs)[-MAX_BELIEFS:]
        if lessons:
            self.data["lessons"] = (list(self.data.get("lessons") or []) + lessons)[-MAX_LESSONS:]
        if questions:
            self.data["open_questions"] = (list(self.data.get("open_questions") or []) + questions)[-MAX_QUESTIONS:]
        row = {
            "ts": _now_iso(now),
            "narrative": narrative,
            "beliefs": beliefs,
            "lessons": lessons,
            "open_questions": questions,
        }
        self.data["reflections"] = (list(self.data.get("reflections") or []) + [{"ts": row["ts"], "text": narrative}])[-80:]
        self.data["last_daily_at"] = row["ts"]
        if self.identity is not None:
            try:
                self.identity.update_chapter(narrative, now=now)
            except Exception:  # noqa: BLE001
                pass
        self._event(narrative, evidence=[str(x.get("text") or "") for x in beliefs], meta={"kind": "daily"})
        self._save()
        return row

    def daily_if_due(
        self,
        now: datetime | None = None,
        *,
        context: str = "",
        hours: float = 8.0,
    ) -> dict[str, Any]:
        """由常驻循环调用：每 8 小时最多一次，避免 Mind 停了就永远不反思。"""
        if not self.enabled:
            return {}
        now = now or datetime.now()
        last = self.data.get("last_daily_at") or ""
        try:
            if last and (now - datetime.fromisoformat(str(last))).total_seconds() < max(1.0, hours) * 3600:
                return {}
        except (TypeError, ValueError):
            pass
        return self.daily(now, context=context)

    def snapshot(self) -> dict[str, Any]:
        return {
            "last_daily_at": self.data.get("last_daily_at") or "",
            "last_micro_at": self.data.get("last_micro_at") or "",
            "beliefs": self.beliefs(limit=8),
            "lessons": self.lessons(limit=5),
            "open_questions": self.questions(limit=5),
            "recent_reflections": [
                x for x in (self.data.get("reflections") or [])[-5:] if isinstance(x, dict)
            ],
        }
