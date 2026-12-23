"""命令意图门：先让模型判断“是不是在命令她做事”，再执行行为。

参考：
- Austin (1962) How to Do Things with Words：言语行为
- Searle (1969) Speech Acts：以言行事
- Grice (1975) 合作原则：意图与字面意义可能不一致
- Zhang et al. (2023) intent classification / HRI command grounding：
  先把指令与陈述、提问、情绪表达分开，再执行动作
"""

from __future__ import annotations

import logging
from typing import Any

from .llm import LLMError, parse_json
from . import adaptive

log = logging.getLogger(__name__)

ACTIONS = (
    "sleep", "wake", "mute", "send_private", "send_group", "task",
    "lookup", "remember", "moment", "sticker", "curiosity", "surprise",
    "screenshot", "remind", "open", "type", "quiet", "none",
)

SYSTEM = """你是大肥鱼的命令意图门。先判断阿明这句话是不是在命令大肥鱼执行一个具体行为。

只输出 JSON：
{
  "speech_act": "command|request|question|statement|emotion|joke|meta",
  "addressed_to": "bot|owner|third|group|unknown",
  "is_command": true/false,
  "action": "sleep|wake|mute|send_private|send_group|task|lookup|remember|moment|sticker|curiosity|surprise|screenshot|remind|open|type|none",
  "confidence": 0.0-1.0,
  "reason": "一句话"
}

关键规则：
- 陈述自己的状态不是命令：我睡了、我困了、我要睡觉、晚安、我醒了 → is_command=false, action=none
- 只有明确要求她做才算命令：你去睡、睡觉去、快睡、醒醒、别睡了、去跟X说、帮我查、发个表情
- 提问、情绪、吐槽、分享日常、单纯说“睡觉”两个字但没指向她 → 不是命令
- 语义不确定时 is_command=false，宁可不动
- "晚安" 默认是结束语，不是命令；只有前面明确让她睡/她已在睡且被要求时才按命令
- 他表达"现在别打扰我"（我在忙 / 别烦 / 换个话题 / 我还没看完 / 先别发 / 等下再说）→ action="quiet"，speech_act 可以是 statement，这不是命令但意思明确
- 他只是在说自己的状态（我困了 / 我去睡了 / 我醒了）→ action="none"，addressed_to="owner"
- action 只在 is_command=true 时有意义；普通聊天用 none
"""


class IntentGate:
    def __init__(self, llm: Any, threshold: float | None = None):
        self.llm = llm
        # 阈值由当前关系/负载/压力投影；0.62 只作为未 bind 时的历史锚点。
        self.threshold = adaptive.confidence_threshold("intent") if threshold is None else threshold
        self._cache: dict[str, dict[str, Any]] = {}

    def classify(self, text: str) -> dict[str, Any]:
        value = (text or "").strip()
        if not value:
            return {"is_command": False, "action": "none", "confidence": 1.0, "reason": "空"}
        if value.startswith(("/", "／")):
            return {"is_command": False, "action": "none", "confidence": 1.0, "reason": "斜杠命令"}
        if value in self._cache:
            return self._cache[value]
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": SYSTEM}, {"role": "user", "content": value}],
                purpose="intent",
                json_mode=True,
                temperature=0.1,
                max_tokens=220,
                # 这是极短的分类判断，别让它走推理档位白等几秒
                reasoning_effort="off",
            )
            data = parse_json(raw)
        except LLMError as exc:
            log.warning("命令意图判断失败，按非命令处理：%s", exc)
            data = {}
        except Exception as exc:  # noqa: BLE001
            log.warning("命令意图判断异常，按非命令处理：%s", exc)
            data = {}
        if not isinstance(data, dict):
            data = {}
        action = str(data.get("action") or "none").lower()
        if action not in ACTIONS:
            action = "none"
        try:
            confidence = float(data.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        command = bool(data.get("is_command")) and confidence >= self.threshold and action != "none"
        # "别打扰我"这类不是命令，但意图明确，单独给个标记，代码里据此降频而不是按关键词
        quiet = action == "quiet" and confidence >= adaptive.confidence_threshold("quiet")
        result = {
            "is_command": command,
            "speech_act": str(data.get("speech_act") or "statement"),
            "addressed_to": str(data.get("addressed_to") or "unknown"),
            "action": action,
            "quiet": quiet,
            "confidence": round(confidence, 2),
            "reason": str(data.get("reason") or "")[:160],
        }
        self._cache[value] = result
        if len(self._cache) > 200:
            self._cache = dict(list(self._cache.items())[-100:])
        return result
