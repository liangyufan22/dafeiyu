"""睡醒/离开后的未回消息补接。

参考：
- Clark & Brennan (1991) grounding：先确认对方说过什么，再决定接不接
- Sacks et al. (1974) turn-taking：异步消息不必逐条立即回
- Horvitz (1999) interruption management：群聊默认低打扰
- Walther (1996) hyperpersonal：私聊可以更主动、更有关系感

2026-10-31 修：原来 `pending = rows[-200:]` 是"按时间留最后 200 条"，
群里一刷屏就把好友私聊整条挤出去，她醒来再也看不到那句"在吗"。
现在改成**私聊优先保留**：好友私聊按人留最近 12 条，群聊只占剩下的空位，
每个群自己最多 6 条。总量仍封顶 200，但私聊不会被群聊顶掉。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
from . import adaptive

MAX_TOTAL = 200          # 积压总量上限（防止 state.json 无限膨胀）
PER_PRIVATE_KEY = 12     # 同一个好友最多留 12 条
PER_GROUP_KEY = 6        # 同一个群最多留 6 条


class CatchUp:
    def __init__(self, store: Any):
        self.store = store
        self.data = store.state.setdefault("catch_up", {})
        self.data.setdefault("pending", [])
        self.data.setdefault("wake_at", None)
        self.data.setdefault("last_run_at", None)

    def record(self, event: Any, reason: str = "sleep") -> None:
        text = str(getattr(event, "text", "") or "").strip()
        if not text or text.startswith(("/", "／")):
            return
        uid = int(getattr(event, "user_id", 0) or 0)
        if not uid:
            return
        gid = int(getattr(event, "group_id", 0) or 0)
        key = f"g{gid}:{uid}" if gid else f"p{uid}"
        rows = list(self.data.get("pending") or [])
        mid = str(getattr(event, "message_id", "") or "")
        if mid and any(str(row.get("message_id") or "") == mid for row in rows):
            return
        rows.append({
            "key": key,
            "kind": "group" if gid else "private",
            "user_id": uid,
            "group_id": gid,
            "name": str(getattr(event, "nickname", "") or uid),
            "text": text[:300],
            "message_id": mid,
            "mentioned": bool(getattr(event, "mentioned", False)),
            "reply_id": str(getattr(event, "reply_id", "") or ""),
            "reason": reason,
            "at": datetime.now().isoformat(timespec="seconds"),
        })
        self.data["pending"] = self._trim(rows)
        self._save()

    def _trim(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """私聊优先：好友的话先占位，剩下的空位才给群聊。"""
        private: dict[str, list[dict[str, Any]]] = {}
        groups: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            if row.get("kind") == "group":
                groups.setdefault(str(row.get("key") or ""), []).append(row)
            else:
                private.setdefault(str(row.get("key") or ""), []).append(row)
        kept_private = [row for items in private.values() for row in items[-PER_PRIVATE_KEY:]]
        kept_private.sort(key=lambda r: str(r.get("at") or ""))
        kept_private = kept_private[-MAX_TOTAL:]
        kept_group = [row for items in groups.values() for row in items[-PER_GROUP_KEY:]]
        kept_group.sort(key=lambda r: str(r.get("at") or ""))
        room = max(0, MAX_TOTAL - len(kept_private))
        kept_group = kept_group[-room:] if room else []
        kept = kept_private + kept_group
        kept.sort(key=lambda r: str(r.get("at") or ""))
        return kept

    def note_wake(self, now: datetime | None = None) -> None:
        now = now or datetime.now()
        self.data["wake_at"] = now.isoformat(timespec="seconds")
        self._save()

    def due(self, now: datetime | None = None, delay_seconds: float | None = None,
            max_age_hours: float | None = None) -> bool:
        now = now or datetime.now()
        rows = list(self.data.get("pending") or [])
        if not rows:
            return False
        if delay_seconds is None:
            if adaptive.bound():
                delay_seconds = adaptive._minutes(adaptive.signals(), kind="seconds")
            else:
                delay_seconds = 90.0
        if max_age_hours is None:
            if adaptive.bound():
                max_age_hours = adaptive._minutes(adaptive.signals(), kind="gap") / 60.0
            else:
                max_age_hours = 18.0
        wake = self.data.get("wake_at")
        if not wake:
            # 进程重启过、没记到"醒来时刻"时，别让积压永远等不到：
            # 用最老那条的时间当起点，过 delay 之后照样补。
            wake = str(rows[0].get("at") or "")
        try:
            woke = datetime.fromisoformat(str(wake))
        except ValueError:
            return False
        if (now - woke).total_seconds() < delay_seconds:
            return False
        cutoff = now - timedelta(hours=max_age_hours)
        fresh = []
        for row in rows:
            try:
                at = datetime.fromisoformat(str(row.get("at")))
            except ValueError:
                continue
            if at >= cutoff:
                fresh.append(row)
        self.data["pending"] = fresh
        self._save()
        return bool(fresh)

    def groups(self) -> list[dict[str, Any]]:
        """按对象归并。私聊排前面，其次按最后一句的时间从新到旧。"""
        grouped: dict[str, dict[str, Any]] = {}
        for row in self.data.get("pending") or []:
            key = str(row.get("key") or "")
            item = grouped.get(key)
            if item is None:
                item = grouped[key] = {
                    "key": key,
                    "kind": row.get("kind"),
                    "user_id": row.get("user_id"),
                    "group_id": row.get("group_id"),
                    "name": row.get("name"),
                    "mentioned": False,
                    "messages": [],
                    "rows": [],
                    "last_at": "",
                }
            item["mentioned"] = bool(item["mentioned"] or row.get("mentioned"))
            item["messages"].append(str(row.get("text") or "")[:200])
            item["rows"].append(row)
            item["last_at"] = str(row.get("at") or item["last_at"])
        items = list(grouped.values())
        items.sort(key=lambda g: str(g.get("last_at") or ""), reverse=True)
        items.sort(key=lambda g: 0 if g.get("kind") != "group" else 1)
        return items

    def clear(self) -> None:
        self.data["pending"] = []
        self.data["last_run_at"] = datetime.now().isoformat(timespec="seconds")
        self._save()

    def status(self) -> dict[str, Any]:
        rows = list(self.data.get("pending") or [])
        return {
            "pending": len(rows),
            "groups": len(self.groups()),
            "private": sum(1 for r in rows if r.get("kind") != "group"),
            "wake_at": self.data.get("wake_at"),
            "last_run_at": self.data.get("last_run_at"),
        }

    def _save(self) -> None:
        self.store.state["catch_up"] = self.data
        try:
            self.store.save_state()
        except Exception as exc:  # noqa: BLE001
            _se.handle("catch_up.py::CatchUp._save::1", exc, level="silent")
