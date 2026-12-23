"""按群管理主动冒泡：是否开、权重、每天上限、最小间隔。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class GroupSocialPlans:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "group_social.json"
        self.data = self._load()

    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("groups", {})
                return raw
        except (OSError, json.JSONDecodeError) as exc:
            _se.handle("group_social.py::GroupSocialPlans._load::1", exc, level="log")
        return {"groups": {}}

    def save(self) -> None:
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def get(self, group_id: int) -> dict:
        return self.data["groups"].setdefault(
            str(group_id),
            {
                "enabled": True,
                "weight": 1.0,
                "max_per_day": 2,
                "min_gap_minutes": 120,
                "note": "",
                "last_sent": "",
                "sent_date": "",
                "sent_today": 0,
            },
        )

    def update(self, group_id: int, patch: dict) -> dict:
        plan = self.get(group_id)
        if "enabled" in patch:
            plan["enabled"] = bool(patch["enabled"])
        if "weight" in patch:
            try:
                plan["weight"] = max(0.1, min(5.0, float(patch["weight"])))
            except (TypeError, ValueError) as exc:
                _se.handle("group_social.py::GroupSocialPlans.update::1", exc, level="log")
        if "max_per_day" in patch:
            try:
                plan["max_per_day"] = max(0, min(20, int(patch["max_per_day"])))
            except (TypeError, ValueError) as exc:
                _se.handle("group_social.py::GroupSocialPlans.update::2", exc, level="log")
        if "min_gap_minutes" in patch:
            try:
                plan["min_gap_minutes"] = max(10, min(1440, int(patch["min_gap_minutes"])))
            except (TypeError, ValueError) as exc:
                _se.handle("group_social.py::GroupSocialPlans.update::3", exc, level="log")
        if "note" in patch:
            plan["note"] = str(patch["note"] or "")[:120]
        plan["group_name"] = str(patch.get("group_name") or plan.get("group_name") or "")[:80]
        self.save()
        return plan

    def due(self, group_id: int, now: datetime) -> bool:
        plan = self.get(group_id)
        if not plan.get("enabled", True):
            return False
        today = now.date().isoformat()
        if plan.get("sent_date") != today:
            plan["sent_date"] = today
            plan["sent_today"] = 0
            self.save()
        if int(plan.get("sent_today", 0)) >= int(plan.get("max_per_day", 2)):
            return False
        last = plan.get("last_sent")
        if last:
            try:
                dt = datetime.fromisoformat(str(last))
                if (now - dt).total_seconds() < int(plan.get("min_gap_minutes", 120)) * 60:
                    return False
            except ValueError as exc:
                _se.handle("group_social.py::GroupSocialPlans.due::1", exc, level="log")
        return True

    def mark_sent(self, group_id: int, now: datetime) -> None:
        plan = self.get(group_id)
        today = now.date().isoformat()
        if plan.get("sent_date") != today:
            plan["sent_date"] = today
            plan["sent_today"] = 0
        plan["sent_today"] = int(plan.get("sent_today", 0)) + 1
        plan["last_sent"] = now.isoformat(timespec="seconds")
        self.save()
