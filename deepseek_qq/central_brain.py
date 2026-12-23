"""
中枢大脑 —— 执行控制系统（相当于前额叶皮层）

不是又一个情绪模块，而是"做最终决定的那个我"。
子系统各自产生冲动和信号，中枢大脑负责：

1. 信号汇总：收集情绪、肉身、心理、社交、记忆等所有子系统此刻的状态
2. 冲突仲裁：当多个系统打架时决定听谁的
   - 肉身想睡 vs 心理想等他消息
   - 情绪想发火 vs 理智知道不该说
   - 想黏人 vs 怕显得太主动
3. 冲动控制：用"意志力"压制不合适的冲动（发脾气、说重话、过度黏人）
4. 注意力分配：决定此刻关注什么、忽略什么
5. 自我调节：主动微调情绪、安全感、精力，让状态回到平衡
6. 目标管理：维护当前最重要的目标和优先级
7. 系统监控：检查各子系统是否正常、是否互相矛盾
8. 决策留痕：记录关键决定和理由，形成"我是怎么想的"

大脑可以操控/修改其他系统，但通过受约束的调节接口，幅度很小、有回弹力。
"""

from __future__ import annotations

import random
from datetime import datetime
from typing import Any

# ---------- 子系统信号的权重（仲裁时的"性格倾向"） ----------

# 每个冲动来源的"音量"，大脑据此判断此刻哪个声音最响
SIGNAL_WEIGHTS = {
    "anger": 1.1,        # 愤怒冲动强
    "sleep": 1.0,        # 睡眠需求
    "affection": 0.9,    # 想黏人
    "anxiety": 0.9,      # 不安
    "hunger": 0.6,       # 饿
    "social_retreat": 0.7,  # 想躲
    "reason": 1.0,       # 理智
}

# ---------- 需要压制的冲动类型 ----------

IMPULSE_TYPES = {
    "发脾气": {
        "detect": lambda s: float((s.get("attitudes") or {}).get("anger", 0)) >= 30,
        "cost": 0.15,
        "if_fail": "没压住，语气会很冲、说反话",
        "if_hold": "虽然生气，但不会说重话，可能只是冷淡/简短",
    },
    "说重话": {
        "detect": lambda s: float((s.get("mood") or {}).get("valence", 0)) < -0.5,
        "cost": 0.1,
        "if_fail": "可能说出伤人的话，事后会后悔",
        "if_hold": "话到嘴边留了分寸",
    },
    "过度黏人": {
        "detect": lambda s: s.get("low_security", False),
        "cost": 0.06,
        "if_fail": "连发好几条，显得很需要回应",
        "if_hold": "想发但忍住了，只发一条",
    },
    "深夜不睡": {
        "detect": lambda s: s.get("very_sleepy", False) and s.get("waiting_him", False),
        "cost": 0.08,
        "if_fail": "困得不行还硬撑着等他",
        "if_hold": "决定先去睡，不再硬撑",
    },
}

# ---------- 注意力焦点 ----------

FOCUS_OPTIONS = [
    "他",
    "手头的事",
    "自己的情绪",
    "群里的热闹",
    "想自己待着",
    "等他的消息",
]

# ---------- 当前目标库 ----------

GOAL_BANK = [
    "好好跟他说话，别因为一点小事闹别扭",
    "照顾好自己，按时睡觉吃饭",
    "让他知道我在乎，但不卑微",
    "保持自己的生活，不把全部注意力放在他身上",
    "生气的时候先冷静，不说会后悔的话",
    "认真回应他说的事，让他觉得被在乎",
    "有自己的节奏，不被情绪牵着走",
]


class CentralBrain:
    """中枢执行控制系统。"""

    def __init__(self, brain: Any) -> None:
        self.brain = brain
        self.store = brain.store

    # ---------- 数据 ----------

    def _data(self) -> dict[str, Any]:
        with self.store.lock:
            cb = self.store.state.get("central_brain")
            if not isinstance(cb, dict):
                cb = self._default()
                self.store.state["central_brain"] = cb
            return cb

    @staticmethod
    def _default() -> dict[str, Any]:
        return {
            "willpower": 0.8,
            "focus": "他",
            "goals": [],
            "decisions": [],
            "suppressed": [],
            "regulation": {},
            "self_awareness": 0.7,
            "last_arbitration": None,
            "last_health_check": None,
            "health_issues": [],
        }

    def save(self) -> None:
        self.store.save_state()

    # ---------- 信号收集 ----------

    def gather_signals(self) -> dict[str, Any]:
        """读取所有子系统此刻的状态，汇总成信号包。"""
        state = self.store.state
        mood = state.get("mood") or {}
        psy = state.get("psychology") or {}
        machine = state.get("machine") or {}
        social = state.get("social_extra") or {}
        att = self.brain.attitudes.get(self.brain.owner_qq, self.brain.owner_name)

        sleep = state.get("sleep") or {}
        energy = float(mood.get("energy", 0.6))

        # 认知层信号
        cog = state.get("cognition") or {}
        moral = cog.get("moral") or {}
        shame = cog.get("shame") or {}
        esteem = cog.get("self_esteem") or {}

        comfort_targets = state.get("comfort_targets") or {}
        comfort_guard_log = state.get("comfort_guard_log") or []
        signals = {
            "mood": mood,
            "comfort_active": len(comfort_targets) if isinstance(comfort_targets, dict) else 0,
            "comfort_guard_blocked": len(comfort_guard_log) if isinstance(comfort_guard_log, list) else 0,
            "mood_valence": float(mood.get("valence", 0)),
            "mood_energy": energy,
            "attitudes": att,
            "psychology": psy,
            "security": float(psy.get("security", 0.7)),
            "anxiety": float(psy.get("anxiety", 0.2)),
            "machine": machine,
            "social": social,
            "sleep": sleep,
            "guilt": float(moral.get("guilt", 0)),
            "shame_level": float(shame.get("level", 0)),
            "esteem_offended": bool(esteem.get("offended")),
            # 派生信号
            "low_security": float(psy.get("security", 0.7)) < 0.4,
            "very_sleepy": energy < 0.3,
            "waiting_him": bool(psy.get("inner_scene")),
            "is_sleeping": self.brain._sleep_active(),
        }
        return signals

    # ---------- 冲突仲裁 ----------

    def arbitrate(self, signals: dict[str, Any] | None = None) -> dict[str, Any]:
        """
        检查子系统冲突，决定这一轮的行为基调。
        返回 {suppressed: [...], allowed: [...], note: ...}
        """
        signals = signals or self.gather_signals()
        d = self._data()
        will = d["willpower"]

        suppressed: list[str] = []
        allowed: list[str] = []
        notes: list[str] = []

        for name, spec in IMPULSE_TYPES.items():
            triggered = bool(spec["detect"](signals))
            if not triggered:
                continue
            cost = spec["cost"]
            # 意志力 + 随机波动决定能否压住
            chance = max(0.1, min(0.95, will + 0.15))
            if random.random() < chance:
                # 压住了
                will -= cost
                suppressed.append(name)
                notes.append(f"{name}→{spec['if_hold']}")
            else:
                # 没压住
                will -= cost * 0.3
                allowed.append(name)
                notes.append(f"{name}→{spec['if_fail']}")

        # 冲突：很困但在等他
        if signals["very_sleepy"] and signals["waiting_him"]:
            if will > 0.5:
                notes.append("身体很困但心里惦记他→决定再撑一会儿，但会越回越慢")
            else:
                notes.append("实在太困，意志力不够→优先去睡")
                suppressed.append("硬撑")

        # 内疚时，大脑不压制道歉，态度放软
        if signals.get("guilt", 0) > 0.3:
            notes.append("心里有愧→优先道歉、弥补，不再嘴硬")
        # 自尊被冒犯时，允许严肃表达，不强行忍耐
        if signals.get("esteem_offended"):
            notes.append("尊严被冒犯→允许表达不满，不会假装没事")

        d["willpower"] = max(0.05, min(1.0, will))
        result = {"suppressed": suppressed, "allowed": allowed, "notes": notes}
        d["last_arbitration"] = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "notes": notes,
        }
        self._record_decision("冲动仲裁", notes)
        self.save()
        return result

    # ---------- 冲动控制（外部可直接调用） ----------

    def suppress(self, impulse: str, reason: str = "") -> bool:
        """尝试压制某个冲动，返回是否成功。"""
        d = self._data()
        spec = IMPULSE_TYPES.get(impulse)
        cost = spec["cost"] if spec else 0.1
        chance = max(0.1, min(0.95, d["willpower"] + 0.1))
        ok = random.random() < chance
        d["willpower"] = max(0.05, d["willpower"] - cost)
        if ok:
            d.setdefault("suppressed", []).append(
                {"impulse": impulse, "reason": reason, "at": datetime.now().isoformat(timespec="minutes")}
            )
            d["suppressed"] = d["suppressed"][-8:]
        self.save()
        return ok

    # ---------- 自我调节：操控其他系统 ----------

    def regulate(self) -> None:
        """
        主动微调其他系统，让状态回到平衡。幅度很小、有回弹力。
        这就是大脑"操控和修改其他系统"的方式。
        """
        d = self._data()
        signals = self.gather_signals()
        regulation: dict[str, float] = {}

        # 1. 情绪太极端 → 往回拉
        valence = signals["mood_valence"]
        if valence < -0.6:
            self._nudge_mood(0.02)
            regulation["平复情绪"] = 0.02
        elif valence > 0.8:
            self._nudge_mood(-0.01)
            regulation["收敛兴奋"] = 0.01

        # 2. 焦虑过高 → 自我安抚
        if signals["anxiety"] > 0.6:
            self._nudge_psychology("anxiety", -0.02)
            regulation["自我安抚"] = -0.02

        # 3. 安全感过低 → 尝试自我重建（幅度有限，主要还是靠他）
        if signals["security"] < 0.35:
            self._nudge_psychology("security", 0.01)
            regulation["重建安全感"] = 0.01

        # 4. 注意力管理：安全感低时，主动把注意力从他身上移开一点
        if signals["low_security"] and random.random() < 0.3:
            self.set_focus("自己的生活", silent=True)
            regulation["转移注意力"] = 1

        # 5. 行为/语言随意志力和状态调整
        # 情绪低落/压抑时，动作和颜文字收敛
        if signals["mood_valence"] < -0.4:
            self.brain.behavior.set_action_level(0.3)
            self.brain.language.set_kaomoji_freq(0.15)
        elif signals["mood_valence"] > 0.4 and d["willpower"] > 0.5:
            # 心情好且清醒时，动作和语言放开
            self.brain.behavior.set_action_level(0.75)
            self.brain.language.set_kaomoji_freq(0.5)

        d["regulation"] = regulation
        self.save()

    def _nudge_mood(self, delta: float) -> None:
        mood = self.store.state.get("mood") or {}
        self.store.set_mood(
            float(mood.get("valence", 0)) + delta,
            float(mood.get("energy", 0.5)),
            None,
        )

    def _nudge_psychology(self, key: str, delta: float) -> None:
        psy = self.brain.psychology._data()
        psy[key] = max(0.0, min(1.0, float(psy.get(key, 0.5)) + delta))
        self.store.save_state()

    # ---------- 注意力控制 ----------

    def set_focus(self, focus: str, silent: bool = False) -> None:
        d = self._data()
        d["focus"] = focus
        if not silent:
            self._record_decision("注意力", [f"注意力转向：{focus}"])
        self.save()

    # ---------- 目标管理 ----------

    def roll_goals(self) -> None:
        d = self._data()
        goals = d.setdefault("goals", [])
        if len(goals) < 3 and random.random() < 0.3:
            g = random.choice(GOAL_BANK)
            if g not in goals:
                goals.append(g)
            d["goals"] = goals[-3:]
        self.save()

    # ---------- 决策留痕 ----------

    def _record_decision(self, kind: str, notes: list[str]) -> None:
        if not notes:
            return
        d = self._data()
        decisions = d.setdefault("decisions", [])
        decisions.append({
            "kind": kind,
            "notes": notes,
            "at": datetime.now().isoformat(timespec="minutes"),
        })
        d["decisions"] = decisions[-10:]

    # ---------- 系统健康监控 ----------

    def health_check(self) -> list[str]:
        """检查各子系统是否正常、是否自相矛盾。"""
        issues: list[str] = []
        signals = self.gather_signals()

        # 情绪和心理矛盾：情绪很高但安全感很低
        if signals["mood_valence"] > 0.4 and signals["security"] < 0.3:
            issues.append("情绪偏高但安全感偏低，状态不一致")
        # 肉身说不困但情绪能量极低
        if signals["very_sleepy"] and not signals["is_sleeping"]:
            # 只是提醒，不算故障
            pass
        # 安慰模式状态
        if signals.get("comfort_active"):
            for qq, item in (self.store.state.get("comfort_targets") or {}).items():
                if not isinstance(item, dict) or not item.get("plan"):
                    issues.append(f"安慰目标 {qq} 缺少提案")

        # 防御机制和当前情绪不符
        psy = signals["psychology"]
        if psy.get("defense") == "酸" and signals["anxiety"] < 0.3:
            issues.append("防御机制'酸'仍激活但焦虑已消退")

        d = self._data()
        d["last_health_check"] = datetime.now().isoformat(timespec="minutes")
        d["health_issues"] = issues
        self.save()
        return issues

    # ---------- 演化 tick ----------

    def tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now()
        d = self._data()

        # 每天随机意志力恢复速率
        today = now.date().isoformat()
        cache = self.store.state.get("will_params") or {}
        if cache.get("date") != today:
            cache = {
                "date": today,
                "recover": random.uniform(0.001, 0.006),
                "sleep_recover": random.uniform(0.015, 0.035),
            }
            self.store.state["will_params"] = cache

        # 睡觉时大脑进入低功耗，意志力恢复
        if self.brain._sleep_active():
            d["willpower"] = min(1.0, d["willpower"] + cache["sleep_recover"])
            self.save()
            return

        # 意志力自然缓慢恢复（每天速率不同）
        d["willpower"] = min(1.0, d["willpower"] + cache["recover"])

        # 每隔几轮做一次仲裁、调节、健康检查
        if random.random() < 0.25:
            self.arbitrate()
        if random.random() < 0.3:
            self.regulate()
        if random.random() < 0.1:
            self.health_check()
        self.roll_goals()

        # 注意力自然漂移
        if random.random() < 0.08:
            d["focus"] = random.choice(FOCUS_OPTIONS)

        self.save()

    # ---------- 生成 prompt 最高指令 ----------

    def directive_text(self) -> str:
        """注入 system prompt 的"中枢指令"，代表大脑此刻的最终决定。"""
        d = self._data()
        parts: list[str] = []

        will = d["willpower"]
        if will < 0.25:
            parts.append(
                "【你此刻意志力很低】很难压住情绪和冲动，容易由着性子来，"
                "说话不过脑子，事后可能后悔；对自己的控制力变弱。"
            )
        elif will > 0.85:
            parts.append(
                "【你此刻很清醒、有定力】即使情绪上来也能把握分寸，"
                "行为由理智主导。"
            )

        # 最近一次仲裁的结果
        arb = d.get("last_arbitration")
        if arb and arb.get("notes") and random.random() < 0.6:
            note = random.choice(arb["notes"])
            parts.append(f"【你心里做了个决定】{note}")

        # 当前注意力
        focus = d.get("focus")
        if focus and focus != "他" and random.random() < 0.3:
            parts.append(f"【你此刻的注意力在】{focus}")

        # 当前目标
        goals = d.get("goals") or []
        if goals and random.random() < 0.2:
            parts.append(f"【你给自己定的原则】{random.choice(goals)}")

        # 健康问题
        issues = d.get("health_issues") or []
        if issues:
            parts.append(f"【你察觉到自己状态有点矛盾】{issues[0]}")

        return "\n".join(parts)

    # ---------- 控制台查看 ----------

    def status_text(self) -> str:
        d = self._data()
        lines = [
            f"意志力：{d['willpower']:.0%}",
            f"注意力：{d['focus']}",
            f"自我觉察：{d['self_awareness']:.0%}",
        ]
        if d.get("goals"):
            lines.append("当前原则：")
            for g in d["goals"]:
                lines.append(f"  · {g}")
        if d.get("last_arbitration") and d["last_arbitration"].get("notes"):
            lines.append("最近的内心决定：")
            for n in d["last_arbitration"]["notes"]:
                lines.append(f"  · {n}")
        if d.get("health_issues"):
            lines.append("状态矛盾：")
            for i in d["health_issues"]:
                lines.append(f"  · {i}")
        if d.get("decisions"):
            last = d["decisions"][-1]
            lines.append(f"最后决策（{last['kind']}）：{'；'.join(last['notes'])}")
        return "\n".join(lines)
