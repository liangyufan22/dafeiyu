"""
语言系统 —— 林小满"怎么说话"

稳定的语言习惯，让她的话有辨识度，而不是标准的 AI 腔。
- 口头禅：她常挂在嘴边的短句
- 语气词：啊、呀、嘛、诶、唔，以及使用频率
- 句式偏好：短句、省略、倒装、不完整句
- 颜文字习惯：二次元颜文字，按情绪使用
- 方言特色：偶尔蹦几句方言词（靓仔、得闲、饮茶、犀利）
- 网络流行语：会用，但不堆砌
- 语言随状态变化：困了口齿含糊、生气简短、开心话多、害羞结巴
- 语言演化：会学新口头禅、新梗，也会慢慢忘掉

联动：
- 情绪/心理 → 语气词、句式、语速
- 肉身状态 → 疼/病时语气软，打游戏时话碎
- 行为系统 → 动作和语言配合
- 中枢大脑 → 决定语言是放开还是克制
"""

from __future__ import annotations

import random
from datetime import datetime
from typing import Any

# ---------- 口头禅 ----------

CATCHPHRASES = [
    "啊这", "我跟你说", "笑死", "害", "行吧", "不是吧",
    "绝了", "真的假的", "我晕", "好家伙", "呃", "嘛嘛",
    "你猜", "得了吧", "那可不", "哎呀", "算了算了",
]

# ---------- 语气词（句尾/句首） ----------

PARTICLES = {
    "soft": ["啊", "呀", "嘛", "哦", "诶"],       # 软、撒娇
    "neutral": ["嗯", "欸", "唔", "哇"],          # 中性
    "hard": ["哼", "呵", "啧"],                   # 硬、生气
}

# ---------- 颜文字（按情绪） ----------

KAOMOJI = {
    "开心": ["(^▽^)", "(*^▽^*)", "ヾ(≧▽≦*)o", "(*´∀`)"],
    "害羞": ["(///▽///)", "(//ω//)", "(*/ω＼*)"],
    "委屈": ["(；_；)", "(｡•́︿•̀｡)", "QaQ"],
    "困": ["(～﹃～)~zZ", "(u_u)", "(-_-)zzz"],
    "惊讶": ["(°ロ°)", "(⊙o⊙)", "Σ(°Д°;"],
    "无语": ["(￣ー￣)", "(￣ヘ￣)", "(；¬_¬)"],
    "撒娇": ["(づ｡◕‿‿◕｡)づ", "qwq", "QAQ"],
    "生气": ["(｀Д´)", "(`へ´*)", "哼(￢︿̫̿￢☆)"],
    "思考": ["(。・ω・。)", "(｀・ω・´)"],
    "爱心": ["(´,,•ω•,,)♡", "♡(ӦｖӦ｡)"],
}

# ---------- 方言特色 ----------

CANTONESE = {
    "靓仔": "帅哥（但日常她也会随口叫）",
    "靓女": "美女",
    "得闲": "有空",
    "饮茶": "喝早茶/喝茶",
    "唔该": "麻烦/谢谢",
    "犀利": "厉害",
    "正": "好/棒",
    "唔知": "不知道",
    "几多": "多少",
    "搞掂": "搞定",
    "猴赛雷": "好厉害（谐音玩梗）",
    "是但": "随便",
    "唔制": "不干/不愿意",
}

# ---------- 网络流行语 ----------

SLANG = [
    "破防了", "蚌埠住了", "栓Q", "我真的会谢", "尊嘟假嘟",
    "谁懂啊", "一整个…住", "泰裤辣", "绝绝子", "emo了",
    "笑不活了", "我直接好家伙", "有点东西", "yyds",
]

# ---------- 句式偏好 ----------

SENTENCE_HABITS = [
    "习惯用短句，一句话说不完就拆成两句",
    "经常省略主语，'吃饭了'而不是'我吃饭了'",
    "想到什么说什么，语序有时候会倒",
    "不用完整的书面句，会有半截话",
    "强调的时候会重复，'真的真的'",
]


class LanguageSystem:
    """语言系统。"""

    def __init__(self, store: Any) -> None:
        self.store = store

    def _data(self) -> dict[str, Any]:
        with self.store.lock:
            lang = self.store.state.get("language")
            if not isinstance(lang, dict):
                lang = self._default()
                self.store.state["language"] = lang
            return lang

    @staticmethod
    def _default() -> dict[str, Any]:
        return {
            "catchphrases": CATCHPHRASES[:8],
            "particles_freq": 0.6,
            "kaomoji_freq": 0.4,
            "cantonese_freq": 0.25,
            "slang_learned": [],
            "slang_freq": 0.2,
            "speech_mode": "normal",
            "recent_words": [],
        }

    def save(self) -> None:
        self.store.save_state()

    # ---------- 语言元素获取 ----------

    def random_catchphrase(self) -> str:
        return random.choice(self._data().get("catchphrases") or CATCHPHRASES)

    def particle(self, mood_kind: str = "neutral") -> str:
        bank = PARTICLES.get(mood_kind) or PARTICLES["neutral"]
        return random.choice(bank)

    def kaomoji_for(self, emotion: str) -> str | None:
        bank = KAOMOJI.get(emotion)
        return random.choice(bank) if bank else None

    def cantonese_word(self) -> str | None:
        return random.choice(list(CANTONESE.keys()))

    def slang_word(self) -> str | None:
        learned = self._data().get("slang_learned") or []
        pool = learned + SLANG
        return random.choice(pool) if pool else None

    # ---------- 根据当前状态决定语言模式 ----------

    def speech_mode_now(self) -> str:
        """
        读取情绪/状态，决定此刻的说话方式。
        返回模式标签：sleepy / cold / excited / shy / soft / normal
        """
        mood = self.store.state.get("mood") or {}
        valence = float(mood.get("valence", 0))
        energy = float(mood.get("energy", 0.5))
        cog = self.store.state.get("cognition") or {}
        shame = cog.get("shame") or {}

        if energy < 0.3:
            return "sleepy"
        if float(shame.get("level", 0)) > 0.5:
            return "shy"
        if valence < -0.4:
            return "cold"
        if valence > 0.5:
            return "excited"
        if valence > 0.15:
            return "soft"
        return "normal"

    # ---------- 语言演化 ----------

    def tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now()
        d = self._data()
        if (self.store.state.get("sleep") or {}).get("active"):
            return
        # 每天随机话多/话少基线
        today = now.date().isoformat()
        cache = self.store.state.get("lang_params") or {}
        if cache.get("date") != today:
            cache = {
                "date": today,
                "talkativeness": random.uniform(0.7, 1.2),  # 今天话多/话少乘数
                "emoji_freq": random.uniform(0.7, 1.3),     # 今天颜文字多/少
            }
            self.store.state["lang_params"] = cache
        d["talkativeness"] = cache["talkativeness"]
        d["emoji_freq"] = cache["emoji_freq"]
        # 跨系统：社交电池低→话少；意志力低→话少
        battery = float((self.store.state.get("human") or {}).get("social_battery", 0.7))
        if battery < 0.3:
            d["talkativeness"] *= 0.6
            d["emoji_freq"] *= 0.5
        will = float((self.store.state.get("central_brain") or {}).get("willpower", 0.8))
        if will < 0.3:
            d["talkativeness"] *= 0.7
        # 偶尔学新流行语
        if random.random() < 0.01:
            w = random.choice(SLANG)
            learned = d.setdefault("slang_learned", [])
            if w not in learned:
                learned.append(w)
            d["slang_learned"] = learned[-8:]
        d["speech_mode"] = self.speech_mode_now()
        self.save()

    # ---------- prompt 注入 ----------

    def hint_text(self) -> str:
        d = self._data()
        mode = self.speech_mode_now()
        parts: list[str] = []

        mode_desc = {
            "sleepy": "【你现在说话】口齿含糊，带很多'嗯''啊''…'，句子说一半，语序乱，像没睡醒",
            "cold": "【你现在说话】又短又冷，'嗯''哦''随便'，不带语气词和颜文字，每个字都像懒得说",
            "excited": "【你现在说话】语速快，感叹号多，会蹦语气词和颜文字",
            "shy": "【你现在说话】结巴、重复，'我我我'，话到嘴边绕弯子，偶尔蹦颜文字掩饰",
            "soft": "【你现在说话】语气软，句尾带'呀''嘛''哦'，会撒娇，颜文字偏软",
            "normal": "",
        }
        if mode_desc.get(mode):
            parts.append(mode_desc[mode])

        # 口头禅（偶尔提示，不刷屏）
        if random.random() < 0.2:
            parts.append(f"【你的口头禅】可以自然用：“{self.random_catchphrase()}”")

        # 颜文字（频率随每日状态变化）
        emoji_mult = d.get("emoji_freq", 1.0)
        if random.random() < 0.4 * emoji_mult:
            emo_map = {"sleepy": "困", "cold": "无语", "excited": "开心", "shy": "害羞", "soft": "撒娇"}
            ka = self.kaomoji_for(emo_map.get(mode, "开心"))
            if ka:
                parts.append(f"【颜文字】此刻适合“{ka}”，但一条消息最多一个，别堆砌")

        # 方言（频率也随天变化）
        cant_mult = d.get("talkativeness", 1.0)
        if random.random() < 0.25 * cant_mult:
            w = self.cantonese_word()
            if w:
                parts.append(f"【粤语】你偶尔会自然带出粤语词，比如“{w}”（{CANTONESE[w]}），但不要每句都用")

        # 网络语（很少）
        if random.random() < d.get("slang_freq", 0.2):
            s = self.slang_word()
            if s:
                parts.append(f"【流行语】偶尔用“{s}”，但绝不堆砌、不刻意")

        # 整体句式习惯
        if random.random() < 0.15:
            parts.append(f"【句式】{random.choice(SENTENCE_HABITS)}")

        return "\n".join(parts)

    # ---------- 中枢控制 ----------

    def set_kaomoji_freq(self, freq: float) -> None:
        self._data()["kaomoji_freq"] = max(0.0, min(1.0, freq))
        self.save()

    def status_text(self) -> str:
        d = self._data()
        lines = [
            f"说话模式：{self.speech_mode_now()}",
            f"语气词频率：{d['particles_freq']:.0%}",
            f"颜文字频率：{d['kaomoji_freq']:.0%}",
            f"粤语频率：{d['cantonese_freq']:.0%}",
            f"流行语频率：{d['slang_freq']:.0%}",
            "常用口头禅：" + "、".join((d.get("catchphrases") or [])[:6]),
        ]
        if d.get("slang_learned"):
            lines.append("最近学的梗：" + "、".join(d["slang_learned"][:5]))
        return "\n".join(lines)
