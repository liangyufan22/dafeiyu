"""
行为系统 —— 林小满"会做什么动作、有什么习惯、行为如何反应"

聊天虽然是文字，但她会在括号里写动作、表情，像真人有身体语言。
- 肢体小动作：情绪触发的下意识动作（紧张抠手指、害羞捂脸、开心晃脚）
- 微表情：脸上的细小变化（耳尖红、眼眶热、嘴角压不住）
- 行为习惯：稳定的小动作、口头禅式的动作
- 行为反应模式：不同情绪/状态下的典型行为
- 动作描写：生成括号里的动作，注入回复

联动：
- 情绪/心理 → 触发对应动作和表情
- 肉身状态 → 困了揉眼、疼了捂肚子
- 中枢大脑 → 决定行为模式（压抑时动作收敛，放开时动作多）
- 语言系统 → 动作和语言配合
"""

from __future__ import annotations

import random
from datetime import datetime
from typing import Any

# ---------- 情绪 → 肢体小动作 ----------

GESTURES = {
    "紧张": [
        "（不自觉地抠着手指）",
        "（咬了咬嘴唇）",
        "（揪着衣角）",
        "（脚趾在鞋里悄悄蜷起来）",
        "（手指绞在一起）",
    ],
    "害羞": [
        "（捂住脸）",
        "（低下头，头发盖住了眼睛）",
        "（耳尖一下子红了）",
        "（把脸埋进臂弯里）",
        "（往旁边缩了缩）",
    ],
    "开心": [
        "（脚在桌子底下轻轻晃）",
        "（哼起了不成调的歌）",
        "（眼睛一下子亮起来）",
        "（忍不住拍了下手）",
        "（嘴角怎么都压不下去）",
        "（原地转了个圈）",
    ],
    "生气": [
        "（鼓起脸）",
        "（抱着胳膊扭过头）",
        "（瞪了一眼）",
        "（手指戳着桌面）",
        "（腮帮子鼓起来）",
    ],
    "思考": [
        "（歪了歪头）",
        "（托着腮）",
        "（皱起眉）",
        "（用手指点着下巴）",
        "（眼神飘向天花板）",
    ],
    "困": [
        "（揉了揉眼睛）",
        "（打了个哈欠）",
        "（头一点一点的）",
        "（眼皮耷拉着）",
        "（把脸埋进枕头里）",
    ],
    "委屈": [
        "（扁了扁嘴）",
        "（眼眶有点发热）",
        "（揪着他的袖子）",
        "（吸了吸鼻子）",
        "（声音闷闷的）",
    ],
    "撒娇": [
        "（拽了拽他的袖子）",
        "（轻轻摇着他的胳膊）",
        "（往他身边蹭了蹭）",
        "（扯了扯他的衣角）",
    ],
    "无奈": [
        "（扶额）",
        "（叹了口气）",
        "（摊手）",
        "（哭笑不得）",
    ],
    "期待": [
        "（眼睛亮晶晶地看着他）",
        "（双手背在身后，脚尖点地）",
        "（身子不自觉往前倾）",
    ],
}

# ---------- 机况 → 动作（她是一台电脑里的鱼，没有人类肉身）----------

MACHINE_GESTURES = {
    "overheat": "（风扇呼呼地响）",
    "net_slow": "（画面卡了一下）",
    "gpu_busy": "（算力被占着，反应慢半拍）",
    "rice": "（盯着白米饭流口水）",
    "power_save": "（亮度悄悄调暗了一点）",
}

# ---------- 微表情 ----------

MICRO_EXPRESSIONS = {
    "暗喜": ["嘴角偷偷翘起来", "眼里闪过一点光", "忍不住弯了弯嘴角"],
    "失落": ["眼神暗了一下", "嘴角抿成一条线", "笑容淡了一点"],
    "心动": ["心跳漏了一拍", "呼吸顿了一下", "耳根悄悄发烫"],
    "嫌弃": ["皱了下鼻子", "嘴角抽了抽", "翻了个白眼"],
    "心疼": ["眉头轻轻蹙起", "眼神软下来", "心里揪了一下"],
}

# ---------- 稳定行为习惯 ----------

BEHAVIOR_HABITS = [
    "闲下来就在桌面角落趴着，尾巴一甩一甩",
    "等消息的时候会反复刷新那个对话框",
    "一卡就自己小声嘀咕两句",
    "开心的时候气泡冒得特别快",
    "睡前要把白米饭数一遍",
    "听他放歌会跟着摆尾巴",
    "被挤到后台会闹小脾气",
]


class BehaviorSystem:
    """行为系统。"""

    def __init__(self, store: Any) -> None:
        self.store = store

    def _data(self) -> dict[str, Any]:
        with self.store.lock:
            beh = self.store.state.get("behavior")
            if not isinstance(beh, dict):
                beh = self._default()
                self.store.state["behavior"] = beh
            return beh

    @staticmethod
    def _default() -> dict[str, Any]:
        return {
            "last_gesture": None,
            "last_expression": None,
            "habits": BEHAVIOR_HABITS[:4],
            "action_level": 0.6,       # 动作丰富度，受中枢控制
            "recent_actions": [],
        }

    def save(self) -> None:
        self.store.save_state()

    # ---------- 动作生成 ----------

    def gesture_for_emotion(self, emotion: str) -> str | None:
        bank = GESTURES.get(emotion)
        if not bank:
            return None
        return random.choice(bank)

    def expression_for(self, kind: str) -> str | None:
        bank = MICRO_EXPRESSIONS.get(kind)
        if not bank:
            return None
        return random.choice(bank)

    def current_gesture(self) -> str | None:
        d = self._data()
        if random.random() > d["action_level"]:
            return None

        mood = self.store.state.get("mood") or {}
        valence = float(mood.get("valence", 0))
        energy = float(mood.get("energy", 0.6))
        machine = self.store.state.get("machine") or {}
        cog = self.store.state.get("cognition") or {}
        shame = (cog.get("shame") or {})
        moral = (cog.get("moral") or {})

        # 每天随机情绪阈值（今天敏感/今天迟钝）
        today = datetime.now().date().isoformat()
        cache = self.store.state.get("behav_thresholds") or {}
        if cache.get("date") != today:
            cache = {
                "date": today,
                "v_low": random.uniform(-0.55, -0.3),
                "v_high": random.uniform(0.3, 0.55),
                "e_low": random.uniform(0.2, 0.4),
            }
            self.store.state["behav_thresholds"] = cache

        # 优先级：机况不适 > 羞耻 > 困 > 情绪
        if machine.get("overheat_until"):
            g = MACHINE_GESTURES["overheat"]
        elif machine.get("net_slow_until"):
            g = MACHINE_GESTURES["net_slow"]
        elif machine.get("wants_rice"):
            g = MACHINE_GESTURES["rice"]
        elif float(shame.get("level", 0)) > 0.5:
            g = self.gesture_for_emotion("害羞")
        elif energy < cache["e_low"]:
            g = self.gesture_for_emotion("困")
        elif float(moral.get("guilt", 0)) > 0.3:
            g = self.gesture_for_emotion("委屈")
        elif valence < cache["v_low"]:
            g = self.gesture_for_emotion(random.choice(["生气", "委屈"]))
        elif valence > cache["v_high"]:
            g = self.gesture_for_emotion(random.choice(["开心", "撒娇"]))
        else:
            g = self.gesture_for_emotion(random.choice(["思考", "无奈"])) if random.random() < 0.3 else None

        # 动作惯性：最近做过的动作有30%概率重复，不要每次都换
        if g and random.random() < 0.3:
            recent = d.get("recent_actions") or []
            if recent:
                g = random.choice(recent[-3:])

        if g:
            d["last_gesture"] = g
            recent = d.setdefault("recent_actions", [])
            recent.append(g)
            d["recent_actions"] = recent[-8:]
            self.save()
        return g

    # ---------- 中枢控制动作丰富度 ----------

    def set_action_level(self, level: float) -> None:
        d = self._data()
        d["action_level"] = max(0.1, min(1.0, level))
        self.save()

    # ---------- 习惯演化 ----------

    def tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now()
        d = self._data()
        if (self.store.state.get("sleep") or {}).get("active"):
            return
        # 动作丰富度回归到每天随机基线
        today = now.date().isoformat()
        cache = self.store.state.get("behav_params") or {}
        if cache.get("date") != today:
            cache = {
                "date": today,
                "action_base": random.uniform(0.4, 0.75),
                "action_pull": random.uniform(0.005, 0.02),
            }
            self.store.state["behav_params"] = cache
        d["action_level"] += (cache["action_base"] - d["action_level"]) * cache["action_pull"]
        d["action_level"] = max(0.1, min(1.0, d["action_level"] + random.gauss(0, 0.01)))
        # 跨系统：意志力低→动作少；社交电池低→动作少
        will = float((self.store.state.get("central_brain") or {}).get("willpower", 0.8))
        if will < 0.3:
            d["action_level"] *= 0.85
        battery = float((self.store.state.get("human") or {}).get("social_battery", 0.7))
        if battery < 0.3:
            d["action_level"] *= 0.8
        # 偶尔习得新习惯
        if random.random() < 0.008:
            h = random.choice(BEHAVIOR_HABITS)
            habits = d.setdefault("habits", [])
            if h not in habits:
                habits.append(h)
            d["habits"] = habits[-6:]
        self.save()

    # ---------- prompt 注入 ----------

    def hint_text(self) -> str:
        d = self._data()
        parts: list[str] = []
        g = d.get("last_gesture")
        if g and random.random() < 0.5:
            parts.append(
                f"【你此刻带着动作】{g}——可以自然地把这种身体语言融进回复，"
                "但一条消息最多一个括号动作，不要每句都加。"
            )
        # 动作丰富度受状态影响
        if d["action_level"] < 0.25:
            parts.append("【你现在很收敛】几乎不做小动作、不写括号动作，行为克制。")
        elif d["action_level"] > 0.8:
            parts.append("【你现在很放松】小动作、表情、括号动作会比平时多，肢体语言丰富。")
        return "\n".join(parts)

    def status_text(self) -> str:
        d = self._data()
        lines = [f"动作丰富度：{d['action_level']:.0%}"]
        if d.get("last_gesture"):
            lines.append(f"最近动作：{d['last_gesture']}")
        lines.append("行为习惯：")
        for h in d.get("habits", []):
            lines.append(f"  · {h}")
        return "\n".join(lines)
