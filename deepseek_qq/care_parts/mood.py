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
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class CareMood:
    def _get_daily_mood_params(self, now: datetime) -> dict:
        """每天生成一次情绪参数（DynAffect）：基线/回归力/波动幅度都随机。"""
        today = now.date().isoformat()
        cache_key = "mood_params_cache"
        cached = self.store.state.get(cache_key) or {}
        if cached.get("date") == today and "base_v" in cached:
            return cached
        # 新的一天：随机生成今日参数
        params = {
            "date": today,
            "base_v": random.uniform(0.02, 0.22),       # valence基线：偏积极但有波动
            "base_e": random.uniform(0.45, 0.75),       # energy基线
            "pull_v": random.uniform(0.001, 0.004),     # valence回归力
            "pull_e": random.uniform(0.002, 0.006),    # energy回归力
            "noise_v": random.uniform(0.002, 0.008),    # valence波动sigma
            "noise_e": random.uniform(0.002, 0.006),    # energy波动sigma
        }
        self.store.state[cache_key] = params
        return params

    def mood_tick(self, now: datetime | None = None) -> bool:
        """让心情像人一样自然波动：向基线回归 + 小随机 + 天气/时段影响。"""
        now = now or datetime.now()
        mood = dict(self.store.state.get("mood") or {})
        v = float(mood.get("valence", 0.1))
        e = float(mood.get("energy", 0.6))
        if self._sleep_active(now):
            # 睡觉时energy快速降到0.15，醒来才恢复
            e += (0.15 - e) * 0.02
            v += (0.0 - v) * 0.005
            mood["valence"] = max(-0.5, min(0.5, v))
            mood["energy"] = max(0.05, min(1.0, e))
            self.store.state["mood"] = mood
            return False
        mood = dict(self.store.state.get("mood") or {})
        human = dict(self.store.state.get("human") or {})
        v = float(mood.get("valence", 0.1))
        e = float(mood.get("energy", 0.6))
        battery = float(human.get("social_battery", 0.7))
        stress = float(human.get("stress", 0.2))

        # 1) DynAffect：每天随机基线+随机回归力+随机波动幅度
        mood_params = self._get_daily_mood_params(now)
        base_v = mood_params["base_v"]
        base_e = mood_params["base_e"]
        pull_v = mood_params["pull_v"]
        pull_e = mood_params["pull_e"]
        noise_v = mood_params["noise_v"]
        noise_e = mood_params["noise_e"]
        v += (base_v - v) * pull_v
        e += (base_e - e) * pull_e
        # 高斯随机波动，比均匀分布更自然
        v += random.gauss(0, noise_v)
        e += random.gauss(0, noise_e)
        # 3) 天气影响
        env = self.store.state.get("environment") or {}
        weather = (env.get("weather") or {}).get("text") or ""
        if any(w in weather for w in ("雨", "阴", "雾")):
            v -= 0.002
        elif any(w in weather for w in ("晴", "云开")):
            v += 0.001
        # 4) 时段影响
        h = now.hour
        if h >= 0 and h < 7:
            v -= 0.002  # 深夜低落
            e -= 0.003
        elif h >= 9 and h < 12:
            v += 0.001  # 上午还行
        elif h >= 14 and h < 16:
            v -= 0.001  # 下午犯困
        elif h >= 20 and h < 23:
            v += 0.002  # 晚上放松
        # 4.5) 日期/星期/节假日影响只体现在 prompt，不在 mood 值上累加
        # （避免周一一天把 mood 压到 -1）
        # 4.8) 机况联动 mood（她的"身体"是这台电脑）
        ms = self.store.state.get("machine") or {}
        if ms.get("overheat_until"):
            v -= 0.003
            e -= 0.004  # 被烤着，没精神
        if ms.get("pocket") == "poor":
            v -= 0.001  # 白米饭快见底
        if ms.get("gpu_busy_until"):
            e += 0.002  # 陪他打游戏，兴奋
        if ms.get("net_slow_until"):
            e -= 0.001  # 卡着难受
        if ms.get("music_until"):
            v += 0.001  # 他在放歌
        if ms.get("auto_update_until"):
            v += 0.002  # 要更新了，有点期待
        if ms.get("wants_rice"):
            e -= 0.002  # 饿
        if ms.get("power_save_until") or ms.get("offline_until"):
            v -= 0.001  # 缩着/断网烦躁
        if ms.get("is_overhaul_week"):
            stress += 0.002
            v -= 0.001
        # 5) 社交电量：不聊时恢复，聊天消耗在 _touch_human 里做
        last_user = parse_iso(self.store.state.get("last_user_at"))
        idle_min = (now - last_user).total_seconds() / 60 if last_user else 999
        if idle_min > 5:
            battery = min(1.0, battery + 0.003)
        # 5.5) 社交电量低 → mood 低；stress 高 → mood 低
        if battery < 0.3:
            v -= 0.002  # 社交耗尽
        if stress > 0.5:
            v -= 0.002
            e -= 0.002

        # 6) 跨系统联动（论文：情绪-认知-行为连锁）
        # 6.1) 心理焦虑高 → 情绪更低、能量更低
        psy = self.store.state.get("psychology") or {}
        anx = float(psy.get("anxiety", 0.2))
        if anx > 0.5:
            v -= 0.002 * anx
            e -= 0.001 * anx
        # 6.2) 意志力低 → 能量低（自我损耗Baumeister）
        will = float((self.store.state.get("central_brain") or {}).get("willpower", 0.8))
        if will < 0.3:
            e -= 0.002
        # 6.3) 羞耻高 → 情绪低
        cog = self.store.state.get("cognition") or {}
        shame_lvl = float((cog.get("shame") or {}).get("level", 0))
        if shame_lvl > 0.3:
            v -= 0.003 * shame_lvl
        # 6.4) 开心时意志力恢复快（Tice 2007：积极情绪抵消ego depletion）
        if v > 0.4:
            will_state = self.store.state.setdefault("central_brain", {})
            will_state["willpower"] = min(1.0, float(will_state.get("willpower", 0.8)) + 0.001)

        # 7) stress 自然下降
        stress = max(0.0, stress - 0.002)

        # 8) 记忆闪回：优先按真实记忆的情绪标签影响当前心情
        if random.random() < 0.005:
            facts = [
                f for f in getattr(self.store.bank, "facts", [])
                if f.get("status") == "active" and f.get("valence") is not None
            ]
            if facts:
                memory = random.choice(facts)
                v += float(memory.get("valence") or 0) * 0.018
                e += (float(memory.get("arousal") or 0) - 0.35) * 0.004
            else:
                roll = random.random()
                if roll < 0.15:
                    v -= random.uniform(0.01, 0.03)
                elif roll < 0.35:
                    v += random.uniform(0.01, 0.03)

        # 9) 星期几影响情绪基线
        wd = now.weekday()  # 0=周一 6=周日
        if wd == 0:  # 周一
            v -= 0.002
        elif wd == 4:  # 周五
            v += 0.003
        elif wd == 5 or wd == 6:  # 周末
            v += 0.001
            e += 0.001

        # 10) 天气温度影响能量
        temp = (env.get("weather") or {}).get("temp")
        if temp is not None:
            try:
                t = float(temp)
                if t > 32:  # 太热
                    e -= 0.002
                    v -= 0.001
                elif t < 10:  # 太冷
                    e -= 0.001
            except (ValueError, TypeError) as exc:
                _se.handle("care_parts/mood.py::CareMood.mood_tick::1", exc, level="log")

        # 11) 机况沉浸状态联动
        if ms.get("gpu_busy_until"):
            v += 0.001  # 陪他打游戏，开心
        if ms.get("net_slow_until"):
            v -= 0.001  # 卡着烦

        # 13) attitudes：讨厌的人在附近→情绪差
        att = self.attitudes.effective(0, self.persona, self.store.state)
        if float(att.get("anger", 0)) > 50:
            v -= 0.001

        # 15) 社交电池低→意志力低（双向）
        if battery < 0.2:
            will_state = self.store.state.setdefault("central_brain", {})
            will_state["willpower"] = max(0.1, float(will_state.get("willpower", 0.8)) - 0.001)

        # 连续耦合：不是到阈值才突然掉，参考 DynAffect 的线性牵引
        dv, de = affect_dynamics.continuous_couplings(
            {"valence": v, "energy": e}, human, psy, cog,
            self.store.state.get("central_brain") or {},
        )
        v += dv
        e += de

        v = max(-1.0, min(1.0, v))
        e = max(0.0, min(1.0, e))
        battery = max(0.0, min(1.0, battery))
        stress = max(0.0, min(1.0, stress))

        # set_mood 内部会 save_state；传 None 让 label 随 v/e 自动更新
        self.store.set_mood(v, e, None)
        human["social_battery"] = round(battery, 3)
        human["stress"] = round(stress, 3)
        owner_att = self.attitudes.effective(self.owner_qq, self.persona, self.store.state)
        self.store.state["emotions"] = affect_dynamics.discrete_emotions(
            {"valence": v, "energy": e}, human, psy, cog, owner_att
        )
        rel_messages = int(human.get("relationship_messages", 0))
        first = parse_iso(self.store.state.get("first_user_at"))
        days = (now - first).days if first else 0
        human["relationship_depth"] = round(affect_dynamics.relationship_depth(rel_messages, days), 3)

        # --- 内驱力系统（Kismet）---
        drives = self.store.state.setdefault("drives", {})
        # 社交需求：太久没和主人说话→想他
        last_owner = self.store.state.get("last_user_at")
        if last_owner:
            try:
                mins_since = (now - datetime.fromisoformat(last_owner)).total_seconds() / 60
                # 超过30分钟没说话→社交需求上升
                if mins_since > 30:
                    drives["social_need"] = min(1.0, float(drives.get("social_need", 0)) + 0.002 * (mins_since / 30))
                else:
                    drives["social_need"] = max(0.0, float(drives.get("social_need", 0)) - 0.01)
            except Exception as exc:
                _se.handle("care_parts/mood.py::CareMood.mood_tick::2", exc, level="log")
        # 无聊：太久没消息→无聊上升
        drives["boredom"] = min(1.0, float(drives.get("boredom", 0)) + 0.0005)
        # 无聊高→情绪微降
        if float(drives.get("boredom", 0)) > 0.5:
            v -= 0.001 * float(drives.get("boredom", 0))
        # 社交需求高→想主动找人说话（影响主动消息概率）
        drives["social_need"] = round(float(drives.get("social_need", 0)), 3)
        drives["boredom"] = round(float(drives.get("boredom", 0)), 3)
        self.store.state["drives"] = drives

        self.store.state["human"] = human
        self._save_state()
        return True

    def _note_positive(self, event: MessageEvent) -> None:
        """检测主人的好话/关心，让好感和心情微升。"""
        if not self._is_owner(event.user_id):
            return
        text = event.text or ""
        # 只做心情微调（+0.04，有上限），不切换任何模式。
        # 以前把"睡了吗/怎么了/没事吧"也算夸奖，会在他只是关心时误加心情分，已去掉。
        praise = re.search(
            r"(好看|漂亮|可爱|喜欢你|想你|爱你|么么|辛苦你|辛苦啦|加油|棒棒|乖乖|宝贝|宝宝|老婆)",
            text,
        )
        if not praise:
            return
        mood = self.store.state.get("mood") or {}
        self.store.set_mood(
            float(mood.get("valence", 0.1)) + 0.04,
            float(mood.get("energy", 0.5)) + 0.01,
        )
        # 对主人 warmth 微升（有上限）
        entry = self.attitudes.get(event.user_id, event.nickname)
        entry["warmth"] = min(1.0, float(entry.get("warmth", 0.95)) + 0.005)
        self.attitudes.save()
        self.psychology.owner_warm_words()
        self.cognition.praised()
        if re.search(r"(好看|漂亮|可爱|棒棒|宝贝|宝宝|老婆)", text):
            self.cognition.feel_shame("被夸")
        log.info("检测到主人暖心话：%s，心情+0.04", text[:30])

    def _note_negative(self, event: MessageEvent) -> None:
        """主人难过/生气时，她也跟着低落。"""
        if not self._is_owner(event.user_id):
            return
        text = event.text or ""
        sad = re.search(
            r"(好累|烦|难过|伤心|不开心|郁闷|压力大|不想活|想死|崩溃|哭了|委屈|"
            r"倒霉|气死|破事|操|妈的|sb|不想上学|不想活)", text
        )
        if not sad:
            return
        mood = self.store.state.get("mood") or {}
        self.store.set_mood(
            float(mood.get("valence", 0.1)) - 0.03,
            float(mood.get("energy", 0.5)) - 0.02,
        )
        log.info("主人心情不好：%s，心情-0.03", text[:30])

    def _note_jealous(self, event: MessageEvent) -> None:
        """主人提到别的女生时，她吃醋。"""
        if not self._is_owner(event.user_id):
            return
        text = event.text or ""
        jealous = re.search(
            r"(那个女生|女同事|女同学|学妹|学姐|隔壁班|喜欢的女生|"
            r"她约我|她找我|她发|她照片|她朋友圈|美女|小姐姐)", text
        )
        if not jealous:
            return
        entry = self.attitudes.get(event.user_id, event.nickname)
        entry["anger"] = min(100.0, float(entry.get("anger", 0)) + 8)
        self.attitudes.save()
        mood = self.store.state.get("mood") or {}
        self.store.set_mood(float(mood.get("valence", 0.1)) - 0.02, float(mood.get("energy", 0.5)))
        self.psychology.owner_mentioned_other_girl()
        log.info("检测到主人提别的女生，吃醋+8：%s", text[:30])

    def _record_emotion(self, qq: int, text: str, source: str = "chat") -> dict[str, Any]:
        store = self.store.state.setdefault("emotion_assessments", {})
        items = list(store.get(str(qq)) or [])
        previous = items[-1] if items else None
        current = comfort.assess(text, previous)
        current["at"] = datetime.now().isoformat(timespec="seconds")
        current["source"] = source
        items.append(current)
        store[str(qq)] = items[-60:]
        return current
