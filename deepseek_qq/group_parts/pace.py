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


class GroupPace:
    def _mention_worth(self, event: MessageEvent) -> bool:
        """大群里被 @ 也不一定回；小群（<=10人）仍然必回。"""
        if self._is_owner(event.user_id):
            return True
        settings = self.cfg.get("bot.group_mention_gate", {}) or {}
        if not settings.get("enabled", True):
            return True
        free_limit = int(settings.get("free_member_limit", 10))
        if self._group_member_count(event.group_id or 0) <= free_limit:
            return True
        att = self.attitudes.effective(event.user_id, self.persona, self.store.state)
        warmth = float(att.get("warmth", 0.55))
        patience = float(att.get("patience", 0.55))
        anger = float(att.get("anger", 0))
        sharpness = float(att.get("sharpness", 0.5))
        content = re.sub(r"@\d+", "", event.text or "").strip()
        chance = float(settings.get("base_chance", 0.55))
        chance += 0.35 * (warmth - 0.5)
        chance += 0.25 * (patience - 0.5)
        chance -= 0.25 * (anger / 100)
        chance += 0.05 * (sharpness - 0.5)
        if len(content) <= 2:
            chance -= 0.2
        if "?" in content or "？" in content:
            chance += 0.06
        if self._insult_score(content):
            chance += 0.12
        chance = max(0.12, min(0.95, chance))
        allowed = random.random() < chance
        if not allowed:
            log.info(
                "群 %s 的 @ 不值得回：%s（%s）worth=%.2f",
                event.group_id, event.nickname, event.user_id, chance,
            )
        return allowed

    def _group_rate_state(self, now: datetime) -> dict[str, Any]:
        state = self.store.state.setdefault("group_rate", {})
        today = now.date().isoformat()
        hour = now.strftime("%Y-%m-%dT%H")
        if state.get("date") != today:
            state["date"] = today
            state["groups"] = {}
        if state.get("hour") != hour:
            state["hour"] = hour
            for item in (state.get("groups") or {}).values():
                item["hour"] = 0
        state.setdefault("groups", {})
        return state

    def _group_rate_allowed(self, group_id: int, now: datetime, relaxed: bool = False) -> bool:
        """群发言配额。`relaxed=True`（被点名/被回复）时上限放宽一倍——
        群友明确找她说话，不该因为"这小时说满了"就当没看见。"""
        settings = self.cfg.get("bot.group_rate", {}) or {}
        if not settings.get("enabled", True):
            return True
        state = self._group_rate_state(now)
        item = state["groups"].setdefault(str(group_id), {"hour": 0, "day": 0})
        per_hour = int(settings.get("max_per_hour", 8))
        per_day = int(settings.get("max_per_day", 40))
        if relaxed:
            per_hour = per_hour * 2 if per_hour > 0 else 0
            per_day = per_day * 2 if per_day > 0 else 0
        if per_hour > 0 and int(item.get("hour", 0)) >= per_hour:
            return False
        if per_day > 0 and int(item.get("day", 0)) >= per_day:
            return False
        return True

    def _note_group_rate(self, group_id: int, now: datetime) -> None:
        state = self._group_rate_state(now)
        item = state["groups"].setdefault(str(group_id), {"hour": 0, "day": 0})
        item["hour"] = int(item.get("hour", 0)) + 1
        item["day"] = int(item.get("day", 0)) + 1
        self._save_state()

    def _group_member_count(self, group_id: int) -> int:
        for group in self._cached_groups():
            if not isinstance(group, dict):   # 缓存里偶尔混进裸字符串（旧格式/半个响应），跳过就好
                continue
            try:
                if int(group.get("group_id") or 0) == int(group_id):
                    return int(group.get("member_count") or 0)
            except (TypeError, ValueError):
                continue
        # 查不到人数时按大群处理，宁可少聊两句
        return int(self.cfg.get("bot.group_large_threshold", 20)) + 1

    def _group_pair_allowed(self, event: MessageEvent) -> bool:
        if not event.is_group or not event.group_id:
            return True
        threshold = int(self.cfg.get("bot.group_large_threshold", 20))
        if self._group_member_count(event.group_id) <= threshold:
            return True
        max_turns = int(self.cfg.get("bot.group_same_person_turns", 5))
        if max_turns <= 0:      # 0 = 不限（解除限制）
            return True
        reset_minutes = float(self.cfg.get("bot.group_same_person_reset_minutes", 30))
        key = str(event.group_id)
        now = datetime.now()
        pairs = self.store.state.setdefault("group_pair", {})
        item = pairs.get(key)
        if item and int(item.get("uid") or 0) == event.user_id:
            last = parse_iso(item.get("last_at"))
            if last and now - last > timedelta(minutes=reset_minutes):
                item["count"] = 0
            item["last_at"] = now.isoformat(timespec="seconds")
            self._save_state()
            return int(item.get("count") or 0) < max_turns
        pairs[key] = {
            "uid": event.user_id,
            "count": 0,
            "last_at": now.isoformat(timespec="seconds"),
        }
        self._save_state()
        return True

    def _note_group_pair_reply(self, event: MessageEvent) -> None:
        if not event.is_group or not event.group_id:
            return
        threshold = int(self.cfg.get("bot.group_large_threshold", 20))
        if self._group_member_count(event.group_id) <= threshold:
            return
        key = str(event.group_id)
        pairs = self.store.state.setdefault("group_pair", {})
        item = pairs.get(key)
        if not item or int(item.get("uid") or 0) != event.user_id:
            item = {"uid": event.user_id, "count": 0, "last_at": ""}
        item["count"] = int(item.get("count") or 0) + 1
        item["last_at"] = datetime.now().isoformat(timespec="seconds")
        pairs[key] = item
        self._save_state()

    def _other_chat_state(self, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now()
        data = self.store.state.setdefault("other_chat", {})
        today = now.date().isoformat()
        if data.get("date") != today:
            data["date"] = today
            data["global"] = 0
            data["global_followups"] = 0
            for item in (data.get("people") or {}).values():
                item["sent"] = 0
                item["followups"] = 0
        data.setdefault("people", {})
        return data

    def _other_chat_entry(self, qq: int, now: datetime | None = None) -> dict[str, Any]:
        data = self._other_chat_state(now)
        return data["people"].setdefault(
            str(qq),
            {"sent": 0, "followups": 0, "last_bot_at": "", "last_user_at": "", "last_topic": ""},
        )

    def _other_chat_allowed(self, event: MessageEvent) -> bool:
        if event.is_group or self._is_owner(event.user_id):
            return True
        s = self.cfg.get("bot.other_chat", {}) or {}
        if not s.get("enabled", True):
            return True
        now = datetime.now()
        entry = self._other_chat_entry(event.user_id, now)
        data = self._other_chat_state(now)
        att = self.attitudes.effective(event.user_id, self.persona, self.store.state)
        warmth = float(att.get("warmth", 0.55))
        patience = float(att.get("patience", 0.55))
        sharpness = float(att.get("sharpness", 0.5))
        anger = float(att.get("anger", 0))
        cap = int(
            float(s.get("per_person_daily", 12))
            * (0.7 + 0.6 * warmth)
            * (0.8 + 0.4 * patience)
            * max(0.35, 1 - anger / 250)
        )
        cap = max(0, cap)
        if int(entry.get("sent", 0)) >= cap:
            log.info("和 %s 今天聊够了，先不回", event.user_id)
            return False
        if int(data.get("global", 0)) >= int(s.get("global_daily", 60)):
            log.info("今天和别人的总聊天次数到上限")
            return False
        last_bot = parse_iso(entry.get("last_bot_at"))
        gap = (
            float(s.get("min_gap_minutes", 2))
            * (1.25 - 0.45 * warmth)
            * (1.2 - 0.3 * patience)
            * (1 + anger / 100)
        )
        if last_bot and (now - last_bot) < timedelta(minutes=max(0.5, gap)):
            return False
        chance = float(s.get("reply_chance", 0.9))
        chance *= 0.7 + 0.6 * warmth
        chance *= 0.8 + 0.4 * patience
        chance *= max(0.4, 1 - anger / 180)
        if self._insult_score(event.text) and sharpness >= 0.4:
            chance = 1.0
        if random.random() > max(0.05, min(0.98, chance)):
            return False
        entry["last_user_at"] = now.isoformat(timespec="seconds")
        if event.text:
            entry["last_topic"] = event.text[:120]
        self._save_state()
        return True

    def _note_other_chat(self, event: MessageEvent) -> None:
        if event.is_group or self._is_owner(event.user_id):
            return
        now = datetime.now()
        entry = self._other_chat_entry(event.user_id, now)
        data = self._other_chat_state(now)
        entry["sent"] = int(entry.get("sent", 0)) + 1
        entry["last_bot_at"] = now.isoformat(timespec="seconds")
        if event.text:
            entry["last_topic"] = event.text[:120]
        data["global"] = int(data.get("global", 0)) + 1
        self._save_state()

    def other_chat_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        if self._sleep_active(now):
            return False
        s = self.cfg.get("bot.other_chat", {}) or {}
        if not s.get("enabled", True) or not s.get("followup_enabled", True):
            return False
        life = getattr(self, "life", None)
        if life is not None and not getattr(life, "permissions", {}).get("social_chat", True):
            return False
        if not self.cfg.get("bot.allow_other_private", False):
            return False
        if not (self.cfg.get("bot.friend_chat", {}) or {}).get("enabled", True):
            return False
        if in_quiet_hours(now, s.get("quiet_hours")):
            return False
        data = self._other_chat_state(now)
        if int(data.get("global_followups", 0)) >= int(s.get("followup_global_daily", 3)):
            return False
        after = timedelta(minutes=float(s.get("followup_after_minutes", 180)))
        for qq_text, entry in list(data.get("people", {}).items()):
            try:
                qq = int(qq_text)
            except ValueError:
                continue
            if not qq or self._is_owner(qq):
                continue
            if not self.friend_plans.chat_enabled(qq):
                continue
            if int(entry.get("followups", 0)) >= int(s.get("followup_per_person_daily", 1)):
                continue
            if int(entry.get("sent", 0)) >= int(s.get("per_person_daily", 12)):
                continue
            if int(data.get("global", 0)) >= int(s.get("global_daily", 60)):
                break
            last_bot = parse_iso(entry.get("last_bot_at"))
            last_user = parse_iso(entry.get("last_user_at"))
            if not last_bot or not last_user or last_user > last_bot:
                continue
            if now - last_bot < after or now - last_bot > timedelta(hours=24):
                continue
            if random.random() > float(s.get("followup_chance", 0.3)):
                continue
            history = self.store.history(qq, 8)
            if not history:
                continue
            last_name = ""
            for item in reversed(history):
                if item.get("role") == "user" and item.get("name"):
                    last_name = str(item["name"])
                    break
            system = build_system_prompt(
                self.persona,
                self.store.state,
                self._person_bank(qq),
                now,
                mode="guest",
                query="（接着刚才聊的，主动发一句）",
                speaker={"name": last_name or "对方", "id": qq, "is_owner": False, "people": {}},
                memory_personal=bool(self._person_bank(qq) is not None),
                extra=(
                    "【接着聊】你们刚才聊到一半，他最后没有回。你主动发一句，"
                    "接着刚才的具体话题，或者分享一点自己的小事、问一个具体的小问题。"
                    "不要发'在吗/在干嘛'，不要连续追问，不要客服腔，1~2 句，20~45 字。"
                    "\n" + self.attitudes.prompt_text(qq, last_name or "对方", self.persona, self.store.state)
                ),
            )
            messages: list[dict[str, str]] = [{"role": "system", "content": system}]
            for item in history[-8:]:
                role = "assistant" if item.get("role") == "assistant" else "user"
                text = str(item.get("text") or "")
                if text:
                    if item.get("name") and role == "user":
                        text = f"{item['name']}：{text}"
                    messages.append({"role": role, "content": text})
            messages.append({"role": "user", "content": "（接着刚才的聊，发一句）"})
            try:
                raw = self.llm.chat(messages, purpose="followup", temperature=1.05)
                text = clean_reply(raw, self.persona.get("name", ""))
            except LLMError as exc:
                log.warning("跟进聊天生成失败：%s", exc)
                continue
            if not text:
                continue
            # 2026-11-17 修：这是**定时器**驱动的主动外发（每轮扫一遍朋友列表），
            # 以前裸 `onebot.send_private` 绕过了 `outbound` 闸——她睡着以后照样能
            # 追着朋友聊（上面只有 in_quiet_hours，不含"她在睡"），也绕过出口几道
            # safe 处理。改走 `_send_plain(proactive=True)`：能不能发由 outbound 判，
            # 发成功后它会自己 append_history（以前这里也记一遍，会双份）。
            if not self._send_plain(int(qq), text, proactive=True, kind="followup"):
                log.info("跟进聊天被挡或没发出去，这轮不算数：%s", qq)
                continue
            entry["followups"] = int(entry.get("followups", 0)) + 1
            entry["sent"] = int(entry.get("sent", 0)) + 1
            entry["last_bot_at"] = now.isoformat(timespec="seconds")
            data["global"] = int(data.get("global", 0)) + 1
            data["global_followups"] = int(data.get("global_followups", 0)) + 1
            self._set_activity("social", "在找人聊天", "cafe")
            self._save_state()
            log.info("跟进聊天 -> %s：%s", qq, text)
            return True
        return False
