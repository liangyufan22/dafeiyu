# -*- coding: utf-8 -*-
"""主动开口 / 盯人 / 停电与刹车（2026-11-15 从 brain_handlers.py 机械拆出，方法体没改）"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any
from ..llm import LLMError
from ..onebot import MessageEvent, OneBotError
from ..brain_util import (
    clean_reply,
)


class OutreachHandlers:
    def _generate_opening(self, name: str, instruction: str) -> str:
        guidance = str(self.store.state.get("action_guidance") or "").strip()
        try:
            message = clean_reply(
                self.llm.chat(
                    [
                        {
                            "role": "system",
                            "content": "你是大肥鱼，一只蓝色鲸鱼娘。给朋友发一句自然、简短的 QQ 开场白，"
                            "别暴露是阿明让你来的，别撒娇，20 字内。",
                        },
                        {
                            "role": "user",
                            "content": f"阿明的指令：{instruction}\n之前的交代：{guidance}",
                        },
                    ],
                    purpose="proxy_open",
                    temperature=0.8,
                    max_tokens=80,
                ),
                self.persona.get("name", ""),
            )
        except LLMError:
            message = ""
        return message or "在干嘛"
    def _active_target(self) -> dict[str, Any] | None:
        target = self.store.state.get("action_target")
        if not isinstance(target, dict):
            # 兼容旧的代聊状态：把最近一个代聊对象接上
            proxies = self.store.state.get("proxy_chats") or {}
            candidates = [
                (str(item.get("created") or ""), key, item)
                for key, item in proxies.items()
                if isinstance(item, dict)
            ]
            if candidates:
                candidates.sort(reverse=True)
                _, key, item = candidates[0]
                target = {
                    "qq": int(key),
                    "name": str(item.get("name") or key),
                    "expires": str(item.get("expires") or ""),
                }
                self.store.state["action_target"] = target
                self._save_state()
        if not isinstance(target, dict):
            return None
        try:
            expiry = datetime.fromisoformat(str(target.get("expires") or ""))
        except ValueError:
            expiry = None
        if not expiry or datetime.now() >= expiry:
            self.store.state.pop("action_target", None)
            self._save_state()
            return None
        return target
    def _set_active_target(self, qq: int, name: str, brief: str = "") -> None:
        self.store.state["action_target"] = {
            "qq": int(qq),
            "name": name,
            "brief": (brief or "")[-400:],
            "expires": (datetime.now() + timedelta(minutes=60)).isoformat(timespec="seconds"),
        }
        if brief:
            self.store.state["action_guidance"] = brief[-400:]
        else:
            self.store.state.pop("action_guidance", None)
        self.store.state["last_draft"] = ""
        self._save_state()
    def _send_active_message(
        self, event: MessageEvent, target: dict[str, Any], message: str
    ) -> bool:
        message = (message or "").strip()
        if not message:
            self._send(event, "发什么")
            return True
        qq = int(target.get("qq") or 0)
        message = self._privacy_text(message)
        message = self._capability_safe(message)
        try:
            self.onebot.send_private(qq, message)
        except OneBotError as exc:
            self._send(event, f"没发出去：{exc}")
            return True
        self.store.append_history(qq, "assistant", message, name=self.persona.get("name"))
        self._enable_proxy(qq, 30)
        self.store.state["action_target"] = {
            "qq": qq,
            "name": str(target.get("name") or qq),
            "brief": str(target.get("brief") or ""),
            "expires": (datetime.now() + timedelta(minutes=60)).isoformat(timespec="seconds"),
        }
        self.store.state["last_draft"] = ""
        self._save_state()
        self._send(event, self._one_liner("代聊消息已经发出去了，轻松确认一下，别太正式，1 句。", "发了"))
        return True
    def _proxy_summary(self, event: MessageEvent, target: dict[str, Any]) -> bool:
        qq = int(target.get("qq") or 0)
        name = str(target.get("name") or qq)
        history = self.store.history(qq, 16)
        if not history:
            self._send(event, self._one_liner("刚帮主人去跟那个人聊，但对方一条都没回过，有点尴尬，轻松吐槽一下，1 句。", "还没聊起来，她一条都没回"))
            return True
        lines = []
        for item in history:
            who = "我" if item.get("role") == "assistant" else name
            text = str(item.get("text") or "").strip()
            if text:
                lines.append(f"{who}：{text}")
        try:
            summary = self.llm.chat(
                [
                    {
                        "role": "system",
                        "content": "你是大肥鱼。用 2~3 句向阿明汇报你和另一个人的聊天："
                        "聊到哪、对方什么态度、接下来你准备怎么接。别编，别列清单。",
                    },
                    {"role": "user", "content": f"对方：{name}\n\n" + "\n".join(lines[-16:])},
                ],
                purpose="proxy_summary",
                temperature=0.7,
                max_tokens=220,
            )
            summary = clean_reply(summary, self.persona.get("name", ""))
        except LLMError:
            summary = ""
        if not summary:
            summary = "最近几句是：" + " / ".join(lines[-4:])
        if not event.is_group:
            self.store.append_history(event.user_id, "user", event.text, name=event.nickname)
        self._send(event, summary, record=True)
        return True
    def _is_send_now(self, text: str) -> bool:
        text = (text or "").strip()
        return bool(
            re.fullmatch(
                r"(?:你)?(?:倒是|就|快|赶紧|现在|马上|别磨叽)?(?:去)?"
                r"(?:给(?:她|他))?(?:发|说)(?:一?句|条|个)?"
                r"(?:就)?(?:好了|就行|吧|啊|呀|呗|嘛)?[。！!？?]*",
                text,
            )
        )
    def _stop_outreach(self, event: MessageEvent, text: str) -> bool:
        """阿明说"别给她发了"时，立刻停掉目标、代聊和每日问候。"""
        target = self._active_target() or {}
        qq = int(target.get("qq") or 0)
        proxies = self.store.state.get("proxy_chats") or {}
        if not qq:
            candidates = [int(key) for key in proxies if str(key).isdigit()]
            qq = candidates[-1] if candidates else 0
        if qq:
            self.friend_plans.update(qq, {"enabled": False, "chat_enabled": False, "per_day": 0})
            proxies.pop(str(qq), None)
            self.store.state["proxy_chats"] = proxies
        self.store.state.pop("action_target", None)
        self.store.state.pop("action_guidance", None)
        self.store.state["last_draft"] = ""
        self._save_state()
        self._send(event, self._one_liner("主人说别发了，你答应一声停下，乖一点，1 句。", "好，不发了。"))
        return True
    def _handle_active_target(self, event: MessageEvent) -> bool:
        """指令发出后，接下来"问问她/就说/发吧/开场白"要真的发到同一个人。"""
        target = self._active_target()
        if not target:
            return False
        text = (event.text or "").strip()
        if not text or text.startswith(("/", "／")):
            return False
        # "你说的没错/你说得对"是在跟阿明聊天，不是给目标发消息
        if re.match(r"^你说(?:的|得|呢|什么|啊|话)", text):
            return False

        if re.fullmatch(r"\d{5,12}", text):
            qq, name_or_error = self._resolve_friend(text)
            if qq:
                self._set_active_target(qq, name_or_error or str(qq))
                self._send(event, f"好，换成{name_or_error or qq}")
                return True

        if re.search(r"聊得怎么样|她回了|他回了|进展|聊到哪|她说什么|他说什么", text):
            return self._proxy_summary(event, target)

        if text in ("对", "对的", "行", "可以", "就这样", "发", "发了", "发吧", "按这个发"):
            draft = str(self.store.state.get("last_draft") or "").strip()
            if draft:
                return self._send_active_message(event, target, draft)

        # "你倒是给她发""去发就好了""发一句"这种，不再反问，直接发
        if self._is_send_now(text):
            name = str(target.get("name") or target.get("qq"))
            message = self._generate_opening(name, text)
            return self._send_active_message(event, target, message)

        if re.search(r"开场白|开始聊|主动聊|去聊|找她聊|跟她聊|你去聊|聊起来|找她说话|跟她说说话", text):
            name = str(target.get("name") or target.get("qq"))
            message = self._generate_opening(name, text)
            return self._send_active_message(event, target, message)

        match = re.match(
            r"^(?:你)?(?:去)?(?:帮我)?"
            r"(?:告诉|给(?:她|他)(?:发|说)|发(?:给)?(?:她|他)|回(?:她|他)|"
            r"讲|跟(?:她|他)?(?:说|讲)|对(?:她|他)说)"
            r"[：: ]*(?P<msg>.+)$",
            text,
        )
        if match:
            message = re.sub(
                r"^(?:她|他|一下|个|给|：|:|\s)+", "", match.group("msg")
            ).strip()
            if message:
                return self._send_active_message(event, target, message)

        if text in ("对", "对的", "行", "可以", "就这样", "发", "发了", "发吧", "按这个发"):
            draft = str(self.store.state.get("last_draft") or "").strip()
            if draft:
                return self._send_active_message(event, target, draft)

        guidance = str(self.store.state.get("action_guidance") or "")
        self.store.state["action_guidance"] = (guidance + " / " + text)[-300:]
        self._save_state()
        return False
    def _instruction_private(self, event: MessageEvent, data: dict[str, Any]) -> bool:
        target = str(data.get("target") or "").strip()
        active = self._active_target()
        if target in ("她", "他", "对方", "那个人", "这个人", "人家") and active:
            qq = int(active.get("qq") or 0)
            name_or_error = str(active.get("name") or qq)
        else:
            qq, name_or_error = self._resolve_friend(target)
        message = str(data.get("message") or "").strip()
        if message in ("信息", "消息", "一句话", "一句", "话", "几句", "个信息"):
            message = ""
        if not qq:
            self.store.state["pending_action"] = {
                "target": target,
                "message": message,
                "instruction": event.text,
                "ts": datetime.now().isoformat(timespec="seconds"),
            }
            self._save_state()
            self._send(event, f"{name_or_error}。把她的 QQ 号发我，我记一下。")
            return True
        if not message:
            message = self._generate_opening(name_or_error or target, event.text)
        message = self._privacy_text(message)
        message = self._capability_safe(message)
        try:
            self.onebot.send_private(qq, message)
        except OneBotError as exc:
            self._send(event, f"发不过去：{exc}")
            return True
        self.store.append_history(qq, "assistant", message, name=self.persona.get("name"))
        self._enable_proxy(qq, 30)
        self._set_activity("visit", "去传话", "post")
        shown = name_or_error or str(qq)
        self._set_active_target(qq, shown, event.text)
        self._send(event, self._one_liner("已经帮主人把消息发出去了，轻松确认，1 句。", "发了"))
        return True
    def _instruction_group(self, event: MessageEvent, data: dict[str, Any]) -> bool:
        target = str(data.get("target") or "").strip()
        if not target:
            self._send(event, "哪个群？给我群名或群号")
            return True
        gid, name_or_error = self._resolve_group(target)
        if not gid:
            self._send(event, name_or_error)
            return True
        message = str(data.get("message") or "").strip()
        if not message:
            self._send(event, "要我在群里说什么")
            return True
        try:
            self.onebot.send_group(gid, message)
        except OneBotError as exc:
            self._send(event, f"群里发不出去：{exc}")
            return True
        self._send(event, f"去群里说了：{message}")
        self._set_activity("visit", "去群里说话", "desk")
        return True
