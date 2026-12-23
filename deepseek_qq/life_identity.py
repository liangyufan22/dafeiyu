# -*- coding: utf-8 -*-
"""L2 身份与当前章节 v5：她只有一个“我是谁、我正在经历什么”。

v5 的根修（2026-12-09）：

- `state["life"]["identity"]` 成为唯一的自我状态；`SelfModel` 不再另建
  `state["self"]`，而是读写同一张表；
- `Mind.reflect` 写进来的 self_narrative 也落到这里，不再和 LifeIdentity 分叉；
- `render(audience="group")` 只输出公开核心，不把私聊章节/信念/意图带进群；
- 身份块有字符预算，核心段落优先，边缘段落按预算裁剪。

不是把 persona.json 再抄一遍。分两层：
- 核心身份（慢变）：名字、关系、底色、硬边界——来自 persona / self_model；
- 当前章节（快变）：最近在做什么、在学什么、在担心什么——来自意图板/反思。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)


class LifeIdentity:
    def __init__(self, store: Any, *, persona: dict[str, Any] | None = None,
                 self_model: Any = None, agency: Any = None, reflector: Any = None,
                 enabled: bool = True):
        self.store = store
        self.persona = persona or {}
        self.self_model = self_model
        self.agency = agency
        self.reflector = reflector
        self.enabled = bool(enabled)
        self.data = store.state.setdefault("life", {})
        if not isinstance(self.data, dict):
            self.data = {}
            store.state["life"] = self.data
        self.identity = self.data.setdefault("identity", {})
        if not isinstance(self.identity, dict):
            self.identity = {}
            self.data["identity"] = self.identity
        for key, default in (
            ("chapter", ""), ("narrative", ""), ("self_view", ""),
            ("concerns", []), ("lessons", []), ("updated_at", ""),
            ("last_reflection_at", ""),
        ):
            self.identity.setdefault(key, default)
        # 旧 state["self"] 一次性迁入 identity，迁完保留只读副本，不再写第二本账。
        legacy = store.state.get("self")
        if isinstance(legacy, dict):
            if not self.identity.get("self_view") and legacy.get("self_view"):
                self.identity["self_view"] = str(legacy.get("self_view") or "")[:160]
            if not self.identity.get("concerns") and legacy.get("concerns"):
                self.identity["concerns"] = [str(x)[:60] for x in (legacy.get("concerns") or [])][:8]
            if not self.identity.get("lessons") and legacy.get("lessons"):
                self.identity["lessons"] = [str(x)[:120] for x in (legacy.get("lessons") or [])][-20:]
            self.identity["legacy_migrated_at"] = datetime.now().isoformat(timespec="seconds")
        # 旧 mind.self_narrative 迁入 narrative
        old_narrative = str(store.state.get("self_narrative") or "").strip()
        if old_narrative and not self.identity.get("narrative"):
            self.identity["narrative"] = old_narrative[:400]

    # ------------------------------------------------------------------ 写入
    def _save(self) -> None:
        self.store.state["life"] = self.data
        try:
            self.store.save_state()
        except Exception:  # noqa: BLE001
            pass

    def update_chapter(self, text: str, *, now: datetime | None = None) -> None:
        if not self.enabled:
            return
        value = str(text or "").strip()[:400]
        if not value:
            return
        self.identity["chapter"] = value
        self.identity["last_reflection_at"] = (now or datetime.now()).isoformat(timespec="seconds")
        self.identity["updated_at"] = (now or datetime.now()).isoformat(timespec="seconds")
        self._save()

    def set_narrative(self, text: str, *, now: datetime | None = None) -> None:
        """Mind.reflect / 旧路径写进来的自我叙事，统一落这里。"""
        if not self.enabled:
            return
        value = str(text or "").strip()[:400]
        if not value:
            return
        self.identity["narrative"] = value
        self.identity["updated_at"] = (now or datetime.now()).isoformat(timespec="seconds")
        self._save()

    def update_self(self, data: dict[str, Any], *, now: datetime | None = None) -> None:
        """模型自己更新的自我认知；SelfModel.update 会转到同一个入口。"""
        if not self.enabled or not isinstance(data, dict):
            return
        now = now or datetime.now()
        concerns = data.get("concerns")
        if isinstance(concerns, list):
            clean = [str(c).strip()[:60] for c in concerns if str(c).strip()]
            if clean:
                self.identity["concerns"] = clean[:8]
        view = str(data.get("self_view") or "").strip()
        if view:
            self.identity["self_view"] = view[:160]
        lesson = str(data.get("lesson") or "").strip()
        if lesson:
            lessons = [str(x) for x in (self.identity.get("lessons") or [])]
            if lesson not in lessons:
                lessons.append(lesson[:120])
            self.identity["lessons"] = lessons[-20:]
        self.identity["updated_at"] = now.isoformat(timespec="seconds")
        self._save()

    # ------------------------------------------------------------------ 读取
    def self_view(self) -> str:
        return str(self.identity.get("self_view") or "").strip()

    def chapter(self) -> str:
        return str(self.identity.get("chapter") or "").strip()

    def narrative(self) -> str:
        return str(self.identity.get("narrative") or "").strip()

    def render(self, max_chars: int = 2400, *, avoid_topics: set[str] | None = None,
               audience: str = "private") -> str:
        if not self.enabled:
            return ""
        avoid_topics = set(avoid_topics or ())
        audience = str(audience or "private")
        group = audience == "group"

        def _blocked(text: str) -> bool:
            body = str(text or "")
            words = {
                "权限坑": ("权限", "沙箱", "锁死", "坑"),
                "小说": ("老林", "小说", "结局"),
                "飞机事件": ("飞机", "七十四", "反转"),
                "期末": ("期末", "备考", "考试", "复习"),
                "群活": ("群里", "喊人", "捎话"),
                "日记": ("日记", "便签"),
                "游戏": ("2048", "游戏", "金铲铲"),
            }
            return any(topic in avoid_topics and any(w in body for w in ws)
                       for topic, ws in words.items())

        lines: list[str] = ["【你是谁（核心，不要改）】"]
        name = str(self.persona.get("name") or "大肥鱼").strip()
        lines.append(f"- 你是{name}，住在阿明的电脑里。")
        core_bits = []
        for key in ("identity", "self_concept", "values", "boundaries"):
            value = self.persona.get(key)
            if isinstance(value, str) and value.strip():
                core_bits.append(value.strip())
            elif isinstance(value, list):
                core_bits.extend(str(x).strip() for x in value if str(x).strip())
        if core_bits:
            lines.append("- " + "；".join(core_bits)[:600])
        # self_model 的稳定自我看法（v5 与 identity 是同一张表）
        view = self.self_view()
        if not view and self.self_model is not None:
            try:
                view = str(self.self_model.self_view() or "").strip()
            except Exception:  # noqa: BLE001
                view = ""
        if view and not _blocked(view) and not group:
            lines.append(f"- 你对自己的看法：{view[:300]}")
        # 当前章节 / 自我叙事只给私聊；群里只说公开核心。
        chapter = self.chapter()
        narrative = self.narrative()
        if not group:
            current = chapter or narrative
            if current and not _blocked(current):
                lines.append(f"- 你最近这一章：{current[:360]}")
            # 正在推进的事
            if self.agency is not None:
                try:
                    owner = int(self.store.state.get("owner_qq") or 0) or None
                    rows = [
                        x for x in self.agency.active(uid=owner)
                        if str(x.get("kind") or "") in (
                            "contact", "care", "open_loop", "promise",
                            "project", "curiosity", "learn", "life", "expression",
                        )
                    ]
                    item = max(rows, key=self.agency.score) if rows else None
                    if item:
                        title = str(item.get("title") or "")
                        if not _blocked(title):
                            lines.append(f"- 你正在推进：{title}（下一步：{item.get('next_action')}）")
                except Exception:  # noqa: BLE001
                    pass
            # 高置信 belief（低置信不进身份，避免一次情绪变成永久人格）
            if self.reflector is not None:
                try:
                    beliefs = self.reflector.beliefs(limit=3, min_confidence=0.65)
                    beliefs = [x for x in beliefs if not _blocked(str(x.get("text") or ""))]
                    if beliefs:
                        lines.append("- 你现在相信：" + "；".join(str(x.get("text") or "") for x in beliefs)[:400])
                except Exception:  # noqa: BLE001
                    pass
            # 她在意的事，只给私聊
            concerns = [str(x) for x in (self.identity.get("concerns") or []) if str(x).strip()][:4]
            if concerns:
                lines.append("- 你在意：" + "；".join(c[:50] for c in concerns)[:300])
        else:
            # 群聊只保留公开身份与一句“今天是来聊天的”，不把私事带出去。
            lines.append("- 群里有别人在：只说公开的、当下的话，不把私聊里的章节、挂念、关系细节带出来。")
        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars].rstrip() + "…"
        return text

    def snapshot(self) -> dict[str, Any]:
        return {
            "chapter": self.chapter(),
            "narrative": self.narrative()[:200],
            "self_view": self.self_view(),
            "concerns": list(self.identity.get("concerns") or []),
            "lessons": list(self.identity.get("lessons") or [])[-5:],
            "updated_at": self.identity.get("updated_at") or "",
            "last_reflection_at": self.identity.get("last_reflection_at") or "",
            "chars": len(self.render()),
        }
