# -*- coding: utf-8 -*-
"""记忆准入的影子观察（P0′ / 2026-11-15 v2.0）。

**只判不拦**：把「如果准入闸门生效，这条会被判成 L几 / 写不写」记到
`shadow/YYYYMMDD.jsonl`，绝不改变任何运行时行为、绝不写 state、绝不发消息。

开关：`flags.json` → `flags.memory_gate_v2`（`enabled` + `shadow_only`）。
文件 mtime 变了自动重载；任何异常都在内部消化，绝不抛给调用方。

为什么这么设计（调研结论）：
- 影子期必须能证明「行为零变化」，所以这里只有 append 一种副作用；
- 系统会自己改自己代码，所以 flags 与 trace 都在它可写范围之外的价值有限，
  但至少保证「读坏了不影响她说话」；
- 不在 deepseek_qq 里写 `except: pass`（守门人 `tools/except_audit.py`）。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .memory_admission import MemoryAdmission

ROOT = Path(__file__).resolve().parent.parent
FLAGS_PATH = ROOT / "flags.json"
SHADOW_DIR = ROOT / "shadow"

_gate: MemoryAdmission | None = None
_cache: dict[str, Any] = {"mtime": -1.0, "data": {}}


def _flags() -> dict[str, Any]:
    try:
        mtime = FLAGS_PATH.stat().st_mtime
    except OSError:
        return _cache.get("data") or {}
    if mtime != _cache.get("mtime"):
        try:
            _cache["data"] = json.loads(FLAGS_PATH.read_text(encoding="utf-8"))
            _cache["mtime"] = mtime
        except (OSError, ValueError):
            # 读坏了就沿用上次的，别因为一个坏 flags 影响她说话
            return _cache.get("data") or {}
    return _cache.get("data") or {}


def enabled() -> bool:
    data = _flags()
    if data.get("emergency_disable_all_experiments"):
        return False
    node = (data.get("flags") or {}).get("memory_gate_v2") or {}
    return bool(node.get("enabled", False))


def gate() -> MemoryAdmission:
    global _gate
    if _gate is None:
        # 影子期强制 shadow_only：即使 flags 写错也不会真拦
        _gate = MemoryAdmission(cfg={"shadow_only": True})
    return _gate


def observe(text: str, *, source: str = "owner_turn", turn_id: str = "",
            reply: str = "") -> dict[str, Any] | None:
    """只判不拦。返回影子记录（供测试），失败返回 None，永不抛。"""
    if not enabled():
        return None
    try:
        d = gate().decide(str(text or ""))
        rec = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "source": source,
            "turn_id": str(turn_id or "")[:40],
            "level": d.level,
            "write": bool(d.write),
            "reason": d.reason_code,
            "conf": round(float(d.confidence), 2),
            "in_len": len(str(text or "")),
            "out_len": len(str(reply or "")),
            "served": "old",
        }
        _append(rec)
        return rec
    except Exception as exc:  # noqa: BLE001
        # 影子观察永远不许影响她说话：出错只留一行类型，不抛
        _append({"ts": datetime.now().isoformat(timespec="seconds"),
                 "source": source, "error": type(exc).__name__})
        return None


def _append(rec: dict[str, Any]) -> None:
    try:
        SHADOW_DIR.mkdir(exist_ok=True)
        day = datetime.now().strftime("%Y%m%d")
        with open(SHADOW_DIR / f"{day}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        # 磁盘满 / 权限问题：丢这一条影子记录，绝不影响主流程
        return


def stats() -> dict[str, Any]:
    """给面板 / 测试看：今天的影子条数与级别分布，不读原文。"""
    day = datetime.now().strftime("%Y%m%d")
    p = SHADOW_DIR / f"{day}.jsonl"
    out: dict[str, Any] = {"enabled": enabled(), "day": day, "total": 0,
                           "by_level": {}, "errors": 0}
    if not p.exists():
        return out
    try:
        for line in p.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if "error" in r:
                out["errors"] += 1
                continue
            out["total"] += 1
            lv = str(r.get("level") or "?")
            out["by_level"][lv] = out["by_level"].get(lv, 0) + 1
    except OSError:
        return out
    return out
