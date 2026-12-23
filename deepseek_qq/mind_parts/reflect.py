# -*- coding: utf-8 -*-
"""记忆整理（含失败退避与原文兜底）（2026-11-15 从 brain_mind.py 机械拆出，方法体没改）"""

from __future__ import annotations

from datetime import datetime, timedelta
import json
import logging
import random
import threading
import time
from pathlib import Path
from typing import Any
from .. import qzone, turn_trace, vision
from ..dialogue_planner import DialoguePlanner
from ..intent_gate import IntentGate
from .. import health_watch, llm
from .. import topic_guard
from ..llm import LLMError, parse_json
from .. import llm as _llm_module
from ..moment_quality import (
    day_material,
    learning_material,
    too_similar,
    window_due,
)
from ..self_build import clean_intent
from ..self_build import extract as extract_build
from ..onebot import MessageEvent, OneBotError
from ..persona import build_system_prompt, effective_interests, effective_traits, load_persona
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
REFLECT_BACKOFF_SECONDS = 1800
REFLECT_BACKOFF_MAX = 6 * 3600
REFLECT_FALLBACK_AFTER = 3
from ..brain_mind import LLMError, REFLECT_BACKOFF_MAX, REFLECT_BACKOFF_SECONDS, REFLECT_FALLBACK_AFTER, build_system_prompt, datetime, log, parse_iso, parse_json, timedelta


class MindReflect:

    def _reflect_waiting(self, now) -> bool:
        """现在还在失败冷却期里吗？"""
        until = parse_iso(self.store.state.get("reflect_backoff_until"))
        return bool(until and now < until)
    def _reflect_give_up_or_wait(self, now, why, chunk, cursor, every):
        """整理失败之后的处置：先歇一会儿；连撞三次就把这批原样存下来，别硬撑。

        以前这里只是 `return False`：不设冷却、不动游标、pending 也不减，
        于是每 60 秒重发一次 3k token 的完整提示词，13 个小时烧掉一百万 token
        还没整理出一段记忆。"""
        fails = int(self.store.state.get("reflect_fails", 0) or 0) + 1
        self.store.state["reflect_fails"] = fails
        self.store.state["reflect_last_fail"] = str(why)[:160]
        if fails >= REFLECT_FALLBACK_AFTER:
            if self._reflect_save_raw(chunk, cursor, every, now):
                log.warning(
                    "记忆整理连撞 %s 次，这批先原样存成一段经历，过一会儿再试结构化", fails
                )
                self.store.state["reflect_fails"] = 0
                self.store.state["reflect_backoff_until"] = (
                    now + timedelta(seconds=REFLECT_BACKOFF_SECONDS)
                ).isoformat(timespec="seconds")
            else:
                self.store.state["reflect_backoff_until"] = (
                    now + timedelta(seconds=REFLECT_BACKOFF_MAX)
                ).isoformat(timespec="seconds")
        else:
            wait = min(REFLECT_BACKOFF_MAX, REFLECT_BACKOFF_SECONDS * (2 ** (fails - 1)))
            self.store.state["reflect_backoff_until"] = (
                now + timedelta(seconds=wait)
            ).isoformat(timespec="seconds")
            log.warning("记忆整理第 %s 次没成，%s 分钟后再试", fails, int(wait / 60))
        self._save_state()
    def _reflect_save_raw(self, chunk, cursor, every, now) -> bool:
        """模型怎么都不给好 JSON 时的兜底：把这段对话原样存成一条粗经历。"""
        lines = []
        for item in chunk[-40:]:
            who = "我" if item.get("role") == "assistant" else self.owner_name
            lines.append(f"{who}：{str(item.get('text') or '')[:120]}")
        body = "\n".join([line for line in lines if line.strip()])
        if not body:
            return False
        head = f"（这段当时没整理成结构，先原样留着）{str(chunk[0].get('ts') or '')[:16]} 起："
        ok = self.store.bank.add_episode(
            (head + body)[:1200], topics=[], importance=0.4, mood="",
            verification="unverified",
        )
        new_cursor = cursor + len(chunk)
        self.store.bank.set_cursor(self.owner_qq, new_cursor)
        self.store.state["reflection_pending"] = every
        self.store.state["last_reflect_raw_at"] = now.isoformat(timespec="seconds")
        return ok
    def reflect_if_due(self, now: datetime | None = None, force: bool = False) -> bool:
        """把「还没整理过」的聊天增量归档进独立记忆库。

        触发条件：聊满 reflection_every 条，或者安静了 reflect_idle_minutes 分钟。
        用游标 cursor 保证同一条消息不会被重复总结。
        """
        if not self.owner_qq:
            return False
        now = now or datetime.now()

        with self._reflect_lock:
            every = max(4, int(self.cfg.get("bot.reflection_every", 12)))
            idle_minutes = max(1, int(self.cfg.get("bot.reflect_idle_minutes", 20)))
            pending = int(self.store.state.get("reflection_pending", 0))
            last_user = parse_iso(self.store.state.get("last_user_at"))
            idle_ok = bool(last_user) and (now - last_user) >= timedelta(minutes=idle_minutes)
            if not force:
                if self._reflect_waiting(now):
                    # 上次没成，正在歇着——别每 60 秒又重发一遍 3k token 的提示词
                    return False
                if pending < 1:
                    return False
                if pending < every and not idle_ok:
                    return False

            total = self.store.history_count(self.owner_qq)
            cursor = self.store.bank.get_cursor(self.owner_qq)
            if cursor > total:
                cursor = 0
            chunk = self.store.history_slice(self.owner_qq, cursor, limit=60)
            if len(chunk) < 2:
                if force:
                    self.store.state["reflection_pending"] = 0
                    self._save_state()
                return False

            # 每条只留 120 字（原来 300），最多 40 条——整理记忆不需要逐字复读
            recent_chunk = chunk[-40:]
            transcript = "\n".join(
                f"{'我' if item.get('role') == 'assistant' else self.owner_name}：{str(item.get('text', ''))[:120]}"
                for item in recent_chunk
            )
            digest = self._memory_digest()
            system = build_system_prompt(
                self.persona,
                self.store.state,
                self.store.bank,
                now,
                mode="reflect",
                # 检索关键词别用整段对话（会把人设和记忆块一起撑大），取开头一小段就够
                query=transcript[:200],
                extra=(
                    "只输出 JSON，格式：\n"
                    '{"episode":"这段对话发生了什么，2-3 句，保留时间、事件、情绪等关键细节",'
                    '"topics":["关键词"],'
                    '"facts":[{"text":"关于他的原子事实，具体、未来有用","category":"偏好|事件|计划|人物|习惯|边界|工作|其他","importance":0.8}],'
                    '"profile":{"工作":"……","作息":"……"},'
                    '"core":["重要到以后绝对不能忘的事，没有就空数组"],'
                    '"journal":"用第一人称写一句今天的日记，像你真的过了这一天",'
                    '"mood":{"valence":-1到1,"energy":0到1,"label":"两个字的情绪"},'
                    '"self_narrative":"你此刻对自己的想法，第一人称，80字内",'
                    '"thoughts":["你脑子里新冒出的念头，最多2条"],'
                    '"relationship":"一句话描述关系的变化",'
                    '"traits":{"黏人":0.02,"嘴硬":-0.01},'
                    '"interests":["最近新喜欢上的东西，最多1条"],'
                    '"value_note":"你最近对是非、关系或自己的新理解，60字内"}'
                    "\n规则：只写这段对话里有依据的新信息；不猜测、不复述已经记住的事；"
                    "事实要原子化（一条只说一件事）；没把握就留空。"
                    "traits 是这次聊天让你性格产生的小幅变化，每项只能 -0.05~0.05，"
                    "大部分时候留空对象，别为了变而变。"
                    f"特别注意：{self.store.state.get('self_id')} 是你自己的 QQ 号，不是他的，别记成他的信息。"
                ),
            )
            user = (
                f"这是你们从 {chunk[0].get('ts', '')[:16]} 到 {chunk[-1].get('ts', '')[:16]} 的新对话，"
                "请整理进长期记忆：\n\n"
                f"{transcript}\n\n"
                f"已经记住的事（不要重复）：\n{digest}"
            )
            try:
                raw = self.llm.chat(
                    [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    purpose="reflect",
                    json_mode=True,
                    temperature=0.6,
                    # 13 个字段的 JSON，900 经常被截断成不可解析 → 白跑一趟
                    max_tokens=1400,
                )
            except LLMError as exc:
                log.warning("记忆整理失败：%s", exc)
                self._health().report("memory_consolidate", False, str(exc))
                self._reflect_give_up_or_wait(now, str(exc), chunk, cursor, every)
                return False

            data = parse_json(raw)
            if not data:
                log.warning("记忆整理返回的不是可解析 JSON（%s 字）", len(raw or ""))
                self._health().report("memory_consolidate", False, "返回的不是可解析 JSON")
                self._reflect_give_up_or_wait(now, "返回的不是可解析 JSON", chunk, cursor, every)
                return False

            mood = data.get("mood") or {}
            mood_label = mood.get("label", "") if isinstance(mood, dict) else ""
            episode = str(data.get("episode") or "").strip()
            added_episode = False
            if episode:
                added_episode = self.store.bank.add_episode(
                    episode,
                    topics=data.get("topics") or [],
                    importance=0.65,
                    mood=mood_label,
                    verification="unverified",
                )

            added_facts = 0
            for item in (data.get("facts") or [])[:6]:
                if isinstance(item, str):
                    ok = self.store.bank.add_fact(item, importance=0.6, verification="unverified")
                elif isinstance(item, dict):
                    text = str(item.get("text") or "").strip()
                    ok = self.store.bank.add_fact(
                        text,
                        category=str(item.get("category") or "其他"),
                        importance=float(item.get("importance") or 0.6),
                        verification="unverified",
                    )
                else:
                    continue
                added_facts += 1 if ok else 0

            profile_changed = self.store.bank.update_profile(data.get("profile") or {})
            for text in (data.get("core") or [])[:2]:
                if isinstance(text, str):
                    self.store.bank.add_core(text, reason="整理记忆时标记为重要")
            journal = str(data.get("journal") or "").strip()
            wrote_journal = self.store.bank.add_journal(
                journal, verification="unverified") if journal else False

            if isinstance(mood, dict) and ("valence" in mood or "energy" in mood):
                # 情绪不要顶到 ±1 的死角，留出还能继续变好/变坏的余地
                try:
                    v = max(-0.8, min(0.8, float(mood.get("valence", 0) or 0)))
                    e = max(0.05, min(1.0, float(mood.get("energy", 0.5) or 0.5)))
                except (TypeError, ValueError):
                    v, e = 0.0, 0.5
                self.store.set_mood(v, e, mood.get("label"))
            narrative = str(data.get("self_narrative") or "").strip()
            if narrative:
                self.store.set_self_narrative(narrative)
            for thought in (data.get("thoughts") or [])[:2]:
                if isinstance(thought, str):
                    self.store.add_thought(thought)
            relationship = str(data.get("relationship") or "").strip()
            if relationship:
                self.store.state["relationship"] = relationship[:100]

            traits_delta = data.get("traits") or {}
            if isinstance(traits_delta, dict):
                base_traits = self.persona.get("traits") or {}
                drift = self.store.state.setdefault("trait_drift", {})
                for name, value in traits_delta.items():
                    if name not in base_traits:
                        continue
                    try:
                        delta = max(-0.05, min(0.05, float(value)))
                    except (TypeError, ValueError):
                        continue
                    drift[name] = round(
                        max(-0.25, min(0.25, float(drift.get(name, 0)) + delta)), 3
                    )
            learned = list(self.store.state.get("learned_interests") or [])
            for item in (data.get("interests") or [])[:2]:
                text = str(item).strip()[:30]
                if text and topic_guard.is_game_text(text):
                    continue  # 游戏不再往“新兴趣”里长，避免以后又被兴趣块带回提示词
                if text and text not in learned:
                    learned.append(text)
            self.store.state["learned_interests"] = learned[-10:]
            value_note = str(data.get("value_note") or "").strip()
            if value_note:
                self.store.state["value_note"] = value_note[:120]

            new_cursor = cursor + len(chunk)
            self.store.bank.set_cursor(self.owner_qq, new_cursor)
            dropped = self.store.trim_history(self.owner_qq, keep=4000)
            if dropped:
                self.store.bank.set_cursor(self.owner_qq, max(0, new_cursor - dropped))
            remaining = self.store.history_count(self.owner_qq) - (new_cursor - dropped)
            self.store.state["reflection_pending"] = every if remaining > 0 else 0
            self.store.state["last_reflect_at"] = now.isoformat(timespec="seconds")
            self.store.state["reflect_fails"] = 0
            self.store.state.pop("reflect_backoff_until", None)
            self.store.state.pop("reflect_last_fail", None)
            self._save_state()
            self._health().report("memory_consolidate", True)
            log.info(
                "记忆整理完成：+%s 条事实、%s 段经历、%s 条日记、%s 项档案",
                added_facts,
                "1" if added_episode else "0",
                "1" if wrote_journal else "0",
                profile_changed,
            )
            return True
