# -*- coding: utf-8 -*-
"""群管理命令（踢人/禁言/公告/撤回）。"""

from __future__ import annotations

from .. import safe_errors

from typing import Any
import logging
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from .. import bili_url
from .. import bili_pond
from ..bili_voice import make_learn_reply, status_line, tool_summary
from .. import aesthetic, curriculum, meme, web
from .. import office
from ..onebot import MessageEvent, OneBotError
from ..persona import effective_interests, effective_traits, mood_sentence
from ..web import WebError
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
from ..brain_commands import Any, MessageEvent


class GroupCommands:

    def _admin(self) -> Any:
        admin = getattr(self, "group_admin", None)
        if admin is not None:
            return admin
        from .. import group_admin as group_admin_mod

        admin = group_admin_mod.GroupAdmin(
            self.onebot,
            self.cfg,
            getattr(self, "store", None),
            int(self.cfg.get("onebot.self_id", 0) or 0),
        )
        try:
            self.group_admin = admin
        except Exception as _e52:  # noqa: BLE001
            safe_errors.handle("commands/group._admin", _e52)
            pass
        return admin
    def _admin_denied(self, event: MessageEvent | None) -> str:
        """命令是不是阿明发的。控制台（event=None）算阿明。"""
        if event is None:
            return ""
        if self._is_owner(event.user_id):
            return ""
        return "这个只有阿明能让我干"
    def _admin_target(
        self, arg: str, event: MessageEvent | None
    ) -> tuple[int, int, str, str]:
        """从命令里抠出 (群号, QQ, 剩下的句子, 错误)。"""
        from .. import group_admin as group_admin_mod

        here = int(event.group_id or 0) if event is not None and event.is_group else 0
        group_id = here
        rest = str(arg or "")
        qq = 0
        if here:
            qq, rest = group_admin_mod.parse_target(arg)
        else:
            gid, rest = group_admin_mod.parse_target(arg)
            if gid:
                group_id = gid
                qq, rest = group_admin_mod.parse_target(rest)
            if gid and not qq:
                return 0, 0, rest, "这里要写两个号：/踢人 群号 QQ号（群里才用 /踢人 QQ号）"
        if not group_id:
            return 0, 0, rest, "得告诉我群号和他的 QQ 号：/踢人 群号 QQ号"
        if not qq:
            return group_id, 0, rest, "得告诉我他的 QQ 号（群里直接 /踢人 QQ号，私聊要写群号）"
        return group_id, qq, rest, ""
    def _cmd_group_kick(self, arg: str, event: MessageEvent | None = None) -> str:
        denied = self._admin_denied(event)
        if denied:
            return denied
        group_id, qq, rest, err = self._admin_target(arg, event)
        if err:
            return err
        reason = rest.strip(" ，,")[:40]
        return self._admin().kick(group_id, qq, reason)["text"]
    def _cmd_group_ban(self, arg: str, event: MessageEvent | None = None) -> str:
        denied = self._admin_denied(event)
        if denied:
            return denied
        from .. import group_admin as group_admin_mod

        group_id, qq, rest, err = self._admin_target(arg, event)
        if err:
            return err
        minutes = group_admin_mod.parse_minutes(rest) or 10
        return self._admin().ban(group_id, qq, minutes)["text"]
    def _cmd_group_unban(self, arg: str, event: MessageEvent | None = None) -> str:
        denied = self._admin_denied(event)
        if denied:
            return denied
        group_id, qq, _rest, err = self._admin_target(arg, event)
        if err:
            return err
        return self._admin().unban(group_id, qq)["text"]
    def _cmd_group_notice(self, arg: str, event: MessageEvent | None = None) -> str:
        denied = self._admin_denied(event)
        if denied:
            return denied
        body = str(arg or "").strip()
        if not body:
            return "公告写点什么：/群公告 内容"
        group_id = (
            int(event.group_id or 0) if event is not None and event.is_group else 0
        )
        if not group_id:
            first, _, rest = body.partition(" ")
            if first.isdigit() and rest.strip():
                group_id, body = int(first), rest.strip()
        if not group_id:
            return "得告诉我群号：/群公告 群号 内容"
        return self._admin().notice(group_id, body)["text"]
    def _cmd_group_recall(self, event: MessageEvent | None = None) -> str:
        """把她这个会话里最后一句收回来（撤回簿里有 message_id 才能撤）。"""
        denied = self._admin_denied(event)
        if denied:
            return denied
        book = getattr(self, "recall_book", None)
        if book is None:
            return "撤回簿没准备好"
        gid = int(event.group_id or 0) if event is not None else 0
        uid = int(event.user_id or 0) if event is not None else int(self.owner_qq or 0)
        key = f"group:{gid}" if gid else f"private:{uid}"
        entry = book.forget(key)
        if not entry:
            return "这个会话里我最近没说过什么能撤回的"
        gone = []
        for mid in list(entry.get("ids") or []):
            try:
                self.onebot.delete_msg(int(str(mid)))
                gone.append(str(mid))
            except Exception as _e150:  # noqa: BLE001
                safe_errors.handle("commands/group._cmd_group_recall", _e150)
                pass
        book.log(key, entry, why="阿明 /撤回")
        if not gone:
            return "那句撤不回来了（大概太久了）"
        return f"撤了：{str(entry.get('text') or '')[:30]}"
