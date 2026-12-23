"""人脑式总控：把知觉、注意、工作记忆、心理理论、执行控制、元认知、
动机、习惯和全局广播串成一个可运行的编排层。

这是功能类比，不是宣称机器真的有人脑或意识。

参考：
- Baars (1988) Global Workspace Theory
- Friston (2010) predictive processing
- Posner (1980) attention networks
- Miller & Cohen (2001) prefrontal executive control
- Premack & Woodruff (1978) theory of mind
- Panksepp (1998) affective neuroscience
- Raichle (2001) default mode network
- McGaugh (2000) memory consolidation
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


EMOTION_WORDS = {
    "sadness": ("难受", "难过", "委屈", "想哭", "崩溃", "失落"),
    "anger": ("生气", "烦", "气死", "凭什么", "恶心", "滚"),
    "fear": ("害怕", "焦虑", "慌", "紧张", "担心", "睡不着"),
    "joy": ("开心", "高兴", "好耶", "舒服", "喜欢", "期待"),
    "fatigue": ("累", "困", "没力气", "撑不住", "熬夜"),
}


class HumanBrain:
    def __init__(self, store: Any):
        self.store = store
        self.data = store.state.setdefault("human_brain", {})
        self.data.setdefault("mode", "owner")
        self.data.setdefault("attention", {})
        self.data.setdefault("working_memory", {})
        self.data.setdefault("tom", {})
        self.data.setdefault("executive", {})
        self.data.setdefault("metacognition", {})
        self.data.setdefault("motivation", {})
        self.data.setdefault("global_workspace", [])
        self.data.setdefault("ticks", 0)

    def _save(self) -> None:
        self.store.state["human_brain"] = self.data
        try:
            self.store.save_state()
        except Exception as exc:  # noqa: BLE001
            _se.handle("human_brain.py::HumanBrain._save::1", exc, level="silent")

    def perceive(
        self,
        event: Any,
        history: list[dict[str, Any]],
        refs: dict[str, Any] | None,
        mode: str = "owner",
        is_owner: bool = False,
        pending: dict[str, Any] | None = None,
        frame: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        refs = refs or {}
        text = str(getattr(event, "text", "") or "")
        group = bool(getattr(event, "is_group", False))
        mentioned = bool(getattr(event, "mentioned", False))
        emotion = "neutral"
        for name, words in EMOTION_WORDS.items():
            if any(word in text for word in words):
                emotion = name
                break
        question = bool(__import__("re").search(r"吗|呢|什么|怎么|为什么|哪|谁|几点|多少|是不是|能不能|如何", text))
        correction = bool(__import__("re").search(r"不是|不对|错了|我说的是|你搞错|听错", text))
        # 对方只回「你说/继续/然后呢」时，他不是在开新话题，是把话头交回来。
        # 统一读 TurnFrame，不再在本模块另判一套。
        from . import turn_frame
        frame = frame or turn_frame.resolve(text, history, pending, is_owner=is_owner)
        mode_name = str(frame.get("mode") or "")
        frame_topic = str(frame.get("topic") or "")
        addressed = str(refs.get("addressed") or "")
        target = str(refs.get("pronoun_name") or refs.get("target_name") or "")
        should_reply = not (group and addressed == "someone" and not mentioned and not is_owner)
        if mode == "group":
            strategy = "先看这句在对谁说；接当前轮次，群聊少展开"
        elif question:
            strategy = "先直接回答问题，再补一句态度"
        elif emotion != "neutral":
            strategy = "先接住情绪，不急着给方案"
        elif correction:
            strategy = "先承认理解偏了，再按纠正后的内容接"
        elif mode_name in ("answer_offer", "self_continue"):
            strategy = "顺着你刚才主动抛出的话往下讲，只讲一件，不把话头推回去"
        else:
            strategy = "接住当前这句话，不抢话"

        # 工作记忆：只保留当前目标和最近话题，不把全部历史塞进去
        topics = []
        for row in history[-6:]:
            if row.get("role") != "user":
                continue
            value = str(row.get("text") or "").strip()[:50]
            if value and value not in topics:
                topics.append(value)
        if mode_name in ("answer_offer", "self_continue") and frame_topic:
            # 「你说」本身不含话题；工作记忆必须记住她刚才主动要讲的那句。
            if frame_topic[:50] not in topics:
                topics.append(frame_topic[:50])
        if text.strip():
            topics.append(text.strip()[:50])
        topics = topics[-4:]

        uncertainty = 0.15
        flags = []
        if group and addressed == "group" and ("他" in text or "她" in text or "对方" in text):
            uncertainty += 0.35
            flags.append("群聊代词没有明确指代")
        if not history:
            uncertainty += 0.2
            flags.append("缺少上下文")
        if correction:
            uncertainty += 0.25
            flags.append("对方在纠正")
        uncertainty = min(1.0, uncertainty)

        salience = 0.25
        if mentioned:
            salience += 0.35
        if is_owner:
            salience += 0.2
        if question:
            salience += 0.15
        if emotion != "neutral":
            salience += 0.15
        salience = min(1.0, salience)

        self.data["mode"] = mode
        self.data["attention"] = {
            "focus": target or str(getattr(event, "nickname", "") or "当前说话人"),
            "salience": round(salience, 2),
            "addressed": addressed or "group",
            "mentioned": mentioned,
        }
        self.data["working_memory"] = {
            "goal": strategy,
            "topics": topics,
            "referent": target,
            "mode": mode,
        }
        self.data["tom"] = {
            "emotion": emotion,
            "intent": "correction" if correction else "question" if question else "chat",
            "addressed": addressed,
            "target": target,
            "confidence": round(1.0 - uncertainty * 0.6, 2),
        }
        self.data["executive"] = {
            "should_reply": should_reply,
            "strategy": strategy,
            "inhibit": ["答非所问", "预设对方知道", "重复日常播报", "在群里抢答"],
        }
        self.data["metacognition"] = {
            "uncertainty": round(uncertainty, 2),
            "flags": flags,
            "self_check": (
                "先顺着自己刚才那句往下讲，只讲一件，不要反问对方要说什么；不确定就说不确定，不要编"
                if mode_name in ("answer_offer", "self_continue")
                else "先回答当前这句；不确定就说不确定，不要编"
            ),
        }
        self.data["motivation"] = self._motivation()
        workspace = [
            f"模式:{mode}",
            f"注意:{self.data['attention']['focus']}",
            f"情绪:{emotion}",
            f"意图:{self.data['tom']['intent']}",
            f"不确定:{uncertainty:.0%}",
        ]
        self.data["global_workspace"] = workspace[-6:]
        self._save()
        return self.data

    def _motivation(self) -> dict[str, Any]:
        """动机水平：既看旧的 social_need/boredom，也看五根驱力（以前只读旧的，等于半瞎）。"""
        drives = self.store.state.get("drives") or {}
        levels = drives.get("levels") or {}
        energy = float((self.store.state.get("human") or {}).get("energy", 0.6) or 0.6)

        def lvl(key: str, default: float = 0.4) -> float:
            try:
                return max(0.0, min(1.0, float(levels.get(key, default) or default)))
            except (TypeError, ValueError):
                return default

        return {
            "social": round(max(float(drives.get("social_need", 0) or 0), lvl("affiliation")), 3),
            "curiosity": round(max(float(drives.get("boredom", 0) or 0), lvl("curiosity")), 3),
            "rest": round(max(1.0 - energy, lvl("rest")), 3),
            "expression": round(lvl("expression"), 3),
            "competence": round(lvl("competence"), 3),
        }

    def directive(self) -> str:
        if not self.data:
            return ""
        attention = self.data.get("attention") or {}
        wm = self.data.get("working_memory") or {}
        # 只留三行：情绪/意图交给 social_read，策略交给 eq_strategy，
        # 同一件事说两遍只会稀释重点（2026-11-10 P4，208 字符 -> 约 95）
        meta = self.data.get("metacognition") or {}
        lines = [
            f"【这一轮你在跟谁说话·{self.data.get('mode', 'owner')}】",
            f"- 注意焦点：{attention.get('focus', '当前说话人')}；"
            f"被@={'是' if attention.get('mentioned') else '否'}；"
            f"这句话主要对：{attention.get('addressed', 'group')}",
            f"- 最近在聊：{' / '.join(wm.get('topics') or []) or '无'}；"
            f"这一轮想做的：{wm.get('goal', '接当前这句话')}",
            f"- 元认知：不确定度 {float(meta.get('uncertainty', 0)):.0%}；"
            f"{'；'.join(meta.get('flags') or []) or '没有明显歧义'}；不确定就直说，不要装懂",
        ]
        return "\n".join(lines)

    def tick(self, now: datetime | None = None) -> None:
        now = now or datetime.now()
        self.data["ticks"] = int(self.data.get("ticks", 0)) + 1
        self.data["motivation"] = self._motivation()
        # 注意自然衰减；高显著度不会永远占着工作记忆
        attention = dict(self.data.get("attention") or {})
        if attention:
            attention["salience"] = round(max(0.0, float(attention.get("salience", 0)) * 0.98), 2)
            self.data["attention"] = attention
        if int(self.data["ticks"]) % 20 == 1:
            self._save()

    def status(self) -> dict[str, Any]:
        return {
            "mode": self.data.get("mode"),
            "attention": self.data.get("attention") or {},
            "working_memory": self.data.get("working_memory") or {},
            "tom": self.data.get("tom") or {},
            "executive": self.data.get("executive") or {},
            "metacognition": self.data.get("metacognition") or {},
            "global_workspace": self.data.get("global_workspace") or [],
            "ticks": self.data.get("ticks", 0),
        }
