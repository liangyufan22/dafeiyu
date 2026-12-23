# -*- coding: utf-8 -*-
"""L4 意图板 v5：把“她可能想做的事”收成一张板，一次只选一个。

v5 的根修（2026-12-09）：

- 补上 `contact`：社交意图不再被归一成 `curiosity`，不会被“搜索”冒充完成；
- 每条意图带 `channel / target_uid / target_group`，私聊和群聊的目标分开；
- `sent` 不再直接 `done`：发出去只是 `waiting`，等对方回了才 `done`；
- `search/researched/learned` 是 `progress`，不是完成；查完没结果就退避再试；
- `claim()` 让 Mind / proactive / 群活只能有一个执行者，避免同一件事双发；
- `mark_replied()` 在主人回话时把等待中的社交意图翻篇；
- 旧 `SelfAgency.open_loops` 一次性迁入，迁完不再维护第二本账。

意图不是“待办清单”，而是“此刻值得推进的一件事”。没有下一步的，不算意图。
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timedelta
from typing import Any, Iterable

log = logging.getLogger(__name__)

KINDS = {
    "open_loop", "promise", "project", "curiosity", "care", "contact",
    "expression", "rest", "learn", "life",
}
ACTIVE_STATUS = {"proposed", "active", "waiting"}
FINAL_STATUS = {"done", "dropped", "expired"}
MAX_ITEMS = 50
MAX_ACTIVE = 16
RETRY_MINUTES = 90
PROGRESS_MINUTES = 60
MAX_ATTEMPTS = 3

_SOCIAL_KINDS = {"contact", "care", "open_loop", "promise", "expression"}


def _norm(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?~～…:：;；\"'“”‘’（）()\[\]【】]+", "", str(text or ""))


def _bigrams(text: str) -> set[str]:
    body = _norm(text)
    return {body[i:i + 2] for i in range(max(0, len(body) - 1))} or ({body} if body else set())


def _similar(a: str, b: str) -> float:
    ga, gb = _bigrams(a), _bigrams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def _id(prefix: str, text: str, source: str = "") -> str:
    raw = f"{prefix}|{text}|{source}".encode("utf-8")
    return f"int_{hashlib.sha1(raw).hexdigest()[:12]}"


def _parse(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def _num(value: Any, default: float = 0.5) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


def _next_action_for_loop(text: str, reason: str = "") -> str:
    """按挂念的性质给下一步；不要所有事都“问一句”。"""
    body = f"{text} {reason}"
    if any(w in body for w in ("备考", "考试", "复习", "作业", "上课", "项目", "论文", "代码")):
        return "先弄清时间/进度，能做一小步就做一小步；别只丢一句“加油”"
    if any(w in body for w in ("难受", "累", "烦", "委屈", "焦虑", "失眠", "哭", "生气", "害怕")):
        return "先接住情绪，不急着解决；对方不想说就陪着，别追问"
    if any(w in body for w in ("群里", "喊人", "捎话", "带话", "喊一声")):
        return "把话捎到/确认对方看到；没回应就当作带到了，别反复追"
    if any(w in body for w in ("明天", "后天", "面试", "开会", "回家", "出发", "见面")):
        return "等事情落地后再问一句结果，别提前催、别追问细节"
    return "找合适时机接一句，别追问；对方不想说就翻篇"


def _next_action_for_goal(kind: str, text: str) -> str:
    kind = str(kind or "").lower()
    body = str(text or "")
    if kind in ("open_loop", "promise"):
        return _next_action_for_loop(body)
    if kind in ("care",):
        return "找个合适时机关心一句，别把关心变成查岗"
    if kind in ("contact", "promise") or any(w in body for w in ("群里", "捎话", "带话", "喊人")):
        return "把话捎到/确认对方看到；没回应就当作带到了，别反复追"
    if kind in ("learn", "study", "project") or any(w in body for w in ("学", "查", "做", "写", "整理", "项目")):
        return "先查/学/做一小步，把结果记下来；别只停在“我想做”"
    if kind in ("expression",):
        return "写下来或者说出来，别只在心里想"
    if kind in ("curiosity",):
        return "先找一个能查/能问的入口，查不到就承认查不到"
    return "先想清楚下一步具体做什么；能一步做完就做，不能就拆小"


_TOPIC_RULES = (
    ("权限坑", ("权限", "沙箱", "锁死", "逃逸")),
    ("小说", ("老林", "小说", "结局", "剧情", "角色")),
    ("期末", ("期末", "备考", "考试", "复习", "四级", "ICT")),
    ("群活", ("群里", "喊人", "捎话", "群友")),
    ("日记", ("日记", "便签")),
    ("飞机事件", ("飞机", "七十四", "反转")),
    ("视频", ("视频", "谜团", "两分钟", "看完", "B站", "b站", "up主")),
    ("自我升级", ("给自己加", "练一练", "判断的能力", "别被热度", "信息碎片")),
    ("游戏", ("2048", "游戏", "金铲铲")),
    # v9：这些不是“不同的事”，是她用不同说法念叨同一件小事。
    # 不并的话，意图板会堆出四条“趴一会儿”、三条“记忆整理”，
    # 每次只能做一条，看起来就像一直在原地打转。
    ("休息", ("趴一会", "趴一会儿", "趴十分钟", "闭个眼", "攒回来", "歇一会", "睡一会")),
    ("洗牌", ("完美洗牌", "置换阶", "8张牌", "洗牌")),
    ("记忆整理", ("记忆整理", "记忆那边", "整理记忆")),
    ("磁盘空间", ("C盘", "腾点地方", "磁盘")),
)


def _topic(text: str) -> str:
    body = str(text or "")
    for name, words in _TOPIC_RULES:
        if any(word in body for word in words):
            return name
    return ""


class LifeAgency:
    """意图板：一次只选一个，行动后写结果，最多追三次。"""

    def __init__(self, store: Any, enabled: bool = True):
        self.store = store
        self.enabled = bool(enabled)
        self.data = store.state.setdefault("life", {})
        if not isinstance(self.data, dict):
            self.data = {}
            store.state["life"] = self.data
        self.board = self.data.setdefault("agency", {})
        if not isinstance(self.board, dict):
            self.board = {}
            self.data["agency"] = self.board
        self.board.setdefault("items", [])
        self.board.setdefault("last_selected", "")
        self.board.setdefault("updated_at", "")
        self._migrate_legacy()
        self._repair_kinds()
        self._prune(datetime.now())
        self._collapse_topics()
        self._enforce_settled()
        self._release_stale_claims()

    # ------------------------------------------------------------------ 基础
    def items(self) -> list[dict[str, Any]]:
        return [x for x in (self.board.get("items") or []) if isinstance(x, dict)]

    def _migrate_legacy(self) -> None:
        """旧 SelfAgency 只在第一次迁入；迁完清空，避免两本账继续分叉。"""
        legacy_root = self.store.state.get("self_agency")
        if not isinstance(legacy_root, dict):
            return
        loops = [x for x in (legacy_root.get("open_loops") or []) if isinstance(x, dict)]
        if not loops:
            return
        moved = 0
        for loop in loops:
            text = str(loop.get("text") or "").strip()
            if not text:
                continue
            if any(str(x.get("title")) == text for x in self.items()):
                continue
            created = _parse(loop.get("created")) or datetime.now()
            due = _parse(loop.get("due")) or created
            kind = "open_loop"
            if any(w in text for w in ("明天", "后天", "面试", "考试", "上课", "回家")):
                kind = "care"
            self.add(
                kind, text,
                why=str(loop.get("reason") or "旧挂念迁入"),
                source_event=f"legacy_loop:{loop.get('id') or ''}",
                evidence=[f"legacy_loop:{loop.get('id') or ''}"],
                next_action=_next_action_for_loop(text, str(loop.get("reason") or "")),
                success_criteria="对方有下文，或明确表示不想说/已经解决",
                due_at=due, expires_at=created + timedelta(hours=36),
                priority=loop.get("priority") or 0.65,
                uid=int(loop.get("uid") or 0),
                source_loop_id=str(loop.get("id") or ""),
                max_attempts=max(MAX_ATTEMPTS, int(loop.get("max_attempts") or 0)),
            )
            moved += 1
        if moved:
            legacy_root["open_loops"] = []
            legacy_root["migrated_to_life_at"] = datetime.now().isoformat(timespec="seconds")
            try:
                self.store.save_state()
            except Exception:  # noqa: BLE001
                pass

    def _repair_kinds(self) -> None:
        """v5 旧账修复：v3 把“群里喊人/捎话”存成了 curiosity，会被搜索冒充完成。"""
        owner = int(self.store.state.get("owner_qq") or 0)
        changed = False
        for item in self.items():
            # v5.1 旧账修复：旧 after_outcome 没有动作↔意图白名单，发一条空间说说
            # 曾把“期末”这种社交意图误标成 done。只撤销这种跨话题的“说说/空间”误归因。
            if (
                str(item.get("status") or "") == "done"
                and str(item.get("kind") or "") in _SOCIAL_KINDS
                and any(w in str(item.get("last_result") or "") for w in ("空间", "说说", "动态", "视频", "飞机"))
                and _topic(str(item.get("title") or "")) != _topic(str(item.get("last_result") or ""))
            ):
                item["status"] = "dropped"
                item["last_result"] = "dropped: 旧代码把发空间/说说误算成这件事完成，已撤销"
                item["settled_at"] = datetime.now().isoformat(timespec="seconds")
                item["updated_at"] = datetime.now().isoformat(timespec="seconds")
                changed = True
                continue
            # 旧 v3 条目没有 settled_at/updated_at；先补一个“现在”，
            # 否则冷却时间永远算不出来，放下的事会立刻复活。
            if (
                str(item.get("status") or "") in FINAL_STATUS
                and not str(item.get("last_result") or "").startswith("merged:")
                and not item.get("settled_at")
            ):
                item["settled_at"] = datetime.now().isoformat(timespec="seconds")
                changed = True
            if str(item.get("status") or "") not in ACTIVE_STATUS:
                continue
            title = str(item.get("title") or "")
            kind = str(item.get("kind") or "")
            topic = _topic(title)
            social_hint = any(
                word in title
                for word in ("群里", "喊人", "喊一声", "捎话", "带话", "群友", "转告", "告诉他", "跟他说")
            )
            if kind == "curiosity" and topic == "休息":
                # v9 旧账：把“趴一会儿”从 curiosity 改成 rest，避免被搜索动作冒领。
                item["kind"] = "rest"
                item["channel"] = "self"
                item["next_action"] = "真的歇一会儿：闭眼、手离鼠标，不再找资料"
                changed = True
                continue
            if kind == "curiosity" and (topic == "群活" or social_hint):
                item["kind"] = "contact"
                item["channel"] = "private"
                item["target_uid"] = owner
                item["priority"] = max(float(item.get("priority") or 0), 0.88)
                item["next_action"] = item.get("next_action") or (
                    "把话捎到/确认对方看到；没回应就当作带到了，别反复追"
                )
                changed = True
            elif kind in _SOCIAL_KINDS and not int(item.get("target_uid") or 0):
                item["target_uid"] = owner
                item["channel"] = item.get("channel") or "private"
                changed = True
        if changed:
            self._save()

    def _enforce_settled(self) -> None:
        """已经放下过的话题，别在同一冷却期里又被 Mind 灌成一条新 active。"""
        changed = False
        now = datetime.now()
        for item in self.items():
            if str(item.get("status") or "") not in ACTIVE_STATUS:
                continue
            kind = str(item.get("kind") or "")
            if kind in _SOCIAL_KINDS:
                # 旧 SelfAgency / Mind 自己生成的目标可能把已放下的社交意图重新激活；
                # 真实聊天（observe:/qq:）不拦，旧账和模型臆想按 6 小时冷却压回去。
                source = str(item.get("source_event") or "")
                settled = _parse(item.get("settled_at"))
                if (
                    source.startswith(("mind:", "mind_goal:", "self_agency:"))
                    and settled
                    and (now - settled).total_seconds() < 6 * 3600
                ):
                    item["status"] = "dropped"
                    item["last_result"] = "cooldown: 旧账/模型念头不能把刚放下的社交意图拉回来"
                    item["updated_at"] = now.isoformat(timespec="seconds")
                    changed = True
                continue
            topic = _topic(str(item.get("title") or ""))
            if topic and self._recently_settled(topic):
                item["status"] = "dropped"
                item["last_result"] = f"cooldown: 刚放下过“{topic}”，先不重新上板"
                item["settled_at"] = now.isoformat(timespec="seconds")
                item["updated_at"] = now.isoformat(timespec="seconds")
                changed = True
        if changed:
            self._save()

    def _collapse_topics(self) -> None:
        """同一话题只留优先级最高的一条；旧的多条“权限坑”合并掉。"""
        keep: dict[str, dict[str, Any]] = {}
        changed = False
        for item in self.items():
            if str(item.get("status") or "active") not in ACTIVE_STATUS:
                continue
            title = str(item.get("title") or "")
            if any(w in title for w in ("权限", "沙箱", "锁死", "逃逸", "外发闸", "外发", "闸门", "拦截", "发不出去")):
                item["status"] = "dropped"
                item["last_result"] = "dropped: 自我工程问题，不再当作社交挂念"
                item["settled_at"] = datetime.now().isoformat(timespec="seconds")
                item["updated_at"] = datetime.now().isoformat(timespec="seconds")
                if str(self.board.get("last_selected") or "") == str(item.get("id") or ""):
                    self.board["last_selected"] = ""
                changed = True
                continue
            topic = _topic(title)
            if not topic:
                continue
            current = keep.get(topic)
            if current is None:
                keep[topic] = item
                continue
            winner, loser = (
                (item, current)
                if float(item.get("priority") or 0) > float(current.get("priority") or 0)
                else (current, item)
            )
            keep[topic] = winner
            loser["status"] = "dropped"
            loser["last_result"] = f"merged: 同一话题“{topic}”只保留一条，合并到 {winner.get('title')}"
            loser["updated_at"] = datetime.now().isoformat(timespec="seconds")
            if str(self.board.get("last_selected") or "") == str(loser.get("id") or ""):
                self.board["last_selected"] = ""
            changed = True
        if changed:
            self._trim()
            self._save()

    def _recently_settled(self, topic: str, *, hours: float = 6.0) -> bool:
        """同一话题刚被放下/完成，短时间内别再复活。

        v5.1：从 2 小时调回 6 小时；如果同一话题已经试过两次以上，
        冷却拉到 12 小时，避免“越想越放不下 → 刚放下又被 Mind 重新灌回来”。
        """
        if not topic:
            return False
        now = datetime.now()
        cooled = float(hours)
        for item in self.items():
            if _topic(str(item.get("title") or "")) != topic:
                continue
            if str(item.get("status") or "") not in FINAL_STATUS:
                continue
            if str(item.get("last_result") or "").startswith("merged:"):
                continue
            if int(item.get("attempts") or 0) >= 2:
                cooled = max(cooled, 12.0)
            at = _parse(item.get("settled_at")) or _parse(item.get("updated_at")) or _parse(item.get("created_at"))
            if at and (now - at).total_seconds() < cooled * 3600:
                return True
        return False

    def drop_topics(self, topics: Iterable[str], *, reason: str = "") -> int:
        """保留给兼容调用：v5 的疲劳不再直接撤意图，只在没有动作时降优先级。"""
        wanted = {str(t) for t in (topics or ()) if str(t)}
        if not wanted:
            return 0
        changed = 0
        for item in self.items():
            if str(item.get("status") or "active") not in ACTIVE_STATUS:
                continue
            if _topic(str(item.get("title") or "")) not in wanted:
                continue
            item["priority"] = round(max(0.2, float(item.get("priority") or 0.5) - 0.12), 3)
            item["updated_at"] = datetime.now().isoformat(timespec="seconds")
            changed += 1
        if changed:
            self._save()
        return changed

    def active(self, *, uid: int | None = None) -> list[dict[str, Any]]:
        rows = [x for x in self.items() if str(x.get("status") or "active") in ACTIVE_STATUS]
        if uid is not None:
            rows = [x for x in rows if int(x.get("uid") or 0) in (0, int(uid))]
        return rows

    def get(self, item_id: str) -> dict[str, Any] | None:
        for item in self.items():
            if str(item.get("id") or "") == str(item_id or ""):
                return item
        return None

    def _save(self) -> None:
        # 选中的那条如果已经完成/放下，别让面板继续显示一个死指针。
        selected = str(self.board.get("last_selected") or "")
        if selected:
            item = self.get(selected)
            if not item or str(item.get("status") or "") not in ACTIVE_STATUS:
                self.board["last_selected"] = ""
        self.store.state["life"] = self.data
        try:
            self.store.save_state()
        except Exception as exc:  # noqa: BLE001
            log.debug("意图板存盘失败（不影响本轮）：%s", exc)

    def _trim(self) -> None:
        rows = self.items()
        live = [x for x in rows if str(x.get("status") or "active") not in FINAL_STATUS]
        done = [x for x in rows if str(x.get("status") or "") in FINAL_STATUS][-15:]
        live.sort(key=lambda x: float(x.get("priority") or 0), reverse=True)
        self.board["items"] = (live[:MAX_ACTIVE] + done)[-MAX_ITEMS:]
        self.board["updated_at"] = datetime.now().isoformat(timespec="seconds")

    # ------------------------------------------------------------------ 写入
    def add(
        self,
        kind: str,
        title: str,
        *,
        why: str = "",
        source_event: str = "",
        evidence: Iterable[str] | None = None,
        next_action: str = "",
        success_criteria: str = "",
        due_at: str | datetime | None = None,
        expires_at: str | datetime | None = None,
        priority: float = 0.6,
        relationship: float = 0.5,
        uid: int = 0,
        channel: str = "",
        target_uid: int = 0,
        target_group: int = 0,
        source_loop_id: str = "",
        max_attempts: int = MAX_ATTEMPTS,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        kind = str(kind or "curiosity").strip().lower()
        if kind not in KINDS:
            kind = "curiosity"
        title = str(title or "").strip()[:120]
        if not title:
            return {}
        nxt_raw = str(next_action or "").strip()[:180]
        nxt = nxt_raw or _next_action_for_goal(kind, title)
        source = str(source_event or "")[:120]
        item_id = _id(kind, title, source)
        existing = self.get(item_id)
        if existing:
            # 同一件事又被提起来：只有“真实外部/旧账迁入”才允许把已放下的事重新上板。
            # Mind 自己每拍生成的目标不能复活旧社交意图，否则“期末/老林”会无限回魂。
            if str(existing.get("status") or "") in FINAL_STATUS and kind in _SOCIAL_KINDS:
                revive_sources = ("observe:", "qq:", "legacy_loop:", "self_agency:")
                if not source.startswith(revive_sources):
                    return existing
                existing["status"] = "active"
                existing["attempts"] = 0
                existing["claimed_by"] = ""
                existing["settled_at"] = ""
                existing["due_at"] = str(due_at) if due_at else datetime.now().isoformat(timespec="seconds")
                existing["last_result"] = ""
            existing["priority"] = max(float(existing.get("priority") or 0), _num(priority))
            existing["updated_at"] = datetime.now().isoformat(timespec="seconds")
            if due_at:
                existing["due_at"] = str(due_at)
            if nxt_raw:
                existing["next_action"] = nxt_raw
            if success_criteria:
                existing["success_criteria"] = str(success_criteria)[:180]
            self._save()
            return existing
        # 放下过的事，短时间内不再被 Mind 的同一个念头灌回来。
        if kind not in ("contact", "care", "open_loop", "promise", "expression"):
            topic = _topic(title)
            if self._recently_settled(topic):
                return {}
        # 近似标题也算同一件事，避免“问面试”和“面试怎么样了”两条例
        for item in self.active():
            if _similar(title, str(item.get("title") or "")) >= 0.62:
                item["priority"] = max(float(item.get("priority") or 0), _num(priority))
                item["updated_at"] = datetime.now().isoformat(timespec="seconds")
                if nxt_raw:
                    item["next_action"] = nxt_raw
                if success_criteria:
                    item["success_criteria"] = str(success_criteria)[:180]
                self._save()
                return item
        now = datetime.now()
        if kind == "contact" and not int(target_uid or 0):
            target_uid = int(self.store.state.get("owner_qq") or 0)
            uid = uid or target_uid
        if not channel:
            if kind in _SOCIAL_KINDS:
                channel = "private" if int(target_uid or uid or 0) else "private_owner"
            elif kind in ("project", "learn", "curiosity", "life", "rest"):
                channel = "self"
            else:
                channel = "private_owner"
        due_value = str(due_at) if due_at else ""
        if not due_value and kind in _SOCIAL_KINDS:
            due_value = now.isoformat(timespec="seconds")
        item = {
            "id": item_id,
            "kind": kind,
            "title": title,
            "why": str(why or "")[:240],
            "source_event": source,
            "evidence": [str(x)[:100] for x in (evidence or []) if str(x).strip()][:10],
            "next_action": nxt,
            "success_criteria": str(success_criteria or "")[:180],
            "due_at": due_value,
            "expires_at": str(expires_at) if expires_at else (now + timedelta(hours=48)).isoformat(timespec="seconds"),
            "priority": round(_num(priority), 3),
            "relationship": round(_num(relationship), 3),
            "uid": int(uid or 0),
            "channel": str(channel or "private_owner")[:24],
            "target_uid": int(target_uid or uid or 0),
            "target_group": int(target_group or 0),
            "source_loop_id": str(source_loop_id or "")[:80],
            "attempts": 0,
            "max_attempts": max(1, int(max_attempts or MAX_ATTEMPTS)),
            "status": "active" if due_value else "proposed",
            "claimed_by": "",
            "claimed_at": "",
            "last_result": "",
            "history": [],
            "meta": meta if isinstance(meta, dict) else {},
            "created_at": now.isoformat(timespec="seconds"),
            "updated_at": now.isoformat(timespec="seconds"),
        }
        self.board["items"] = self.items() + [item]
        self._trim()
        self._save()
        # 同一话题只留一条；新加的如果优先级低，会被标记 dropped 并保留历史。
        self._collapse_topics()
        return self.get(item_id) or item

    def sync_from_self_agency(self, self_agency: Any, now: datetime | None = None) -> int:
        """兼容旧调用：只迁 `open_loops`，迁完清空，避免第二本账继续长。"""
        if not self.enabled or self_agency is None:
            return 0
        now = now or datetime.now()
        try:
            loops = list(getattr(self_agency, "data", {}).get("open_loops") or [])
        except Exception:  # noqa: BLE001
            return 0
        changed = 0
        for loop in loops:
            if not isinstance(loop, dict):
                continue
            text = str(loop.get("text") or "").strip()
            if not text:
                continue
            created = _parse(loop.get("created")) or now
            due = _parse(loop.get("due")) or (created + timedelta(hours=1))
            if now > created + timedelta(hours=36):
                continue
            before = len(self.items())
            self.add(
                "open_loop", text,
                why=str(loop.get("reason") or ""),
                source_event=f"self_agency:{loop.get('id') or ''}",
                evidence=[f"self_agency:{loop.get('id') or ''}"],
                next_action=_next_action_for_loop(text, str(loop.get("reason") or "")),
                success_criteria="对方有下文，或明确表示不想说/已经解决",
                due_at=due, expires_at=created + timedelta(hours=36),
                priority=loop.get("priority") or 0.65,
                relationship=0.8 if int(loop.get("uid") or 0) else 0.5,
                uid=int(loop.get("uid") or 0),
                source_loop_id=str(loop.get("id") or ""),
            )
            if len(self.items()) >= before:
                changed += 1
            item = self.get(_id("open_loop", text, f"self_agency:{loop.get('id') or ''}"))
            if item:
                item["attempts"] = max(int(item.get("attempts") or 0), int(loop.get("attempts") or 0))
        # 迁完就清空旧账，避免下个进程再迁一次、把已放下的事重新拉活。
        try:
            legacy = getattr(self_agency, "data", None)
            if isinstance(legacy, dict) and legacy.get("open_loops"):
                legacy["open_loops"] = []
                save = getattr(self_agency, "_save", None)
                if callable(save):
                    save()
        except Exception:  # noqa: BLE001
            pass
        if changed:
            self._save()
        return changed

    def sync_from_mind_goals(self, mind: Any, now: datetime | None = None) -> int:
        """把 `Mind.goals()` 收进意图板；`contact` 不再被归一成 `curiosity`。"""
        if not self.enabled or mind is None:
            return 0
        now = now or datetime.now()
        try:
            goals = list(mind.goals() or [])
        except Exception:  # noqa: BLE001
            return 0
        goals = sorted(goals, key=lambda g: float((g or {}).get("urge") or 0), reverse=True)[:4]
        changed = 0
        for goal in goals:
            if not isinstance(goal, dict):
                continue
            text = str(goal.get("text") or "").strip()
            if not text:
                continue
            created = _parse(goal.get("created_at")) or now
            if (now - created).total_seconds() > 48 * 3600:
                continue
            raw_kind = str(goal.get("kind") or "").strip().lower()
            if raw_kind in ("contact", "care", "promise"):
                kind = raw_kind
            elif raw_kind in ("project", "learn", "study"):
                kind = "project"
            elif _topic(text) == "休息":
                # v9：趴一会儿/闭眼/攒精力是照顾自己，不是待查资料。
                # 以前落成 curiosity，被内核接管成 search，才会出现“趴一会儿去查洗牌”。
                kind = "rest"
            else:
                kind = "curiosity"
            before = len(self.items())
            self.add(
                kind, text,
                why=str(goal.get("why") or ""),
                source_event=f"mind_goal:{hashlib.sha1(text.encode('utf-8')).hexdigest()[:10]}",
                evidence=[f"mind_goal:{text[:40]}"],
                next_action=_next_action_for_goal(kind, text),
                success_criteria="这件事有明确进展/产物，或确认不值得做",
                due_at=created + timedelta(hours=6),
                expires_at=created + timedelta(hours=48),
                priority=goal.get("urge") or 0.6,
                relationship=0.75 if kind in _SOCIAL_KINDS else 0.5,
                uid=int(goal.get("uid") or 0),
            )
            if len(self.items()) >= before:
                changed += 1
        if changed:
            self._save()
        return changed

    # ------------------------------------------------------------------ 选择
    def score(self, item: dict[str, Any], now: datetime | None = None) -> float:
        now = now or datetime.now()
        due = _parse(item.get("due_at"))
        expires = _parse(item.get("expires_at"))
        if expires and now > expires:
            return -1.0
        urgency = _num(item.get("priority"), 0.5)
        if due:
            minutes = (due - now).total_seconds() / 60.0
            if minutes <= 0:
                urgency = min(1.0, urgency + 0.15)
            elif minutes <= 30:
                urgency = min(1.0, urgency + 0.08)
            else:
                urgency = max(0.0, urgency - min(0.2, minutes / 1440.0))
        freshness = 0.6
        created = _parse(item.get("created_at"))
        if created:
            hours = max(0.0, (now - created).total_seconds() / 3600.0)
            freshness = max(0.2, 1.0 - hours / 72.0)
        annoyance = min(0.5, int(item.get("attempts") or 0) * 0.18)
        return round(
            urgency * 0.45
            + _num(item.get("relationship"), 0.5) * 0.20
            + freshness * 0.20
            + (1.0 - annoyance) * 0.15,
            4,
        )

    def select(self, now: datetime | None = None, *, uid: int | None = None) -> dict[str, Any] | None:
        """只选一个：到期/可做的里面分数最高的；没有就返回 None。"""
        if not self.enabled:
            return None
        now = now or datetime.now()
        self._prune(now)
        rows = []
        for item in self.active(uid=uid):
            if str(item.get("status") or "") == "proposed" and not item.get("due_at"):
                continue
            score = self.score(item, now)
            if score < 0:
                continue
            due = _parse(item.get("due_at"))
            if due and now < due:
                continue
            rows.append((score, item))
        if not rows:
            if self.board.get("last_selected"):
                self.board["last_selected"] = ""
                self._save()
            return None
        rows.sort(key=lambda pair: pair[0], reverse=True)
        chosen = rows[0][1]
        chosen["status"] = "active"
        chosen["last_selected_at"] = now.isoformat(timespec="seconds")
        self.board["last_selected"] = str(chosen.get("id") or "")
        self._save()
        return chosen

    def claim(self, item_id: str, owner: str, *, now: datetime | None = None,
              stale_minutes: float = 10.0) -> bool:
        """抢占一条意图，避免 Mind / proactive / 群活同时发同一件事。"""
        item = self.get(item_id)
        if not item or str(item.get("status") or "") not in ACTIVE_STATUS:
            return False
        now = now or datetime.now()
        claimed_at = _parse(item.get("claimed_at"))
        if item.get("claimed_by") and claimed_at:
            if (now - claimed_at).total_seconds() < stale_minutes * 60:
                return False
        item["claimed_by"] = str(owner or "")[:40]
        item["claimed_at"] = now.isoformat(timespec="seconds")
        item["updated_at"] = now.isoformat(timespec="seconds")
        self._save()
        return True

    def release(self, item_id: str) -> None:
        item = self.get(item_id)
        if not item:
            return
        item["claimed_by"] = ""
        item["claimed_at"] = ""
        item["updated_at"] = datetime.now().isoformat(timespec="seconds")
        self._save()

    def _release_stale_claims(self) -> None:
        now = datetime.now()
        changed = False
        for item in self.items():
            claimed_at = _parse(item.get("claimed_at"))
            if item.get("claimed_by") and claimed_at and (now - claimed_at).total_seconds() > 15 * 60:
                item["claimed_by"] = ""
                item["claimed_at"] = ""
                changed = True
        if changed:
            self._save()

    # ------------------------------------------------------------------ 结果
    def record_outcome(
        self,
        item_id: str,
        status: str,
        detail: str = "",
        *,
        now: datetime | None = None,
    ) -> dict[str, Any] | None:
        """写结果：只有真正完成才 done；sent / searched 只是 waiting / active。"""
        now = now or datetime.now()
        item = self.get(item_id)
        if not item:
            return None
        status = str(status or "failed").strip().lower()
        detail = str(detail or "").strip()[:300]
        item.setdefault("history", []).append({
            "ts": now.isoformat(timespec="seconds"),
            "status": status,
            "detail": detail,
        })
        item["last_result"] = f"{status}: {detail}"[:300]
        item["updated_at"] = now.isoformat(timespec="seconds")
        item["claimed_by"] = ""
        item["claimed_at"] = ""
        attempts = int(item.get("attempts") or 0)
        max_attempts = max(1, int(item.get("max_attempts") or MAX_ATTEMPTS))
        if status in ("done", "completed", "replied", "resolved", "finished"):
            item["status"] = "done"
            item["settled_at"] = now.isoformat(timespec="seconds")
        elif status in ("dropped", "cancelled", "expired", "abandoned"):
            item["status"] = "dropped"
            item["settled_at"] = now.isoformat(timespec="seconds")
        elif status == "sent":
            # 发出去只代表“等她/等他”，不代表事情完成。
            item["attempts"] = attempts + 1
            if item["attempts"] >= max_attempts:
                item["status"] = "waiting"
                item["last_result"] = f"waiting: 已发 {item['attempts']} 次，仍无回应，留最后一条"
            else:
                item["status"] = "waiting"
                item["due_at"] = (now + timedelta(minutes=RETRY_MINUTES)).isoformat(timespec="seconds")
        elif status in ("searched", "researched", "learned", "progress", "partial"):
            item["attempts"] = attempts + 1
            if item["attempts"] >= max_attempts:
                item["status"] = "waiting"
                item["last_result"] = f"waiting: 查/学了 {item['attempts']} 次，先停一停"
            else:
                item["status"] = "active"
                item["due_at"] = (now + timedelta(minutes=PROGRESS_MINUTES)).isoformat(timespec="seconds")
        elif status in ("waiting", "ignored"):
            item["attempts"] = attempts + 1
            if item["attempts"] >= max_attempts:
                item["status"] = "dropped"
                item["last_result"] = f"dropped: 追了 {item['attempts']} 次没有下文"
            else:
                item["status"] = "waiting"
                item["due_at"] = (now + timedelta(minutes=RETRY_MINUTES)).isoformat(timespec="seconds")
        elif status in ("no_response", "no_send"):
            # 2026-12-17 修：没送达 ≠ 对方没回。之前失败也写 waiting，而 due() 只选
            # active/proposed，结果“重试一次”永远不会发生，挂念直接卡死在 waiting。
            item["attempts"] = attempts + 1
            if item["attempts"] >= max_attempts:
                item["status"] = "dropped"
                item["last_result"] = f"dropped: 试了 {item['attempts']} 次都没送出去"
                item["settled_at"] = now.isoformat(timespec="seconds")
            else:
                item["status"] = "active"
                item["due_at"] = (now + timedelta(minutes=RETRY_MINUTES)).isoformat(timespec="seconds")
        elif status in ("failed", "blocked", "error"):
            item["attempts"] = attempts + 1
            if item["attempts"] >= max_attempts:
                item["status"] = "dropped"
                item["last_result"] = f"dropped: 连续 {item['attempts']} 次没做成"
            else:
                item["status"] = "waiting"
                item["due_at"] = (now + timedelta(minutes=RETRY_MINUTES)).isoformat(timespec="seconds")
        else:
            item["status"] = "active"
        self._save()
        return item

    def mark_replied(self, uid: int, *, now: datetime | None = None) -> int:
        """主人回话：把等待中的社交意图翻篇，别等 90 分钟后再追。"""
        now = now or datetime.now()
        changed = 0
        for item in self.items():
            if str(item.get("status") or "") != "waiting":
                continue
            if str(item.get("kind") or "") not in _SOCIAL_KINDS:
                continue
            if int(item.get("uid") or 0) not in (0, int(uid)):
                continue
            item["status"] = "done"
            item["last_result"] = "replied: 他回我了，这件事翻篇"
            item["settled_at"] = now.isoformat(timespec="seconds")
            item["updated_at"] = now.isoformat(timespec="seconds")
            item.setdefault("history", []).append({
                "ts": now.isoformat(timespec="seconds"),
                "status": "replied",
                "detail": "主人回话，等待结束",
            })
            changed += 1
        if changed:
            self._save()
        return changed

    def _prune(self, now: datetime) -> None:
        changed = False
        for item in self.items():
            if str(item.get("status") or "") in FINAL_STATUS:
                continue
            expires = _parse(item.get("expires_at"))
            if expires and now > expires:
                item["status"] = "expired"
                item["last_result"] = "expired: 超过 48 小时没有推进"
                changed = True
        if changed:
            self._trim()
            self._save()

    # ------------------------------------------------------------------ 输出
    def render_prompt(self, item: dict[str, Any] | None = None) -> str:
        item = item or self.select()
        if not item:
            return ""
        lines = [
            "【你现在最想推进的一件事】",
            f"- 事情：{item.get('title')}",
        ]
        if item.get("kind"):
            lines.append(f"- 类型：{item.get('kind')}")
        if item.get("why"):
            lines.append(f"- 为什么：{item.get('why')}")
        if item.get("next_action"):
            lines.append(f"- 下一步：{item.get('next_action')}")
        if item.get("success_criteria"):
            lines.append(f"- 算完成：{item.get('success_criteria')}")
        if item.get("last_result"):
            lines.append(f"- 上次结果：{item.get('last_result')}")
        lines.append(
            "（不是必须做。时机不对、对方在忙、或者你判断这件事不值得，"
            "就明确选择“先不做”，并写清楚为什么；不要为了显得主动而硬找话说。）"
        )
        return "\n".join(lines)

    def snapshot(self) -> dict[str, Any]:
        items = self.items()
        selected = str(self.board.get("last_selected") or "")
        if selected:
            chosen = self.get(selected)
            if not chosen or str(chosen.get("status") or "") not in ACTIVE_STATUS:
                selected = ""
        return {
            "updated_at": self.board.get("updated_at") or "",
            "last_selected": selected,
            "counts": {
                status: len([x for x in items if str(x.get("status") or "") == status])
                for status in ("proposed", "active", "waiting", "done", "dropped", "expired")
            },
            "kinds": {
                kind: len([x for x in items if str(x.get("kind") or "") == kind])
                for kind in sorted(KINDS)
            },
            "items": [
                {
                    "id": x.get("id"), "kind": x.get("kind"), "title": x.get("title"),
                    "status": x.get("status"), "priority": x.get("priority"),
                    "attempts": x.get("attempts"), "due_at": x.get("due_at"),
                    "channel": x.get("channel"), "target_uid": x.get("target_uid"),
                    "uid": x.get("uid"), "claimed_by": x.get("claimed_by"),
                    "next_action": x.get("next_action"), "last_result": x.get("last_result"),
                }
                for x in items[-30:]
            ],
        }
