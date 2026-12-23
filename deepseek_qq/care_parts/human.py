# -*- coding: utf-8 -*-
"""状态与照顾：心情、身体、安慰、睡觉、环境

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import logging
import random
import re
import time
from datetime import date, datetime, timedelta
from typing import Any

from .. import affect_dynamics, comfort, comfort_guard, environment
from ..llm import LLMError
from ..onebot import MessageEvent, OneBotError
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


class CareHuman:
    def _human_state(self, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now()
        state = self.store.state.setdefault("human", {})
        state.setdefault("energy", 0.62)
        state.setdefault("stress", 0.2)
        state.setdefault("social_battery", 0.9)
        traits = self.persona.get("traits") or {}
        lively = float(traits.get("活泼", 0.9))
        gentle = float(traits.get("温柔", 0.7))
        last = parse_iso(state.get("last_update"))
        if last:
            minutes = max(0.0, min(720.0, (now - last).total_seconds() / 60))
            state["energy"] = float(state.get("energy", 0.6)) + minutes * 0.0006 * (0.8 + 0.4 * lively)
            state["stress"] = float(state.get("stress", 0.2)) - minutes * 0.001 * (0.7 + 0.5 * gentle)
            # 社交电池恢复速率每天随机
            today = now.date().isoformat()
            batt_cache = self.store.state.get("batt_params") or {}
            if batt_cache.get("date") != today:
                batt_cache = {"date": today, "recover_rate": random.uniform(0.0015, 0.004)}
                self.store.state["batt_params"] = batt_cache
            state["social_battery"] = float(state.get("social_battery", 0.9)) + minutes * batt_cache["recover_rate"]
        state["energy"] = max(0.0, min(1.0, float(state.get("energy", 0.6))))
        state["stress"] = max(0.0, min(1.0, float(state.get("stress", 0.2))))
        state["social_battery"] = max(0.9, min(1.0, float(state.get("social_battery", 0.9))))
        state["last_update"] = now.isoformat(timespec="seconds")
        mood = self.store.state.setdefault("mood", {})
        mood["energy"] = float(state["energy"])
        if float(state["energy"]) >= 0.65 and str(mood.get("label") or "") in (
            "累得不想说话", "累", "困", "困死了", "没精神",
        ):
            mood["label"] = "还算有精神"
        return state

    def _conversation_cues(self, text: str) -> str:
        """根据对方这句话的写法，调语气、长度和支持策略。"""
        text = (text or "").strip()
        hints: list[str] = []
        if len(text) <= 8:
            hints.append("对方这句话很短，你也短，别展开。")
        if re.search(r"您|请问|麻烦|感谢|不好意思", text):
            hints.append("对方偏正式，你收一点，但别客服腔。")
        if re.search(r"[\U0001F300-\U0001FAFF]|\([^)]{0,12}\)", text):
            hints.append("对方带表情/颜文字，你可以跟一点，但别多。")
        if text.count("?") + text.count("？") >= 2:
            hints.append("对方连着问，先挑最要紧的一句答，别一次全答完。")

        elif re.search(r"好累|心累|难受|烦死|崩溃|想哭|压力|失眠|焦虑|委屈|撑不住|难过", text):
            hints.append(
                "【情绪支持】先接住情绪，不要马上讲道理、列方案或分析原因；"
                "可以复述一句他的感受，或问一个具体的小问题。除非他问怎么办，否则别给建议。"
            )
        return "\n".join(hints)

    def _cool_topic(self, keyword: str, hours: float = 12) -> None:
        data = self.store.state.setdefault("topic_cooldowns", {})
        data[keyword] = (datetime.now() + timedelta(hours=hours)).isoformat(timespec="seconds")
        self._save_state()

    def _topic_cooling(self, keyword: str) -> bool:
        data = self.store.state.get("topic_cooldowns") or {}
        until = parse_iso(data.get(keyword))
        return bool(until and datetime.now() < until)

    def _human_delay(self, delay: float) -> float:
        state = self._human_state()
        energy = float(state.get("energy", 0.6))
        stress = float(state.get("stress", 0.2))
        battery = float(state.get("social_battery", 0.7))
        if energy <= 0.3:
            delay *= 1.35
        if battery <= 0.25:
            delay *= 1.2
        if stress >= 0.65:
            delay *= 0.85
        # 双峰分布（Wu PNAS 2011）：少量概率想久一点，但必须有硬上限，不能聊到几分钟不回
        # 中转站本身就有网络延迟时，这个概率可以调小（bot.humanize.long_think_chance）
        settings = self.cfg.get("bot.humanize", {}) or {}
        long_chance = float(settings.get("long_think_chance", 0.15))
        if long_chance > 0 and random.random() < long_chance:
            low, high = (settings.get("long_think_factor") or [2, 4])[:2]
            delay *= random.uniform(float(low), float(high))
        # 2026-11-06：以前钳死在 10 秒，而 bot.humanize.slow_reply_seconds=[8,15] 配的是 15，
        # 配了也永远等不到。上限放到 20，具体值交给配置（默认 15）。
        hard_cap = min(20.0, max(1.0, float(settings.get("hard_cap_seconds", 6))))
        return max(1.0, min(hard_cap, delay))

    def _remaining_delay(self, delay: float) -> float:
        """把这一轮已经花掉的时间（排队 + 模型往返）从拟人延迟里扣掉。

        中转站响应慢的时候，如果再老老实实睡满“思考 N 秒”，用户体感就是双倍等待。
        这里保证：整轮从收到消息到发出第一条，最多≈设定的思考时长，最少 0.4 秒留点人味。
        """
        spent = 0.0
        started = getattr(self, "_turn_started", None)
        if started:
            spent = max(0.0, time.perf_counter() - started)
        floor = float((self.cfg.get("bot.latency", {}) or {}).get("min_delay_seconds", 0.4))
        return max(floor, delay - spent)

    def _touch_human(self, event: MessageEvent, now: datetime) -> None:
        state = self._human_state(now)
        length = len(event.text or "")
        state["social_battery"] = float(state["social_battery"]) - 0.002 - min(0.005, length / 2000)
        if event.is_group:
            # 群聊比私聊更耗社交电量
            state["social_battery"] = float(state["social_battery"]) - 0.004
        if self._insult_score(event.text):
            state["stress"] = float(state["stress"]) + 0.10
            state["energy"] = float(state["energy"]) - 0.015
        else:
            state["stress"] = float(state["stress"]) - 0.004
        if self._is_owner(event.user_id):
            state["stress"] = float(state["stress"]) - 0.003
            state["relationship_messages"] = int(state.get("relationship_messages", 0)) + 1
        if now.hour >= 23 or now.hour < 7:
            state["energy"] = float(state["energy"]) - 0.004
        state["energy"] = max(0.0, min(1.0, float(state["energy"])))
        state["stress"] = max(0.0, min(1.0, float(state["stress"])))
        state["social_battery"] = max(0.0, min(1.0, float(state["social_battery"])))
        state["last_update"] = now.isoformat(timespec="seconds")
        mood = self.store.state.setdefault("mood", {})
        mood["energy"] = float(state["energy"])
        self._save_state()
