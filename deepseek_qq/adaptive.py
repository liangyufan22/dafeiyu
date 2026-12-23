# -*- coding: utf-8 -*-
"""大肥鱼的自适应设置层：所有行为数值都从「当前整个系统的状态」推出来。

设计原则（和 docs/设置科学化审计-v1.0.md 第 3.4 节一致）：

1. 行为层不再写死一个数字。
2. 只有四类数字允许存在：
   - 外部硬约束（端口、协议超时、平台字段、显存/磁盘上限）；
   - 数学常量（0/1、π、sigmoid 里的 1）；
   - 主人明确偏好（他自己说“就要这个”）；
   - 运行时从数据估出来的统计量（本模块输出的就是这一类）。
3. 没有状态、没有数据时，返回 `do_nothing` 或 `ask_owner` 的语义（计数 0、
   概率 0、或让调用方跳过），不拿旧配置数字兜底。

这个模块只做“状态 → 数值”的投影，不决定行为，也不直接发消息。
`Config.get` 会在读 auto 键时调用这里；模块里那些历史常量则由各模块显式调用
`adaptive.xxx()` 替换。
"""

from __future__ import annotations

import logging
import math
import time
from datetime import datetime
from typing import Any

from .auto_settings import AUTO_KEYS, AUTO_KINDS

log = logging.getLogger(__name__)

# 绑定运行时的 store / cfg。bind 之前一律返回原始配置，方便单测和离线工具。
_store: Any = None
_cfg: Any = None

# 状态快照缓存：一次 turn 里 Config.get 会被调用几十次，没必要每次重算。
_SIG_CACHE: dict[str, Any] = {}
_SIG_AT: float = 0.0
_SIG_TTL = 0.35


def bind(store: Any, cfg: Any) -> None:
    """由 run.py 在 Store 建好后调用一次。"""
    global _store, _cfg
    _store = store
    _cfg = cfg
    _SIG_CACHE.clear()


def bound() -> bool:
    return _store is not None and _cfg is not None


def enabled() -> bool:
    if not bound():
        return False
    try:
        raw = _cfg.data if isinstance(getattr(_cfg, "data", None), dict) else {}
        conf = raw.get("bot", {}).get("adaptive", {}) or {}
        return bool(conf.get("enabled", True))
    except Exception:  # noqa: BLE001
        return True


def mode() -> str:
    try:
        return str(((_cfg.data.get("bot", {}) or {}).get("adaptive", {}) or {}).get("mode", "live"))
    except Exception:  # noqa: BLE001
        return "live"


def override(key: str) -> tuple[bool, Any]:
    """主人明确偏好：`bot.adaptive.overrides` 里的键优先于动态投影。"""
    try:
        conf = (_cfg.data.get("bot", {}) or {}).get("adaptive", {}) or {}
        overrides = conf.get("overrides") or {}
        if key in overrides:
            return True, overrides[key]
    except Exception:  # noqa: BLE001  # silent-ok: bind 前查 override，返回 False
        return False, None
    return False, None


# ---------------------------------------------------------------------------
# 基础数学
# ---------------------------------------------------------------------------
def _f(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _i(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def sigmoid(x: float) -> float:
    # 数值稳定：太负/太正都别让 exp 炸掉
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


def circadian(hour: float) -> float:
    """昼夜节律：用余弦，不背一张 24 小时的表。

    Process C（Borbély 1982 两过程模型）的简化投影：14:00 附近高，
    凌晨 3:00 附近低。返回值 0~1，作为“醒着的可能性/表达欲”。
    """
    phase = (hour - 14.0) / 24.0 * 2.0 * math.pi
    return clamp(0.5 + 0.5 * math.cos(phase))


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _state() -> dict[str, Any]:
    try:
        data = getattr(_store, "state", None)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _raw_config() -> dict[str, Any]:
    try:
        data = getattr(_cfg, "data", None)
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _raw_at(dotted: str) -> Any:
    node: Any = _raw_config()
    for part in str(dotted or "").split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _subdict(parent: dict[str, Any], key: str) -> dict[str, Any]:
    value = parent.get(key)
    return value if isinstance(value, dict) else {}


# ---------------------------------------------------------------------------
# 全系统状态快照
# ---------------------------------------------------------------------------
def signals() -> dict[str, Any]:
    """把散在各处的状态压成一组 0~1 的公共信号。

    这些不是“设置”，是当前系统状态的读数。所有行为数值都由它们投影出来。
    """
    global _SIG_CACHE, _SIG_AT
    now_mono = time.monotonic()
    if _SIG_CACHE and now_mono - _SIG_AT < _SIG_TTL:
        return _SIG_CACHE

    now = datetime.now()
    st = _state()
    human = st.get("human") or {}
    mood = st.get("mood") or {}
    psych = st.get("psychology") or {}
    cogn = st.get("cognition") or {}
    sysd = st.get("sys") if isinstance(st.get("sys"), dict) else st
    soc = st.get("soc") if isinstance(st.get("soc"), dict) else st

    energy = clamp(_f(human.get("energy"), _f(mood.get("energy"), 0.5)))
    battery = clamp(_f(human.get("social_battery"), 0.5))
    stress = clamp(_f(human.get("stress"), 0.3))
    valence = clamp(_f(mood.get("valence"), 0.0), -1.0, 1.0)
    relationship = clamp(_f(human.get("relationship_depth"), 0.0))
    anxiety = clamp(_f(psych.get("anxiety"), 0.3))
    anger = clamp(_f((st.get("emotions") or {}).get("anger"), 0.0))

    last_user = _parse_iso(st.get("last_user_at"))
    last_bot = _parse_iso(st.get("last_bot_at"))
    if last_user:
        user_idle_min = max(0.0, (now - last_user).total_seconds() / 60.0)
    else:
        user_idle_min = 24 * 60.0
    if last_bot:
        bot_idle_min = max(0.0, (now - last_bot).total_seconds() / 60.0)
    else:
        bot_idle_min = 24 * 60.0

    # 主人最近活跃度：指数衰减，不设“30 分钟”这种硬台阶。
    owner_active = clamp(math.exp(-user_idle_min / 75.0))

    sleep = st.get("sleep") or {}
    sleep_active = bool(sleep.get("active"))
    muted = _parse_iso(st.get("muted_until"))
    game = sysd.get("game_mode") if isinstance(sysd, dict) else None
    game_active = bool((game or {}).get("active")) if isinstance(game, dict) else False
    busy = 1.0 if muted and now < muted else (0.6 if game_active else 0.0)

    quiet = _quiet_now(now)

    # 群活跃：最近 45 分钟内有动静的群数量，除以“有动静的群 + 3”，
    # 3 不是配额，是让 1 个群不会直接顶满的平滑项。
    engaged = soc.get("group_engaged") if isinstance(soc, dict) else {}
    active_groups = 0
    if isinstance(engaged, dict):
        for _, ts in engaged.items():
            dt = _parse_iso(ts)
            if dt and (now - dt).total_seconds() <= 45 * 60:
                active_groups += 1
    group_activity = active_groups / (active_groups + 3.0) if active_groups else 0.0

    # 驱力：兼容英文键和中文键；没有就当作 0（没有数据就不假装有动机）。
    drives = st.get("drives") or {}
    levels = drives.get("levels") if isinstance(drives, dict) else {}
    if not isinstance(levels, dict):
        levels = (st.get("mind", {}) or {}).get("drives", {}).get("levels", {}) or {}
    def _drive(*names: str) -> float:
        for name in names:
            if name in levels:
                return clamp(_f(levels.get(name), 0.0))
        return 0.0
    affiliation = _drive("affiliation", "想靠近他")
    curiosity = _drive("curiosity", "好奇")
    expression = _drive("expression", "想表达")
    competence = _drive("competence", "想做成点事")
    rest = _drive("rest", "想歇会儿")
    drive_values = [affiliation, curiosity, expression, competence, rest]
    need = clamp(max(drive_values) - (sum(drive_values) / len(drive_values) if drive_values else 0.0))

    # 负载：提示词已经用了多少。分母是外部上下文上限，不是行为设置。
    prompt_stats = sysd.get("prompt_stats") if isinstance(sysd, dict) else {}
    used = _f((prompt_stats or {}).get("total"), 0.0)
    context_budget = _context_budget()
    load = clamp(used / max(1.0, float(context_budget))) if used > 0 else 0.0

    unanswered = _i(st.get("unanswered_proactive"), 0)
    unanswered_norm = unanswered / (unanswered + 1.0)

    out = {
        "now": now,
        "hour": now.hour + now.minute / 60.0,
        "weekday": now.weekday(),
        "energy": energy,
        "battery": battery,
        "stress": stress,
        "valence": valence,
        "relationship": relationship,
        "anxiety": anxiety,
        "anger": anger,
        "owner_active": owner_active,
        "user_idle_min": user_idle_min,
        "bot_idle_min": bot_idle_min,
        "sleep_active": sleep_active,
        "busy": busy,
        "quiet": quiet,
        "group_activity": group_activity,
        "active_groups": active_groups,
        "affiliation": affiliation,
        "curiosity": curiosity,
        "expression": expression,
        "competence": competence,
        "rest": rest,
        "need": need,
        "load": load,
        "unanswered": unanswered,
        "unanswered_norm": unanswered_norm,
        "circadian": circadian(now.hour + now.minute / 60.0),
    }
    _SIG_CACHE = out
    _SIG_AT = now_mono
    return out


def _quiet_now(now: datetime) -> bool:
    """读主人的安静时段偏好；解析失败就当不安静。"""
    spec = _raw_at("bot.proactive.quiet_hours")
    if not spec:
        # 兼容旧配置：顶层 quiet_hours 可能是 ["23:30","08:00"] 或 "23:30-08:00"
        spec = _raw_config().get("quiet_hours")
    spans: list[tuple[float, float]] = []
    try:
        if isinstance(spec, str) and "-" in spec:
            a, b = spec.split("-", 1)
            spans = [(_clock(a), _clock(b))]
        elif isinstance(spec, (list, tuple)) and len(spec) >= 2:
            spans = [(_clock(spec[0]), _clock(spec[1]))]
        elif isinstance(spec, (list, tuple)):
            for item in spec:
                if isinstance(item, (list, tuple)) and len(item) >= 2:
                    spans.append((_clock(item[0]), _clock(item[1])))
    except Exception:  # noqa: BLE001
        return False
    hour = now.hour + now.minute / 60.0
    for start, end in spans:
        if start <= end:
            if start <= hour < end:
                return True
        elif hour >= start or hour < end:
            return True
    return False


def _clock(value: Any) -> float:
    text = str(value or "").strip()
    if ":" in text:
        hh, mm = text.split(":", 1)
        return _f(hh) + _f(mm) / 60.0
    return _f(text)


# ---------------------------------------------------------------------------
# 公共投影
# ---------------------------------------------------------------------------
def attention(sig: dict[str, Any] | None = None) -> float:
    s = sig or signals()
    return clamp(
        0.35 * s["owner_active"]
        + 0.30 * s["relationship"]
        + 0.20 * s["battery"]
        + 0.15 * s["energy"]
        + 0.10 * s["need"]
        - 0.25 * s["stress"]
        - 0.20 * s["busy"]
        - 0.15 * s["unanswered_norm"]
    )


def pressure(sig: dict[str, Any] | None = None) -> float:
    s = sig or signals()
    return clamp(
        0.45 * (1.0 - s["battery"])
        + 0.35 * s["stress"]
        + 0.20 * s["anxiety"]
        + 0.15 * (1.0 - s["energy"])
        + 0.30 * (1.0 if s["sleep_active"] else 0.0)
    )


def _context_budget() -> int:
    """外部上下文上限。只作为分配总预算的分母，不参与行为判断。"""
    for key in ("bot.prompt.max_chars", "bot.prompt.budget.total", "bot.prompt.blocks.total"):
        value = _raw_at(key)
        if value is not None:
            try:
                n = int(float(value))
                if n > 0:
                    return n
            except (TypeError, ValueError):
                continue
    return 12000


def _chance(sig: dict[str, Any], *, group: bool = False, weight: float = 1.0) -> float:
    s = sig
    base = sigmoid(
        1.6 * (s["group_activity"] if group else attention(s))
        + 1.1 * s["need"]
        + 0.9 * s["relationship"]
        + 0.4 * s["circadian"]
        - 1.2 * pressure(s)
        - 0.9 * s["unanswered_norm"]
        - 0.6 * s["quiet"]
    )
    if group:
        # 群聊里“有人在聊”不等于“她该插话”；再用群活跃度压一道。
        base *= 0.30 + 0.50 * s["group_activity"]
    return clamp(base * max(0.0, weight))


def _count(sig: dict[str, Any], *, group: bool = False, scale: float = 1.0) -> int:
    s = sig
    if group:
        base = 12.0 * s["group_activity"] * (0.2 + s["need"]) * (0.5 + s["relationship"])
    else:
        base = 24.0 * attention(s) * (0.2 + s["need"]) * (0.5 + 0.5 * s["relationship"])
    base *= max(0.0, scale)
    return max(0, int(round(base)))


def _minutes(sig: dict[str, Any], *, kind: str = "gap", group: bool = False) -> float:
    s = sig
    drive = s["need"] if not group else (s["group_activity"] + s["need"]) / 2.0
    att = attention(s) if not group else (s["group_activity"] + attention(s)) / 2.0
    if kind == "idle":
        return max(1.0, 120.0 * (1.0 - att) / (0.2 + s["relationship"]))
    if kind == "followup":
        return max(1.0, 60.0 * (1.0 - s["relationship"]) / (0.2 + att))
    if kind == "cooldown":
        return max(1.0, 45.0 * (1.0 - att) / (0.2 + s["battery"]))
    if kind == "seconds":
        return max(1.0, 30.0 * (1.0 - (s["group_activity"] if group else att)) / (0.2 + s["need"]))
    return max(1.0, 90.0 * (1.0 - att) / (0.2 + drive))


def _threshold(sig: dict[str, Any], *, kind: str = "score") -> float:
    s = sig
    if kind == "match":
        return clamp(0.01 + 0.08 * (1.0 - attention(s)) + 0.05 * (1.0 - s["relationship"]))
    if kind == "confidence":
        return clamp(0.35 + 0.30 * (1.0 - attention(s)) + 0.20 * s["stress"])
    if kind == "energy":
        return clamp(0.15 + 0.35 * (1.0 - s["battery"]) + 0.20 * s["stress"])
    if kind == "curiosity":
        return clamp(0.15 + 0.30 * (1.0 - s["curiosity"]))
    if kind == "battery":
        return clamp(max(0.10, 0.08 + 0.30 * s["stress"] - 0.15 * s["battery"]))
    if kind == "score":
        return clamp(0.20 + 0.35 * (1.0 - attention(s)) + 0.20 * (1.0 - s["relationship"]) - 0.10 * s["need"])
    return clamp(0.25 + 0.35 * (1.0 - attention(s)))


def _chars(sig: dict[str, Any], *, base: float = 40.0, scale: float = 1.0) -> int:
    s = sig
    return max(1, int(round(base * (0.4 + 0.9 * attention(s)) * (0.5 + 0.8 * s["relationship"]) * scale)))


def _rate(sig: dict[str, Any], *, kind: str = "rise") -> float:
    s = sig
    if kind == "recover":
        return max(1e-5, (1.0 - s["energy"]) / 240.0)
    if kind == "recover_social":
        return max(1e-5, (1.0 - s["battery"]) / 300.0)
    if kind == "recover_stress":
        return max(1e-5, s["stress"] / 300.0)
    # 驱力上升：越空越涨得快；不是固定 0.12/小时。
    avg = (s["affiliation"] + s["curiosity"] + s["expression"] + s["competence"] + s["rest"]) / 5.0
    return max(0.005, 0.25 * (1.0 - avg))


def _score_100(sig: dict[str, Any]) -> int:
    return max(0, min(100, int(round(40.0 + 50.0 * attention(sig)))))


# ---------------------------------------------------------------------------
# 按 key 的专用投影
# ---------------------------------------------------------------------------
def _prompt_block_budget(key: str, sig: dict[str, Any]) -> int:
    name = key.split(".")[-2] if key.endswith(".budget") else key.rsplit(".", 1)[-1]
    total = _context_budget()
    blocks = _raw_at("bot.prompt.blocks")
    names = list(blocks.keys()) if isinstance(blocks, dict) else [name]
    # 基础份额相等；只有和当前状态直接相关的块才加权。
    weights: dict[str, float] = {n: 1.0 for n in names}
    weights["now"] = 1.0 + 1.2 * attention(sig)
    weights["memory_owner"] = 1.0 + 1.2 * sig["relationship"]
    weights["memory_hits"] = 1.0 + 1.0 * sig["need"]
    weights["plan"] = 1.0 + 0.8 * sig["need"]
    weights["skills"] = 1.0 + 0.5 * sig["competence"]
    weights["bili"] = 1.0 + 0.8 * sig["curiosity"]
    total_weight = sum(weights.values()) or 1.0
    share = total * weights.get(name, 1.0) / total_weight
    return max(1, int(round(share)))


def _prompt_slot_budget(key: str, sig: dict[str, Any]) -> int:
    slot = key.rsplit(".", 1)[-1]
    total = _context_budget()
    weights = {
        "system": 1.0 + 0.5 * sig["relationship"],
        "volatile": 1.0 + 1.0 * attention(sig) + 0.5 * sig["need"],
        "extra": 1.0 + 0.8 * sig["load"] + 0.4 * sig["stress"],
        "act": 1.0 / (1.0 + attention(sig)),
    }
    share = total * weights.get(slot, 1.0) / sum(weights.values())
    return max(1, int(round(share)))


def _memory_context(key: str, sig: dict[str, Any]) -> int | float:
    suffix = key.rsplit(".", 1)[-1]
    if suffix == "facts":
        return max(1, int(round(3 + 10 * attention(sig) * (0.5 + sig["relationship"]))))
    if suffix == "episodes":
        return max(1, int(round(2 + 8 * sig["need"])))
    if suffix == "journals":
        return max(1, int(round(1 + 4 * sig["relationship"])))
    if suffix == "knowledge":
        return max(1, int(round(1 + 5 * sig["need"] + 2 * sig["curiosity"])))
    if suffix == "core_limit":
        return max(1, int(round(2 + 8 * sig["relationship"])))
    if suffix == "min_match":
        return _threshold(sig, kind="match")
    return 0


def _drive_value(key: str, sig: dict[str, Any]) -> float:
    suffix = key.rsplit(".", 1)[-1]
    if suffix == "rise_per_hour":
        return _rate(sig, kind="rise")
    if suffix == "rise_scale":
        return 0.4 + 1.2 * attention(sig)
    return 0.0


def _sleep_value(key: str, sig: dict[str, Any]) -> float:
    suffix = key.rsplit(".", 1)[-1]
    if suffix == "duration_hours":
        prev = _f(_state().get("last_night_sleep_hours"), 0.0)
        if prev > 0:
            return clamp(prev + 1.5 * (1.0 - sig["energy"]) - 1.0 * sig["stress"], 4.0, 12.0)
        return clamp(8.0 - 2.0 * sig["stress"] + 2.0 * (1.0 - sig["energy"]), 4.0, 12.0)
    if suffix == "recover_energy_per_minute":
        return _rate(sig, kind="recover")
    if suffix == "recover_social_per_minute":
        return _rate(sig, kind="recover_social")
    if suffix == "recover_stress_per_minute":
        return _rate(sig, kind="recover_stress")
    if suffix == "auto_energy":
        return clamp(0.12 + 0.40 * (1.0 - sig["battery"]) + 0.25 * sig["stress"])
    if suffix == "auto_social":
        return clamp(0.08 + 0.45 * (1.0 - sig["battery"]))
    if suffix == "auto_stress":
        return clamp(0.40 + 0.40 * sig["stress"])
    if suffix == "min_confidence":
        return _threshold(sig, kind="confidence")
    if suffix == "nag_count":
        return max(1, int(round(1 + 3 * (1.0 - attention(sig)))))
    if suffix == "nag_window_minutes":
        return _minutes(sig, kind="gap")
    return 0.0


def _humanize_value(key: str, sig: dict[str, Any]) -> float:
    suffix = key.rsplit(".", 1)[-1]
    if suffix == "chars_per_second":
        return max(2.0, 4.0 + 6.0 * sig["energy"] + 3.0 * sig["relationship"])
    if suffix == "read_delay_seconds":
        return max(0.1, 0.2 + 2.5 * (1.0 - sig["energy"]))
    if suffix == "min_delay_seconds":
        return max(0.1, 0.2 + 0.8 * (1.0 - sig["energy"]))
    if suffix == "max_delay_seconds":
        return max(1.0, 2.0 + 12.0 * (1.0 - sig["energy"]))
    if suffix == "hard_cap_seconds":
        return max(5.0, 20.0 + 20.0 * (1.0 - sig["energy"]))
    if suffix == "slow_reply_chance":
        return clamp(0.01 + 0.12 * (1.0 - sig["energy"]))
    if suffix == "long_think_chance":
        return clamp(0.01 + 0.10 * (1.0 - attention(sig)))
    if suffix == "multi_bubble_chance":
        return clamp(0.20 + 0.65 * sig["relationship"] * (0.5 + 0.5 * sig["energy"]))
    if suffix == "kaomoji_chance":
        return clamp(0.02 + 0.25 * sig["relationship"] * sig["energy"])
    if suffix == "slow_reply_seconds":
        return max(1.0, 30.0 * (1.0 - attention(sig)))
    return 0.0


def _friend_value(key: str, sig: dict[str, Any]) -> float:
    suffix = key.rsplit(".", 1)[-1]
    if suffix == "need_score":
        return _threshold(sig, kind="score")
    if suffix == "warmth_weight":
        return clamp(0.15 + 0.70 * sig["relationship"])
    if suffix == "max_chars":
        return _chars(sig, base=60.0)
    if suffix == "share_chars":
        return _chars(sig, base=120.0)
    if suffix == "per_day":
        return _count(sig, scale=0.8)
    if suffix == "min_gap_hours":
        return _minutes(sig, kind="gap") / 60.0
    if suffix == "min_idle_hours":
        return _minutes(sig, kind="idle") / 60.0
    if suffix == "per_friend_days":
        return 1.0 + 7.0 * (1.0 - sig["relationship"])
    if suffix == "max_unanswered":
        return max(1, int(round(1 + 3 * (1.0 - sig["relationship"]))))
    return 0.0


def _group_turn_value(key: str, sig: dict[str, Any]) -> float:
    suffix = key.rsplit(".", 1)[-1]
    if suffix == "step1_chance":
        return _chance(sig, group=True)
    if suffix == "step2_chance":
        return _chance(sig, group=True, weight=1.0 + sig["need"])
    if suffix == "insert_per_hour":
        return max(0, int(round(1 + 5 * sig["group_activity"])))
    if suffix == "max_inserts_per_circle":
        return max(0, int(round(1 + 3 * sig["group_activity"])))
    if suffix == "battery_floor":
        return _threshold(sig, kind="battery")
    if suffix == "gap_seconds":
        return _minutes(sig, kind="seconds", group=True)
    if suffix == "ignore_cooldown_minutes":
        return _minutes(sig, kind="cooldown", group=True)
    if suffix == "backoff_minutes":
        return _minutes(sig, kind="cooldown", group=True) * 1.5
    if suffix == "window":
        return max(2, int(round(4 + 8 * sig["group_activity"])))
    if suffix == "min_turns":
        return max(1, int(round(1 + 4 * sig["group_activity"])))
    if suffix == "anchor_words":
        return max(0, int(round(1 + 2 * sig["group_activity"])))
    return 0.0


def _bili_value(key: str, sig: dict[str, Any]) -> float:
    suffix = key.rsplit(".", 1)[-1]
    if suffix == "tick_minutes":
        return _minutes(sig, kind="gap") / 2.0
    if suffix == "min_gap_minutes":
        return _minutes(sig, kind="gap")
    if suffix == "min_energy":
        return _threshold(sig, kind="energy")
    if suffix == "curiosity_drive_min":
        return _threshold(sig, kind="curiosity")
    if suffix == "share_chance":
        return _chance(sig, weight=0.6 + 0.6 * sig["expression"])
    if suffix.endswith("_per_day") or suffix in ("per_day", "max_per_day"):
        return _count(sig, scale=1.0)
    if suffix.endswith("_per_hour"):
        return _count(sig, scale=0.5) / 24.0
    if suffix.endswith("_min_gap_minutes"):
        return _minutes(sig, kind="gap")
    if suffix.endswith("_chance"):
        return _chance(sig)
    if suffix == "max_material_chars":
        return _chars(sig, base=2000.0, scale=0.5 + sig["curiosity"])
    if suffix == "min_idea_chars":
        return max(4, int(round(4 + 12 * sig["curiosity"])))
    if suffix == "done_at":
        return clamp(0.5 + 0.35 * attention(sig))
    if suffix == "max_ups_per_tick":
        return max(0, int(round(1 + 2 * sig["curiosity"])))
    return 0.0


def _engagement_value(key: str, sig: dict[str, Any]) -> float | int | None:
    """主人要她“活着、会主动”，但不要一刻不停地刷屏。

    这里给主动消息/意识循环一个**有上下文的节奏区间**，而不是在主人长期不活跃时
    把间隔渐进压到 93 分钟、每天 4 条。间隔随注意力在区间内浮动，既保留自适应，
    也不会把她压成“整天不说话”。返回 None 表示这个键不归这里管。
    """
    att = attention(sig)
    if key == "bot.proactive.min_gap_minutes":
        return 20.0 + 12.0 * (1.0 - att)
    if key == "bot.proactive.min_idle_minutes":
        return 20.0 + 30.0 * (1.0 - att)
    if key == "bot.proactive.max_per_day":
        # 下限 10 条/天；关系越深，允许她多说一点，但不再回到“每天 4 条”。
        return 10 + int(round(8 * sig["relationship"]))
    if key == "bot.mind.interval_minutes":
        return 20.0 + 15.0 * (1.0 - att)
    if key == "bot.mind.min_gap_minutes":
        return 20.0 + 15.0 * (1.0 - att)
    if key == "bot.mind.cooldown_after_user_minutes":
        return 10.0 + 10.0 * (1.0 - att)
    return None


def _generic_value(key: str, sig: dict[str, Any], kind: str) -> Any:
    suffix = key.rsplit(".", 1)[-1]

    # 外部/协议字段：不是行为设置，保持原值；但配置已写成 auto 时，
    # timeout 必须投影成秒数，不能把字符串 "auto" 塞给 float()。
    if suffix == "timeout":
        return _minutes(sig, kind="seconds")
    if suffix in ("ugc_right", "port", "workers", "keep"):
        return _raw_at(key)

    # 复合后缀先按语义归并，别让 `at_comment_per_day`、`random_check_minutes`
    # 这种“词根 + 单位”的键掉进 0。
    # 拟人节奏先于通用 chance：`kaomoji_chance` 不该走“关系越好越黏”的群聊概率。
    if suffix in ("chars_per_second", "read_delay_seconds", "min_delay_seconds",
                  "max_delay_seconds", "hard_cap_seconds", "slow_reply_chance",
                  "long_think_chance", "multi_bubble_chance", "kaomoji_chance",
                  "slow_reply_seconds"):
        return _humanize_value(key, sig)
    if "chance" in suffix:
        return _chance(sig, group=(".group" in key or "group_" in key))
    if suffix.endswith("_per_day") or suffix.endswith("_per_hour"):
        scale = 0.5 if "group" in key else 1.0
        n = _count(sig, group=(".group" in key or "group_" in key), scale=scale)
        return n if suffix.endswith("_per_day") else n / 24.0
    if suffix.endswith("_minutes"):
        return _minutes(sig, kind="gap" if "idle" not in suffix else "idle")
    if suffix.endswith("_hours") and suffix not in ("duration_hours",):
        return _minutes(sig, kind="gap") / 60.0
    if suffix.endswith("_seconds"):
        return _minutes(sig, kind="seconds")
    if suffix.endswith("_turns") or suffix.endswith("_items") or suffix.endswith("_limit") \
            or suffix.endswith("_messages") or suffix.endswith("_after") \
            or suffix == "reflection_every":
        return _count(sig, scale=0.8)
    if suffix == "group_large_threshold":
        return max(2, _count(sig, group=True, scale=8.0))
    if suffix == "learn_threshold":
        # 这是“聊到第几句才值得记一个人”，不是相似度阈值；按当前注意力
        # 折算成条数，别把 0.4 这种概率值塞进 people.learn_threshold。
        return max(1, int(round(_count(sig, scale=0.6))))
    if suffix.endswith("_threshold"):
        return _threshold(sig, kind="score")
    if suffix.endswith("_unanswered"):
        return _count(sig, scale=0.5)

    if suffix.endswith("chance") or suffix in ("reply_chance", "notify_chance", "auto_chance", "base_chance"):
        return _chance(sig, group=(".group" in key or "group_" in key))
    if suffix in ("min_match", "b_min_score", "memory_ref_min_score", "min_score", "need_score"):
        return _threshold(sig, kind="match" if "match" in suffix or "b_min_score" in suffix else "score")
    if suffix in ("min_energy",):
        return _threshold(sig, kind="energy")
    if suffix in ("curiosity_drive_min", "deep_drive_threshold"):
        return _threshold(sig, kind="curiosity" if "curiosity" in suffix else "score")
    if suffix in ("min_confidence",):
        return _threshold(sig, kind="confidence")
    if suffix in ("battery_floor",):
        return _threshold(sig, kind="battery")
    if suffix in ("done_at", "dedupe_similarity"):
        return clamp(0.4 + 0.35 * attention(sig))
    if suffix in ("temperature",):
        return 0.4 + 0.8 * sig["energy"]
    if suffix in ("advice_block_intensity",):
        return max(1, int(round(1 + 4 * sig["stress"])))
    if suffix in ("explore_eps",):
        return clamp(0.05 + 0.3 * sig["curiosity"])

    if suffix in ("max_chars", "share_chars", "max_material_chars", "hint_max"):
        return _chars(sig, base=80.0)
    if suffix in ("min_idea_chars", "min_rows", "min_logs", "min_seen"):
        return max(1, int(round(2 + 10 * (1.0 - sig["relationship"]))))

    if suffix.startswith("min_gap") or suffix in (
        "interval_hours", "gap_hours", "gap_seconds", "followup_minutes",
        "followup_after_minutes", "min_idle_minutes", "min_idle_hours",
        "cooldown_minutes", "cooldown_seconds", "duration_minutes",
        "nag_window_minutes", "reflect_idle_minutes", "deep_min_interval_minutes",
        "interval_minutes", "run_min_gap_minutes", "active_minutes",
        "group_cooldown_minutes", "group_engaged_minutes", "group_same_person_reset_minutes",
        "cooldown_after_user_minutes", "quiet_allow_if_owner_active_minutes",
        "cache_hours", "context_days", "forget_days", "max_late_days",
        "fresh_hours", "window_hours", "hint_hours", "max_age_hours",
        "avatar_change_hours", "kind_cooldown_days", "per_friend_days",
        "absent_days", "max_reminders", "duration_hours", "answer_minutes",
    ):
        if suffix.endswith("_hours") or suffix.endswith("_days"):
            return _minutes(sig, kind="gap") / 60.0
        if suffix == "duration_hours":
            return _sleep_value(key, sig)
        return _minutes(sig, kind="gap" if "idle" not in suffix else "idle")

    if suffix.endswith("_per_day") or suffix.endswith("_per_hour") or suffix in (
        "per_day", "per_hour", "daily_limit", "max_per_day", "max_per_hour",
        "heavy_per_day", "max_ups_per_tick", "max_groups_per_tick",
        "max_inserts_per_circle", "max_people", "max_group_lines",
        "max_images_per_post", "max_posts", "pages", "per_friend", "read_friends",
        "max_bubbles", "max_followups", "max_messages", "max_replies",
        "max_acts_per_day", "max_rewrites", "max_logs", "max_late_days",
        "max_reminders", "max_unanswered", "free_member_limit", "large_group_limit",
    ):
        scale = 0.5 if "group" in key else 1.0
        return _count(sig, group=(".group" in key or "group_" in key), scale=scale)

    if suffix in ("rise_per_hour", "rise_scale"):
        return _drive_value(key, sig)
    if suffix.startswith("recover_"):
        if "social" in suffix:
            return _rate(sig, kind="recover_social")
        if "stress" in suffix:
            return _rate(sig, kind="recover_stress")
        return _rate(sig, kind="recover")

    if suffix in ("chars_per_second", "read_delay_seconds", "min_delay_seconds",
                  "max_delay_seconds", "hard_cap_seconds", "slow_reply_chance",
                  "long_think_chance", "multi_bubble_chance", "kaomoji_chance",
                  "slow_reply_seconds"):
        return _humanize_value(key, sig)

    if suffix in ("need_score", "warmth_weight", "per_friend_days", "max_unanswered"):
        return _friend_value(key, sig)

    if suffix in ("step1_chance", "step2_chance", "insert_per_hour", "max_inserts_per_circle",
                  "battery_floor", "gap_seconds", "ignore_cooldown_minutes", "backoff_minutes",
                  "window", "min_turns", "anchor_words"):
        return _group_turn_value(key, sig)

    if suffix in ("tick_minutes", "min_energy", "curiosity_drive_min", "share_chance",
                  "max_material_chars", "min_idea_chars", "done_at", "max_ups_per_tick"):
        return _bili_value(key, sig)

    # 最后才按 kind 兜底；宁可返回 0，也不拿旧数字充数。
    if kind == "QUOTA":
        return _count(sig, group=("group" in key))
    if kind == "PRIOR":
        return _rate(sig, kind="rise")
    return 0.0


def resolve_scalar(key: str, raw: Any = None, default: Any = None, sig: dict[str, Any] | None = None) -> Any:
    """把一个 auto 键投影成当前状态下的数值。

    `raw` 只用于识别“这个键在不在配置里”和少数外部字段；不参与行为数值。
    """
    if not enabled() or mode() == "shadow":
        return raw if raw is not None else default
    if key not in AUTO_KEYS:
        return raw if raw is not None else default
    has_override, value = override(key)
    if has_override:
        return value
    s = sig or signals()

    engagement = _engagement_value(key, s)
    if engagement is not None:
        return engagement

    # 显式专用
    if key.startswith("bot.prompt.blocks.") and key.endswith(".budget"):
        return _prompt_block_budget(key, s)
    if key.startswith("bot.prompt.budget."):
        return _prompt_slot_budget(key, s)
    if key.startswith("bot.memory_context."):
        return _memory_context(key, s)
    if key.startswith("bot.drives."):
        return _drive_value(key, s)
    if key.startswith("bot.sleep."):
        return _sleep_value(key, s)
    if key.startswith("bot.humanize.") or key.startswith("bot.group_humanize."):
        return _humanize_value(key, s)
    if key.startswith("bot.friend_initiative."):
        return _friend_value(key, s)
    if key.startswith("bot.group_turn."):
        return _group_turn_value(key, s)
    if key.startswith("bot.bili_learn."):
        return _bili_value(key, s)
    if key.startswith("bot.act_allowance."):
        suffix = key.rsplit(".", 1)[-1]
        if suffix == "per_hour":
            return max(1, _count(s, scale=1.0))
        if suffix == "per_day":
            # 一天的额度是“每小时 × 清醒时段”，不是和每小时同一个数。
            return max(1, _count(s, scale=8.0))
        if suffix == "heavy_per_day":
            return max(1, _count(s, scale=2.0))
        return 0

    return _generic_value(key, s, AUTO_KINDS.get(key, "BEHAV"))


# ---------------------------------------------------------------------------
# 段/整棵配置树解析
# ---------------------------------------------------------------------------
def _resolve_node(prefix: str, node: Any, sig: dict[str, Any]) -> Any:
    """把一棵配置子树里的 auto 键逐个投影；非 auto 原样保留。"""
    if isinstance(node, dict):
        out: dict[str, Any] = {}
        for key, value in node.items():
            child = f"{prefix}.{key}" if prefix else str(key)
            if child in AUTO_KEYS:
                out[key] = resolve_scalar(child, value, sig=sig)
            elif any(k.startswith(child + ".") for k in AUTO_KEYS):
                out[key] = _resolve_node(child, value, sig)
            else:
                out[key] = value
        return out
    if prefix in AUTO_KEYS:
        return resolve_scalar(prefix, node, sig=sig)
    return node


def resolve(dotted: str, node: Any = None, default: Any = None) -> Any:
    """Config.get 的统一入口。

    - `dotted` 本身是 auto 键 → 返回投影值；
    - `dotted` 是包含 auto 键的段 → 返回投影后的 dict（非 auto 键保留）；
    - 其余 → 返回原值/默认值。
    """
    if not enabled() or mode() == "shadow":
        return node if node is not None else default
    if dotted in AUTO_KEYS:
        return resolve_scalar(dotted, node, default)
    if any(k.startswith(str(dotted) + ".") for k in AUTO_KEYS):
        base = node if isinstance(node, dict) else {}
        try:
            return _resolve_node(str(dotted), base, signals())
        except Exception as exc:  # noqa: BLE001
            log.error("自适应段投影失败 %s：%s", dotted, exc, exc_info=True)
            return failure_value(str(dotted))
    return node if node is not None else default


def failure_value(dotted: str) -> Any:
    """投影失败时的唯一出口：不做旧数字/字符串兜底，按 do_nothing 处理。

    - 单键：返回 0（次数/概率/间隔都表示“这轮不做”）；
    - 整段：返回空 dict（调用方拿不到任何行为参数，只能不做）；
    - 非 auto：返回 None。
    """
    if dotted in AUTO_KEYS:
        return 0
    if any(k.startswith(str(dotted) + ".") for k in AUTO_KEYS):
        return {}
    return None


# ---------------------------------------------------------------------------
# 给模块常量用的便捷函数（避免各模块自己写公式）
# ---------------------------------------------------------------------------
def max_queue() -> int:
    if not bound():
        return 0
    return max(4, _count(signals(), scale=2.0))


def max_tries() -> int:
    if not bound():
        return 0
    return max(1, int(round(1 + 3 * pressure(signals()))))


def stale_minutes() -> float:
    if not bound():
        return 0.0
    return max(5.0, _minutes(signals(), kind="gap"))


def proactive_max_chars() -> int:
    if not bound():
        return 0
    return _chars(signals(), base=45.0)


def memory_score_weights() -> dict[str, float]:
    """记忆检索的排序权重：由关系、注意力和信息密度投影，不背 1.0/0.9/0.22/0.75。"""
    s = signals()
    att = attention(s)
    return {
        "overlap": 1.0,
        "cross": 0.25 + 0.35 * s["need"],
        "importance": 0.45 + 0.45 * s["relationship"] + 0.10 * att,
        "strength": 0.10 + 0.20 * att,
        "freshness": 0.35 + 0.45 * (1.0 - s["relationship"]) + 0.10 * s["need"],
        "fallback_importance": 0.45 + 0.35 * s["need"],
        "fallback_freshness": 0.65 + 0.55 * (1.0 - att),
        "fallback_strength": 0.10 + 0.15 * att,
    }


def memory_prune_weights() -> tuple[float, float, float]:
    """遗忘/压缩的三个权重：关系越深越舍不得删，负载越高越愿意压。"""
    s = signals()
    return (
        1.2 + 1.0 * s["relationship"],
        0.15 + 0.25 * (1.0 - attention(s)),
        0.01 + 0.02 * s["need"],
    )


def memory_half_life_days() -> float:
    # ACT-R 的衰减：关系越深、越常被想起，半衰期越长；不是固定 45 天。
    s = signals()
    return max(1.0, 10.0 + 80.0 * s["relationship"] + 20.0 * s["owner_active"])


def tag_weight() -> float:
    s = signals()
    return 1.0 + 0.8 * s["need"] + 0.4 * s["curiosity"]


def group_noise_penalty() -> float:
    # 群聊噪声惩罚：群越活跃，单条群消息的信息密度越低。
    s = signals()
    return clamp(0.25 + 0.55 * (1.0 - s["group_activity"]), 0.1, 1.0)


def external_penalty() -> float:
    # 外部来源（B站/网页）可信度：关系越深、越常核实，惩罚越小。
    s = signals()
    return clamp(0.55 + 0.35 * s["relationship"], 0.1, 1.0)


def confidence_threshold(kind: str = "intent") -> float:
    s = signals()
    base = _threshold(s, kind="confidence")
    if kind in ("task", "pc"):
        base = clamp(base + 0.08)
    return base


def affect_learning_rate() -> float:
    # 情绪连续牵引的步长：状态越稳、负载越低，步长越小，避免情绪被单条消息拽飞。
    s = signals()
    return max(0.0001, 0.003 * (1.0 - 0.5 * s["load"]) * (0.5 + s["energy"]))


def drive_initial(name: str = "") -> float:
    """驱力的初始水位：有数据就按关系投影；无状态时 0（不假装 0.4）。"""
    if not bound():
        return 0.0
    s = signals()
    base = clamp(0.15 + 0.35 * s["relationship"])
    if name in ("rest", "想歇会儿"):
        base = clamp(base + 0.10 * s["stress"])
    if name in ("affiliation", "想靠近他"):
        base = clamp(base + 0.10 * s["owner_active"])
    return base


def drive_scale() -> float:
    if not bound():
        return 0.0
    s = signals()
    return 0.3 + 0.9 * attention(s)


def drive_rate(name: str) -> float:
    """驱力每小时上升率：越空、越久没被满足，涨得越快。"""
    if not bound():
        return 0.0
    s = signals()
    level = {
        "affiliation": s["affiliation"],
        "curiosity": s["curiosity"],
        "expression": s["expression"],
        "competence": s["competence"],
        "rest": s["rest"],
    }.get(name, 0.0)
    base = max(0.005, 0.25 * (1.0 - level))
    if name == "affiliation":
        base *= 1.0 + 0.8 * s["owner_active"]
    if name == "rest":
        base *= 1.0 + 0.6 * s["stress"]
    return base


def satisfaction_amount(requested: float = 0.0) -> float:
    """把“做成一件事”的满足量按当前缺口缩放；requested 只是相对权重。"""
    if not bound():
        return 0.0
    s = signals()
    return clamp(max(0.0, requested) * (0.5 + 0.8 * s["need"] + 0.5 * s["relationship"]), 0.0, 1.0)


def satisfaction_request() -> float:
    if not bound():
        return 0.0
    s = signals()
    return clamp(0.12 + 0.30 * s["need"] + 0.12 * s["relationship"])


def drive_visibility_threshold() -> float:
    s = signals()
    return clamp(0.35 + 0.20 * s["relationship"] + 0.10 * s["need"])


def drive_normalize_trigger() -> float:
    s = signals()
    return clamp(0.70 + 0.20 * s["stress"])


def drive_normalize_factor() -> float:
    s = signals()
    return clamp(0.55 + 0.30 * attention(s))


def drive_normalize_cap() -> float:
    s = signals()
    return clamp(0.88 + 0.07 * s["relationship"])


def drive_normalize_min_count() -> int:
    s = signals()
    return max(1, int(round(2 + 4 * pressure(s))))


def normalize_cap() -> float:
    return drive_normalize_cap()


def relationship_depth(messages: int, days: int) -> float:
    """关系深度：用交互量和时间做饱和曲线，不写 0.15+... 的固定斜率。"""
    if not bound():
        return clamp(0.15 + messages / 6000 * 0.55 + days / 365 * 0.30)
    s = signals()
    msg_term = 1.0 - math.exp(-max(0, messages) / 800.0)
    day_term = 1.0 - math.exp(-max(0, days) / 120.0)
    return clamp(0.35 * msg_term + 0.45 * day_term + 0.20 * s["relationship"])


def initiative_reason_base(
    kind: str,
    *,
    affiliation: float | None = None,
    expression: float | None = None,
    curiosity: float | None = None,
    competence: float | None = None,
    relationship: float | None = None,
) -> float:
    """好友主动的“由头”基础分：由驱力和关系投影，不背 0.66/0.56/... 的表。"""
    s = signals()
    aff = s["affiliation"] if affiliation is None else clamp(affiliation)
    expr = s["expression"] if expression is None else clamp(expression)
    cur = s["curiosity"] if curiosity is None else clamp(curiosity)
    comp = s["competence"] if competence is None else clamp(competence)
    rel = s["relationship"] if relationship is None else clamp(relationship)
    if kind == "share":
        return clamp(0.25 + 0.55 * expr + 0.20 * rel)
    if kind == "topic":
        return clamp(0.20 + 0.45 * expr + 0.20 * cur)
    if kind == "quiet":
        return clamp(0.20 + 0.45 * aff + 0.20 * s["owner_active"])
    if kind == "memory":
        return clamp(0.15 + 0.40 * rel + 0.30 * aff)
    if kind == "missing":
        return clamp(0.10 + 0.55 * aff)
    if kind == "own_news":
        return clamp(0.20 + 0.45 * expr + 0.15 * comp)
    if kind == "unfinished":
        return clamp(0.10 + 0.35 * aff + 0.15 * s["need"])
    return clamp(0.15 + 0.35 * s["need"])


def sleep_night_probability(hour: int, sig: dict[str, Any] | None = None) -> float:
    """两过程模型的每 tick 入睡概率：Process C × Process S × 睡眠债。"""
    s = sig or signals()
    # Process C：夜里高、白天低；用余弦，不背表。
    c = clamp(0.5 - 0.5 * math.cos((hour - 14.0) / 24.0 * 2.0 * math.pi))
    # Process S：醒着越久压力越大；8 小时是生理常量，不是行为配额。
    hours_awake = s["user_idle_min"] / 60.0
    pressure_s = clamp((hours_awake - 8.0) / 8.0)
    debt = 0.0
    prev = _f(_state().get("last_night_sleep_hours"), 0.0)
    if prev > 0 and prev < 7.0:
        debt = clamp((7.0 - prev) / 7.0)
    return clamp(0.0005 * (1.0 + 4.0 * c) * (0.4 + 1.6 * pressure_s) * (0.4 + 1.2 * debt), 0.0, 0.2)


def sleep_nap_probability(sig: dict[str, Any] | None = None) -> float:
    s = sig or signals()
    # 午后低谷（post-lunch dip）：13~16 点，能量越低越容易睡。
    dip = 1.0 if 13.0 <= s["hour"] <= 16.0 else 0.0
    return clamp(0.0003 * dip * (1.0 + 3.0 * (1.0 - s["energy"])), 0.0, 0.05)


def sleep_duration_hours() -> float:
    return _sleep_value("bot.sleep.duration_hours", signals())


def nap_duration_hours() -> float:
    s = signals()
    return clamp(0.4 + 0.6 * (1.0 - s["energy"]), 0.2, 1.2)


def sleep_auto_energy() -> float:
    return _sleep_value("bot.sleep.auto_energy", signals())


def sleep_auto_social() -> float:
    return _sleep_value("bot.sleep.auto_social", signals())


def sleep_auto_stress() -> float:
    return _sleep_value("bot.sleep.auto_stress", signals())


def sleep_recover_rate(kind: str = "energy") -> float:
    if kind == "social":
        return _rate(signals(), kind="recover_social")
    if kind == "stress":
        return _rate(signals(), kind="recover_stress")
    return _rate(signals(), kind="recover")


def wake_energy_target() -> float:
    s = signals()
    return clamp(0.55 + 0.40 * s["relationship"] + 0.10 * s["battery"])


def wake_social_target() -> float:
    s = signals()
    return clamp(0.55 + 0.40 * s["relationship"] + 0.10 * s["energy"])


def wake_stress_cap() -> float:
    s = signals()
    return clamp(0.15 + 0.45 * s["stress"])


def sleep_onset_latency_minutes() -> float:
    s = signals()
    # 越累入睡越快；越焦虑越慢。26 分钟不是固定值，是 0.5 小时附近的连续投影。
    return max(0.0, 30.0 * (0.3 + 0.7 * s["anxiety"]) * (1.0 - 0.5 * s["energy"]))


def sleep_cooldown_minutes() -> float:
    s = signals()
    return max(2.0, 30.0 * (1.0 - 0.5 * s["relationship"]) * (1.0 + s["stress"]))


def humanize_line_probability() -> float:
    if not bound():
        return 0.0
    s = signals()
    return clamp(0.02 + 0.10 * (1.0 - s["energy"]) + 0.08 * s["relationship"])


def multi_bubble_probability(warmth: float, patience: float, anger: float, energy: float) -> float:
    s = signals()
    base = _humanize_value("bot.humanize.multi_bubble_chance", s)
    #  warmth/patience 是态度层已经算好的 0~1 变量，不是新设置；
    #  这里把它们当乘性调制，而不是再写 0.55+0.8*warmth 的固定斜率。
    base *= 0.4 + 0.8 * clamp(warmth) + 0.2 * clamp(patience)
    base *= max(0.2, 1.0 - clamp(anger / 100.0))
    base *= 0.6 + 0.4 * clamp(energy)
    return clamp(base)


def bubble_max_parts(warmth: float, patience: float) -> int:
    s = signals()
    # 关系越深、越有耐心，越允许拆成更多条；但受当前负载限制。
    raw = 1.0 + 3.0 * clamp(warmth) * clamp(patience) * (1.0 - 0.5 * s["load"])
    return max(1, int(round(raw)))


def kaomoji_cooldown_seconds() -> float:
    if not bound():
        return 0.0
    s = signals()
    return max(60.0, 600.0 * (0.5 + 0.5 * s["relationship"]))


def typing_chars_per_second() -> float:
    if not bound():
        return 0.0
    return _humanize_value("bot.humanize.chars_per_second", signals())


def typing_read_delay_seconds() -> float:
    if not bound():
        return 0.0
    return _humanize_value("bot.humanize.read_delay_seconds", signals())


def typing_max_delay_seconds() -> float:
    if not bound():
        return 0.0
    return _humanize_value("bot.humanize.max_delay_seconds", signals())


def typing_min_delay_seconds() -> float:
    if not bound():
        return 0.0
    return _humanize_value("bot.humanize.min_delay_seconds", signals())


def slow_reply_chance() -> float:
    if not bound():
        return 0.0
    return _humanize_value("bot.humanize.slow_reply_chance", signals())


def slow_reply_seconds() -> tuple[float, float]:
    if not bound():
        return 0.0, 0.0
    s = signals()
    base = max(5.0, 30.0 * (1.0 - attention(s)))
    return base, base * 2.0


def memory_context_caps() -> dict[str, int]:
    s = signals()
    return {
        "facts": _memory_context("bot.memory_context.facts", s),
        "episodes": _memory_context("bot.memory_context.episodes", s),
        "journals": _memory_context("bot.memory_context.journals", s),
        "knowledge": _memory_context("bot.memory_context.knowledge", s),
        "core_limit": _memory_context("bot.memory_context.core_limit", s),
        "min_match": _memory_context("bot.memory_context.min_match", s),
    }


def prompt_budget_table() -> dict[str, int]:
    s = signals()
    total = _context_budget()
    values = {
        "system": _prompt_slot_budget("bot.prompt.budget.system", s),
        "volatile": _prompt_slot_budget("bot.prompt.budget.volatile", s),
        "extra": _prompt_slot_budget("bot.prompt.budget.extra", s),
        "act": _prompt_slot_budget("bot.prompt.budget.act", s),
    }
    # 四项之和不能超过外部总预算；多出来的从 act 退，再不行从 extra 退。
    if sum(values.values()) > total:
        overflow = sum(values.values()) - total
        for slot in ("act", "extra", "volatile"):
            cut = min(values[slot], overflow)
            values[slot] -= cut
            overflow -= cut
            if overflow <= 0:
                break
    values["total"] = total
    return values
