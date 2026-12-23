"""每个好友单独设置：是否进入每日问候、每几天一次、几点、聊什么。"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)


class FriendPlans:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "friend_plans.json"
        self.data = self._load()

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("plans", {})
                return data
        except (OSError, json.JSONDecodeError) as exc:
            _se.handle("friends.py::FriendPlans._load::1", exc, level="log")
        return {"plans": {}}

    def save(self) -> None:
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def all(self) -> dict:
        return self.data.setdefault("plans", {})

    def chat_enabled(self, qq: int) -> bool:
        return bool(self.get(qq).get("chat_enabled", True))

    def get(self, qq: int) -> dict:
        return self.all().setdefault(
            str(qq),
            {
                "enabled": False,
                "chat_enabled": True,
                "every_days": 1,
                "per_day": 1,
                "time": "20:00",
                "note": "",
                "last_sent": "",
                "sent_date": "",
                "sent_today": 0,
                "next_at": "",
                "total": 0,
            },
        )

    def update(self, qq: int, patch: dict) -> dict:
        plan = self.get(qq)
        if "enabled" in patch:
            plan["enabled"] = bool(patch["enabled"])
        if "chat_enabled" in patch:
            plan["chat_enabled"] = bool(patch["chat_enabled"])
        if "every_days" in patch:
            try:
                plan["every_days"] = max(1, min(30, int(patch["every_days"])))
            except (TypeError, ValueError) as exc:
                _se.handle("friends.py::FriendPlans.update::1", exc, level="log")
        if "per_day" in patch:
            try:
                plan["per_day"] = max(1, min(10, int(patch["per_day"])))
            except (TypeError, ValueError) as exc:
                _se.handle("friends.py::FriendPlans.update::2", exc, level="log")
        if "time" in patch:
            value = str(patch["time"] or "").strip()
            if len(value) == 5 and value[2] == ":":
                plan["time"] = value
        if "note" in patch:
            plan["note"] = str(patch["note"] or "")[:200]
        plan["name"] = str(patch.get("name") or plan.get("name") or "")[:40]
        self.save()
        return plan

    def due(self, qq: int, now: datetime) -> bool:
        plan = self.get(qq)
        if not plan.get("enabled"):
            return False
        today = now.date().isoformat()
        if plan.get("sent_date") != today:
            plan["sent_date"] = today
            plan["sent_today"] = 0
            plan["next_at"] = ""
            self.save()
        if int(plan.get("sent_today", 0)) >= int(plan.get("per_day", 1)):
            return False
        next_at = str(plan.get("next_at") or "")
        if next_at:
            try:
                if now < datetime.fromisoformat(next_at):
                    return False
            except ValueError as exc:
                _se.handle("friends.py::FriendPlans.due::1", exc, level="log")
        last = str(plan.get("last_sent") or "")
        if last and int(plan.get("sent_today", 0)) == 0:
            try:
                days = (now.date() - date.fromisoformat(last)).days
                if days < int(plan.get("every_days", 1)):
                    return False
            except ValueError as exc:
                _se.handle("friends.py::FriendPlans.due::2", exc, level="log")
        try:
            hour, minute = [int(x) for x in str(plan.get("time") or "20:00").split(":")]
            if now.hour < hour or (now.hour == hour and now.minute < minute):
                return False
        except (ValueError, TypeError) as exc:
            _se.handle("friends.py::FriendPlans.due::3", exc, level="log")
        return True

    def mark_sent(self, qq: int, now: datetime) -> None:
        plan = self.get(qq)
        today = now.date().isoformat()
        if plan.get("sent_date") != today:
            plan["sent_date"] = today
            plan["sent_today"] = 0
        plan["last_sent"] = today
        plan["sent_today"] = int(plan.get("sent_today", 0)) + 1
        plan["total"] = int(plan.get("total", 0)) + 1
        plan["last_sent_at"] = now.isoformat(timespec="seconds")
        if plan["sent_today"] < int(plan.get("per_day", 1)):
            plan["next_at"] = (now + timedelta(hours=2)).isoformat(timespec="seconds")
        else:
            plan["next_at"] = ""
        self.save()
