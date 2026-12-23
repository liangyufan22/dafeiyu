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


class GroupMemory:
    def _is_important_person(self, qq: int) -> bool:
        if not qq:
            return False
        if qq == self.owner_qq:
            return True
        settings = self.cfg.get("bot.memory", {}) or {}
        important = {int(x) for x in (settings.get("important_qqs") or []) if str(x).isdigit()}
        if qq in important:
            return True
        profile = (self.store.people.people or {}).get(str(qq)) or {}
        override = profile.get("important")
        if override is True:
            return True
        if override is False:
            return False
        relation = str(profile.get("relation") or "").strip()
        if relation and not re.search(r"陌生|普通群友|刚加", relation) and re.search(
            r"重要|家人|对象|男朋友|女朋友|好友|朋友|闺蜜|兄弟|同学|同事|熟人", relation
        ):
            return True
        try:
            return int(profile.get("message_count") or 0) >= int(
                settings.get("important_min_messages", 30)
            )
        except (TypeError, ValueError):
            return False

    def _person_bank(self, qq: int) -> MemoryBank | None:
        """好友个人库。

        2026-11-06 修（审计②高危 §3.1）：这里以前自己 `new MemoryBank(...)`，而
        `MemoryHub.person_scope()` 也持有一份 —— 同一个目录两个长寿命实例，
        各自全量读进内存、保存时整文件重写，后写者把先写者这段时间新增的全覆盖掉。
        现在一律向记忆中枢要那唯一一份。
        """
        if qq == self.owner_qq:
            return self.store.bank
        if not self._is_important_person(qq):
            return None
        hub = getattr(self, "memory_hub", None)
        if hub is not None:
            bank = hub.person_scope(int(qq)).bank
            self._person_banks[int(qq)] = bank
            return bank
        if qq not in self._person_banks:
            self._person_banks[qq] = MemoryBank(
                self.cfg.data_dir / "memory_people" / str(qq)
            )
        return self._person_banks[qq]

    def _group_bank(self, group_id: int) -> MemoryBank:
        """群档案库。同样改成向记忆中枢要唯一实例（缘由见 `_person_bank`）。"""
        gid = int(group_id or 0)
        hub = getattr(self, "memory_hub", None)
        if hub is not None:
            bank = hub.group_scope(gid).bank
            self._group_banks[gid] = bank
            return bank
        if gid not in self._group_banks:
            self._group_banks[gid] = MemoryBank(
                self.cfg.data_dir / "memory_groups" / str(gid)
            )
        return self._group_banks[gid]

    def _group_memory_rows(self, group_id: int, after: str) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        for item in self.store.group_history(int(group_id), 300):
            ts = str(item.get("ts") or "")
            text = str(item.get("text") or "").strip()
            if not ts or not text or ts <= after:
                continue
            if self._contains_private(text):
                continue
            rows.append(
                {
                    "ts": ts,
                    "who": "我" if item.get("role") == "assistant" else str(item.get("name") or "群友"),
                    "text": text[:180],
                    "source": f"群{group_id}",
                }
            )
        return rows[-80:]

    def _reflect_group_memory(self, group_id: int, rows: list[dict[str, str]], now: datetime) -> bool:
        if len(rows) < 6:
            return False
        name = ""
        for group in self._cached_groups():
            if int(group.get("group_id") or 0) == int(group_id):
                name = str(group.get("group_name") or "")
                break
        name = name or f"群{group_id}"
        transcript = "\n".join(
            f"[{row.get('ts', '')[:16]}] {row.get('who', '')}：{row.get('text', '')}"
            for row in rows[-40:]
        )
        system = (
            f"你在整理 QQ 群「{name}」的长期记忆。只记录：重要事件、群里反复出现的梗/话题、"
            "群氛围、值得以后接话的背景；不记录每句闲聊，不记录隐私、QQ、学校、住址、现实身份。\n"
            "输出 JSON："
            '{"summary":"2~3 句这个群最近发生了什么","events":["值得记住的具体事件，最多4条"],'
            '"topics":["话题关键词"],"vibe":"群氛围，10字内"}。\n'
            "只写有依据的内容，不要编；没有重要事件就把 events 留空。"
        )
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": transcript}],
                purpose="group_memory",
                json_mode=True,
                temperature=0.35,
                max_tokens=450,
            )
        except LLMError as exc:
            log.warning("群记忆整理失败（%s）：%s", name, exc)
            return False
        data = parse_json(raw)
        summary = str(data.get("summary") or "").strip()
        if summary and self._contains_private(summary):
            summary = ""
        bank = self._group_bank(group_id)
        if summary:
            bank.add_episode(summary, topics=[str(t) for t in (data.get("topics") or [])][:6], importance=0.55, kind="group")
        for event in (data.get("events") or [])[:4]:
            text = str(event).strip() if not isinstance(event, dict) else str(event.get("text") or "").strip()
            if text and not self._contains_private(text):
                bank.add_episode(text[:180], topics=["群事件"], importance=0.7, kind="group_event")
        bank.update_profile(
            {"群名": name, "群氛围": str(data.get("vibe") or "").strip()[:20] or "普通群聊"}
        )
        return bool(summary or data.get("events"))

    def _group_memory_context(self, group_id: int, query: str, speaker_uid: int | None = None) -> str:
        """群记忆：走统一记忆中枢的群范围（群档案 + 群事件 + 时间线 + 相关群知识）。

        2026-11-14 加：后面再挂一段**共享人物图**（谁在说话、他跟你什么关系、
        这些人之间什么关系、关于他们能说什么）。群记忆是"这个群发生过什么"，
        人物图是"这些人是谁、彼此怎么连着"——两件事，分开给。
        """
        try:
            hub = getattr(self, "memory_hub", None)
            if hub is not None:
                scope = hub.group_scope(group_id)
                context = hub.build_context(scope, query, now=datetime.now(), budget=700)
            else:
                context = self._group_bank(group_id).context_for_prompt(
                    query, datetime.now(), include_personal=True
                )
        except Exception:  # noqa: BLE001
            context = ""
        context = (context or "").replace("【你记得的他】", "【群档案】")
        context = context.replace("【你们经历的】", "【群事件】")
        context = context.replace("【你们一起经历的】", "【群事件】")
        context = context[:700]
        people_block = ""
        try:
            people_block = self.social_block(
                query, group_id=group_id, speaker_uid=speaker_uid, audience="group"
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("群人物图块失败：%s", exc)
            people_block = ""
        if people_block:
            context = (context + "\n" + people_block).strip() if context else people_block
        # ⑤ 这个说话的人，我在私聊里记过的东西（只给一小段，见 _speaker_memory）
        person_block = ""
        try:
            person_block = self._speaker_memory(speaker_uid, query)
        except Exception as exc:  # noqa: BLE001
            log.debug("群聊个人记忆块失败：%s", exc)
            person_block = ""
        if person_block:
            context = (context + "\n" + person_block).strip() if context else person_block
        return context

    def _speaker_memory(self, speaker_uid: int | None, query: str = "") -> str:
        """群里说话的人，我私底下记过什么。

        以前群聊只读"这个群发生过什么"，完全不读"这个人我知道什么"——
        于是在群里跟认识了几个月的人说话，跟陌生人一样。
        但群里是公开场合：只给一小段、明确写着"别当众念"，具体隐私由出口
        `privacy_lens` 再拦一道。
        """
        if not speaker_uid:
            return ""
        conf = self._social_conf() if hasattr(self, "_social_conf") else {}
        if not bool(conf.get("person_memory", True)):
            return ""
        owners = [int(q) for q in (getattr(self, "owners", None)
                                   or getattr(self.bot, "owners", []) or [])]
        if int(speaker_uid) in owners:
            return ""  # 主人的私事不进群里，他有单独的【群里的主人】那段
        hub = getattr(self, "memory_hub", None)
        if hub is None:
            return ""
        # 只为"真有过个人库"的人读：不然每个群友说一句话都会新建一个空目录
        try:
            folder = Path(getattr(hub, "data_dir", "")) / "memory_people" / str(int(speaker_uid))
            if not folder.exists():
                return ""
        except Exception:  # noqa: BLE001
            return ""
        try:
            scope = hub.person_scope(int(speaker_uid))
        except Exception:  # noqa: BLE001
            return ""
        if not scope:
            return ""
        try:
            bank = getattr(scope, "bank", None)
            cards = (bank.stats() if bank is not None else {}) or {}
            if not (cards.get("facts") or cards.get("episodes")):
                return ""
        except Exception:  # noqa: BLE001
            return ""
        budget = int(conf.get("person_budget", 320) or 320)
        try:
            body = hub.build_context(scope, query, now=datetime.now(), budget=budget)
        except Exception:  # noqa: BLE001
            return ""
        if not str(body or "").strip():
            # 按这句话检索不到（比如只说了个"猫"，2-gram 对不上），
            # 就退回"不提关键词"的模式：给最重要的几条，别让这个人在群里像个陌生人
            try:
                body = hub.build_context(scope, "", now=datetime.now(), budget=budget)
            except Exception:  # noqa: BLE001
                body = ""
        body = str(body or "").strip()
        if not body:
            return ""
        head = "【我私下记得的这个人】（这些是私下知道的，别当众念出来，合适的时候自然带一句）"
        return (head + "\n" + body)[: budget + 80]

    def _group_share_to_self(self, group_id: int, now: datetime | None = None) -> int:
        """把群里刚发生的事记进她**自己**的记忆，让私聊也能接得上。

        以前群聊记忆只落在群 bank 里，跟他私聊时完全用不到——
        他问「群里刚才怎么了」她答不上来，这就是"两套记忆不互通"。
        """
        now = now or datetime.now()
        try:
            rows = self.store.group_history(group_id, 14)
        except Exception:  # noqa: BLE001
            return 0
        if not rows:
            return 0
        lines: list[str] = []
        for row in rows[-10:]:
            who = "我" if row.get("role") == "assistant" else str(
                row.get("name") or row.get("user_id") or "?"
            )
            text = str(row.get("text") or "").replace("\n", " ")[:60]
            if text:
                lines.append(f"{who}：{text}")
        if not lines:
            return 0
        summary = f"群 {group_id} 里刚才在聊：" + "；".join(lines[-6:])
        wrote = 0
        hub = getattr(self, "memory_hub", None)
        # 2026-11-06 修：以前群摘要灌进**主号的** bank（私聊记忆被群闲聊刷满），
        # 而真正该写的 `hub.remember("shared", "episodic", …)` 因为把字符串当 Scope 传、
        # kind 也写成不存在的 "episodic"，每次都抛异常被 log.debug 吞掉——
        # 群聊其实从没进过记忆中枢。现在：群这一份写群作用域，另写一份到公共记忆，
        # 私聊想得起来"群里谁说过什么"。
        if hub is not None:
            try:
                hub.remember(
                    hub.group_scope(group_id), "episode", summary[:380],
                    importance=0.45, topics=[f"群聊{group_id}"], source=f"群{group_id}",
                )
                wrote += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("群聊写进群记忆失败：%s", exc)
            try:
                hub.remember(
                    hub.shared_scope(), "fact", summary[:300],
                    importance=0.35, topics=["群聊"], source=f"群{group_id}",
                )
                wrote += 1
            except Exception as exc:  # noqa: BLE001
                log.warning("群聊写进公共记忆失败：%s", exc)
        else:
            try:
                bank = getattr(self.store, "bank", None)
                if bank is not None and bank.add_episode(
                    summary[:380], topics=[f"群聊{group_id}"], kind="group_chat"
                ):
                    wrote += 1
            except Exception as exc:  # noqa: BLE001
                log.debug("群聊写进记忆失败：%s", exc)
        if wrote:
            log.info("群 %s 的对话已记进她自己的记忆", group_id)
        return wrote

    def group_memory_tick(self, now: datetime | None = None) -> bool:
        """公开入口，调度器使用。"""
        return self._group_memory_tick(now)

    def _group_memory_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        settings = self.cfg.get("bot.group_memory", {}) or {}
        if not settings.get("enabled", True):
            return False
        last = parse_iso(self.store.state.get("group_memory_last_check_at"))
        if last and (now - last) < timedelta(minutes=float(settings.get("interval_minutes", 60))):
            return False
        self.store.state["group_memory_last_check_at"] = now.isoformat(timespec="seconds")
        cursors = self.store.state.setdefault("group_memory_cursors", {})
        candidates: list[tuple[str, int, list[dict[str, str]]]] = []
        for gid in self.store.group_ids():
            key = str(gid)
            after = str(cursors.get(key) or "")
            if not after:
                after = (now - timedelta(days=1)).isoformat(timespec="seconds")
            rows = self._group_memory_rows(gid, after)
            if len(rows) >= int(settings.get("min_rows", 6)):
                candidates.append((str(rows[-1].get("ts") or now.isoformat()), gid, rows))
        candidates.sort(reverse=True)
        changed = False
        for _, gid, rows in candidates[: max(1, int(settings.get("max_groups_per_tick", 2)))]:
            if self._reflect_group_memory(gid, rows, now):
                cursors[str(gid)] = max(str(row.get("ts") or "") for row in rows)
                changed = True
        if changed:
            self._save_state()
        # 群里的对话也要进她自己的记忆：跟他私聊时才能接上"群里刚才发生了什么"
        try:
            for _, gid, _rows in candidates[:2]:
                self._group_share_to_self(gid, now)
        except Exception as exc:  # noqa: BLE001
            log.debug("群聊同步到自身记忆失败：%s", exc)
        # 每天本地压缩一次旧群经历，不额外调用模型
        daily_key = now.date().isoformat()
        if now.hour >= int(settings.get("daily_hour", 3)) and self.store.state.get("group_memory_daily_date") != daily_key:
            for gid, bank in self._group_banks.items():
                episodes = bank.active_episodes()
                if len(episodes) > 10:
                    old = episodes[:-6]
                    summary = "；".join(str(item.get("summary") or "")[:80] for item in old[-8:])
                    if summary:
                        bank.add_episode("群聊近期整理：" + summary, topics=["每日整理"], importance=0.45, kind="daily_group")
                        bank.archive_episodes([str(item.get("id") or "") for item in old if item.get("id")])
            self.store.state["group_memory_daily_date"] = daily_key
            self._save_state()
        return changed

    def _group_memory_messages(self, qq: int, after: str) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        limit = int((self.cfg.get("bot.memory", {}) or {}).get("large_group_limit", 100))
        for gid in self.store.group_ids():
            if qq != self.owner_qq and self._group_member_count(gid) > limit:
                continue
            history = self.store.group_history(gid, 300)
            for index, item in enumerate(history):
                ts = str(item.get("ts") or "")
                if not ts or ts <= after:
                    continue
                if int(item.get("user_id") or 0) != qq:
                    continue
                text = str(item.get("text") or "").strip()
                if not text:
                    continue
                if qq != self.owner_qq and self._contains_private(text):
                    continue
                rows.append(
                    {
                        "ts": ts,
                        "who": str(item.get("name") or qq),
                        "text": text,
                        "source": f"群{gid}",
                    }
                )
                # 带上紧随其后的她的回复，保留上下文
                for reply in history[index + 1 : index + 3]:
                    if reply.get("role") != "assistant":
                        break
                    reply_text = str(reply.get("text") or "").strip()
                    if reply_text and (qq == self.owner_qq or not self._contains_private(reply_text)):
                        rows.append(
                            {
                                "ts": str(reply.get("ts") or ts),
                                "who": self.persona.get("name", "大肥鱼"),
                                "text": reply_text,
                                "source": f"群{gid}",
                            }
                        )
        return rows

    def _remember_group_bot_msg(self, group_id: int, result: Any) -> str:
        ids = self._message_ids(result)
        if not ids:
            return ""
        key = str(group_id)
        store = self.store.state.setdefault("group_bot_msgs", {})
        current = list(store.get(key) or [])
        current.extend(ids)
        store[key] = current[-30:]
        self._save_state()
        return ids[0]
