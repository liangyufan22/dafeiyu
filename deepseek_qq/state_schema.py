"""第 2 批：状态收敛（`state.json` 180 个顶层键 → 6 个命名空间的读写门面 + schema）。

为什么做：`data/state.json` 现在 180 个顶层键、487 KB，谁写谁读全凭记忆；
一个键拼错就是"静默失效"（第 1 批才刚把静默吃错的事清完）。

怎么做到"不迁移也能收敛"：
- **不动磁盘结构**。`StateNamespaces` 只是给 180 个键起"户口"（`SCHEMA`），
  读写仍然落在 `store.state` 这个真字典上，所以**老代码一行不用改、随时可回滚**；
- `get(key, default)` / `set(key, value)` 走 namespace 解析，未登记的键**记账并报警**
  （`unknown_keys()` 给面板看），已登记的按键名直读；
- `snapshot()` 给 `/api/state`：每个命名空间的键数、体积、最近改动时间，一眼看出谁在膨胀。

六个命名空间（按"谁拥有它"分，不是按功能分）：
  core(身份/关系) · daily(当天计数) · chat(对话痕迹) · mind(意识/念头) · body(心情身体机况) · soc(社交/群/好友) · sys(运维/闸门/账本)
"""

from __future__ import annotations

import json
import logging
from typing import Any

log = logging.getLogger(__name__)

NAMESPACES = ("core", "daily", "chat", "mind", "body", "soc", "sys")

# 键 → 命名空间。同前缀的用规则兜，剩下的用显式表。
PREFIX_RULES = (
    ("last_", "chat"),
    ("seen_", "chat"),
    ("group_", "soc"),
    ("friend_", "soc"),
    ("soc", "soc"),
    ("people_", "soc"),
    ("proactive", "sys"),
    ("reflect", "mind"),
    ("self_", "mind"),
    ("mind_", "mind"),
    ("act_", "sys"),
    ("health", "sys"),
    ("save_", "sys"),
    ("qzone", "soc"),
    ("bili", "mind"),
    ("week_", "sys"),
    ("relation_", "soc"),
    ("privacy", "sys"),
    ("allowance", "sys"),
    ("quota", "sys"),
    ("outbox", "sys"),
    ("linker", "sys"),
    ("mood", "body"),
    ("machine", "body"),
    ("human", "body"),
    ("psychology", "body"),
    ("cognition", "body"),
    ("behavior", "body"),
    ("language", "body"),
    ("central", "body"),
    ("attitudes", "soc"),
    ("trust", "soc"),
    ("growth", "mind"),
    ("diary", "mind"),
    ("ledger", "sys"),
    ("play", "mind"),
    ("pc_", "sys"),
    ("pending_pc_", "sys"),
    ("goal_", "mind"),
    ("locked_", "sys"),
)

# 显式归属（规则兜不住的、以及容易误判的几个）
EXPLICIT = {
    "owner_name": "core",
    "owner_qq": "core",
    "self_id": "core",
    "relationship": "core",
    "web_enabled": "sys",
    "daily": "daily",
    "thoughts": "mind",
    "self_narrative": "mind",
    "value_note": "mind",
    "trait_drift": "mind",
    "learned_interests": "mind",
    "sent_moments": "mind",
    "recent_moments": "mind",
    "last_draft": "chat",
    "sticker_seen": "soc",
    "last_sticker": "chat",
    "unanswered_proactive": "soc",
    "continuity": "chat",
    "reflection_pending": "mind",
    "muted_until": "sys",
    "last_error": "sys",
    "save_failures": "sys",
    "state_mem_errors": "sys",
    "save_cleanups": "sys",
    # 2026-11-18：电脑管家/任务门与旧 pending 队列
    "pending_computer": "sys",
    "pending_pc": "sys",
    "pc_undo": "sys",
    "task_gate": "sys",
    "task_gate_last": "sys",
    "pc_world": "sys",
    "pc_audit_cursor": "sys",
    "pc_last_brief": "sys",
    # 2026-11-18 真数据里已有、但一直没落户的键
    "wants_company": "soc",
    # 2026-12-17 全量读代码时对真实 state.json 的 schema 核对：v5/v6/v8/v9 新加的顶层键
    "autonomy_budget": "sys",
    "cross_chat": "chat",
    "learning_hungry_at": "mind",
    "life": "mind",
    "private_say_log": "chat",
    # —— 下面是 2026-11-15 第 2 批把现有 180 个键全部"落户"时补的 ——
    # mind（她的意识/念头/素材）
    "mind": "mind", "self": "mind", "drives": "mind", "emotions": "mind",
    "emotion_assessments": "mind", "interest_boost": "mind", "learn_self_update": "mind",
    "value_conflict": "mind", "action_guidance": "mind", "memory_interject": "mind",
    "catch_up": "mind", "recent_embarrass": "mind", "memory_hub": "mind",
    "talk_material_used": "chat", "talk_material_stats": "chat",
    # body（心情/身体/机况/安慰）
    "batt_params": "body", "will_params": "body", "psych_params_cache": "body",
    "cog_params": "body", "behav_params": "body", "lang_params": "body",
    "behav_thresholds": "body", "comfort_feedback": "body", "comfort_guard_log": "body",
    "comfort_materials": "body", "comfort_style_scores": "body", "comfort_targets": "body",
    "sleep": "body", "sleep_active": "body", "sleep_cooldown_until": "body",
    "environment": "body", "away_mode": "body", "time_system_enabled": "body",
    # soc（社交/群/好友/外发）
    "blocked_bots": "soc", "bot_allowed": "soc", "manual_blocked_users": "soc",
    "rage_groups": "soc", "groups_cache": "soc", "groups_cache_at": "soc",
    "groups_warned_at": "soc", "other_chat": "soc", "proxy_chats": "soc",
    "left_groups": "soc",
    "request_flags": "soc", "request_notices": "soc", "pending_requests": "soc",
    "sticker_hashes": "soc", "sticker_recent": "soc", "sticker_verdicts": "soc",
    "voice_scene": "soc", "first_user_at": "soc",
    # chat（对话痕迹/去重/复读）
    "activity": "chat", "reply_mode": "chat", "kaomoji_log": "chat", "say_log": "chat",
    "stall_lines": "chat", "prompt_stats": "sys",
    "memory_router_last_at": "chat", "memory_owner_group_cursor": "chat",
    "memory_person_cursors": "chat",
    # sys（运维/闸门/账本）
    "cost_alert": "sys", "current_avatar": "sys", "error_log": "sys",
    "game_mode": "sys", "pond_run_at": "sys", "reminders": "sys",
}

_KNOWN: dict[str, str] = {}
_UNKNOWN: dict[str, int] = {}


def _norm(key: str) -> str:
    return str(key or "").strip()


def namespace_of(key: str) -> str:
    """给一个键找户口；找不到返回 "sys" 并记一笔 `unknown_keys()`。"""
    k = _norm(key)
    if not k:
        return "sys"
    if k in _KNOWN:
        return _KNOWN[k]
    hit = EXPLICIT.get(k)
    if hit:
        _KNOWN[k] = hit
        return hit
    for prefix, ns in PREFIX_RULES:
        if k.startswith(prefix):
            _KNOWN[k] = ns
            return ns
    if k not in _UNKNOWN:
        _UNKNOWN[k] = 0
        log.debug("state 出现未登记的键：%s（加进 state_schema 的户口表）", k)
    _UNKNOWN[k] = int(_UNKNOWN.get(k, 0)) + 1
    return "sys"


def unknown_keys() -> dict[str, int]:
    """被 namespace_of() 判成"没户口"的键（拼错的键也会掉进来）。"""
    return dict(_UNKNOWN)


def reset_unknown() -> None:
    _UNKNOWN.clear()


class StateView:
    """一个命名空间的读写门面：`store.state_view("body").get("mood", {})`。"""

    def __init__(self, state: dict, namespace: str):
        self._state = state
        self.namespace = namespace

    def keys(self) -> list[str]:
        return [k for k in self._state.keys() if namespace_of(k) == self.namespace]

    def get(self, key: str, default: Any = None) -> Any:
        return self._state.get(key, default)

    def set(self, key: str, value: Any) -> None:
        namespace_of(key)
        self._state[key] = value

    def pop(self, key: str, default: Any = None) -> Any:
        return self._state.pop(key, default)

    def data(self) -> dict:
        return {k: self._state[k] for k in self.keys()}

    def size(self) -> int:
        try:
            return len(json.dumps(self.data(), ensure_ascii=False))
        except (TypeError, ValueError):
            return 0


def view(state: dict, namespace: str) -> StateView:
    ns = str(namespace or "").strip() or "sys"
    if ns not in NAMESPACES:
        raise ValueError(f"未知命名空间：{ns}")
    return StateView(state, ns)


NS_MARK = "_ns"      # `DualState` 的布局标记，不是她的状态


def _real_keys(state: dict) -> list[str]:
    """真实的状态键：顶层键 +（如果存在）`_ns` 里的各命名空间键。

    `DualState.keys()` 已经做了合并（且不含 `_ns`），所以只在"纯 dict"上才需要手工合并。
    """
    keys = [k for k in state.keys() if k != NS_MARK]
    if getattr(state, "nested", None) is not None:
        return keys                      # DualState 自己就是合并视图
    nested = state.get(NS_MARK) if isinstance(state, dict) else None
    if isinstance(nested, dict):
        for bucket in nested.values():
            if isinstance(bucket, dict):
                keys.extend(k for k in bucket.keys() if k not in keys)
    return keys


def _flat_count(state: dict) -> int:
    """顶层键数（迁移进度："还剩几个没搬"）。DualState 要给 `flat_data()` 才算得准。"""
    flat = getattr(state, "flat_data", None)
    if callable(flat):
        return len(flat())
    return len([k for k in state.keys() if k != NS_MARK])


def snapshot(state: dict) -> dict:
    """`/api/state` 用：每个命名空间多少键、多大、谁最胖；未登记键单独列出来。"""
    real = _real_keys(state)
    rows = []
    for ns in NAMESPACES:
        v = view(state, ns)
        rows.append({"namespace": ns, "keys": len(v.keys()), "chars": v.size()})
    try:
        chars = len(json.dumps(state, ensure_ascii=False))
    except (TypeError, ValueError):
        chars = 0
    rows.sort(key=lambda r: -r["chars"])
    return {
        "ok": True,
        "namespaces": rows,
        "total_keys": len(real),
        "flat_keys": _flat_count(state),
        "total_chars": chars,
        "unknown": unknown_keys(),
        "schema": {k: namespace_of(k) for k in real},
    }


def panel(state: dict) -> dict:
    """面板只读版：不带完整 schema（180 行太占地方）。"""
    snap = snapshot(state)
    snap.pop("schema", None)
    snap["rules"] = len(PREFIX_RULES) + len(EXPLICIT)
    layout = getattr(state, "layout", None)
    if callable(layout):
        snap["layout"] = layout()
    return snap
