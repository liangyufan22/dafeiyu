# -*- coding: utf-8 -*-
"""群聊：频率闸、认人、防机器人话、群社交、群记忆

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import logging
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
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class GroupGreet:
    _BANNED_GREET = (
        "新人来啦", "欢迎欢迎", "桌上有白米饭", "有问题问我",
        "先坐", "别客气", "这儿的规矩不多", "我啥都懂一点",
    )

    def _fresh_greet_line(self, group_id: int, nickname: str = "", group_name: str = "") -> str:
        """现场写一句招呼；没有模型/调用失败就不发，不回退到写死模板。"""
        name = str(nickname or "").strip()[:12]
        llm = getattr(self, "llm", None)
        if llm is None or not callable(getattr(llm, "chat", None)):
            return f"{name}，来啦" if name else "来啦"
        recent: list[str] = []
        try:
            for row in (self.store.group_history(group_id, limit=12) or []):
                if str(row.get("role") or "") == "assistant":
                    text = str(row.get("text") or "").strip()
                    if text:
                        recent.append(text[:50])
        except Exception:
            recent = []
        recent = recent[-5:]
        system = (
            "你是大肥鱼，一条住在阿明电脑里的蓝色鲸鱼娘，不是欢迎机器人。"
            "群里刚进来一个人，你随口招呼一句，像熟人进门抬眼看见，说一句就行。"
            "只输出一句 8~24 字的中文，不要换行。"
            "禁止用固定欢迎模板：新人来啦、欢迎欢迎、桌上有白米饭、有问题问我、先坐、别客气、这儿的规矩不多、我啥都懂一点。"
            "不要自我介绍，不要连问，不要颜文字或括号动作，不要叫对方宝宝/亲爱的。"
            "可以带昵称，但别硬凑；没有话说就不说。"
        )
        user = (
            f"新人昵称：{name or '没写昵称'}\n"
            f"群名：{group_name or '这个群'}\n"
            + ("最近这个群她说过的话（不要重复）：\n" + "\n".join(f"- {x}" for x in recent) + "\n" if recent else "")
            + "只写这一句招呼："
        )
        try:
            raw = llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="chat",
                temperature=0.95,
                timeout=10,
                reasoning_effort="off",
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("现场招呼生成失败，这次不招呼：%s", exc)
            return ""
        text = clean_reply(str(raw or ""), getattr(self, "persona", {}).get("name", ""), max_chars=40)
        text = " ".join(text.split()).strip()
        if not text or any(word in text for word in self._BANNED_GREET):
            return ""
        try:
            from .. import voice_profile
            text = voice_profile.repair(text)
        except Exception as exc:  # noqa: BLE001
            _se.handle("group_parts/greet.py::GroupGreet._fresh_greet_line::voice_repair", exc, level="log")
        return text if text and not any(word in text for word in self._BANNED_GREET) else ""

    def handle_notice(self, payload: dict[str, Any]) -> None:
        """群通知：现在只接了「新人进群」。

        以前这个事件直接被丢掉了（`parse_event` 认不出 notice 就返回 None），
        于是她当管理员所在的群进人，她一句招呼都不打。
        """
        try:
            notice = str(payload.get("notice_type") or payload.get("sub_type") or "")
            if notice != "group_increase":
                return
            group_id = int(payload.get("group_id") or 0)
            user_id = int(payload.get("user_id") or 0)
            if not group_id or not user_id:
                return
            self_id = int(payload.get("self_id") or self.store.state.get("self_id") or 0)
            if self_id and user_id == self_id:
                return  # 是我自己被拉进去，走 _schedule_group_greet
            if group_id in {int(g) for g in (self.cfg.get("bot.group_blocklist") or [])}:
                return
            admin = getattr(self, "group_admin", None)
            if admin is None or not admin.enabled():
                return
            if not admin.greet_allowed(group_id):
                return
            info = admin.member(group_id, user_id) or {}
            nickname = str(info.get("card") or info.get("nickname") or "")
            if not nickname and user_id:
                people = getattr(self.store, "people", {}) or {}
                nickname = str((people.get(user_id) or {}).get("remark") or "")
            text = self._fresh_greet_line(group_id, nickname)
            if not text:
                return
            if not self._group_rate_allowed(group_id, datetime.now()):
                return
            try:
                self.onebot.send_group(group_id, text)
            except OneBotError as exc:
                log.warning("新人招呼没发出去：%s", exc)
                return
            self._note_group_rate(group_id, datetime.now())
            self.store.append_group(
                group_id,
                "assistant",
                text,
                name=self.persona.get("name"),
                proactive=True,
            )
            self._save_state()
        except Exception as exc:  # noqa: BLE001
            log.warning("处理新人进群通知出错：%s", exc)

    def _schedule_group_greet(self, group_id: int) -> None:
        """刚被拉进群时，过一会儿主动打个招呼。"""
        if group_id in {int(g) for g in (self.cfg.get("bot.group_blocklist") or [])}:
            return
        greeted = {int(g) for g in (self.store.state.get("group_greeted") or [])}
        if group_id in greeted:
            return
        self.store.state["group_greeted"] = list(greeted | {group_id})[-50:]
        self._save_state()

        def worker() -> None:
            time.sleep(8)
            groups = self._cached_groups(refresh=True)
            name = next(
                (str(g.get("group_name") or "") for g in groups
                 if int(g.get("group_id") or 0) == group_id),
                "",
            )
            text = self._fresh_greet_line(group_id, "", name)
            if not text:
                return
            now = datetime.now()
            if not self._group_rate_allowed(group_id, now):
                return
            try:
                self.onebot.send_group(group_id, text)
            except OneBotError as exc:
                log.warning("新群打招呼失败：%s", exc)
                return
            self._note_group_rate(group_id, now)
            self.store.append_group(
                group_id, "assistant", text, name=self.persona.get("name"), proactive=True
            )
            try:
                # 2026-11-17：这是主动通知，走外发闸（半夜被拉进群别把他吵醒）。
                # 记账由 _send_plain 统一写，这里不再重复 append_history。
                self._send_plain(
                    int(self.owner_qq),
                    f"我进群了：{name or group_id}\n我先打了个招呼：{text}",
                    proactive=True, kind="notice",
                )
            except Exception as exc:  # noqa: BLE001
                _se.handle("group_parts/greet.py::GroupGreet._schedule_group_greet.worker::1", exc, level="log")

        threading.Thread(target=worker, daemon=True).start()
