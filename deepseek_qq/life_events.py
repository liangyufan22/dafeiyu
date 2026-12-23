# -*- coding: utf-8 -*-
"""L0 事件流 v5：她这一生发生过什么，按时间只追加、不改写。

v5 的改动（2026-12-09，阿明要求“从根源接入自主意识”）：

1. 事件流不再只是“念头/反思的垃圾桶”，所有外部输入统一进来：
   私聊/群聊（含没叫她的旁听）、动作总线、日记、B 站、项目、空间、电脑感知、
   人物图、反思、意图生命周期。
2. `subscribe()` 让下游（工作区、跨聊天、反省）挂到同一个 append 上，
   不再靠每个调用点自己记得“顺便喂给 life”。
3. `recent()` 从全文件 readlines 改成进程内尾部缓存，长期运行不会 O(n)。
4. 隐私档位固定为 private / group / public，群聊内容永远带 group，
   私聊内容永远带 private，跨聊天投影只能读、不能把 private 原文搬进群。

这一层仍然不调用 LLM、不决定行为、不存密码/密钥。
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

log = logging.getLogger(__name__)

MAX_TEXT = 1200
MAX_ENTITIES = 16
MAX_EVIDENCE = 16
CACHE_LINES = 6000

# 事件类型白名单。新增类型必须在这里登记，避免事件流变成随手日志。
EVENT_TYPES = {
    # 对话
    "message.in", "message.out", "group.message",
    # 外部感知（只读世界）
    "percept.pc", "percept.bili", "percept.book", "percept.diary",
    "percept.project", "percept.qzone", "percept.social", "percept.other",
    # 她自己的内部活动
    "thought", "intention.created", "intention.selected", "intention.closed",
    "intention.updated",
    # 行动与结果
    "action.requested", "action.sent", "action.failed", "action.blocked",
    "action.done", "outcome.replied", "outcome.ignored", "outcome.completed",
    "outcome.blocked",
    # 记忆/情绪/反思/身份
    "memory.write", "memory.recall", "emotion.episode",
    "reflection", "identity.change", "tick.start", "tick.end", "note",
}

# 这些类型是“世界发生的事”，工作区可以当 percept；她自己的念头/反思不能回流。
PERCEPT_TYPES = {
    "message.in", "message.out", "group.message",
    "percept.pc", "percept.bili", "percept.book", "percept.diary",
    "percept.project", "percept.qzone", "percept.social", "percept.other",
    "action.sent", "action.failed", "action.done", "outcome.*",
}


def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def _canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _clean_text(text: Any, limit: int = MAX_TEXT) -> str:
    value = str(text or "").replace("\x00", "").strip()
    return value[:limit]


class LifeEventLog:
    """append-only JSONL 事件流，带哈希链与进程内尾部缓存。"""

    def __init__(self, data_dir: Path | str, enabled: bool = True):
        self.dir = Path(data_dir) / "life"
        self.path = self.dir / "events.jsonl"
        self.enabled = bool(enabled)
        self._lock = threading.RLock()
        self._last_hash = ""
        self._last_id = ""
        self._cache: deque[dict[str, Any]] = deque(maxlen=CACHE_LINES)
        self._listeners: list[Callable[[dict[str, Any]], None]] = []
        if self.enabled:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._load_tail()

    # ------------------------------------------------------------------ 读写
    def _load_tail(self) -> None:
        """启动时只读文件尾部，避免事件多了以后每次启动扫全文件。"""
        if not self.path.exists():
            return
        try:
            with self.path.open("rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                chunk = max(65536, min(size, 4 * 1024 * 1024))
                fh.seek(max(0, size - chunk))
                tail = fh.read().decode("utf-8", errors="replace")
            lines = [ln for ln in tail.splitlines() if ln.strip()]
            rows: list[dict[str, Any]] = []
            for line in lines[-CACHE_LINES:]:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict):
                    rows.append(item)
            self._cache.extend(rows)
            if rows:
                last = rows[-1]
                self._last_hash = str(last.get("hash") or "")
                self._last_id = str(last.get("id") or "")
        except Exception as exc:  # noqa: BLE001
            log.debug("读事件流尾部失败，按空链继续：%s", exc)

    def subscribe(self, listener: Callable[[dict[str, Any]], None]) -> None:
        """挂一个 append 监听器。监听器异常只记日志，绝不影响写入。"""
        if callable(listener) and listener not in self._listeners:
            self._listeners.append(listener)

    def _notify(self, event: dict[str, Any]) -> None:
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception as exc:  # noqa: BLE001
                log.debug("事件监听器失败（不拖垮写入）：%s", exc)

    def append(
        self,
        event_type: str,
        *,
        source: str = "",
        actor: str = "",
        text: str = "",
        entities: Iterable[str] | None = None,
        evidence: Iterable[str] | None = None,
        privacy: str = "private",
        meta: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """写一条事件；失败只记日志，绝不拖垮意识循环。"""
        if not self.enabled:
            return {}
        kind = str(event_type or "note").strip()
        if kind not in EVENT_TYPES:
            kind = "note"
        ts = _now_iso(now)
        body: dict[str, Any] = {
            "id": f"evt_{ts.replace('-', '').replace(':', '').replace('T', '')}_{secrets.token_hex(3)}",
            "ts": ts,
            "type": kind,
            "source": _clean_text(source, 100),
            "actor": _clean_text(actor, 80),
            "text": _clean_text(text, MAX_TEXT),
            "entities": [str(x)[:50] for x in (entities or []) if str(x).strip()][:MAX_ENTITIES],
            "evidence": [str(x)[:100] for x in (evidence or []) if str(x).strip()][:MAX_EVIDENCE],
            "privacy": str(privacy or "private")[:20],
            "meta": meta if isinstance(meta, dict) else {},
            "hash_prev": self._last_hash,
        }
        body["hash"] = hashlib.sha256(
            (_canonical(body) + "|" + self._last_hash).encode("utf-8")
        ).hexdigest()
        try:
            with self._lock:
                self.dir.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8", newline="\n") as fh:
                    fh.write(json.dumps(body, ensure_ascii=False, separators=(",", ":")) + "\n")
                    fh.flush()
                self._last_hash = body["hash"]
                self._last_id = body["id"]
                self._cache.append(body)
        except Exception as exc:  # noqa: BLE001
            log.warning("事件流写入失败（不拖垮本轮）：%s", exc)
            return {}
        self._notify(body)
        return body

    def recent(
        self,
        limit: int = 20,
        *,
        types: Iterable[str] | None = None,
        since: datetime | str | None = None,
        privacy: str | None = None,
    ) -> list[dict[str, Any]]:
        """倒序读最近事件；limit 上限 300。"""
        if not self.enabled:
            return []
        limit = max(1, min(300, int(limit or 20)))
        type_set = {str(t) for t in (types or []) if str(t).strip()}
        since_dt: datetime | None = None
        if isinstance(since, datetime):
            since_dt = since
        elif since:
            try:
                since_dt = datetime.fromisoformat(str(since))
            except ValueError:
                since_dt = None
        out: list[dict[str, Any]] = []
        for item in reversed(self._cache):
            if len(out) >= limit:
                break
            if type_set:
                kind = str(item.get("type") or "")
                matched = kind in type_set or any(
                    t.endswith("*") and kind.startswith(t[:-1]) for t in type_set
                )
                if not matched:
                    continue
            if privacy and str(item.get("privacy")) != privacy:
                continue
            if since_dt is not None:
                try:
                    if datetime.fromisoformat(str(item.get("ts"))) < since_dt:
                        continue
                except ValueError:
                    continue
            out.append(item)
        return out

    def by_id(self, event_id: str) -> dict[str, Any] | None:
        if not event_id:
            return None
        # 先查缓存（99% 的查询都在最近 6000 条里）
        for item in reversed(self._cache):
            if str(item.get("id") or "") == event_id:
                return item
        if not self.path.exists():
            return None
        try:
            with self.path.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if event_id not in line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(item, dict) and item.get("id") == event_id:
                        return item
        except Exception as exc:  # noqa: BLE001
            log.debug("按 id 查事件失败：%s", exc)
        return None

    def verify(self, limit: int = 500) -> dict[str, Any]:
        """校验最近 limit 条的哈希链；返回 broken 位置，不做修复。"""
        if not self.path.exists():
            return {"ok": True, "checked": 0, "broken": []}
        broken: list[dict[str, Any]] = []
        checked = 0
        prev = ""
        try:
            with self.path.open("r", encoding="utf-8", errors="replace") as fh:
                lines = fh.readlines()[-max(1, int(limit or 500)):]
            if lines:
                try:
                    prev = str(json.loads(lines[0].strip()).get("hash_prev") or "")
                except (json.JSONDecodeError, AttributeError):
                    prev = ""
            for idx, line in enumerate(lines):
                line = line.strip()
                if not line:
                    continue
                item = json.loads(line)
                checked += 1
                expect_prev = str(item.get("hash_prev") or "")
                if expect_prev != prev:
                    broken.append({"line": idx, "id": item.get("id"), "reason": "hash_prev"})
                body = {k: v for k, v in item.items() if k != "hash"}
                expect_hash = hashlib.sha256(
                    (_canonical(body) + "|" + expect_prev).encode("utf-8")
                ).hexdigest()
                if str(item.get("hash") or "") != expect_hash:
                    broken.append({"line": idx, "id": item.get("id"), "reason": "hash"})
                prev = str(item.get("hash") or "")
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "checked": checked, "broken": broken, "error": str(exc)}
        return {"ok": not broken, "checked": checked, "broken": broken}

    def stats(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"events": 0, "bytes": 0, "last_id": "", "last_hash": "", "types": {}}
        try:
            count = 0
            with self.path.open("rb") as fh:
                for _ in fh:
                    count += 1
            types: dict[str, int] = {}
            for item in self._cache:
                kind = str(item.get("type") or "")
                types[kind] = types.get(kind, 0) + 1
            return {
                "events": count,
                "bytes": self.path.stat().st_size,
                "last_id": self._last_id,
                "last_hash": self._last_hash,
                "types": dict(sorted(types.items(), key=lambda kv: -kv[1])[:12]),
            }
        except Exception as exc:  # noqa: BLE001
            return {"events": 0, "bytes": 0, "error": str(exc), "types": {}}

    def count(self, *, types: Iterable[str] | None = None,
              since: datetime | str | None = None) -> int:
        return len(self.recent(limit=300, types=types, since=since))

    def since_minutes(self, minutes: float) -> datetime:
        return datetime.now() - timedelta(minutes=max(0.0, float(minutes or 0)))
