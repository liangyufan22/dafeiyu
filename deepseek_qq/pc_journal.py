# -*- coding: utf-8 -*-
"""电脑动作审计（2026-11-18，v0.2 第一刀）。

原则：**先记再动，失败也记**。每条记录至少回答四个问题：
- 谁（caller / agent_id / actor）
- 做了什么（cap / level / args）
- 结果（ok / denied / error）
- 凭什么（approval / evidence / task_id）

文件是追加式 JSONL，路径 `data/pc/journal.jsonl`；不覆盖、不轮转，
后续再加按天分片和归档。当前记录 L0 读取、L1 文件动作和门控事件；
每条写动作还配一份 `data/pc/manifests/<task_id>.json` 用于撤销。
"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_SECRET_KEYS = ("password", "passwd", "token", "secret", "cookie", "authorization", "api_key", "apikey")
_MAX_TEXT = 240


def _clip(value: Any, limit: int = _MAX_TEXT) -> Any:
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in list(value.items())[:20]:
            if str(key).lower() in _SECRET_KEYS:
                out[str(key)] = "***"
            else:
                out[str(key)] = _clip(item, limit)
        return out
    if isinstance(value, (list, tuple)):
        return [_clip(item, limit) for item in list(value)[:20]]
    return str(value)[:limit]


class PcJournal:
    """追加式审计日志。线程安全，读最近 N 条。"""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "pc" / "journal.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def record(
        self,
        cap: str,
        level: str = "L0",
        result: str = "ok",
        summary: str = "",
        args: dict[str, Any] | None = None,
        evidence: str = "",
        task_id: str = "",
        caller: str = "dialog",
        actor: str = "owner",
        agent_id: str = "dafeiyu",
    ) -> dict[str, Any]:
        """写一条审计；返回刚落盘的记录。"""
        now = datetime.now()
        row = {
            "id": f"pc_{now:%Y%m%d_%H%M%S}_{now.microsecond:06d}",
            "ts": now.isoformat(timespec="seconds"),
            "agent_id": str(agent_id or "dafeiyu")[:64],
            "actor": str(actor or "owner")[:64],
            "caller": str(caller or "dialog")[:64],
            "task_id": str(task_id or "")[:80],
            "cap": str(cap or "")[:80],
            "level": str(level or "L0")[:4].upper(),
            "result": str(result or "ok")[:20],
            "summary": str(summary or "")[:300],
            "args": _clip(args or {}),
            "evidence": str(evidence or "")[:500],
        }
        line = json.dumps(row, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return row

    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        """读最近 N 条；坏行跳过，不因为一条脏数据挡住整份审计。"""
        try:
            limit = max(1, min(int(limit), 500))
        except (TypeError, ValueError):
            limit = 50
        if not self.path.exists():
            return []
        rows: list[dict[str, Any]] = []
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            log.debug("读审计失败：%s", exc)
            return []
        for line in lines[-limit:]:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    def count(self) -> int:
        if not self.path.exists():
            return 0
        try:
            return sum(1 for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines() if line.strip())
        except OSError:
            return 0

    def last(self, cap: str = "", result: str = "") -> dict[str, Any] | None:
        """最近一条匹配的记录；用于“上次做这件事是什么时候”。"""
        for row in reversed(self.recent(200)):
            if cap and row.get("cap") != cap:
                continue
            if result and row.get("result") != result:
                continue
            return row
        return None

    def tail_text(self, limit: int = 10) -> str:
        """给聊天/面板的短摘要：时间 + 能力 + 结果。"""
        rows = self.recent(limit)
        return "\n".join(
            f"{row.get('ts','')} {row.get('cap','')} {row.get('result','')}"
            for row in rows
        )
