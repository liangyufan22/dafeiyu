# -*- coding: utf-8 -*-
"""群友小档案的"主动关心"：谁好久没来，就在群里念他一句。

数据全在 `people.people`（`data/memory/people.json`）里，已经记了：
每个人的 `message_count`、`names`、各群 `groups[gid] = {name, count, last_seen}`。

这里只做三件事：
1. `candidates()` 挑出"熟、但确实好久没在这个群说话"的人；
2. `PeopleCare` 管额度（一天最多几次、两次之间隔多久、同一个人多久内不重复念）；
3. `run()` 把话说出去并记账（账本 `data/people_care.json`）。

刻意不做的事：不猜人家为什么没来、不追问隐私、不去私聊轰炸 —— 只在群里轻轻问一句。
"""
from __future__ import annotations

import inspect
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "absent_days": 14,
    "per_day": 1,
    "gap_hours": 20.0,
    "min_seen": 3,
    "same_person_days": 30,
}

LINES = (
    "{name} 好久没见你说话了，最近忙啥呢",
    "诶 {name} 好像有阵子没冒泡了，还好吗",
    "{name} 你是不是把我忘了…好久没听见你说话了",
    "群里安静好几天了，{name} 是不是很忙啊",
    "{name} 在不在呀，好久没看你聊天了",
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

_MAX_NAME = 12


def _now(now: datetime | None = None) -> datetime:
    return now or datetime.now()


def _parse(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except (TypeError, ValueError) as exc:
        _se.handle("people_care.py::_parse::1", exc, level="log")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    return None


def _ago_days(value: Any, now: datetime) -> float:
    """这条记录是多久以前的（天）。认不出时间就当很久很久。"""
    at = _parse(value)
    if at is None:
        return 9999.0
    return max(0.0, (now - at).total_seconds() / 86400.0)


def _clean_name(name: Any) -> str:
    text = re.sub(r"\s+", " ", str(name or "")).strip()
    text = text.strip("@")
    if not text or text.isdigit():
        return ""
    return text[:_MAX_NAME]


def _people_dict(people: Any) -> dict[str, Any]:
    data = getattr(people, "people", None)
    if isinstance(data, dict):
        return data
    if isinstance(people, dict):
        return people
    return {}


def candidates(
    people: Any,
    *,
    days: float = 14,
    min_seen: int = 3,
    now: datetime | None = None,
    skip: tuple[int, ...] | list[int] = (),
    limit: int = 5,
) -> list[dict[str, Any]]:
    """挑"熟但好久没来"的人。每人只取他最活跃的那个群。"""
    now = _now(now)
    skip_set = {int(x) for x in (skip or ())}
    out: list[dict[str, Any]] = []
    for key, profile in _people_dict(people).items():
        if not isinstance(profile, dict) or profile.get("is_owner"):
            continue
        try:
            qq = int(profile.get("qq") or key)
        except (TypeError, ValueError):
            continue
        if not qq or qq in skip_set:
            continue
        if int(profile.get("message_count", 0) or 0) < int(min_seen):
            continue
        groups = profile.get("groups") or {}
        if not isinstance(groups, dict) or not groups:
            continue
        best_gid = ""
        best = None
        for gid, group in groups.items():
            if not isinstance(group, dict):
                continue
            if best is None or int(group.get("count", 0) or 0) > int(best.get("count", 0) or 0):
                best, best_gid = group, str(gid)
        if best is None or not best_gid.isdigit():
            continue
        quiet = _ago_days(best.get("last_seen"), now)
        if quiet < float(days):
            continue
        names = [n for n in (_clean_name(x) for x in (profile.get("names") or [])) if n]
        name = _clean_name(best.get("name")) or (names[-1] if names else "")
        if not name:
            continue
        out.append(
            {
                "qq": qq,
                "name": name,
                "group_id": int(best_gid),
                "group_name": _clean_name(best.get("name")) or "",
                "quiet_days": int(quiet),
                "message_count": int(profile.get("message_count", 0) or 0),
                "relation": str(profile.get("relation") or ""),
                "impression": str(profile.get("impression") or ""),
            }
        )
    out.sort(key=lambda item: (-item["quiet_days"], -item["message_count"]))
    return out[: max(0, int(limit))]


def _supports_at(send: Callable[..., Any]) -> bool:
    """回调能不能收第三个参数（目标 QQ）。收不了就按老样子发纯文本。"""
    try:
        params = inspect.signature(send).parameters
    except (TypeError, ValueError):
        return False
    return len(params) >= 3 or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


class PeopleCare:
    """额度与记账。`send` 由调用方给（tick 里是 `onebot.send_group`）。"""

    def __init__(self, people: Any, cfg: Any, data_dir: Path | str):
        self.people = people
        self._cfg = cfg
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "people_care.json"
        self.state: dict[str, Any] = {"day": "", "count": 0, "last_at": "", "sent": {}}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.state.update(data)
        except (OSError, json.JSONDecodeError) as exc:
            _se.handle("people_care.py::PeopleCare.__init__::1", exc, level="log")
        if not isinstance(self.state.get("sent"), dict):
            self.state["sent"] = {}

    # ---------- 配置 ----------
    def conf(self) -> dict[str, Any]:
        raw = self._cfg
        if callable(raw):
            try:
                raw = raw()
            except Exception:  # noqa: BLE001
                raw = {}
        merged = dict(DEFAULTS)
        if isinstance(raw, dict):
            merged.update({k: v for k, v in raw.items() if k in DEFAULTS})
        return merged

    def enabled(self) -> bool:
        return bool(self.conf().get("enabled"))

    # ---------- 账本 ----------
    def _save(self) -> None:
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(self.path)
        except OSError as exc:
            _se.handle("people_care.py::PeopleCare._save::1", exc, level="log")

    def _roll(self, now: datetime) -> None:
        day = now.strftime("%Y-%m-%d")
        if str(self.state.get("day") or "") != day:
            self.state["day"] = day
            self.state["count"] = 0

    def rooms(self, now: datetime | None = None) -> tuple[bool, str]:
        """现在能不能去念人。返回 (可以吗, 不能的原因)。"""
        now = _now(now)
        conf = self.conf()
        if not conf.get("enabled"):
            return False, "关心群友是关着的"
        self._roll(now)
        per_day = int(conf.get("per_day", 1) or 0)
        if per_day <= 0:
            return False, "今天不喊人"
        if int(self.state.get("count", 0) or 0) >= per_day:
            return False, "今天已经喊过了"
        gap = float(conf.get("gap_hours", 20.0) or 0.0)
        last = _parse(self.state.get("last_at"))
        if gap > 0 and last is not None:
            if (now - last).total_seconds() < gap * 3600:
                return False, "上次喊得太近了"
        return True, ""

    def recent_qqs(self, now: datetime | None = None) -> list[int]:
        now = _now(now)
        keep = float(self.conf().get("same_person_days", 30) or 0)
        out = []
        for qq, at in (self.state.get("sent") or {}).items():
            if keep <= 0 or _ago_days(at, now) < keep:
                try:
                    out.append(int(qq))
                except (TypeError, ValueError):
                    continue
        return out

    # ---------- 挑人与说话 ----------
    def pick(self, now: datetime | None = None) -> dict[str, Any] | None:
        now = _now(now)
        conf = self.conf()
        items = candidates(
            self.people,
            days=float(conf.get("absent_days", 14) or 14),
            min_seen=int(conf.get("min_seen", 3) or 0),
            now=now,
            skip=self.recent_qqs(now),
            limit=5,
        )
        return items[0] if items else None

    def line(self, cand: dict[str, Any], now: datetime | None = None, *,
             mention: bool = False) -> str:
        """挑一句关心的话。

        mention=True 时把 {name} 抹掉：QQ 的 @ 消息段本身就会显示对方昵称，
        留着名字会变成「@张三 张三 你是不是把我忘了…」。
        """
        now = _now(now)
        name = _clean_name(cand.get("name")) or "你"
        idx = abs(hash((int(cand.get("qq", 0) or 0), now.strftime("%Y-%m-%d")))) % len(LINES)
        if mention:
            return re.sub(r"\{name\}\s*", "", LINES[idx]).strip()
        return LINES[idx].format(name=name)

    def run(
        self,
        send: Callable[[int, str], Any],
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now = _now(now)
        ok, why = self.rooms(now)
        if not ok:
            return {"ok": False, "skipped": why}
        cand = self.pick(now)
        if cand is None:
            return {"ok": False, "skipped": "没有好久没来的人"}
        text = self.line(cand, now)          # 带名字，给账本/控制台看
        sent_text = text
        extra: tuple[int, ...] = ()
        if _supports_at(send):
            sent_text = self.line(cand, now, mention=True)  # @ 自己会显示名字
            extra = (int(cand["qq"]),)
        try:
            sent = send(cand["group_id"], sent_text, *extra)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"没发出去：{exc}"[:120], "qq": cand["qq"]}
        if sent is False:
            return {"ok": False, "error": "没发出去", "qq": cand["qq"]}
        self._roll(now)
        self.state["count"] = int(self.state.get("count", 0) or 0) + 1
        self.state["last_at"] = now.isoformat(timespec="seconds")
        self.state["sent"][str(cand["qq"])] = now.isoformat(timespec="seconds")
        if len(self.state["sent"]) > 200:
            keep = sorted(
                self.state["sent"].items(), key=lambda kv: _ago_days(kv[1], now)
            )[:200]
            self.state["sent"] = dict(keep)
        self._save()
        return {
            "ok": True,
            "qq": cand["qq"],
            "name": cand["name"],
            "group_id": cand["group_id"],
            "quiet_days": cand["quiet_days"],
            "text": text,
            "sent_text": sent_text,
            "mentioned": bool(extra),
        }

    # ---------- 给控制台看 ----------
    def stats(self, now: datetime | None = None) -> dict[str, Any]:
        now = _now(now)
        conf = self.conf()
        items = candidates(
            self.people,
            days=float(conf.get("absent_days", 14) or 14),
            min_seen=int(conf.get("min_seen", 3) or 0),
            now=now,
            limit=10,
        )
        return {
            "enabled": bool(conf.get("enabled")),
            "absent_days": conf.get("absent_days"),
            "per_day": conf.get("per_day"),
            "count_today": int(self.state.get("count", 0) or 0)
            if str(self.state.get("day") or "") == now.strftime("%Y-%m-%d")
            else 0,
            "last_at": self.state.get("last_at") or "",
            "waiting": items,
        }