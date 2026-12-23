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


class GroupBotFilter:
    def _bot_text_score(self, text: str) -> int:
        text = text or ""
        score = 0
        if len(text) >= 120:
            score += 1
        if len(text) >= 220:
            score += 1
        if re.search(r"(?m)^\s*\d+[.、]\s+", text):
            score += 2
        if re.search(r"(首先|其次|总之|总的来说|总结一下|需要注意的是|换句话说)", text):
            score += 1
        if "**" in text or "```" in text:
            score += 1
        if len(re.findall(r"[\U0001F300-\U0001FAFF]", text)) >= 4:
            score += 1
        return score

    def _raw_bot_reason(self, event: MessageEvent, block_cards: bool = True) -> str:
        raw = event.raw or {}
        sender = raw.get("sender") or {}
        for obj in (sender, raw):
            for key in ("is_robot", "is_bot", "robot"):
                if obj.get(key):
                    return "账号被标记为机器人"
        if str(sender.get("role") or "").lower() in ("bot", "robot"):
            return "账号身份是机器人"
        if not block_cards:
            return ""
        message = raw.get("message")
        card_like = False
        if isinstance(message, list):
            kinds = {str(seg.get("type") or "") for seg in message if isinstance(seg, dict)}
            card_like = bool(kinds & {"json", "xml", "markdown", "light_app", "ark", "share"})
        raw_message = str(raw.get("raw_message") or "")
        card_like = card_like or any(
            f"CQ:{kind}" in raw_message for kind in ("json", "xml", "markdown")
        )
        # 分享游戏/小程序卡片本身很常见，不能单独判机器人；只有同时出现长文排版才拦截
        if card_like and self._bot_text_score(event.text) >= 6:
            return "卡片加长文排版像机器人"
        return ""

    def _bot_identity_reason(self, event: MessageEvent) -> str:
        settings = self.cfg.get("bot.bot_detection", {}) or {}
        name = str(event.nickname or "")
        names = settings.get("official_names") or ["Q群管家", "QQ群管家", "群管家"]
        if any(str(item) and str(item) in name for item in names):
            return "账号名称是官方群管家"
        text = str(event.text or "")
        patterns = (
            "我是Q群管家", "我是QQ群管家", "我是群管家", "我是机器人", "我是AI",
            "我是人工智能", "语言模型", "可以发送入群欢迎", "可以发送定时消息",
            "暂时还不能和你对话", "我不能和你对话", "欢迎加入本群", "本群关键词",
            "自动回复", "定时消息", "发送入群欢迎", "机器人助手",
        )
        if any(pattern in text for pattern in patterns):
            return "消息里明确自称群管家/机器人"
        return ""

    def _looks_like_bot(self, event: MessageEvent) -> str:
        settings = self.cfg.get("bot.bot_detection", {}) or {}
        if not settings.get("enabled", True):
            return ""
        if not event.is_group and not settings.get("ignore_private_bots", True):
            return ""
        if not event.user_id or event.user_id == self.owner_qq or event.user_id == int(
            self.store.state.get("self_id") or 0
        ):
            return ""
        uid = str(event.user_id)
        if uid in (self.store.state.get("bot_allowed") or []):
            return ""
        known = {str(x) for x in (settings.get("known_ids") or [])}
        if uid in known:
            return "在已知机器人名单里"
        reason = self._bot_identity_reason(event)
        if reason:
            return reason
        reason = self._raw_bot_reason(event, bool(settings.get("block_rich_cards", True)))
        if reason:
            return reason
        if not event.is_group:
            return ""
        threshold = int(settings.get("text_score_threshold", 6))
        if self._bot_text_score(event.text) >= threshold:
            return "长文/列表/排版像机器人"
        try:
            records = self.store.group_history(event.group_id or 0, 80)
        except Exception:  # noqa: BLE001
            records = []
        same = [
            self._bot_text_score(str(item.get("text") or ""))
            for item in records
            if item.get("role") == "user" and int(item.get("user_id") or 0) == event.user_id
        ]
        if any(score >= threshold for score in same) or sum(1 for score in same if score >= 4) >= 2:
            return "历史消息结构像机器人"
        return ""

    def _cleanup_card_blocks(self) -> int:
        blocked = self.store.state.get("blocked_bots") or {}
        removed = 0
        for uid, item in list(blocked.items()):
            reason = str((item or {}).get("reason") or "")
            if "卡片" in reason and "机器人" in reason:
                blocked.pop(uid, None)
                removed += 1
        if removed:
            self.store.state["blocked_bots"] = blocked
            self._save_state()
            log.info("清理误封卡片消息账号：%s 个", removed)
        return removed

    def _block_bot(self, event: MessageEvent, reason: str) -> None:
        blocked = self.store.state.setdefault("blocked_bots", {})
        uid = str(event.user_id)
        if uid in blocked:
            return
        blocked[uid] = {
            "name": event.nickname or uid,
            "reason": reason,
            "group_id": event.group_id,
            "at": datetime.now().isoformat(timespec="seconds"),
        }
        self._save_state()
        log.warning("检测到机器人并屏蔽：%s %s（%s）", event.nickname, uid, reason)
        if (self.cfg.get("bot.bot_detection", {}) or {}).get("notify_owner", True):
            self._notify_owner(
                humanize.event("bot_blocked", name=str(event.nickname or uid))
                + "\n要放出来的话发 /解封 " + str(uid),
                human=False,
            )

    def _is_manual_blocked(self, user_id: int) -> bool:
        return str(user_id) in (self.store.state.get("manual_blocked_users") or {})

    def _manual_block(self, user_id: int, reason: str = "") -> bool:
        if user_id == self.owner_qq:
            return False
        users = self.store.state.setdefault("manual_blocked_users", {})
        uid = str(user_id)
        users[uid] = {
            "qq": int(user_id),
            "reason": (reason or "主人手动封禁")[:120],
            "at": datetime.now().isoformat(timespec="seconds"),
        }
        self._save_state()
        return True

    def _manual_unblock(self, user_id: int) -> bool:
        users = self.store.state.setdefault("manual_blocked_users", {})
        removed = users.pop(str(user_id), None) is not None
        if removed:
            self._save_state()
        return removed

    def _manual_block_text(self) -> str:
        users = self.store.state.get("manual_blocked_users") or {}
        if not users:
            return "手动封禁名单是空的。"
        lines = [f"手动封禁 {len(users)} 人："]
        for uid, item in users.items():
            lines.append(f"- {uid}：{item.get('reason','')}")
        return "\n".join(lines)

    def _is_blocked_bot(self, user_id: int) -> bool:
        return str(user_id) in (self.store.state.get("blocked_bots") or {})

    def _unblock_bot(self, user_id: int) -> bool:
        blocked = self.store.state.setdefault("blocked_bots", {})
        uid = str(user_id)
        removed = blocked.pop(uid, None) is not None
        allowed = self.store.state.setdefault("bot_allowed", [])
        if uid not in allowed:
            allowed.append(uid)
        self._save_state()
        return removed

    def _blocked_bot_text(self) -> str:
        blocked = self.store.state.get("blocked_bots") or {}
        if not blocked:
            return "现在没有屏蔽的机器人。"
        lines = [f"已屏蔽 {len(blocked)} 个机器人："]
        for uid, item in blocked.items():
            lines.append(f"- {item.get('name','')}（{uid}）：{item.get('reason','')}")
        return "\n".join(lines)
