"""Token 异常监控：发现异常自动熔断、记录原因并做保守修复。"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)


class TokenMonitor:
    def __init__(self, cfg, data_dir: Path):
        self.cfg = cfg
        self.path = Path(data_dir) / "token_guard.json"
        self.incident_path = Path(data_dir) / "token_incidents.jsonl"
        self._lock = threading.RLock()
        self._recent: list[dict[str, Any]] = []
        self._notice: dict[str, Any] | None = None
        self.data = self._load()
        self.data.setdefault("open", False)
        self.data.setdefault("opened_at", None)
        self.data.setdefault("until", None)
        self.data.setdefault("reason", "")
        self.data.setdefault("cause", {})
        self.data.setdefault("fixes", [])
        self.data.setdefault("override_until", None)
        self.data.setdefault("paused_purposes", {})
        self.data.setdefault("incidents", [])
        self.data.setdefault("started_at", datetime.now().isoformat(timespec="seconds"))

    def _settings(self) -> dict[str, Any]:
        return self.cfg.get("bot.token_guard", {}) or {}

    def _load(self) -> dict[str, Any]:
        try:
            value = json.loads(self.path.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.debug("Token 监控状态写入失败：%s", exc)

    def _now(self) -> datetime:
        return datetime.now()

    def _expire(self) -> None:
        until = self.data.get("until")
        try:
            if until and self._now() >= datetime.fromisoformat(str(until)):
                self.data["open"] = False
                self.data["reason"] = ""
                self.data["cause"] = {}
                self.data["fixes"] = []
                self.data["until"] = None
                self._save()
            override = self.data.get("override_until")
            if override and self._now() >= datetime.fromisoformat(str(override)):
                self.data["override_until"] = None
                self._save()
        except ValueError as exc:
            _se.handle("token_monitor.py::TokenMonitor._expire::1", exc, level="log")

    def allow(self, purpose: str) -> tuple[bool, str]:
        if not self._settings().get("enabled", True):
            return True, ""
        with self._lock:
            self._expire()
            if self.data.get("override_until") and self._now() < datetime.fromisoformat(str(self.data["override_until"])):
                return True, ""
            if self.data.get("open"):
                return False, str(self.data.get("reason") or "Token 监控熔断中")
            paused = self.data.get("paused_purposes") or {}
            until = paused.get(purpose)
            if until:
                try:
                    if self._now() < datetime.fromisoformat(str(until)):
                        return False, f"该用途被临时暂停：{purpose}"
                    paused.pop(purpose, None)
                    self._save()
                except ValueError:
                    paused.pop(purpose, None)
            return True, ""

    def record(self, record: dict[str, Any], prompt_chars: int = 0) -> None:
        if not self._settings().get("enabled", True):
            return
        with self._lock:
            self._expire()
            now = self._now()
            item = dict(record)
            item["prompt_chars"] = int(prompt_chars or 0)
            self._recent.append(item)
            window = float(self._settings().get("window_minutes", 10))
            cutoff = now - timedelta(minutes=window)
            self._recent = [
                row for row in self._recent
                if self._parse_at(row.get("at")) and self._parse_at(row.get("at")) >= cutoff
            ]
            if self.data.get("open"):
                return
            override = self.data.get("override_until")
            if override:
                try:
                    if self._now() < datetime.fromisoformat(str(override)):
                        return
                except ValueError as exc:
                    _se.handle("token_monitor.py::TokenMonitor.record::1", exc, level="log")
            cause = self._diagnose(item, now)
            if cause:
                self._open(cause)

    def _parse_at(self, value: Any) -> datetime | None:
        try:
            return datetime.fromisoformat(str(value))
        except (TypeError, ValueError):
            return None

    def _diagnose(self, latest: dict[str, Any], now: datetime) -> dict[str, Any] | None:
        settings = self._settings()
        window = self._recent
        total_window = sum(int(row.get("total") or 0) for row in window)
        calls = len(window)
        purpose_counts: dict[str, int] = {}
        for row in window:
            name = str(row.get("purpose") or "chat")
            purpose_counts[name] = purpose_counts.get(name, 0) + 1
        top_purpose = max(purpose_counts, key=purpose_counts.get) if purpose_counts else ""
        top_count = purpose_counts.get(top_purpose, 0)
        max_call = max((int(row.get("total") or 0) for row in window), default=0)
        max_prompt = max((int(row.get("prompt_chars") or 0) for row in window), default=0)
        daily = self._daily_total()
        budget = int((self.cfg.get("bot.token_budget", {}) or {}).get("daily_total", 0) or 0)
        hard = budget * float(settings.get("daily_hard_multiplier", 6)) if budget else 0
        triggers: list[str] = []
        if max_call > int(settings.get("max_total_per_call", 30000)):
            triggers.append(f"单次调用 {max_call} tokens")
        if total_window > int(settings.get("max_tokens_per_window", 250000)):
            triggers.append(f"{int(float(settings.get('window_minutes', 10)))} 分钟 {total_window} tokens")
        if calls and total_window / max(1, int(float(settings.get("window_minutes", 10)))) > int(settings.get("max_tokens_per_minute", 30000)):
            triggers.append("每分钟消耗过高")
        if calls > int(settings.get("max_calls_per_window", 120)):
            triggers.append(f"{int(float(settings.get('window_minutes', 10)))} 分钟调用 {calls} 次")
        if top_count > int(settings.get("max_same_purpose_per_window", 100)):
            triggers.append(f"{top_purpose} 重复调用 {top_count} 次")
        if max_prompt > int(settings.get("max_prompt_chars", 40000)):
            triggers.append(f"提示词达到 {max_prompt} 字符")
        if hard and daily > hard:
            triggers.append(f"日消耗 {daily} 超过硬阈值 {int(hard)}")
        if not triggers:
            return None
        return {
            "at": now.isoformat(timespec="seconds"),
            "triggers": triggers,
            "window_total": total_window,
            "window_calls": calls,
            "max_call": max_call,
            "max_prompt_chars": max_prompt,
            "top_purpose": top_purpose,
            "top_count": top_count,
            "daily_total": daily,
            "budget": budget,
            "latest": {k: latest.get(k) for k in ("at", "purpose", "prompt", "completion", "total", "model")},
        }

    def _daily_total(self) -> int:
        return int(sum(item["tokens"] for item in self._daily_breakdown().values()))

    # purpose → 系统归属
    SYSTEM_MAP = {
        "chat": "大脑/对话",
        "proxy_open": "大脑/对话",
        "intent": "大脑/对话",
        "casual_reply": "大脑/对话",
        "task": "大脑/对话",
        "reflect": "记忆系统",
        "person_learn": "记忆系统",
        "people_memory": "记忆系统",
        "proactive": "主动消息",
        "followup": "主动消息",
        "comfort": "安慰模式",
        "friend_daily": "好友日常",
        "reading": "阅读学习",
        "learning": "学习系统",
        "group_social": "群聊社交",
        "self_extension": "自我扩展",
        "self_edit": "自我扩展",
        "web": "联网搜索",
        "chat_web": "联网搜索",
        "vision": "视觉理解",
        "sticker_judge": "表情判断",
        "voice": "语音处理",
    }

    def _daily_breakdown(self) -> dict[str, dict]:
        """按系统分组统计今日用量。"""
        path = Path(self.cfg.data_dir) / "usage.jsonl"
        today = self._now().date().isoformat()
        groups: dict[str, dict] = {}
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not str(row.get("at") or "").startswith(today):
                    continue
                purpose = str(row.get("purpose") or "chat")
                system = self.SYSTEM_MAP.get(purpose, "其他")
                item = groups.setdefault(system, {"tokens": 0, "calls": 0, "prompt": 0, "completion": 0})
                item["tokens"] += int(row.get("total") or 0)
                item["calls"] += 1
                item["prompt"] += int(row.get("prompt") or 0)
                item["completion"] += int(row.get("completion") or 0)
        except OSError as exc:
            _se.handle("token_monitor.py::TokenMonitor._daily_breakdown::1", exc, level="log")
        return groups

    def _open(self, cause: dict[str, Any]) -> None:
        settings = self._settings()
        minutes = float(settings.get("cooldown_minutes", 10))
        now = self._now()
        self.data["open"] = True
        self.data["opened_at"] = now.isoformat(timespec="seconds")
        self.data["until"] = (now + timedelta(minutes=minutes)).isoformat(timespec="seconds")
        self.data["reason"] = "；".join(cause.get("triggers") or [])[:300]
        self.data["cause"] = cause
        fixes: list[str] = []
        # 保守修复：临时缩小提示词；暂停异常用途
        if cause.get("max_prompt_chars", 0) > int(settings.get("max_prompt_chars", 40000)):
            fixes.append("已临时降低提示词长度上限")
        top = str(cause.get("top_purpose") or "")
        if top and cause.get("top_count", 0) > int(settings.get("max_same_purpose_per_window", 100)):
            self.data.setdefault("paused_purposes", {})[top] = (now + timedelta(minutes=minutes)).isoformat(timespec="seconds")
            fixes.append(f"已暂停用途 {top}")
        self.data["fixes"] = fixes
        incident = dict(cause)
        incident["fixes"] = fixes
        incident["until"] = self.data["until"]
        self.data.setdefault("incidents", []).append(incident)
        self.data["incidents"] = self.data["incidents"][-20:]
        self._notice = incident
        self._save()
        try:
            with self.incident_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(incident, ensure_ascii=False) + "\n")
        except OSError as exc:
            _se.handle("token_monitor.py::TokenMonitor._open::1", exc, level="log")
        log.warning("Token 监控熔断：%s", self.data["reason"])

    def apply_runtime_fixes(self, llm: Any) -> None:
        if not self.data.get("open"):
            return
        cause = self.data.get("cause") or {}
        if cause.get("max_prompt_chars", 0) > int(self._settings().get("max_prompt_chars", 40000)):
            old = getattr(llm, "max_prompt_chars", 0)
            if old > 12000:
                llm.max_prompt_chars = 12000

    def consume_notice(self) -> dict[str, Any] | None:
        with self._lock:
            item, self._notice = self._notice, None
            return item

    def allow_for(self, minutes: float = 0, until_today: bool = False) -> None:
        with self._lock:
            now = self._now()
            if until_today:
                until = now.replace(hour=23, minute=59, second=59, microsecond=0)
            else:
                until = now + timedelta(minutes=max(1, minutes))
            self.data["open"] = False
            self.data["until"] = None
            self.data["reason"] = ""
            self.data["cause"] = {}
            self.data["fixes"] = []
            self.data["override_until"] = until.isoformat(timespec="seconds")
            self._save()
            self._notice = None

    def manual_trip(self, reason: str = "主人手动熔断") -> None:
        with self._lock:
            self._open({
                "at": self._now().isoformat(timespec="seconds"),
                "triggers": [reason],
                "window_total": 0,
                "window_calls": 0,
                "max_call": 0,
                "max_prompt_chars": 0,
                "top_purpose": "",
                "top_count": 0,
                "daily_total": self._daily_total(),
                "budget": int((self.cfg.get("bot.token_budget", {}) or {}).get("daily_total", 0) or 0),
                "latest": {},
            })

    def reset(self) -> None:
        with self._lock:
            self.data["open"] = False
            self.data["until"] = None
            self.data["reason"] = ""
            self.data["cause"] = {}
            self.data["fixes"] = []
            self.data["paused_purposes"] = {}
            self.data["override_until"] = None
            self._save()

    def status(self) -> dict[str, Any]:
        with self._lock:
            self._expire()
            budget = int((self.cfg.get("bot.token_budget", {}) or {}).get("daily_total", 0) or 0)
            breakdown = self._daily_breakdown()
            daily = sum(item["tokens"] for item in breakdown.values())
            hard = int(budget * float(self._settings().get("daily_hard_multiplier", 4))) if budget else 0
            return {
                "ok": True,
                "enabled": bool(self._settings().get("enabled", True)),
                "open": bool(self.data.get("open")),
                "reason": self.data.get("reason") or "",
                "until": self.data.get("until"),
                "cause": self.data.get("cause") or {},
                "fixes": self.data.get("fixes") or [],
                "incidents": list(self.data.get("incidents") or [])[-5:],
                "window_tokens": sum(int(row.get("total") or 0) for row in self._recent),
                "window_calls": len(self._recent),
                "daily_total": daily,
                "system_breakdown": breakdown,
                "hard_threshold": hard,
                "will_trip": bool(hard and daily > hard and not self.data.get("override_until")),
                "override_until": self.data.get("override_until"),
            }
