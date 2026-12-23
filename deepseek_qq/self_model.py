# -*- coding: utf-8 -*-
"""自我模型 v5：她对自己的表征，和 `life.identity` 共用同一张表。

v5 的根修（2026-12-09）：以前 `SelfModel` 写 `state["self"]`，`LifeIdentity`
写 `state["life"]["identity"]`，`Mind.reflect` 又写 `state["self_narrative"]`，
三份“我是谁”互相打架。现在统一到 `state["life"]["identity"]`：

    concerns    我在意什么
    actions     我最近做过什么（带有没有被回应）
    lessons     我学到的
    self_view   我最近怎么评价自己
    pending     等我回应的动作

`SelfModel` 保留原来的 API，只做读写适配；旧 `state["self"]` 在首次访问时
一次性迁入，之后不再写第二本账。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from . import safe_errors as _se

log = logging.getLogger(__name__)

MAX_ACTIONS = 30
MAX_LESSONS = 20
MAX_CONCERNS = 6


class SelfModel:
    def __init__(self, store: Any, cfg: Any):
        self.store = store
        self.cfg = cfg

    # ---------------- 存取 ----------------
    def state(self) -> dict[str, Any]:
        """唯一自我状态：life.identity。"""
        life = self.store.state.setdefault("life", {})
        if not isinstance(life, dict):
            life = {}
            self.store.state["life"] = life
        ident = life.setdefault("identity", {})
        if not isinstance(ident, dict):
            ident = {}
            life["identity"] = ident
        for key, default in (
            ("concerns", []), ("actions", []), ("lessons", []),
            ("self_view", ""), ("pending", []), ("updated_at", ""),
        ):
            ident.setdefault(key, default)
        # 旧 state["self"] 一次性迁入
        legacy = self.store.state.get("self")
        if isinstance(legacy, dict) and not ident.get("_legacy_self_migrated"):
            for key in ("concerns", "actions", "lessons", "self_view", "pending", "updated_at"):
                if not ident.get(key) and legacy.get(key):
                    ident[key] = legacy.get(key)
            ident["_legacy_self_migrated"] = datetime.now().isoformat(timespec="seconds")
        return ident

    def concerns(self) -> list[str]:
        return [str(c) for c in (self.state().get("concerns") or [])][:MAX_CONCERNS]

    def lessons(self, limit: int = 6) -> list[str]:
        return [str(x) for x in (self.state().get("lessons") or [])][-limit:]

    def actions(self, limit: int = 5) -> list[dict[str, Any]]:
        return [a for a in (self.state().get("actions") or []) if isinstance(a, dict)][-limit:]

    def self_view(self) -> str:
        return str(self.state().get("self_view") or "")

    # ---------------- 写入 ----------------
    def note_action(
        self,
        kind: str,
        text: str,
        now: datetime | None = None,
        expect_reply: bool = False,
    ) -> None:
        now = now or datetime.now()
        st = self.state()
        item = {
            "at": now.isoformat(timespec="seconds"),
            "kind": kind,
            "text": str(text)[:120],
            "replied": False,
            "latency_min": None,
        }
        actions = [a for a in (st.get("actions") or []) if isinstance(a, dict)]
        actions.append(item)
        st["actions"] = actions[-MAX_ACTIONS:]
        if expect_reply:
            pending = [p for p in (st.get("pending") or []) if isinstance(p, dict)]
            pending.append(item)
            st["pending"] = pending[-6:]
        st["updated_at"] = now.isoformat(timespec="seconds")
        self._save()

    def on_owner_message(self, text: str, now: datetime | None = None) -> None:
        now = now or datetime.now()
        st = self.state()
        pending = [p for p in (st.get("pending") or []) if isinstance(p, dict)]
        if not pending:
            return
        for item in pending:
            try:
                sent = datetime.fromisoformat(str(item.get("at")))
                item["latency_min"] = round((now - sent).total_seconds() / 60.0, 1)
            except (TypeError, ValueError):
                item["latency_min"] = None
            item["replied"] = True
        st["pending"] = []
        self._save()

    def evaluate(self, now: datetime | None = None) -> list[str]:
        now = now or datetime.now()
        st = self.state()
        fresh: list[str] = []
        for item in [a for a in (st.get("actions") or []) if isinstance(a, dict)]:
            if item.get("evaluated"):
                continue
            try:
                sent = datetime.fromisoformat(str(item.get("at")))
            except (TypeError, ValueError):
                item["evaluated"] = True
                continue
            age_min = (now - sent).total_seconds() / 60.0
            if item.get("kind") != "message":
                if age_min > 30:
                    item["evaluated"] = True
                continue
            if item.get("replied"):
                latency = item.get("latency_min")
                if latency is not None and latency <= 15:
                    fresh.append("我主动说一句的时候他通常很快就回，可以多说")
                elif latency is not None and latency > 180:
                    fresh.append("他忙的时候我发的东西会压很久，别连着发")
                item["evaluated"] = True
            elif age_min > 240:
                fresh.append("没回的时候我追着问更没用，安静等反而好")
                item["evaluated"] = True
        if fresh:
            lessons = [str(x) for x in (st.get("lessons") or [])]
            for text in fresh:
                if text not in lessons:
                    lessons.append(text)
            st["lessons"] = lessons[-MAX_LESSONS:]
            log.info("自我模型学到：%s", "；".join(fresh))
        self._save()
        return fresh

    def update(self, data: dict[str, Any], now: datetime | None = None) -> None:
        now = now or datetime.now()
        st = self.state()
        concerns = data.get("concerns")
        if isinstance(concerns, list):
            clean = [str(c).strip()[:40] for c in concerns if str(c).strip()]
            if clean:
                st["concerns"] = clean[:MAX_CONCERNS]
        view = str(data.get("self_view") or "").strip()
        if view:
            st["self_view"] = view[:120]
        lesson = str(data.get("lesson") or "").strip()
        if lesson:
            lessons = [str(x) for x in (st.get("lessons") or [])]
            if lesson not in lessons:
                lessons.append(lesson[:80])
            st["lessons"] = lessons[-MAX_LESSONS:]
        st["updated_at"] = now.isoformat(timespec="seconds")
        self._save()

    # ---------------- 给模型看 ----------------
    def prompt_block(self) -> str:
        st = self.state()
        lines: list[str] = []
        if st.get("self_view"):
            lines.append(f"【你对自己的看法】{st['self_view']}")
        if self.concerns():
            lines.append("【你在意的事】" + "；".join(self.concerns()[:4]))
        recent = [a for a in self.actions(4) if a.get("kind") == "message" and a.get("text")]
        if recent:
            lines.append("【你最近主动说过的】" + "；".join(str(a["text"])[:24] for a in recent[-3:]))
        if self.lessons():
            lines.append("【你学到的】" + "；".join(self.lessons(3)))
        return ("\n" + "\n".join(lines)) if lines else ""

    def snapshot(self) -> dict[str, Any]:
        st = self.state()
        return {
            "concerns": self.concerns(),
            "self_view": self.self_view(),
            "lessons": self.lessons(8),
            "recent_actions": self.actions(6),
            "pending": st.get("pending") or [],
            "updated_at": st.get("updated_at") or "",
        }

    def _save(self) -> None:
        try:
            self.store.save_state()
        except Exception as exc:  # noqa: BLE001
            _se.handle("self_model.py::SelfModel._save::1", exc, level="silent")
