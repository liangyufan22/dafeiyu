# -*- coding: utf-8 -*-
"""群聊：频率闸、认人、防机器人话、群社交、群记忆

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import logging
import random
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import humanize
from ..llm import LLMError, parse_json
from ..memory_bank import MemoryBank
from ..onebot import MessageEvent, OneBotError
from ..persona import build_system_prompt
log = logging.getLogger(__name__)
from ..brain_util import (
    HELP_TEXT,
    clean_reply,
    clean_task_reply,
    compact_chat,
    compute_typing_delay,
    human_gap,
    in_quiet_hours,
    parse_iso,
    split_bubbles,
)


class GroupSocial:
    def _owner_in_group(self, group_id: int) -> bool:
        """主人是不是在这个群里（带缓存，别每次都问 NapCat）。"""
        gid = int(group_id or 0)
        if not gid or not self.owner_qq:
            return False
        cached = self._owner_group_cache.get(gid)
        now = time.time()
        if cached and now - cached[0] < 600:
            return cached[1]
        info = self.onebot.group_member(gid, self.owner_qq)
        present = bool(info)
        self._owner_group_cache[gid] = (now, present)
        return present

    def _cached_groups(self, refresh: bool = False) -> list[dict[str, Any]]:
        cached = self.store.state.get("groups_cache") or []
        at = parse_iso(self.store.state.get("groups_cache_at"))
        if not refresh and cached and at and (datetime.now() - at).total_seconds() < 600:
            return list(cached)
        try:
            groups = self.onebot.get_group_list()
        except OneBotError as exc:
            # 节流：失败后10分钟内不重复打 warning
            last_warn = parse_iso(self.store.state.get("groups_warned_at"))
            if not last_warn or (datetime.now() - last_warn).total_seconds() > 600:
                log.warning("群列表读取失败：%s", exc)
                self.store.state["groups_warned_at"] = datetime.now().isoformat(timespec="seconds")
            return list(cached)
        self.store.state["groups_cache"] = groups
        self.store.state["groups_cache_at"] = datetime.now().isoformat(timespec="seconds")
        self._save_state()
        return groups

    def _pick_social_group(self, groups: list[dict[str, Any]]) -> dict[str, Any] | None:
        blocked = {int(g) for g in (self.cfg.get("bot.group_blocklist") or [])}
        now = datetime.now()
        candidates: list[tuple[float, dict[str, Any]]] = []
        for group in groups:
            try:
                gid = int(group.get("group_id") or 0)
            except (TypeError, ValueError):
                continue
            if not gid or gid in blocked:
                continue
            plan = self.group_social.get(gid)
            if not self.group_social.due(gid, now):
                continue
            history = self.store.group_history(gid, 1)
            last = parse_iso(history[-1].get("ts")) if history else None
            if last and (now - last).total_seconds() < 180:
                continue
            if last:
                age = (now - last).total_seconds()
                weight = (3.0 if age < 3600 else 1.0) * float(plan.get("weight", 1.0))
            else:
                weight = 0.5 * float(plan.get("weight", 1.0))
            candidates.append((weight, group))
        if not candidates:
            return None
        return random.choices(
            [c[1] for c in candidates],
            weights=[c[0] for c in candidates],
            k=1,
        )[0]

    def _group_social_text(self, group: dict[str, Any]) -> str:
        gid = int(group.get("group_id") or 0)
        name = str(group.get("group_name") or "群里")
        history = self.store.group_history(gid, 8)
        system = build_system_prompt(
            self.persona,
            self.store.state,
            self.store.bank,
            datetime.now(),
            mode="group",
            query=f"（{name}现在有点安静，你主动开个话题）",
            speaker={"name": "群友", "id": 0, "is_owner": False, "people": {}},
            extra=(
                "【现在】群里安静了一会儿。你是群里的普通群友，随口起个话头就好，"
                "不要自我介绍，不要@所有人，不要总结，不要客服腔，不要像主持人。"
                "可以是一句吐槽、观察、分享，不一定要问问题；1 句，30 字内。"
            ),
        )
        messages: list[dict[str, str]] = [{"role": "system", "content": system}]
        for item in history:
            role = "assistant" if item.get("role") == "assistant" else "user"
            text = str(item.get("text") or "")
            if not text:
                continue
            if item.get("name") and role == "user":
                text = f"{item['name']}：{text}"
            messages.append({"role": role, "content": text})
        messages.append({"role": "user", "content": "（现在群里没人说话，你主动发一句）"})
        try:
            raw = self.llm.chat(messages, purpose="group_social", temperature=1.1)
            text = clean_reply(raw, self.persona.get("name", ""))
        except LLMError as exc:
            log.warning("群话题生成失败：%s", exc)
            text = ""
        if not text:
            text = random.choice(self.GROUP_SOCIAL_LINES)
        text = text.replace(f"@{self.owner_qq}", "").strip()
        text = self._capability_safe(text)
        text = self._time_safe(text)
        return text[:60]

    def group_social_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        if self._sleep_active(now):
            return False
        settings = self.cfg.get("bot.group_social", {}) or {}
        if not settings.get("enabled", True):
            return False
        life = getattr(self, "life", None)
        if life is not None and not getattr(life, "permissions", {}).get("group_social", True):
            return False
        if in_quiet_hours(now, settings.get("quiet_hours")):
            return False
        self.store.roll_day(now)
        if int(self.store.state["daily"].get("group_social", 0)) >= int(
            settings.get("max_per_day", 8)
        ):
            return False
        last = parse_iso(self.store.state.get("last_group_social_at"))
        if last is None:
            self.store.state["last_group_social_at"] = now.isoformat(timespec="seconds")
            self._save_state()
            return False
        if now - last < timedelta(minutes=float(settings.get("min_gap_minutes", 25))):
            return False
        if random.random() > float(settings.get("chance", 0.25)):
            return False
        groups = self._cached_groups()
        if not groups:
            return False
        group = self._pick_social_group(groups)
        if not group:
            return False
        gid = int(group.get("group_id") or 0)
        if not self._group_rate_allowed(gid, now):
            return False
        text = self._group_social_text(group)
        if not text:
            return False
        try:
            self.onebot.send_group(gid, text)
        except OneBotError as exc:
            log.warning("群主动发言失败：%s", exc)
            return False
        self._note_group_rate(gid, now)
        self.group_social.mark_sent(gid, now)
        self.store.append_group(
            gid, "assistant", text, name=self.persona.get("name"), proactive=True
        )
        self.store.state.setdefault("group_last_reply", {})[str(gid)] = now.isoformat(
            timespec="seconds"
        )
        self.store.state["last_group_social_at"] = now.isoformat(timespec="seconds")
        self._set_activity("social", "在群里聊天", "desk")
        self.store.bump("group_social", now)
        self._save_state()
        log.info("群主动发言 %s：%s", gid, text)
        return True
