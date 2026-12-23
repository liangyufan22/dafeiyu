"""连续情绪动力学与离散情绪。

参考：
- Kuppens et al. (2010) DynAffect：情绪围绕基线回归，受连续状态牵引
- Mehrabian & Russell (1974) PAD：pleasure-arousal-dominance
- Gebhard (2005) ALMA：情绪强度随时间衰减并影响行为
- Bowlby (1969) 依恋：关系深度改变亲密表达
"""

from __future__ import annotations

from typing import Any

from . import adaptive

NEG = ("难受", "痛苦", "累", "烦", "委屈", "崩溃", "焦虑", "压力", "失眠", "哭", "生气", "害怕", "孤单", "失败", "讨厌")
POS = ("开心", "高兴", "喜欢", "舒服", "顺利", "谢谢", "爱", "期待", "放松", "成功", "好笑")


def tag(text: str) -> dict[str, Any]:
    value = text or ""
    neg = sum(1 for word in NEG if word in value)
    pos = sum(1 for word in POS if word in value)
    total = pos + neg
    valence = max(-1.0, min(1.0, (pos - neg) / max(1, total)))
    # 唤醒度不是固定 0.25+0.08*n；它随事件密度和情绪绝对值走，并受当前能量调制。
    s = adaptive.signals()
    arousal = max(0.0, min(1.0, 0.35 * abs(valence) + 0.35 * (1.0 - 1.0 / (1.0 + total)) + 0.30 * s["energy"]))
    if neg > pos:
        dominant = "sadness" if any(w in value for w in ("难受", "哭", "委屈", "失败")) else "anger"
    elif pos > neg:
        dominant = "joy"
    else:
        dominant = "neutral"
    return {"valence": round(valence, 3), "arousal": round(arousal, 3), "dominant": dominant}


def continuous_couplings(
    mood: dict[str, Any],
    human: dict[str, Any],
    psych: dict[str, Any],
    cog: dict[str, Any],
    central: dict[str, Any],
) -> tuple[float, float]:
    """返回每 tick 的连续 dv/de，不设阈值。

    2026-11-23：不再用 0.0009/0.0008/... 这套手调系数。步长由
    `adaptive.affect_learning_rate()` 按当前负载/能量给出；方向由状态差决定。
    """
    v = float(mood.get("valence", 0))
    battery = float(human.get("social_battery", 0.5))
    stress = float(human.get("stress", 0.3))
    anxiety = float(psych.get("anxiety", 0.3))
    shame = float((cog.get("shame") or {}).get("level", 0))
    will = float(central.get("willpower", 0.5))
    lr = adaptive.affect_learning_rate()
    # 用“相对当前基线”的差，而不是固定 0.55/0.5 的中心。
    dv = lr * (
        0.9 * (battery - 0.5)
        - 0.7 * stress
        - 0.8 * anxiety
        - 0.5 * shame
        + 0.4 * (will - 0.5)
        + 0.3 * v
    )
    de = lr * (
        0.8 * (battery - 0.5)
        - 0.6 * anxiety
        - 0.4 * shame
        + 0.3 * (will - 0.5)
    )
    return dv, de


def discrete_emotions(
    mood: dict[str, Any],
    human: dict[str, Any],
    psych: dict[str, Any],
    cog: dict[str, Any],
    attitudes: dict[str, Any],
) -> dict[str, float]:
    v = float(mood.get("valence", 0))
    e = float(mood.get("energy", 0.5))
    battery = float(human.get("social_battery", 0.5))
    anxiety = float(psych.get("anxiety", 0.3))
    shame = float((cog.get("shame") or {}).get("level", 0))
    anger = float(attitudes.get("anger", 0)) / 100.0
    s = adaptive.signals()
    # 强度权重来自当前状态，不再写 0.8/0.4/0.5/0.85/0.8/0.2/0.35/0.15。
    strength = 0.4 + 0.6 * s["energy"]
    values = {
        "joy": max(0.0, v) * strength + max(0.0, e - 0.5) * (0.4 + 0.4 * s["relationship"]),
        "sadness": max(0.0, -v) * strength + max(0.0, 0.35 - battery) * (0.4 + 0.4 * s["stress"]),
        "fear": anxiety * (0.5 + 0.5 * s["stress"]),
        "anger": min(1.0, anger * (0.4 + 0.5 * s["anger"]) + max(0.0, -v) * 0.2),
        "disgust": min(1.0, shame * (0.5 + 0.4 * s["stress"]) + anger * 0.2),
        "surprise": min(1.0, abs(v) * 0.35 + anxiety * 0.15),
    }
    return {key: round(max(0.0, min(1.0, value)), 3) for key, value in values.items()}


def relationship_depth(messages: int, days: int) -> float:
    """关系深度：相处越久越放得开，但有上限，不是线性无限增长。"""
    return adaptive.relationship_depth(messages, days)


def emotion_prompt(emotions: dict[str, float], depth: float = 0.0) -> str:
    if not emotions:
        return ""
    top, value = max(emotions.items(), key=lambda item: item[1])
    label = {
        "joy": "开心", "sadness": "难过", "fear": "不安",
        "anger": "生气", "disgust": "反感", "surprise": "意外",
    }.get(top, "平静")
    if value < adaptive.drive_visibility_threshold():
        return ""
    text = f"【此刻主导情绪】{label}（强度 {value:.0%}）。"
    if depth >= adaptive.drive_visibility_threshold() + 0.2:
        text += "你们已经很熟了，可以更自然地黏一点、开一点玩笑。"
    elif depth <= adaptive.drive_visibility_threshold() - 0.2:
        text += "你们还在熟悉阶段，别一下子太越界。"
    return text
