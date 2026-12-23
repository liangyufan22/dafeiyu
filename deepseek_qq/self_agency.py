# -*- coding: utf-8 -*-
"""旧 SelfAgency 的 v5 适配层：所有挂念都归 `LifeAgency` 一张板。

v5 的根修（2026-12-09）：以前 `SelfAgency.open_loops` 和 `LifeAgency` 是两本账，
同一件“期末”在两边状态不一样。现在：

- `SelfAgency` 不再维护 `open_loops`；`due/context/list/forget/consume` 全部读写
  `LifeAgency`；
- `observe_owner` 从对话里识别出的挂念，直接 `LifeAgency.add()`；
- `due()` 只返回社交类（contact/care/open_loop/promise）的到期意图，
  不会把“查资料/做项目”当成主动找人；
- `consume(sent=True)` 写 `sent`，意图进入 waiting 等回，不再直接消失；
- 旧 `state["self_agency"]["open_loops"]` 由 `LifeAgency` 首次构造时迁入并清空。

保留这个类是为了不一次性改掉 `proactive_tick`、`brain_commands`、`persona` 的调用点；
它现在只是适配器，不再是第二套自主性。
"""

from __future__ import annotations

import random
import re
from datetime import datetime, timedelta
from typing import Any

from . import safe_errors as _se
from .life_agency import LifeAgency, _next_action_for_goal, _similar, _topic

EMOTION = ("难受", "累", "烦", "委屈", "开心", "焦虑", "压力", "失眠", "哭", "生气", "害怕", "孤单")
FUTURE = ("明天", "后天", "等会", "晚点", "下周", "考试", "面试", "开会", "上课", "回家", "见面", "出发")
CARE = ("吃药", "吃饭", "睡觉", "休息", "喝水", "带伞", "下雨", "降温", "生病", "医院")
GOODBYE = ("晚安", "睡了", "先这样", "拜拜", "再见", "不聊了")
RESOLVED = re.compile(
    r"(搞定了|解决了|通过了|结束了|考完了|做完了|弄完了|修好了|没事了|不用了|"
    r"不用管了|已经好了|完成了|成功了|回来了|到了|过了|结束了|考过了|面完了)"
)
CONTEXT_MIN_AGE_MINUTES = 90
DUE_EMOTION = (120, 360)
DUE_FUTURE_NEAR = (120, 240)
DUE_FUTURE_MID = (240, 480)
DUE_FUTURE_FAR = (480, 1080)
DUE_CARE = (90, 180)
DUE_GOODBYE = (480, 720)
DUE_LONG_TEXT = (120, 300)
RETRY_AFTER_MINUTES = 90
CONTEXT_EXPIRE_HOURS = 24

_SOCIAL = ("contact", "care", "open_loop", "promise", "expression")


def _norm(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?~～…:：;；\"'“”‘’（）()]+", "", str(text or ""))


# 认“同一件事”时不算数的 2-gram：结果词/口水词，撞上不代表说的是同一件事。
# （"明天要早起"和"今天起晚了"不该因为都含"天要/要起"就互相翻篇）
_SAME_TOPIC_STOP = {
    "没事", "事了", "好了", "搞定", "定了", "解决", "决了", "通过", "过了",
    "结束", "束了", "完成", "成了", "成功", "功了", "不用", "用了", "管了",
    "已经", "经好", "考完", "完了", "做完", "弄完", "修好", "回来", "到了",
    "现在", "明天", "今天", "后天", "以后", "下次", "一下", "什么", "怎么",
}


def _same_topic(a: str, b: str) -> bool:
    if _similar(a, b) >= 0.42:
        return True
    # 2026-12-17 修：v5 把 _similar 换成 bigram Jaccard 后，"明天面试，好紧张"
    # 和"面试通过了"只有 0.11，具体解决的话永远匹配不上挂念。这里补一条
    # "实词 2-gram 有交集"的判定："面试"/"作业"/"考试"这类实词撞上就算同一件事。
    na, nb = _norm(a), _norm(b)
    if len(na) < 2 or len(nb) < 2:
        return False
    ga = {na[i:i + 2] for i in range(len(na) - 1)}
    gb = {nb[i:i + 2] for i in range(len(nb) - 1)}
    return bool((ga & gb) - _SAME_TOPIC_STOP)


def _parse(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except (TypeError, ValueError):
        return None


class SelfAgency:
    def __init__(self, store: Any):
        self.store = store
        self.agency = LifeAgency(store)
        self.data = store.state.setdefault("self_agency", {})
        if not isinstance(self.data, dict):
            self.data = {}
            store.state["self_agency"] = self.data
        self.data.setdefault("open_loops", [])
        self.data.setdefault("self_model", {
            "current_focus": "",
            "last_reflection": "",
            "awareness": 0.45,
            "last_observed_at": None,
        })
        self.data.setdefault("last_acted_at", None)

    def _save(self) -> None:
        self.store.state["self_agency"] = self.data
        try:
            self.store.save_state()
        except Exception as exc:  # noqa: BLE001
            _se.handle("self_agency.py::SelfAgency._save::1", exc, level="silent")

    # ------------------------------------------------------------------ 读
    def _social_items(self, uid: int | None = None) -> list[dict[str, Any]]:
        rows = []
        for item in self.agency.items():
            if str(item.get("kind") or "") not in _SOCIAL:
                continue
            if str(item.get("status") or "") not in ("active", "waiting", "proposed"):
                continue
            if uid is not None and int(item.get("uid") or 0) not in (0, int(uid)):
                continue
            rows.append(item)
        return rows

    def context(self, limit: int = 2, now: datetime | None = None,
                uid: int | None = None, query: str = "") -> str:
        now = now or datetime.now()
        limit = max(1, min(4, int(limit or 2)))
        query = str(query or "").strip()
        rows: list[tuple[datetime, dict[str, Any]]] = []
        for item in self._social_items(uid):
            created = _parse(item.get("created_at"))
            if not created or (now - created).total_seconds() > CONTEXT_EXPIRE_HOURS * 3600:
                continue
            if (now - created).total_seconds() < CONTEXT_MIN_AGE_MINUTES * 60:
                continue
            if int(item.get("attempts") or 0) >= 2:
                continue
            if query and not (
                _same_topic(str(item.get("title") or ""), query)
                or _same_topic(str(item.get("why") or ""), query)
            ):
                continue
            rows.append((created, item))
        if not rows:
            return ""
        rows.sort(key=lambda row: row[0])
        lines = []
        for _, item in rows[-limit:]:
            body = str(item.get("title") or "").strip()[:70]
            reason = str(item.get("why") or "").strip()
            if body:
                lines.append(f"- {body}" + (f"（{reason}）" if reason else ""))
        if not lines:
            return ""
        return (
            "【还在进行中的事】\n"
            + "\n".join(lines)
            + "\n（有下文就顺手提一句，别每次都问，也别列清单；对方已经解决就翻篇。）"
        )

    def list_owner(self, uid: int | None = None, limit: int = 6) -> list[dict[str, Any]]:
        now = datetime.now()
        rows: list[tuple[datetime, dict[str, Any]]] = []
        for item in self._social_items(uid):
            created = _parse(item.get("created_at"))
            due = _parse(item.get("due_at"))
            if not created or not due:
                continue
            if (now - created).total_seconds() > 36 * 3600:
                continue
            row = {
                "id": item.get("id"),
                "uid": int(item.get("uid") or 0),
                "text": item.get("title"),
                "reason": item.get("why"),
                "priority": item.get("priority"),
                "due": item.get("due_at"),
                "created": item.get("created_at"),
                "attempts": int(item.get("attempts") or 0),
                "status": item.get("status"),
                "kind": item.get("kind"),
            }
            row["due_dt"] = due
            row["created_dt"] = created
            row["ready"] = now >= due
            rows.append((due, row))
        rows.sort(key=lambda pair: pair[0])
        return [row for _, row in rows[: max(1, min(12, int(limit or 6)))]]

    def due(self, now: datetime | None = None, uid: int | None = None) -> dict[str, Any] | None:
        """到期且可主动的社交挂念；不包含 curiosity/project。"""
        now = now or datetime.now()
        ready = []
        for item in self._social_items(uid):
            if str(item.get("status") or "") not in ("active", "proposed"):
                continue
            due = _parse(item.get("due_at"))
            created = _parse(item.get("created_at"))
            if not due or not created:
                continue
            if (now - created).total_seconds() > 36 * 3600:
                continue
            if now < due:
                continue
            if int(item.get("attempts") or 0) >= max(1, int(item.get("max_attempts") or 3)):
                continue
            ready.append(item)
        if not ready:
            return None
        ready.sort(key=lambda item: float(item.get("priority") or 0), reverse=True)
        item = ready[0]
        return {
            "id": item.get("id"),
            "_intent_id": item.get("id"),
            "uid": int(item.get("uid") or 0),
            "text": item.get("title"),
            "reason": item.get("why"),
            "priority": item.get("priority"),
            "due": item.get("due_at"),
            "created": item.get("created_at"),
            "attempts": int(item.get("attempts") or 0),
            "kind": item.get("kind"),
            "next_action": item.get("next_action"),
        }

    def resolve_owner(self, user_text: str, now: datetime | None = None, uid: int | None = None) -> int:
        text = (user_text or "").strip()
        if not text or not RESOLVED.search(text):
            return 0
        now = now or datetime.now()
        rows = self._social_items(uid)
        hits = []
        for item in rows:
            if _same_topic(str(item.get("title") or ""), text):
                hits.append(item)
        if not hits and rows:
            vague = bool(re.search(r"(那个|这事|那事|刚才|之前|已经|都|总算|终于)", text))
            bare = bool(re.fullmatch(
                r"(没事了|好了|搞定了|解决了|通过了|结束了|完成了|成功了|不用了|不用管了)",
                _norm(text),
            ))
            if vague or bare:
                hits = [rows[-1]]
        for item in hits:
            self.agency.record_outcome(str(item.get("id") or ""), "done", f"他本人说“{text[:24]}”", now=now)
        return len(hits)

    # ------------------------------------------------------------------ 写
    def observe_owner(self, user_text: str, assistant_text: str,
                      now: datetime | None = None, uid: int = 0) -> None:
        now = now or datetime.now()
        text = (user_text or "").strip()
        reply = (assistant_text or "").strip()
        if not text or text.startswith(("/", "／")):
            return
        model = self.data.setdefault("self_model", {})
        model["last_observed_at"] = now.isoformat(timespec="seconds")
        model["awareness"] = min(0.95, float(model.get("awareness", 0.45)) + 0.004)
        if len(text) >= 6:
            model["current_focus"] = text[:40]

        if RESOLVED.search(text):
            self.resolve_owner(text, now, uid=uid)
            self._save()
            return

        reasons: list[str] = []
        priority = 0.0
        due_minutes = DUE_CARE[0]
        future_far = any(word in text for word in ("明天", "后天", "下周", "开学", "回家", "见面", "出发"))
        future_soon = any(word in text for word in ("今天", "马上", "等会", "晚点", "一会", "待会"))
        if any(word in text for word in EMOTION):
            reasons.append("刚才那段情绪还没完全落地")
            priority = max(priority, 0.75)
            due_minutes = max(due_minutes, random.randint(*DUE_EMOTION))
        if any(word in text for word in FUTURE):
            reasons.append("他刚提到一件之后会发生的事")
            priority = max(priority, 0.8)
            window = DUE_FUTURE_FAR if future_far else (DUE_FUTURE_NEAR if future_soon else DUE_FUTURE_MID)
            due_minutes = max(due_minutes, random.randint(*window))
        if any(word in text for word in CARE):
            reasons.append("刚才提到身体/吃饭/天气，想再问一句")
            priority = max(priority, 0.65)
            due_minutes = max(due_minutes, random.randint(*DUE_CARE))
        if any(word in text for word in GOODBYE):
            reasons.append("刚说完再见，但还有一句没说完")
            priority = max(priority, 0.6)
            due_minutes = max(due_minutes, random.randint(*DUE_GOODBYE))
        if len(text) >= 30 and len(reply) <= 12:
            reasons.append("刚才他讲了很长，我只回了一点点")
            priority = max(priority, 0.55)
            due_minutes = max(due_minutes, random.randint(*DUE_LONG_TEXT))
        if not reasons:
            return

        title = text[:80]
        # 同一句/近义句已经挂着，就不重复建。
        for item in self._social_items(uid):
            if _similar(title, str(item.get("title") or "")) >= 0.7:
                return
        self.agency.add(
            "open_loop", title,
            why="；".join(reasons),
            source_event=f"observe:{uid}:{now.isoformat(timespec='seconds')}",
            evidence=[f"owner:{uid}"],
            due_at=(now + timedelta(minutes=due_minutes)).isoformat(timespec="seconds"),
            expires_at=(now + timedelta(hours=36)).isoformat(timespec="seconds"),
            priority=priority or 0.55,
            relationship=0.85 if int(uid or 0) else 0.5,
            uid=int(uid or 0),
            max_attempts=2,
        )
        model["last_reflection"] = reasons[0]
        self._save()

    def forget_owner(self, uid: int | None = None, key: str | None = None) -> int:
        rows = self.list_owner(uid=uid, limit=12)
        if not rows:
            return 0
        key = str(key or "").strip()
        if not key:
            for row in rows:
                self.agency.record_outcome(str(row.get("id") or ""), "dropped", "主人手动翻篇")
            return len(rows)
        target = None
        if key.isdigit():
            index = int(key) - 1
            if 0 <= index < len(rows):
                target = rows[index]
        else:
            for row in rows:
                if str(row.get("id") or "").startswith(key) or key in str(row.get("text") or ""):
                    target = row
                    break
        if target is None:
            return 0
        self.agency.record_outcome(str(target.get("id") or ""), "dropped", "主人手动翻篇")
        return 1

    def consume(self, loop: dict[str, Any], sent: bool, now: datetime | None = None) -> None:
        now = now or datetime.now()
        item_id = str(loop.get("_intent_id") or loop.get("id") or "")
        if not item_id:
            return
        status = "sent" if sent else "no_send"
        self.agency.record_outcome(item_id, status, "proactive_tick 发送成功" if sent else "proactive_tick 没发", now=now)
        if sent:
            self.data["last_acted_at"] = now.isoformat(timespec="seconds")
            self._save()

    def prompt(self, loop: dict[str, Any]) -> str:
        return (
            "【此刻自发的念头】不是定时任务，是你自己脑子里还挂着这件事：\n"
            f"- 刚才：{loop.get('text', '')}\n"
            f"- 为什么现在想起来：{loop.get('reason', '')}\n"
            f"- 下一步：{loop.get('next_action') or '接一句，别追问'}\n"
            "如果你现在真的想说，就主动发一条；不要像汇报，也不要提“定时/任务/系统”。"
            "只输出 JSON。"
        )

    def status(self) -> dict[str, Any]:
        model = self.data.get("self_model") or {}
        return {
            "awareness": float(model.get("awareness", 0.45)),
            "current_focus": model.get("current_focus", ""),
            "last_reflection": model.get("last_reflection", ""),
            "open_loops": len(self._social_items()),
            "last_acted_at": self.data.get("last_acted_at"),
            "agency": self.agency.snapshot().get("counts", {}),
        }

    # ---------- v5：LifeKernel 的适配器接口 ----------
    # LifeKernel 既可以接 LifeAgency（独立进程/测试），也可以接这个旧适配器。
    # 旧适配器的真相在 self.agency（LifeAgency），所以这里只做转发，不另存状态。
    def snapshot(self) -> dict[str, Any]:
        return self.agency.snapshot()

    def get(self, intent_id: str) -> dict[str, Any] | None:
        return self.agency.get(str(intent_id or ""))

    def claim(self, intent_id: str, claimant: str = "life_kernel", now: datetime | None = None) -> bool:
        return bool(self.agency.claim(str(intent_id or ""), claimant, now=now))

    def release(self, intent_id: str) -> None:
        self.agency.release(str(intent_id or ""))

    def select(self, now: datetime | None = None, uid: int = 0) -> dict[str, Any] | None:
        item = self.due(now=now, uid=uid)
        if not item:
            return None
        item = dict(item)
        item["next_action"] = item.get("next_action") or _next_action_for_goal(
            str(item.get("kind") or ""), str(item.get("text") or ""))
        return item

    def add(self, title: str, *, kind: str = "open_loop", why: str = "", priority: float = 0.6,
            next_action: str = "", due_at: Any = None, channel: str = "private",
            target_uid: int = 0, uid: int = 0, **kwargs: Any) -> dict[str, Any]:
        return self.agency.add(
            kind, title, why=why, priority=priority, next_action=next_action,
            due_at=due_at, channel=channel, target_uid=target_uid, uid=uid,
        )

    def record_outcome(self, intent_id: str, result: str, detail: str = "",
                       *, sent: bool = False, now: datetime | None = None) -> None:
        status = "sent" if sent and result not in ("done", "dropped", "expired") else result
        self.agency.record_outcome(str(intent_id or ""), status, detail, now=now)

    def render_prompt(self, limit: int = 3) -> str:
        return self.agency.render_prompt(limit=limit)

