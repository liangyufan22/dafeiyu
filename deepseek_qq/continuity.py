# -*- coding: utf-8 -*-
"""跨会话的「上次聊到哪」。

参考 `Elio896/dsh-familiar-memory` 的 `neuron_opening / neuron_handoff`：
换一个会话，她还是同一个人。这里不额外调模型，只从上一轮真实聊天里
留下三样东西：停在哪、本来想问什么、当时什么心情。下一次隔了一段时间
再开口时，把这段接上，避免每次都从「在吗/忙啥」重新开始。

只给主人私聊用。群聊和别人的私聊不读、不写这份档案，主人私事不外带。
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any

from . import adaptive

MAX_OWNERS = 8
# 她主动抛出的话头最多活 3 小时。超过这个时间，对方再说“你说”已经
# 不是在接这句话，不能再把旧素材翻出来。
OFFER_TTL_MINUTES = 180
_QUESTION_RE = re.compile(r"[？?]|吗|呢|嘛|没$|怎么样|咋样|后来|结果|是不是")
_FILLER = {
    "嗯", "哦", "啊", "好", "行", "可以", "在吗", "在不在", "在么", "？", "?",
    "没事", "没啥", "算了", "随便", "都行", "晚安", "早安", "哈哈", "哈哈哈",
    "你说", "你说吧", "继续", "然后呢", "后来呢", "啥事", "什么事", "咋了", "怎么了",
}
_PREFIX_RE = re.compile(r"^(?:【隔了[^】]*】|\[\d{1,2}:\d{2}\]|[\w\u4e00-\u9fff]{1,12}：)")
# 「你说/继续/然后呢」这类不是新话题，是把话头交回给她。
# 必须和「哦/嗯」区分开：后者只是敷衍，前者明确要求她接着讲。
_ACK_RE = re.compile(
    r"^(?:你说|你说吧|你讲|你讲吧|说吧|讲吧|说说吧|你接着说|接着说|继续说|"
    r"继续|然后呢|后来呢|听着|我听着|在听|说下去|展开说说|"
    r"你说啥|你刚说啥|你刚才说啥|你继续说|你接着讲|"
    r"啥事|什么事|咋了|怎么了|什么情况|说说看|我听听|让我听听|"
    r"嗯+|哦+|啊+|好+|行+|可以|收到|知道了|明白了)"
    r"[\s，,。.！!？?~～…]*(?:吧|呀|啊|呢)?[\s，,。.！!？?~～…]*$"
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
# “啥事/怎么啦”不是普通的“嗯”，但同样是在催她讲下去；保留同一套待讲锚点。
_PROBE_RE = re.compile(
    r"^(?:你说啥|你刚说啥|你刚才说啥|你继续说|你接着讲|啥事|什么事|"
    r"咋了|怎么了|什么情况|说说看|我听听|让我听听)"
    r"[\s，,。.！!？?~～…]*(?:呀|啊|呢)?[\s，,。.！!？?~～…]*$"
)
_QZONE_RE = re.compile(r"(空间|说说|动态|朋友圈|你最近发|发过|发条|发了条|刷到)")
_MATERIAL_PREFIX_RE = re.compile(
    r"^(?:我在[^：:]{0,24}(?:日记|记录)里写了[：:]\s*|刚在空间发了条[：:]\s*|"
    r"刚翻到[：:]\s*)"
)


def is_ack(text: str) -> bool:
    """对方只是把话头交回来，没有提供新话题。"""
    return bool(_ACK_RE.match(str(text or "").strip()))


def is_topic_probe(text: str) -> bool:
    """“啥事/怎么啦/你刚说啥”是在催她讲，不是新话题。"""
    return bool(_PROBE_RE.match(str(text or "").strip()))


def qzone_relevant(text: str) -> bool:
    """只有对方真的问到空间/说说/动态时，才把空间背景掏出来。"""
    return bool(_QZONE_RE.search(str(text or "")))


def pending_topic(pending: dict[str, Any] | None, limit: int = 80) -> str:
    """把主动开口时存下的“本来要讲的那件事”变成一句可接的话题。"""
    if not isinstance(pending, dict):
        return ""
    material = str(pending.get("material") or "").strip()
    if material:
        material = _MATERIAL_PREFIX_RE.sub("", material).strip()
        if material:
            return _clean(material, limit)[:limit]
    return _clean(str(pending.get("text") or ""), limit)


def _clean(text: str, limit: int = 80) -> str:
    text = str(text or "").replace("\n", " ").strip()
    text = _PREFIX_RE.sub("", text).strip()
    text = re.sub(r"\s+", " ", text)
    return text[:limit]


def _norm(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?~～…:：;；\"'“”‘’（）()]+", "", str(text or ""))


def _substantive(text: str) -> bool:
    body = _norm(text)
    return bool(body) and body not in _FILLER and len(body) >= 2


def _question(text: str) -> bool:
    text = str(text or "").strip()
    return bool(text) and bool(_QUESTION_RE.search(text)) and len(_norm(text)) >= 2


def _topic(history: list[dict[str, Any]], query: str, pending: dict[str, Any] | None = None) -> str:
    """从最近几轮里挑一句像「事情」的话，跳过嗯哦啊和纯问句。"""
    # 她刚主动问完、对方只回“你说”时，真正的话题是她当时要讲的那件事，
    # 不是历史里更早的用户话题。没有锚点才退回旧逻辑。
    if (is_ack(query) or is_topic_probe(query)) and pending:
        anchor = pending_topic(pending, 60)
        if anchor:
            return anchor
    candidates: list[str] = []
    if _substantive(query):
        candidates.append(_clean(query))
    for item in reversed(history or []):
        if str(item.get("role") or "") != "user":
            continue
        text = _clean(str(item.get("text") or ""))
        if _substantive(text):
            candidates.append(text)
    for text in candidates:
        if not _question(text) and len(_norm(text)) >= 3:
            return text[:60]
    return candidates[0][:60] if candidates else ""


def pending_note(pending: dict[str, Any] | None, now: datetime | None = None) -> str:
    """对方把话头交回来时，给她一张“这次只讲这一件”的硬提示。"""
    if not isinstance(pending, dict):
        return ""
    message = _clean(str(pending.get("text") or ""), 80)
    material = pending_topic(pending, 100)
    if not message and not material:
        return ""
    now = now or datetime.now()
    minutes: int | None = None
    try:
        at = datetime.fromisoformat(str(pending.get("at") or ""))
        minutes = max(0, int((now - at).total_seconds() / 60))
    except (TypeError, ValueError) as exc:
        _se.handle("continuity.py::pending_note::1", exc, level="silent")
    lines = ["【你刚才主动开的口】"]
    if minutes is not None and minutes <= 1:
        lines.append(f"你刚刚对他说：{message or material}")
    elif minutes is not None and minutes < 60:
        lines.append(f"你在 {minutes} 分钟前对他说：{message or material}")
    elif minutes is not None:
        lines.append(f"你在 {minutes // 60} 小时前对他说：{message or material}")
    else:
        lines.append(f"你刚才对他说：{message or material}")
    if material and material != message:
        lines.append(f"你当时真正想讲的是：{material}")
    lines.append(
        "他现在把话头交回给你了。只讲这一件，讲完就停；"
        "不要角色反转成听众，不要改讲最近说说、空间动态或别的挂念，也不要一次说两件。"
    )
    return "\n".join(lines)


def active_offer(
    store: Any,
    uid: int,
    now: datetime | None = None,
    *,
    max_age_minutes: float = OFFER_TTL_MINUTES,
) -> dict[str, Any]:
    """读取这个主人当前还开着的“主动开口”。

    这是话轮状态的唯一来源：`note_proactive()` 写，`active_offer()` 读，
    `clear_offer()` 消费。`talk_material` 的 pending 只保留素材统计用途，
    不再参与“这一轮到底该讲什么”的判断。
    """
    try:
        uid_int = int(uid or 0)
    except (TypeError, ValueError):
        return {}
    if uid_int <= 0:
        return {}
    card = (store.state.get("continuity") or {}).get(str(uid_int)) or {}
    row = card.get("offer") if isinstance(card, dict) else None
    if not isinstance(row, dict) or str(row.get("status") or "open") != "open":
        return {}
    now = now or datetime.now()
    try:
        at = datetime.fromisoformat(str(row.get("at") or ""))
    except (TypeError, ValueError):
        return {}
    if (now - at).total_seconds() > max(0.0, float(max_age_minutes)) * 60:
        return {}
    if not (row.get("material") or row.get("text")):
        return {}
    return dict(row)


def clear_offer(
    store: Any,
    uid: int,
    reason: str = "",
    now: datetime | None = None,
) -> bool:
    """消费/作废当前 offer；返回是否真的关掉了一条。"""
    try:
        uid_int = int(uid or 0)
    except (TypeError, ValueError):
        return False
    if uid_int <= 0:
        return False
    card = (store.state.get("continuity") or {}).get(str(uid_int)) or {}
    row = card.get("offer") if isinstance(card, dict) else None
    if not isinstance(row, dict):
        return False
    if str(row.get("status") or "open") != "open":
        return False
    now = now or datetime.now()
    row["status"] = "consumed"
    row["closed_at"] = now.isoformat(timespec="seconds")
    row["close_reason"] = _clean(reason, 40)
    card["offer"] = row
    try:
        if callable(getattr(store, "save_state", None)):
            store.save_state()
    except Exception as exc:  # noqa: BLE001
        _se.handle("continuity.py::clear_offer::1", exc, level="silent")
    return True


def note_proactive(
    store: Any,
    uid: int,
    message: str,
    material: str = "",
    now: datetime | None = None,
    *,
    name: str = "",
    call: str = "",
    mood: str = "",
    materials: list[dict[str, Any]] | None = None,
    source: str = "proactive",
) -> dict[str, Any] | None:
    """她主动开口后，把“这次本来要讲的事”写成一份可消费的 offer。

    以前的交接卡只在用户发言那轮更新，所以主动问完“有空听我扯两句不”
    之后，卡片还停在更早的旧话题；下次隔久了再开口会把旧话题当“上次”。
    现在 offer 和交接卡一起写：offer 负责下一轮接话，交接卡负责隔很久的开场。
    """
    try:
        uid_int = int(uid or 0)
    except (TypeError, ValueError):
        return None
    if uid_int <= 0:
        return None
    now = now or datetime.now()
    topic = pending_topic({"material": material, "text": message}, 70)
    if not (topic or _question(message)):
        return None
    points: list[dict[str, Any]] = []
    for item in materials or []:
        if not isinstance(item, dict):
            continue
        point = str(item.get("text") or item.get("material") or "").strip()
        if not point:
            continue
        points.append({
            "anchor": str(item.get("anchor") or ""),
            "kind": str(item.get("kind") or ""),
            "text": point[:140],
            "topics": list(item.get("topics") or [])[:8],
        })
    if not points and material:
        points = [{
            "anchor": "",
            "kind": "",
            "text": pending_topic({"material": material}, 140),
            "topics": [],
        }]
    card = {
        "at": now.isoformat(timespec="seconds"),
        "name": _clean(name, 20),
        "call": _clean(call, 20),
        "topic": topic,
        "next_ask": _clean(message, 60) if _question(message) else "",
        "mood": _clean(mood, 12),
        "offer": {
            "id": f"{uid_int}:{int(now.timestamp())}",
            "at": now.isoformat(timespec="seconds"),
            "owner": uid_int,
            "status": "open",
            "source": _clean(source, 20),
            "text": _clean(message, 120),
            "material": _clean(material or topic, 140),
            "materials": points,
            "topics": [str(t) for t in (points[0].get("topics") if points else []) or []][:8],
        },
    }
    book = store.state.setdefault("continuity", {})
    if not isinstance(book, dict):
        book = {}
        store.state["continuity"] = book
    book[str(uid_int)] = card
    if len(book) > MAX_OWNERS:
        ordered = sorted(
            book.items(),
            key=lambda pair: str((pair[1] or {}).get("at") or ""),
        )
        for key, _ in ordered[: len(book) - MAX_OWNERS]:
            book.pop(key, None)
    try:
        if callable(getattr(store, "save_state", None)):
            store.save_state()
    except Exception as exc:  # noqa: BLE001
        _se.handle("continuity.py::note_proactive::1", exc, level="silent")
    return card


def remember(
    store: Any,
    uid: int,
    history: list[dict[str, Any]],
    query: str,
    reply: str,
    now: datetime | None = None,
    *,
    name: str = "",
    call: str = "",
    mood: str = "",
    pending: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """把这一轮收成一张交接卡，存在 `state["continuity"]` 里。"""
    try:
        uid_int = int(uid or 0)
    except (TypeError, ValueError):
        return None
    if uid_int <= 0:
        return None
    now = now or datetime.now()
    topic = _topic(history, query, pending=pending)
    # 只记「这一轮她最后问出口的那句」。如果这一轮她没问，就不硬塞旧问题——
    # 对方可能已经答过了，再拿出来会像没听懂。
    ask = _clean(reply, 60) if _question(reply) else ""
    card = {
        "at": now.isoformat(timespec="seconds"),
        "name": _clean(name, 20),
        "call": _clean(call, 20),
        "topic": topic,
        "next_ask": ask,
        "mood": _clean(mood, 12),
    }
    if not (card["topic"] or card["next_ask"]):
        return None
    book = store.state.setdefault("continuity", {})
    if not isinstance(book, dict):
        book = {}
        store.state["continuity"] = book
    book[str(uid_int)] = card
    # 只留最近 8 个聊天对象，别让 long tail 把 state 撑大。
    if len(book) > MAX_OWNERS:
        ordered = sorted(
            book.items(),
            key=lambda pair: str((pair[1] or {}).get("at") or ""),
        )
        for key, _ in ordered[: len(book) - MAX_OWNERS]:
            book.pop(key, None)
    return card


def _last_message_at(history: list[dict[str, Any]] | None) -> datetime | None:
    """最近一条真实对话的时间；history 里没有时间就返回 None。"""
    for item in reversed(history or []):
        raw = str(item.get("ts") or item.get("at") or "").strip()
        if not raw:
            continue
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            continue
    return None


def opening_note(
    store: Any,
    uid: int,
    now: datetime | None = None,
    *,
    name: str = "",
    call: str = "",
    history: list[dict[str, Any]] | None = None,
) -> str:
    """隔了 2 小时以上再开口时，给一句「接着上次」。

    这里有个容易踩的坑：交接卡只在**用户发言触发的一轮**结束时更新，
    机器人自己主动发的那句不会更新它。如果只按卡片时间判断，会出现
    “她 10 秒前刚主动问过一句，这一轮却把 40 分钟前的旧话题当成‘上次停在这里’”，
    于是「你说」被接成「嗯，你说，鱼听着」。所以先看真实 history 的最后一条：
    只要对话其实没断，就不要注入旧交接卡。
    """
    if not adaptive.bound():
        return ""
    try:
        uid_int = int(uid or 0)
        card = (store.state.get("continuity") or {}).get(str(uid_int)) or {}
        at = datetime.fromisoformat(str(card.get("at") or ""))
    except (TypeError, ValueError, AttributeError):
        return ""
    if not card:
        return ""
    now = now or datetime.now()
    age = now - at
    if age < timedelta(0):
        # 时钟回拨/未来时间：别硬接一段还没发生的事。
        return ""
    gap_minutes = adaptive._minutes(adaptive.signals(), kind="gap")
    # 机器人刚主动说过话、或对方刚回过一句，也算“对话还在继续”，
    # 不能拿旧卡片把当前话轮盖掉。history 由调用方传入**不含当前这句**。
    recent_at = _last_message_at(history)
    if recent_at is not None and now - recent_at < timedelta(minutes=gap_minutes):
        return ""
    max_age_days = max(1.0, adaptive.memory_half_life_days() / 6.0)
    if age < timedelta(minutes=gap_minutes):
        return ""
    if age > timedelta(days=max_age_days):
        return ""
    who = _clean(name or card.get("name") or "", 20)
    how = _clean(call or card.get("call") or "", 20)
    topic = _clean(card.get("topic") or "", 60)
    ask = _clean(card.get("next_ask") or "", 60)
    if at.date() == now.date():
        when_word = "今天早些时候"
    elif at.date() == (now - timedelta(days=1)).date():
        when_word = "昨天"
    else:
        when_word = f"{at.month}月{at.day}日"
    lines = ["【接着上次】"]
    if who:
        lines.append(f"你正在和{who}" + (f"（{how}）" if how else "") + "说话。")
    if topic:
        lines.append(f"{when_word}你们停在这里：{topic}")
    if ask:
        lines.append(f"你本来想问他：{ask}")
    lines.append("先接上，不要重新自我介绍；不确定就问他，别编。")
    return "\n".join(lines)
