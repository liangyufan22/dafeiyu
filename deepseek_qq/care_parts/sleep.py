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
from .. import adaptive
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
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class CareSleep:
    SLEEP_MENTION = re.compile(r"睡|醒|起床|晚安|闭眼|困|觉")

    def _sleep_threshold(self) -> float:
        return float((self.cfg.get("bot.sleep", {}) or {}).get("min_confidence", 0.8))

    def _sleep_verdict(self, text: str) -> dict[str, Any]:
        """让模型判断：这句话是不是在**让她**睡/叫醒她。"""
        gate = self.intent_gate.classify(text)
        action = str(gate.get("action") or "none")
        addressed = str(gate.get("addressed_to") or "unknown")
        speech = str(gate.get("speech_act") or "statement")
        confidence = float(gate.get("confidence") or 0)
        ok = (
            bool(gate.get("is_command"))
            and action in ("sleep", "wake")
            and speech in ("command", "request")
            and addressed in ("bot", "unknown")   # 明确在说别人 → 不动
            and confidence >= self._sleep_threshold()
        )
        return {**gate, "decided": ok}

    def _sleep_nag(self, event: MessageEvent) -> bool:
        if not (self._is_owner(event.user_id) and event.is_private):
            return False
        text = (event.text or "").strip()
        if not text:
            return False
        # 睡眠是她自己的作息，不是把主人锁在外面：显式 `/` 命令照常放行，
        # 否则半夜发 /管家、/隔离 会被当成“翻个身”吞掉。
        if text.startswith(("/", "／")):
            return False
        now = datetime.now()
        conf = self.cfg.get("bot.sleep", {}) or {}
        if self._sleep_active(now):
            # 睡着时她本来就不看消息；只有模型判断"他在叫她起来"才醒
            if not self.SLEEP_MENTION.search(text):
                return True
            verdict = self._sleep_verdict(text)
            if verdict["decided"] and verdict.get("action") == "wake":
                self._wake_sleep("他说叫我起来", now)
                self._send(event, "嗯……醒了")
            return True
        if text.startswith(("/", "／")):
            return False
        if not bool(conf.get("chat_trigger", True)):
            # 关掉"他说一句就睡"：睡眠只由她自己的作息（sleep_tick）和控制台决定
            return False
        if not self.SLEEP_MENTION.search(text):
            return False
        verdict = self._sleep_verdict(text)
        if not verdict["decided"] or verdict.get("action") != "sleep":
            if self.SLEEP_MENTION.search(text):
                log.info("他提到睡，但判断不是让她睡（%s / %s / %.2f）：%s",
                         verdict.get("speech_act"), verdict.get("addressed_to"),
                         float(verdict.get("confidence") or 0), text[:24])
            return False
        self._send(event, "好，我睡了，晚安")
        self._enter_sleep("他说让我睡（模型判断）", now)
        return True

    def manual_wake(self) -> dict[str, Any]:
        self._wake_sleep("控制台叫醒")
        return self._sleep_status()

    def manual_sleep(self, hours: float | None = None) -> dict[str, Any]:
        self._enter_sleep("控制台让她睡", hours=hours)
        return self._sleep_status()

    def _sleep_active(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        sleep = self.store.state.get("sleep") or {}
        if not sleep.get("active"):
            return False
        wake_at = parse_iso(sleep.get("wake_at"))
        if wake_at and now >= wake_at:
            self._wake_sleep("睡到自然醒", now)
            return False
        return True

    def _sleep_status(self, now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now()
        sleep = self.store.state.get("sleep") or {}
        if not sleep.get("active"):
            return {"active": False}
        wake_at = parse_iso(sleep.get("wake_at"))
        return {
            "active": True,
            "reason": sleep.get("reason") or "",
            "started_at": sleep.get("started_at") or "",
            "wake_at": sleep.get("wake_at") or "",
            "remaining_minutes": max(0, int((wake_at - now).total_seconds() / 60)) if wake_at else 0,
        }

    def _enter_sleep(
        self,
        reason: str,
        now: datetime | None = None,
        hours: float | None = None,
        nap: bool = False,
    ) -> None:
        now = now or datetime.now()

        # === 两过程模型：睡眠时长由 adaptive 按当前能量/压力/昨晚睡眠投影 ===
        if hours is None:
            if nap:
                # 午睡：没有固定 40±20 分钟；均值来自当前能量，波动来自压力
                mean_h = adaptive.nap_duration_hours()
                use_hours = max(0.2, min(1.5, mean_h * max(0.6, random.gauss(1.0, 0.25))))
            else:
                base = adaptive.sleep_duration_hours()
                # 不是固定 7.5h；围绕当前投影做一次小幅随机，保留人的个体差异
                use_hours = max(4.0, min(12.0, base + random.gauss(0, 0.4 + 0.4 * float((self.store.state.get("human") or {}).get("stress", 0.3) or 0.3))))
        else:
            use_hours = max(0.1, float(hours))

        # 入睡潜伏期：不是立刻睡，也不是固定 26±45 分钟
        onset_latency = max(0.0, adaptive.sleep_onset_latency_minutes() * max(0.5, random.gauss(1.0, 0.35)))

        self.store.state["sleep"] = {
            "active": True,
            "reason": reason,
            "nap": nap,
            "started_at": now.isoformat(timespec="seconds"),
            "wake_at": (now + timedelta(hours=use_hours)).isoformat(timespec="seconds"),
            "onset_latency_min": onset_latency,
            "last_tick": now.isoformat(timespec="seconds"),
            "nag_count": 0,
        }
        self._set_activity("sleep", "睡着了", "bed")
        self._save_state()
        log.info("进入睡眠模式：%s（%.1f小时，潜伏期%.0f分钟，午睡=%s）",
                 reason, use_hours, onset_latency, nap)

    def _wake_sleep(self, reason: str, now: datetime | None = None) -> None:
        now = now or datetime.now()
        sleep = dict(self.store.state.get("sleep") or {})
        was_nap = bool(sleep.get("nap", False))
        sleep["active"] = False
        sleep["last_wake_at"] = now.isoformat(timespec="seconds")
        sleep["last_wake_reason"] = reason
        self.store.state["sleep"] = sleep

        # 记录昨晚睡了多久（影响明天）
        started = parse_iso(sleep.get("started_at"))
        if started and not was_nap:
            slept_hours = (now - started).total_seconds() / 3600.0
            self.store.state["last_night_sleep_hours"] = round(slept_hours, 1)
            log.info("昨晚睡了 %.1f 小时", slept_hours)

        self.store.state["sleep_cooldown_until"] = (
            now + timedelta(minutes=adaptive.sleep_cooldown_minutes())
        ).isoformat(timespec="seconds")
        human = self.store.state.setdefault("human", {})
        human["energy"] = max(float(human.get("energy", 0.6)), adaptive.wake_energy_target())
        human["social_battery"] = max(float(human.get("social_battery", 0.7)), adaptive.wake_social_target())
        human["stress"] = min(float(human.get("stress", 0.2)), adaptive.wake_stress_cap())
        human["last_update"] = now.isoformat(timespec="seconds")
        mood = self.store.state.setdefault("mood", {})
        mood["energy"] = float(human["energy"])
        if str(mood.get("label") or "") in ("累得不想说话", "累", "困", "困死了", "没精神"):
            mood["label"] = "还算有精神"
        self._set_activity("idle", "睡醒了", "cafe")
        self.catch_up.note_wake(now)
        # 睡着期间被外发闸拦下来的话（B站刷到的、想跟他说的），醒来补一句
        try:
            outbound = getattr(self, "outbound", None)
            if outbound is not None and outbound.pending() > 0:
                outbound.flush(now)
        except Exception as exc:  # noqa: BLE001
            log.debug("补发攒下的消息失败：%s", exc)
        self._save_state()
        log.info("退出睡眠模式：%s", reason)

    def sleep_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        settings = self.cfg.get("bot.sleep", {}) or {}
        if not settings.get("enabled", True):
            return False
        if self._sleep_active(now):
            sleep = self.store.state.get("sleep") or {}
            last = parse_iso(sleep.get("last_tick")) or parse_iso(sleep.get("started_at"))
            minutes = max(0.0, min(180.0, (now - last).total_seconds() / 60)) if last else 0.0
            if minutes > 0:
                human = self.store.state.setdefault("human", {})
                human["energy"] = min(
                    1.0,
                    float(human.get("energy", 0.6))
                    + minutes * float(settings.get("recover_energy_per_minute", adaptive.sleep_recover_rate("energy"))),
                )
                human["social_battery"] = min(
                    1.0,
                    float(human.get("social_battery", 0.7))
                    + minutes * float(settings.get("recover_social_per_minute", adaptive.sleep_recover_rate("social"))),
                )
                human["stress"] = max(
                    0.0,
                    float(human.get("stress", 0.2))
                    - minutes * float(settings.get("recover_stress_per_minute", adaptive.sleep_recover_rate("stress"))),
                )
                human["last_update"] = now.isoformat(timespec="seconds")
                self.store.state["sleep"]["last_tick"] = now.isoformat(timespec="seconds")
                self._save_state()
            return True
        human = self._human_state(now)
        cooldown = parse_iso(self.store.state.get("sleep_cooldown_until"))
        if cooldown and now < cooldown:
            return False

        hour = now.hour
        minute = now.minute
        hf = hour + minute / 60.0  # 精确到小时

        # === 两过程模型：Process C（昼夜节律）× Process S（稳态压力）× 睡眠债 ===
        # 概率不再背 21:0.0005 / 22:0.001 / ... 的 9 行表，由 adaptive 现算。
        if hour >= 21 or hour < 6:
            p = adaptive.sleep_night_probability(hour)
            if random.random() < p:
                self._enter_sleep("困了想睡觉", now)
                return True

        # === 午睡：13:00-16:00，post-lunch dip，概率由能量和压力现算 ===
        if 13 <= hf <= 16.0:
            if random.random() < adaptive.sleep_nap_probability():
                self._enter_sleep("午后犯困午睡", now, nap=True)
                return True

        # 强制睡的门槛也来自 adaptive；不是 0.25 / 0.18 / 0.85 三个硬数。
        low_energy = float(human.get("energy", 0.6)) <= float(settings.get("auto_energy", adaptive.sleep_auto_energy()))
        low_social = float(human.get("social_battery", 0.7)) <= float(settings.get("auto_social", adaptive.sleep_auto_social()))
        high_stress = float(human.get("stress", 0.2)) >= float(settings.get("auto_stress", adaptive.sleep_auto_stress()))
        if low_energy or low_social or (high_stress and now.hour >= 23):
            reason = "精力不足" if low_energy else "社交电量低" if low_social else "太累了"
            self._enter_sleep(reason, now)
            return True
        return False
