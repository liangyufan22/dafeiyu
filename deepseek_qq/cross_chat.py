# -*- coding: utf-8 -*-
"""跨聊天串联：把私聊和群聊里“同一件事的回声”收成一张只读卡。

边界：
- 只读 life_events，不把私聊原文搬进群聊；
- 群聊上下文不注入私聊内容；
- 主人侧只看到“同一话题在哪些聊天里出现过”的摘要，不逐字复述私聊。

它解决的是“每个聊天各聊各的”：
同一件事在私聊提过、群里也提过，她应该知道自己是在同一个生活里，
而不是每进一个聊天就换一个人格。
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# 只收“有明确话题”的回声，避免把“哈哈/在吗”这种噪音串起来。
TOPIC_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("期末/考试", ("期末", "考试", "复习", "备考", "考完", "成绩", "四级")),
    ("权限/沙箱", ("权限", "沙箱", "锁死", "逃逸", "越权")),
    ("老林/小说", ("老林", "小说", "剧情", "结局", "龙族")),
    ("钱/充值", ("充值", "花钱", "钱包", "三百", "氪", "快递", "买东西")),
    ("群活/喊人", ("喊人", "喊你", "喊一声", "捎话", "带话", "群友", "群活")),
    ("日记", ("日记", "便签", "写下来")),
    ("游戏/2048", ("2048", "游戏", "金铲铲", "开一局")),
    ("代码/项目", ("代码", "报错", "编译", "bug", "功能", "项目", "比赛", "ICT")),
    ("作息", ("熬夜", "失眠", "困", "起床", "睡觉", "睡了")),
    ("吃饭", ("吃饭", "外卖", "饿了", "吃什么")),
    ("健身", ("健身", "减肥", "体重", "跑步")),
    ("社团/活动", ("社团", "活动", "报名", "开会")),
    ("家里/父母", ("家里", "爸妈", "父母", "回家")),
    ("天气", ("下雨", "天气", "降温", "毛毛雨")),
    ("心情", ("难过", "开心", "烦", "闷", "气人", "崩溃")),
)

_SCOPE_PRIVATE = re.compile(r"qq\.private:(\d+)")
_SCOPE_GROUP = re.compile(r"qq\.group:(\d+)")


def _now(now: datetime | None = None) -> datetime:
    return now or datetime.now()


def _iso(now: datetime | None = None) -> str:
    return _now(now).isoformat(timespec="seconds")


def _clean(text: Any, limit: int = 120) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    return value[:limit]


def _scope_of(event: dict[str, Any]) -> tuple[str, str]:
    """返回 (scope, kind)。scope 例：private:100010001 / group:900100002。"""
    meta = event.get("meta")
    if not isinstance(meta, dict):
        meta = {}
    try:
        gid = int(meta.get("group_id") or 0)
    except (TypeError, ValueError):
        gid = 0
    if gid:
        return f"group:{gid}", "group"
    try:
        uid = int(meta.get("user_id") or 0)
    except (TypeError, ValueError):
        uid = 0
    if uid:
        return f"private:{uid}", "private"
    source = str(event.get("source") or "")
    match = _SCOPE_GROUP.search(source)
    if match:
        return f"group:{match.group(1)}", "group"
    match = _SCOPE_PRIVATE.search(source)
    if match:
        return f"private:{match.group(1)}", "private"
    return "", ""


def _topic_of(text: str) -> str:
    body = str(text or "")
    for topic, words in TOPIC_RULES:
        if any(word in body for word in words):
            return topic
    return ""


def _scope_label(scope: str) -> str:
    if scope.startswith("private:"):
        return "私聊"
    if scope.startswith("group:"):
        return f"群{scope.split(':', 1)[1]}"
    return scope


def _prompt_labels(scopes: list[Any]) -> str:
    labels = []
    if any(str(scope).startswith("private:") for scope in scopes):
        labels.append("私聊")
    if any(str(scope).startswith("group:") for scope in scopes):
        labels.append("群聊")
    return "、".join(labels)


class CrossChatBoard:
    """跨聊天回声板。

    不调用 LLM；每 10 分钟从事件流重算一次，够轻，也够稳定。
    """

    def __init__(
        self,
        store: Any,
        cfg: Any = None,
        *,
        events: Any = None,
        memory_hub: Any = None,
    ):
        self.store = store
        self.cfg = cfg
        self.events = events
        self.memory_hub = memory_hub
        conf = cfg.get("bot.cross_chat", {}) if cfg is not None else {}
        if not isinstance(conf, dict):
            conf = {}
        self.enabled = bool(conf.get("enabled", True))
        self.hours = max(1, min(72, int(conf.get("hours", 24) or 24)))
        self.max_threads = max(1, min(20, int(conf.get("max_threads", 8) or 8)))
        self.refresh_minutes = max(1, min(120, int(conf.get("refresh_minutes", 10) or 10)))
        data_dir = getattr(store, "dir", None)
        if data_dir is None:
            data_dir = "data"
        self.dir = Path(data_dir) / "cross_chat"
        state = store.state if isinstance(getattr(store, "state", None), dict) else {}
        self.owner_qq = int(state.get("owner_qq") or 0)
        self.data = state.setdefault("cross_chat", {})
        if not isinstance(self.data, dict):
            self.data = {}
            state["cross_chat"] = self.data
        self._last_refresh: datetime | None = None
        self._remembered_sig: tuple[str, ...] = tuple(
            str(x) for x in (self.data.get("threads") or []) if isinstance(x, dict)
        )

    # ------------------------------------------------------------------ 计算
    def refresh(self, now: datetime | None = None, *, force: bool = False) -> dict[str, Any]:
        if not self.enabled or self.events is None:
            return self.snapshot()
        now = _now(now)
        if not force and self._last_refresh is not None:
            if (now - self._last_refresh).total_seconds() < self.refresh_minutes * 60:
                return self.snapshot()
        try:
            rows = self.events.recent(
                limit=200,
                types=("message.in", "message.out", "group.message"),
                since=now - timedelta(hours=self.hours),
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("跨聊天读取事件失败：%s", exc)
            return self.snapshot()

        threads: dict[str, dict[str, Any]] = {}
        people: dict[str, dict[str, Any]] = {}
        for event in reversed(rows or []):
            if not isinstance(event, dict):
                continue
            scope, kind = _scope_of(event)
            if not scope:
                continue
            # 多主人隔离：别人的私聊不进主人的跨聊天板，避免把别人的私事写进主人记忆。
            if kind == "private" and self.owner_qq and scope != f"private:{self.owner_qq}":
                continue
            text = _clean(event.get("text"), 160)
            if len(text) < 2:
                continue
            at = str(event.get("ts") or "")
            actor = str(event.get("actor") or "").strip()
            topic = _topic_of(text)

            if actor:
                person = people.setdefault(
                    actor,
                    {"actor": actor, "scopes": set(), "topics": set(), "count": 0, "last_at": ""},
                )
                person["scopes"].add(scope)
                person["count"] += 1
                person["last_at"] = at or person["last_at"]
                if topic:
                    person["topics"].add(topic)

            if not topic:
                continue
            item = threads.setdefault(
                topic,
                {
                    "topic": topic,
                    "scopes": set(),
                    "by_scope": {},
                    "count": 0,
                    "last_at": "",
                    "samples": [],
                    "actors": set(),
                },
            )
            item["scopes"].add(scope)
            item["by_scope"][scope] = int(item["by_scope"].get(scope, 0)) + 1
            item["count"] += 1
            item["last_at"] = at or item["last_at"]
            if actor:
                item["actors"].add(actor)
            # 每个 scope 只留一条样本；只在主人侧上下文里做“我还记得”的依据，
            # 不注入群聊，也不逐字复述。
            if len(item["samples"]) < 6 and not any(s.get("scope") == scope for s in item["samples"]):
                item["samples"].append({"scope": scope, "kind": kind, "text": text[:100]})

        cross = []
        all_threads = []
        for item in threads.values():
            scopes = sorted(item["scopes"])
            row = {
                "topic": item["topic"],
                "scopes": scopes,
                "scope_labels": [_scope_label(s) for s in scopes],
                "by_scope": {s: int(item["by_scope"].get(s, 0)) for s in scopes},
                "count": int(item["count"]),
                "last_at": item["last_at"],
                "samples": item["samples"],
                "actors": sorted(item["actors"]),
                "cross": len(scopes) >= 2,
            }
            all_threads.append(row)
            if row["cross"]:
                cross.append(row)
        cross.sort(key=lambda x: (x["count"], x["last_at"]), reverse=True)
        all_threads.sort(key=lambda x: (x["count"], x["last_at"]), reverse=True)

        person_rows = []
        for item in people.values():
            scopes = sorted(item["scopes"])
            person_rows.append(
                {
                    "actor": item["actor"],
                    "scopes": scopes,
                    "scope_labels": [_scope_label(s) for s in scopes],
                    "topics": sorted(item["topics"]),
                    "count": int(item["count"]),
                    "last_at": item["last_at"],
                }
            )
        person_rows.sort(key=lambda x: (x["count"], x["last_at"]), reverse=True)

        self.data = {
            "at": _iso(now),
            "hours": self.hours,
            "threads": cross[: self.max_threads],
            "all_threads": all_threads[: self.max_threads],
            "people": person_rows[:12],
            "event_count": len(rows or []),
        }
        try:
            self.store.state["cross_chat"] = self.data
            if hasattr(self.store, "save_state"):
                self.store.save_state()
        except Exception as exc:  # noqa: BLE001
            log.debug("跨聊天状态写入失败：%s", exc)
        self._last_refresh = now
        self._save()

        sig = tuple(str(t.get("topic") or "") for t in self.data["threads"])
        if sig and sig != self._remembered_sig:
            self._remember()
            self._remembered_sig = sig
        return self.snapshot()

    def _save(self) -> None:
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            payload = json.dumps(self.data, ensure_ascii=False, indent=2)
            (self.dir / "latest.json").write_text(payload, encoding="utf-8")
            day = str(self.data.get("at") or "")[:10] or _now().date().isoformat()
            (self.dir / f"{day}.json").write_text(payload, encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            log.debug("跨聊天卡片落盘失败：%s", exc)

    def _remember(self) -> None:
        """把“这件事在多个聊天里都出现过”写进主人侧记忆，供普通私聊召回。

        只写摘要，不写原文；不写 shared，避免群聊召回时看到私聊的影子。
        """
        if self.memory_hub is None:
            return
        try:
            bank = self.memory_hub.owner_scope().bank
        except Exception as exc:  # noqa: BLE001
            log.debug("跨聊天写记忆拿不到 owner scope：%s", exc)
            return
        for thread in self.data.get("threads") or []:
            if not isinstance(thread, dict):
                continue
            topic = str(thread.get("topic") or "").strip()
            labels = _prompt_labels(thread.get("scopes") or [])
            if not topic or not labels:
                continue
            text = f"最近{self.hours}小时，“{topic}”在{labels}里都出现过，是同一件事的不同侧面。"
            try:
                bank.add_fact(
                    text,
                    category="事件",
                    importance=0.58,
                    source="cross_chat",
                    origin="owner",
                )
            except Exception as exc:  # noqa: BLE001
                log.debug("跨聊天写事实失败：%s", exc)

    # ------------------------------------------------------------------ 输出
    def snapshot(self) -> dict[str, Any]:
        data = self.data if isinstance(self.data, dict) else {}
        return {
            "enabled": self.enabled,
            "at": data.get("at") or "",
            "hours": int(data.get("hours") or self.hours),
            "threads": list(data.get("threads") or []),
            "all_threads": list(data.get("all_threads") or []),
            "people": list(data.get("people") or []),
            "event_count": int(data.get("event_count") or 0),
        }

    def render_for_private(self, max_chars: int = 900) -> str:
        data = self.data if isinstance(self.data, dict) else {}
        threads = [t for t in (data.get("threads") or []) if isinstance(t, dict)]
        if not threads:
            return ""
        lines = [f"【跨聊天串联｜最近{int(data.get('hours') or self.hours)}小时】"]
        for thread in threads[:6]:
            topic = str(thread.get("topic") or "").strip()
            labels = _prompt_labels(thread.get("scopes") or [])
            if not topic or not labels:
                continue
            count = int(thread.get("count") or 0)
            last_at = str(thread.get("last_at") or "")
            short = last_at[11:16] if len(last_at) >= 16 else last_at
            lines.append(f"- {topic}：{labels}，{count}次，最近 {short or '—'}")
        if len(lines) <= 1:
            return ""
        lines.append("（同一件事在不同聊天里的回声；只用来保持连续，不逐字复述私聊原话。）")
        text = "\n".join(lines)
        return text[:max_chars]

    def render_for_group(self, group_id: int | str, max_chars: int = 400) -> str:
        """群聊侧只允许“这个群自己内部”的重复话题，不跨私聊。"""
        gid = str(group_id or "")
        if not gid:
            return ""
        scope = f"group:{gid}"
        rows = []
        for thread in self.data.get("all_threads") or []:
            if not isinstance(thread, dict):
                continue
            if thread.get("scopes") == [scope] and int(thread.get("count") or 0) >= 3:
                rows.append(thread)
        if not rows:
            return ""
        lines = ["【这个群最近反复出现的话题】"]
        for thread in rows[:3]:
            lines.append(f"- {thread.get('topic')}（{int(thread.get('count') or 0)}次）")
        return "\n".join(lines)[:max_chars]
