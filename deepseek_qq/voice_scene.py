# -*- coding: utf-8 -*-
"""语音场景化：决定"这句话该用嘴巴说，还是打字"。

她早就会说话（`tts.py`，现在是派蒙的克隆音色）也听得见（`asr.py` vosk），
但以前只有"他发语音 → 她回语音"这一条路，等于她永远在被动。这个模块补上
"什么时候她自己想开口"，并且**不再按天卡次数**（2026-11-14 阿明要求）：

- **不设每日上限**：`max_per_day = 0` 表示不限，想开口就开口；
- **按情境算一个分**（0~1），过阈值就说：分数由情绪、需求、策略、撒娇浓度、
  时段、句子长度、有没有干货一起决定，不是掷骰子；
- **和其他系统连起来**（零模型调用，纯规则）：
  - `social_read.read_turn()` 的 `emotion / intensity / need` → 情绪重、想被陪就该出声；
  - `eq_strategy.choose()` 的 `strategy` → "给建议/给信息"是干货，打字更清楚；
  - 她自己的 `state["sajiao"]`（撒娇值）、`state["human"]`（精力/社交电量）；
  - 作息 `state["sleep"]`（刚睡醒 / 睡着 / 安静时段）；
  - 日历 `occasion`（生日、纪念日）；
  - 只对主人私聊（群里说话会打扰别人），要开也得显式配 `allow_group` + 被点名；
  - 记账写进 `state["voice_scene"]`，面板 `/api/voice-scene` 能看到"刚才为什么出声"。

一句话：**以前是掷骰子 + 每日 6 次上限，现在是读空气打分 + 不限次数，但该打字的时候
照样打字（干货、长句、他可能在睡觉）。**
"""

from __future__ import annotations

import random
from datetime import datetime, time as dtime
from typing import Any

# 撒娇浓度高的词：命中就更容易开口
TENDER_WORDS = (
    "想你", "想我", "抱", "陪", "晚安", "早点睡", "亲", "摸", "蹭", "赖着",
    "不困", "陪我", "等你", "别走", "在呢", "看着你", "心软", "哄",
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
# 这些句子不该用语音说：太长、太方、太正经
PLAIN_MARKERS = ("http://", "https://", "[[", "<", "{", "【", "1.", "2.", "3.")
# 像给方案/发清单的句子：文字更清楚
PLAIN_PHRASES = ("怎么用", "步骤", "如下", "建议你", "你可以", "分别是", "首先", "其次")

DEFAULT = {
    "enabled": True,
    "max_per_day": 0,            # 0 = 不限（阿明 2026-11-14 要求）
    "min_gap_minutes": 2,        # 只防"同一秒连发两条"，不是配额
    "max_chars": 90,
    "soft_max_chars": 46,        # 语音最舒服的长度，超过不加分
    "wake_window_minutes": 30,
    "tender_threshold": 0.55,
    "threshold": 0.40,           # 分数过这条线才开口
    "quiet_hours": ["02:00", "07:30"],
    "night": ["23:00", "02:00"],
    "allow_group": False,
}

# 情绪 → 加多少分（再乘强度 1~5 / 5）
EMOTION_SCORE = {
    "lonely": 0.34, "sad": 0.30, "tired": 0.22, "shy": 0.24,
    "happy": 0.18, "anxious": 0.16, "angry": 0.10, "calm": 0.0,
}
# 他想干什么 → 加多少分（负数表示"这该打字"）
NEED_SCORE = {
    "被陪": 0.24, "被理解": 0.16, "被听见": 0.12,
    "闲聊": 0.06, "要答案": -0.16, "要办法": -0.20,
}
# 她的回应策略 → 加多少分（"给建议/给信息"是干货）
STRATEGY_SCORE = {
    "陪着": 0.24, "接情绪": 0.20, "复述": 0.12, "肯定": 0.12,
    "说自己": 0.10, "问一句": 0.04, "给建议": -0.16, "给信息": -0.22,
}


def _cfg_get(cfg: Any, key: str, default: Any) -> Any:
    if cfg is None:
        return default
    try:
        value = cfg.get(key, default)
    except Exception:  # noqa: BLE001
        return default
    return default if value is None else value


def settings(cfg: Any) -> dict[str, Any]:
    """把 config 里的 bot.voice.scene 补全成完整字典。"""
    out = dict(DEFAULT)
    raw = _cfg_get(cfg, "bot.voice.scene", {}) or {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if value is not None:
                out[key] = value
    return out


def _minutes_between(now: datetime, then: datetime) -> float:
    return (now - then).total_seconds() / 60.0


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def wake_minutes(state: dict[str, Any], now: datetime) -> float | None:
    """她醒来多久了（分钟）。没在睡的痕迹就返回 None。"""
    sleep = state.get("sleep") or {}
    if sleep.get("active"):
        return None
    stamp = str(sleep.get("wake_at") or sleep.get("ended_at") or "")
    if not stamp:
        return None
    try:
        woke = datetime.fromisoformat(stamp)
    except Exception:  # noqa: BLE001
        return None
    minutes = _minutes_between(now, woke)
    return minutes if minutes >= 0 else None


def in_hours(now: datetime, start: str, end: str) -> bool:
    """跨零点的时段判断（23:00-02:00 这种）。"""
    try:
        s = dtime.fromisoformat(start)
        e = dtime.fromisoformat(end)
    except Exception:  # noqa: BLE001
        return False
    t = now.time()
    if s <= e:
        return s <= t <= e
    return t >= s or t <= e


def in_quiet_hours(now: datetime, scene: dict[str, Any]) -> bool:
    pair = scene.get("quiet_hours") or DEFAULT["quiet_hours"]
    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
        return False
    return in_hours(now, str(pair[0]), str(pair[1]))


def ratio(state: dict[str, Any]) -> float:
    """她的"软"程度（0~1）：优先用 state["sajiao"]，没有就从真实的亲密度和心情算。

    真实 state 里没有 sajiao 这个键（2026-11-14 核对），所以别再假设它有：
    - `human.relationship_depth`（跟阿明处了多久，1568 条消息 ≈ 0.3）
    - `mood.valence`（心情好不好）
    - `human.stress`（越紧张越不软）
    """
    raw = state.get("sajiao")
    if raw is not None:
        try:
            return max(0.0, min(1.0, float(raw)))
        except (TypeError, ValueError) as exc:
            _se.handle("voice_scene.py::ratio::1", exc, level="log")
    human = state.get("human") or {}
    mood = state.get("mood") or {}
    intimacy = _num(human.get("relationship_depth"), 0.4)
    valence = _num(mood.get("valence"), 0.2)
    stress = _num(human.get("stress"), 0.2)
    soft = 0.55 * intimacy + 0.25 * (0.5 + valence / 2.0) + 0.20 * (1.0 - min(1.0, stress))
    return max(0.0, min(1.0, soft))


def _energy(state: dict[str, Any]) -> float:
    human = state.get("human") or {}
    return max(0.0, min(1.0, _num(human.get("energy"), 0.7)))


def _read_field(read: Any, key: str, default: Any = None) -> Any:
    """read 可能是 social_read 的 dict，也可能是对象；两种都认。"""
    if read is None:
        return default
    if isinstance(read, dict):
        return read.get(key, default)
    return getattr(read, key, default)


def score(
    *,
    state: dict[str, Any],
    now: datetime,
    text: str,
    read: Any = None,
    plan: Any = None,
    occasion: str = "",
    is_group: bool = False,
    mentioned: bool = False,
    scene: dict[str, Any] | None = None,
) -> tuple[float, list[str]]:
    """算"这句话用语音说有多合适"（0~1）并给出理由。不涉及次数限制。"""
    scene = scene or DEFAULT
    text = str(text or "").strip()
    total = 0.0
    why: list[str] = []

    # ① 情绪：他难过/孤单/累了，语音比文字有温度
    emotion = str(_read_field(read, "emotion", "") or "")
    intensity = _num(_read_field(read, "intensity", 0), 0.0)
    if emotion in EMOTION_SCORE:
        # 已经有情绪词了，强度至少按 2.5 算（"心里堵得慌"这类基线为中间值）
        level = max(2.5, min(5.0, intensity))
        add = EMOTION_SCORE[emotion] * (level / 5.0)
        if add:
            total += add
            why.append(f"他{emotion}")
    # ② 他想要什么：想被陪 → 出声；要办法/要答案 → 打字
    need = str(_read_field(read, "need", "") or "")
    if need in NEED_SCORE:
        total += NEED_SCORE[need]
        why.append(f"他{need}")
    # ③ 她打算怎么回：陪着/接情绪 → 出声；给建议/给信息 → 打字
    strategy = str(_read_field(plan, "strategy", "") or "")
    if strategy in STRATEGY_SCORE:
        total += STRATEGY_SCORE[strategy]
        why.append(f"策略{strategy}")

    # ④ 撒娇浓度
    soft = ratio(state)
    tender = any(word in text for word in TENDER_WORDS)
    if tender:
        if soft >= float(scene.get("tender_threshold", 0.55)):
            total += 0.30
            why.append("这句太软")
        else:
            total += 0.12
            why.append("句子里有软话")
    # 她这会儿越是"认他、心情好、不紧张"，越愿意用嘴说
    if soft >= 0.6:
        total += 0.12 * soft
        why.append(f"她这会儿软{soft:.2f}")
    # ⑤ 时段与作息
    woke = wake_minutes(state, now)
    if woke is not None and woke <= float(scene.get("wake_window_minutes", 30)):
        total += 0.38
        why.append(f"刚睡醒{int(woke)}分钟")
    night = scene.get("night") or DEFAULT["night"]
    if isinstance(night, (list, tuple)) and len(night) == 2 and in_hours(now, str(night[0]), str(night[1])):
        # 深夜只在"有情要讲"时更想出声；白天式的闲聊深夜反而该打字（他可能要睡）
        warm = emotion in ("lonely", "sad", "tired", "shy") or tender
        total += 0.22 if warm else 0.02
        why.append("深夜")
    if occasion:
        total += 0.40
        why.append(f"今天是{occasion}")
    if is_group and mentioned:
        total += 0.12
        why.append("群里点她名了")
    # ⑥ 句子本身：短句加分，长句减分；情绪很重时短句更好说
    length = len(text)
    if length <= 20:
        total += 0.10
    elif length > int(scene.get("soft_max_chars", 46)):
        total -= 0.10
    if intensity >= 4:
        total += 0.12
        why.append("他情绪重")
    # ⑦ 累了少说话（她自己的精力）
    energy = _energy(state)
    if energy < 0.25:
        total -= 0.10
        why.append("她没力气")
    # ⑧ 刚说过语音别连着说（不是配额，只是别刷屏）
    stats = (state or {}).get("voice_scene") or {}
    last_at = str(stats.get("last_at") or "")
    if last_at and str(stats.get("last_kind") or "") == "voice":
        try:
            gap = _minutes_between(now, datetime.fromisoformat(last_at))
            if gap < 3:
                total -= 0.10
                why.append("刚才才说过")
        except Exception as exc:  # noqa: BLE001
            _se.handle("voice_scene.py::score::1", exc, level="silent")

    return max(0.0, min(1.0, total)), why


def should_voice(
    *,
    state: dict[str, Any],
    now: datetime,
    text: str,
    is_owner: bool,
    is_group: bool = False,
    mentioned: bool = False,
    occasion: str = "",
    read: Any = None,
    plan: Any = None,
    cfg: Any = None,
    rng: random.Random | None = None,
) -> tuple[bool, str]:
    """要不要用语音说这句话。返回 (要不要, 为什么)。

    2026-11-14 起**没有每日上限**：`max_per_day <= 0` 就是不限；判定改成读空气打分。
    """
    scene = settings(cfg)
    if not scene.get("enabled", True):
        return False, "场景语音关着"
    if not bool(_cfg_get(cfg, "bot.voice.enabled", True)):
        return False, "语音总开关关着"
    if is_group:
        if not bool(scene.get("allow_group")):
            return False, "群里不发语音（会打扰别人）"
        if not mentioned:
            return False, "群里没点名，不插语音"
    elif not is_owner:
        return False, "不是主人私聊"
    if (state.get("sleep") or {}).get("active"):
        return False, "她睡着了"
    text = str(text or "").strip()
    if len(text) < 4 or len(text) > int(scene.get("max_chars", 90)):
        return False, f"长度不合适（{len(text)} 字）"
    if any(mark in text for mark in PLAIN_MARKERS):
        return False, "这句里有链接/格式，读出来很怪"
    if any(phrase in text for phrase in PLAIN_PHRASES):
        return False, "像在给方案，文字更清楚。"
    if in_quiet_hours(now, scene):
        return False, "这个点他大概在睡，别出声"

    # 次数：0 或负数 = 不限
    stats = state.setdefault("voice_scene", {}) if isinstance(state, dict) else {}
    today = f"{now:%Y-%m-%d}"
    if str(stats.get("date") or "") != today:
        stats["date"] = today
        stats["count"] = 0
    cap = int(_num(scene.get("max_per_day"), 0))
    if cap > 0 and int(stats.get("count") or 0) >= cap:
        return False, f"今天已经开口 {stats.get('count')} 次，到上限了"

    got, why = score(state=state, now=now, text=text, read=read, plan=plan,
                     occasion=occasion, is_group=is_group, mentioned=mentioned,
                     scene=scene)
    threshold = float(scene.get("threshold", 0.40))
    # 分数越高，允许的间隔越短（情绪很重时不该被"上一句才 2 分钟"拦住）
    gap_need = float(scene.get("min_gap_minutes", 2)) * (1.6 - min(0.9, got))
    last = str(stats.get("last_at") or "")
    if last:
        try:
            gap = _minutes_between(now, datetime.fromisoformat(last))
            if gap < gap_need:
                return False, f"上一次开口才 {int(gap)} 分钟前"
        except Exception as exc:  # noqa: BLE001
            _se.handle("voice_scene.py::should_voice::1", exc, level="silent")

    if got >= threshold:
        reason = "、".join(why[:3]) or "就是想说"
        return True, f"{reason}（{got:.2f}）"
    return False, f"这次打字就好（{got:.2f} < {threshold:.2f}）"


def note_sent(state: dict[str, Any], now: datetime, reason: str = "", *, kind: str = "voice") -> None:
    """她真的开口了：记数、记上次时间、记原因（面板要看）。"""
    if not isinstance(state, dict):
        return
    stats = state.setdefault("voice_scene", {})
    today = f"{now:%Y-%m-%d}"
    if str(stats.get("date") or "") != today:
        stats["date"] = today
        stats["count"] = 0
    stats["count"] = int(stats.get("count") or 0) + 1
    stats["last_at"] = now.isoformat(timespec="seconds")
    stats["last_reason"] = str(reason or "")[:80]
    stats["last_kind"] = kind
    stats["total"] = int(stats.get("total") or 0) + 1
    reasons = stats.setdefault("reasons", {})
    head = str(reason or "").split("（")[0][:24] or "其他"
    reasons[head] = int(reasons.get(head) or 0) + 1


def note_typed(state: dict[str, Any], now: datetime) -> None:
    """这一轮她打字了：只记"上次是文字"，用来避免连着发语音。"""
    if not isinstance(state, dict):
        return
    stats = state.setdefault("voice_scene", {})
    stats["last_typed_at"] = now.isoformat(timespec="seconds")


def status(state: dict[str, Any], cfg: Any = None) -> dict[str, Any]:
    """给面板的摘要。"""
    scene = settings(cfg)
    stats = (state or {}).get("voice_scene") or {}
    cap = int(_num(scene.get("max_per_day"), 0))
    today = int(stats.get("count") or 0) if str(stats.get("date") or "") == f"{datetime.now():%Y-%m-%d}" else 0
    reasons = dict(stats.get("reasons") or {})
    top = sorted(reasons.items(), key=lambda kv: -kv[1])[:5]
    return {
        "enabled": bool(scene.get("enabled", True)),
        "unlimited": cap <= 0,
        "max_per_day": cap,
        "min_gap_minutes": float(_num(scene.get("min_gap_minutes"), 2)),
        "threshold": float(_num(scene.get("threshold"), 0.45)),
        "quiet_hours": scene.get("quiet_hours") or DEFAULT["quiet_hours"],
        "allow_group": bool(scene.get("allow_group")),
        "today": today,
        "total": int(stats.get("total") or 0),
        "last_at": stats.get("last_at") or "",
        "last_reason": stats.get("last_reason") or "",
        "reasons": [{"why": k, "times": v} for k, v in top],
    }
