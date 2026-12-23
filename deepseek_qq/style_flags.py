# -*- coding: utf-8 -*-
"""说话形态 v2 的灰度开关（2026-11-18，P1-4）。

只做一件事：按 flags.json 的 style_v2 分桶，决定这一轮分气泡用新参数(8/12)
还是原来的 config 值(18/26)。纯读，不碰发送、不碰 state、不碰记忆。

分桶算法与 tools/eval_gate.bucket 完全一致（sha256(flag:session) % 100）。
调试可用环境变量 QQBOT_STYLE_V2_FORCE=1/0 强制命中/回退，便于 A/B 对照。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from . import safe_errors as _se

ROOT = Path(__file__).resolve().parent.parent
FLAGS = ROOT / "flags.json"
FLAG_NAME = "style_v2"
DEFAULT_V2 = {"min_chars": 8, "max_bubble_chars": 12}
_CACHE: dict[str, Any] = {"mtime": -1.0, "data": {}}


def _load() -> dict[str, Any]:
    """按 mtime 缓存整份 flags.json：一轮对话最多读一次盘。"""
    try:
        mtime = FLAGS.stat().st_mtime
    except OSError as exc:
        _se.handle("style_flags._load::stat", exc, level="log")
        return _CACHE["data"]
    if _CACHE["mtime"] == mtime:
        return _CACHE["data"]
    try:
        data = json.loads(FLAGS.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        _se.handle("style_flags._load::read", exc, level="log")
        return _CACHE["data"]
    _CACHE["mtime"] = mtime
    _CACHE["data"] = data
    return data


def _hit(session: str, percent: int) -> bool:
    h = hashlib.sha256(f"{FLAG_NAME}:{session}".encode("utf-8")).hexdigest()
    return int(h, 16) % 100 < percent


def _as_int(value: Any, default: int) -> int:
    try:
        out = int(value)
    except (TypeError, ValueError):
        return default
    return out if out > 0 else default


def enabled(user_id: int = 0, group_id: int = 0) -> bool:
    """这一轮是否走 v2。总闸关 / flag 关 / 未命中 / 文件坏 —— 一律回退旧参数。"""
    data = _load()
    if data.get("emergency_disable_all_experiments"):
        return False
    force = os.environ.get("QQBOT_STYLE_V2_FORCE", "").strip().lower()
    if force in ("1", "true", "on", "yes"):
        return True
    if force in ("0", "false", "off", "no"):
        return False
    flag = (data.get("flags") or {}).get(FLAG_NAME) or {}
    if not flag.get("enabled"):
        return False
    try:
        percent = int(flag.get("rollout_percent", 0))
    except (TypeError, ValueError):
        return False
    if percent <= 0:
        return False
    if percent >= 100:
        return True
    return _hit(f"{int(user_id)}:{int(group_id)}", percent)


def bubble_profile(
    user_id: int = 0, group_id: int = 0, *,
    legacy_min: int = 18, legacy_target: int = 26,
) -> dict[str, Any]:
    """返回这一轮生效的分气泡参数。

    命中 v2 -> flags.json 里的 params（默认 8/12）；否则 -> config.json 原值。
    返回 {"min_chars": int, "target_chars": int, "v2": bool}。
    """
    if not enabled(user_id, group_id):
        return {"min_chars": _as_int(legacy_min, 18),
                "target_chars": _as_int(legacy_target, 26), "v2": False}
    raw = ((_load().get("flags") or {}).get(FLAG_NAME) or {}).get("params") or {}
    return {
        "min_chars": _as_int(raw.get("min_chars"), DEFAULT_V2["min_chars"]),
        "target_chars": _as_int(raw.get("max_bubble_chars"), DEFAULT_V2["max_bubble_chars"]),
        "v2": True,
    }


def rollback() -> None:
    """把 flags.json 的 style_v2 关掉（不删 params，方便下次重开）。仅本地文件。"""
    data = _load()
    flag = (data.get("flags") or {}).get(FLAG_NAME)
    if not isinstance(flag, dict):
        return
    flag["rollout_percent"] = 0
    FLAGS.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _CACHE["mtime"] = -1.0
