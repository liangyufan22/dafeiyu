"""群聊「慢慢插话」：先在旁边听，确认有对话圈，再一档一档往上挪。

为什么要有它（2026-11-06，阿明的原话）：
  「群里有人聊天的时候也会硬插」「我 @ 别人讲话，她也插一句，以为我是在跟她聊天」

以前的做法是：对**每一条**群消息独立掷一次骰子（`bot.group_reply_chance`，默认 0.15），
她既不知道「这句是说给谁的」，也不知道「这两个人正在聊」。于是要么答非所问，
要么在别人聊得正热的时候横插一句。

这里的模型是**台阶**，不是开关：

  台阶 0「旁听」  不说话，只记住他们在聊什么
  台阶 1「轻搭腔」等他们停手（有空隙）才附和一句自己的小事，不许提问、不许换话题
  台阶 2「补一句」她真知道点他们不知道的（记忆/知识命中）才补，最多一个问句
  台阶 3「正式聊」被 @ / 被回复 / 有人接了她的话，走正常的群聊逻辑

升级靠「有人接」，降级靠「没人接」：被接住就往上走一档，没人接就退一档并在
`ignore_cooldown_minutes` 内不再开口；连续两次没人接，这个话题她整段退场
`backoff_minutes` 分钟。

本模块是纯逻辑：不联网、不调模型、不读文件，只吃 history / state / 配置，方便单测。
"""

from __future__ import annotations

import math
import random
import re
from datetime import datetime, timedelta
from typing import Any

from . import adaptive

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "window": 8,                    # 看最近几条消息判断对话圈
    "min_turns": 3,                 # 至少几轮才叫"在聊"
    "gap_seconds": 12,              # 他们停手多少秒才允许搭腔
    "insert_per_hour": 4,           # 每小时最多插几次（全群范围）
    "max_inserts_per_circle": 2,    # 同一个对话圈最多插两次
    "stranger_need_known": False,   # 陌生人互聊要不要"有料"才允许搭腔（阿明已放宽）
    "step1_chance": 0.35,           # 有空隙时搭腔的概率
    "step2_chance": 0.8,            # 有料时补一句的概率
    "ignore_cooldown_minutes": 20,  # 没人接她之后多久不再开口
    "backoff_minutes": 30,          # 连续没人接，整段退场多久
    "battery_floor": 0.3,           # 社交电量低于这个，只能"有料"时开口
    "anchor_words": 2,              # 搭腔至少要带回他们说的几个词
    "warm_warmth": 0.7,             # 熟人门槛
    "hint_chars": 80,               # 提示词里"他们在聊什么"最多几个字
}

STEP_LABEL = {0: "旁听", 1: "轻搭腔", 2: "补一句", 3: "正式聊"}

STOP_WORDS = frozenset(
    "这个 那个 什么 怎么 就是 不是 可以 我们 你们 他们 她们 自己 一下 一个 没有 现在 刚才 "
    "然后 但是 因为 所以 如果 已经 还是 还有 知道 感觉 觉得 真的 其实 可能 应该 东西 时候 "
    "哈哈 呵呵 啊啊 嗯嗯 哦哦 谢谢 你好 好的 是的 对呀 算了 反正 而且 或者 不过 之类".split()
)

_ROLE_BOT = ("assistant", "bot")
_TOKEN_RE = re.compile(r"[\u4e00-\u9fa5]{2,}|[A-Za-z]{3,}")
_PUNCT_RE = re.compile(r"\s+")
_SIG_TEXT_LEN = 20


def _int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def settings(cfg: Any = None) -> dict[str, Any]:
    """读 `bot.group_turn`，缺项用默认值；坏值不抛异常。"""
    raw = {}
    try:
        got = cfg.get("bot.group_turn") if cfg is not None else None
        if isinstance(got, dict):
            raw = got
        elif got is not None:
            raw = {}
    except Exception:  # noqa: BLE001
        raw = {}
    out = dict(DEFAULTS)
    for key, default in DEFAULTS.items():
        if key not in raw:
            continue
        value = raw[key]
        if isinstance(default, bool):
            out[key] = bool(value)
        elif isinstance(default, int):
            out[key] = _int(value, default)
        elif isinstance(default, float):
            out[key] = _float(value, default)
        else:
            out[key] = value
    out["enabled"] = bool(out.get("enabled", True))
    for key in ("window", "min_turns", "insert_per_hour", "max_inserts_per_circle", "anchor_words"):
        out[key] = max(0, _int(out.get(key), DEFAULTS[key]))
    out["window"] = max(2, out["window"] or 8)
    out["gap_seconds"] = max(0.0, _float(out.get("gap_seconds"), DEFAULTS["gap_seconds"]))
    for key in ("step1_chance", "step2_chance"):
        out[key] = min(1.0, max(0.0, _float(out.get(key), DEFAULTS[key])))
    out["battery_floor"] = min(1.0, max(0.0, _float(out.get("battery_floor"), DEFAULTS["battery_floor"])))
    out["warm_warmth"] = min(1.0, max(0.0, _float(out.get("warm_warmth"), DEFAULTS["warm_warmth"])))
    # 2026-11-23：DEFAULTS 里的 0.35/0.8/4/2/0.3/12/3/8/30/20 不再作为运行时兜底。
    # 配置里没写、或者写的是 "auto"，都从这里按群活跃/电量/关系现算。
    try:
        from .auto_settings import AUTO_KEYS

        for key in list(out.keys()):
            dotted = f"bot.group_turn.{key}"
            if dotted in AUTO_KEYS:
                out[key] = adaptive.resolve_scalar(dotted, out[key])
    except Exception:  # noqa: BLE001  # silent-ok: auto 清单导入失败时保留原值
        return out
    return out


def _parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def is_bot_row(row: dict[str, Any], self_id: int = 0) -> bool:
    role = str(row.get("role") or "").lower()
    if role in _ROLE_BOT:
        return True
    uid = int(row.get("user_id") or 0)
    return bool(self_id and uid == self_id)


def tokens(text: str, *, limit: int = 24) -> list[str]:
    """切出像样的词：中文按连续汉字，英文按单词；滤掉口水词。"""
    out: list[str] = []
    for match in _TOKEN_RE.findall(str(text or "")):
        word = match.strip()
        if len(word) < 2:
            continue
        if word in STOP_WORDS:
            continue
        if word not in out:
            out.append(word)
        if len(out) >= limit:
            break
    return out


def _clean(text: str, limit: int = 60) -> str:
    text = _PUNCT_RE.sub(" ", str(text or "")).strip()
    return text[:limit]


def circle(
    history: list[dict[str, Any]],
    event: Any = None,
    self_id: int = 0,
    *,
    options: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """判断「现在是不是两个人在聊」。

    只有满足这几条才算：最近 window 条里至少有 min_turns 条是**不同两个人**在交替说、
    最后几条没有 @ 她、也没人在回答她。返回的 dict 里带 speakers / turns / anchor /
    topic / gap / last_ts，供 decide() 与提示词使用。
    """
    opt = options or DEFAULTS
    window = max(2, _int(opt.get("window"), 8))
    min_turns = max(1, _int(opt.get("min_turns"), 3))
    rows = [r for r in (history or []) if isinstance(r, dict) and str(r.get("text") or "").strip()]
    tail = rows[-window:]
    now = now or datetime.now()

    speakers: list[int] = []
    names: dict[int, str] = {}
    turns = 0
    for row in tail:
        if is_bot_row(row, self_id):
            continue
        uid = int(row.get("user_id") or 0)
        if not uid:
            continue
        turns += 1
        if uid not in speakers:
            speakers.append(uid)
            names[uid] = str(row.get("name") or uid)

    last_ts = None
    for row in reversed(tail):
        last_ts = _parse_ts(row.get("ts"))
        if last_ts:
            break
    gap = None
    if last_ts:
        gap = max(0.0, (now - last_ts).total_seconds())

    called_her = False
    for row in tail[-3:]:
        ats = row.get("at_targets") or []
        try:
            if self_id and self_id in {int(x) for x in ats}:
                called_her = True
                break
        except (TypeError, ValueError):
            continue

    anchor: list[str] = []
    for row in tail[-3:]:
        if is_bot_row(row, self_id):
            continue
        for word in tokens(row.get("text") or "", limit=8):
            if word not in anchor:
                anchor.append(word)
    anchor = anchor[:6]

    topic = ""
    for row in reversed(tail):
        if is_bot_row(row, self_id):
            continue
        text = _clean(row.get("text") or "", _int(opt.get("hint_chars"), 80))
        if len(text) >= 4:
            topic = text
            break

    active = bool(len(speakers) >= 2 and turns >= min_turns and not called_her)
    return {
        "active": active,
        "speakers": speakers,
        "names": names,
        "turns": turns,
        "window": len(tail),
        "anchor": anchor,
        "topic": topic,
        "topic_words": tokens(topic, limit=4),
        "gap": gap,
        "last_ts": last_ts.isoformat(timespec="seconds") if last_ts else "",
        "called_her": called_her,
        "signature": "|".join(str(x) for x in sorted(speakers)) + f"#{len(anchor)}",
    }


def _slot(state: Any, gid: int) -> dict[str, Any] | None:
    """取/建这个群的台阶记录（存在 store.state["group_turn"] 里）。"""
    if not isinstance(state, dict):
        return None
    book = state.get("group_turn")
    if not isinstance(book, dict):
        book = {}
        state["group_turn"] = book
    slot = book.get(str(gid))
    if not isinstance(slot, dict):
        slot = {}
        book[str(gid)] = slot
    return slot


def slot_of(state: Any, gid: int) -> dict[str, Any]:
    return _slot(state, gid) or {}


def step_of(state: Any, gid: int) -> int:
    slot = _slot(state, gid) or {}
    return max(0, min(3, _int(slot.get("step"), 0)))


def _hour_key(now: datetime) -> str:
    return now.strftime("%Y-%m-%dT%H")


def inserts_last_hour(state: Any, gid: int, now: datetime) -> int:
    slot = _slot(state, gid) or {}
    stamps = [s for s in (slot.get("inserts") or []) if isinstance(s, str)]
    key = _hour_key(now)
    kept = [s for s in stamps if s.startswith(key)]
    slot["inserts"] = kept[-20:]
    return len(kept)


def inserts_in_circle(state: Any, gid: int, signature: str) -> int:
    slot = _slot(state, gid) or {}
    if str(slot.get("circle_sig") or "") != str(signature or ""):
        return 0
    return max(0, _int(slot.get("circle_inserts"), 0))


def cooling(state: Any, gid: int, now: datetime) -> float:
    """还要冷却多少秒（>0 表示现在别开口）。"""
    slot = _slot(state, gid) or {}
    for key in ("muted_until", "cooldown_until"):
        until = _parse_ts(slot.get(key))
        if until and now < until:
            return (until - now).total_seconds()
    return 0.0


def decide(
    info: dict[str, Any],
    event: Any = None,
    *,
    state: Any = None,
    gid: int = 0,
    cfg: Any = None,
    warmth: float = 0.55,
    known_hit: bool = False,
    battery: float = 0.7,
    mood: float = 0.5,
    now: datetime | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """这一步该不该开口。

    返回值：{"step": 0..3, "speak": bool, "why": 人话原因, "anchor": [...]}
    `why` 会写进日志和控制台，方便事后问"她刚才为什么没接"。
    """
    opt = settings(cfg)
    now = now or datetime.now()
    rnd = rng or random

    if not opt["enabled"]:
        return {"step": 0, "speak": False, "why": "群聊插话关掉了", "anchor": []}
    if not info.get("active"):
        return {"step": 0, "speak": False, "why": "没有在聊（不像两个人的对话）", "anchor": []}

    anchor = list(info.get("anchor") or [])
    step = step_of(state, gid) if state is not None else 0
    if step >= 3:
        return {"step": 3, "speak": True, "why": "已经被他们接进去了", "anchor": anchor}

    wait = cooling(state, gid, now) if state is not None else 0.0
    if wait > 0:
        return {
            "step": step,
            "speak": False,
            "why": f"刚插过没人接，还要安静 {int(math.ceil(wait / 60))} 分钟",
            "anchor": anchor,
        }

    if state is not None:
        if inserts_last_hour(state, gid, now) >= opt["insert_per_hour"]:
            return {"step": step, "speak": False, "why": "这个钟头说得够多了", "anchor": anchor}
        if inserts_in_circle(state, gid, info.get("signature") or "") >= opt["max_inserts_per_circle"]:
            return {"step": step, "speak": False, "why": "这一轮我已经插过话了", "anchor": anchor}

    gap = info.get("gap")
    gap = None if gap is None else float(gap)
    has_gap = gap is not None and gap >= float(opt["gap_seconds"])
    warm = float(warmth or 0)

    # 台阶 2：她真知道点他们不知道的——这条最值钱，优先
    if known_hit:
        if warm < float(opt["warm_warmth"]) and opt["stranger_need_known"] and not has_gap:
            return {"step": step, "speak": False, "why": "他们聊得很热，先不插", "anchor": anchor}
        chance = opt["step2_chance"] * (0.85 + 0.3 * warm)
        if float(battery) < float(opt["battery_floor"]):
            chance *= 0.5
        if rnd.random() > min(1.0, chance):
            return {"step": step, "speak": False, "why": "有料但今天不想多嘴", "anchor": anchor}
        return {"step": 2, "speak": True, "why": "这事我知道点别的", "anchor": anchor}

    # 台阶 1：等空隙，附和一句
    if not has_gap:
        return {"step": step, "speak": False, "why": "他们正在说话，等他们停手", "anchor": anchor}
    if float(battery) < float(opt["battery_floor"]):
        return {"step": step, "speak": False, "why": "今天社交电量低，先听着", "anchor": anchor}
    if opt["stranger_need_known"] and warm < float(opt["warm_warmth"]):
        return {"step": step, "speak": False, "why": "不熟的人聊天，只听", "anchor": anchor}
    chance = opt["step1_chance"] * (0.7 + 0.6 * warm)
    if float(mood) < 0.3:
        chance *= 0.6
    if rnd.random() > min(1.0, chance):
        return {"step": step, "speak": False, "why": "有空隙但没接上话", "anchor": anchor}
    return {"step": 1, "speak": True, "why": "他们停了一下，可以搭一句", "anchor": anchor}


def hint(info: dict[str, Any], decision: dict[str, Any], *, owner_name: str = "") -> str:
    """给模型看的说明段：谁在跟谁聊、你在第几档、能做什么不能做什么。"""
    step = _int(decision.get("step"), 0)
    if step <= 0:
        return ""
    names = info.get("names") or {}
    who = "、".join(str(v) for v in list(names.values())[:3]) or "群里几个人"
    topic = str(info.get("topic") or "").strip()
    anchor = "、".join(list(decision.get("anchor") or [])[:4])
    lines = [
        "【你旁边正在聊的那种】",
        f"现在是{who}在互相说话，{owner_name or '阿明'}不是对你说的，也没人叫你。"
        if step < 3
        else f"你已经被{who}接进话题里了。",
    ]
    if topic:
        lines.append(f"他们在聊：{topic[:60]}")
    if anchor:
        lines.append(f"他们用到的词：{anchor}（你说话时带上其中一个，才像在接他们）")
    if step == 1:
        lines += [
            "你可以插一句附和——就说一句你自己的小经历或感受，二十个字以内；",
            "不许提问，不许把话题拐到你自己最近在看的东西上，说完就停下等他们。",
        ]
    elif step == 2:
        lines += [
            "你确实知道点他们不知道的，可以补一句（四十个字以内，最多一个问句）；",
            "先说清你补的是哪件事，别一上来就换话题。",
        ]
    else:
        lines.append("正常说话就行。")
    return "\n".join(lines)


def note_spoke(state: Any, gid: int, decision: dict[str, Any], info: dict[str, Any], now: datetime) -> None:
    """记一笔「我插话了」：台阶、这一圈第几次、本小时第几次。"""
    slot = _slot(state, gid)
    if slot is None:
        return
    step = max(1, min(2, _int(decision.get("step"), 1)))
    sig = str(info.get("signature") or "")
    if str(slot.get("circle_sig") or "") != sig:
        slot["circle_sig"] = sig
        slot["circle_inserts"] = 0
    slot["circle_inserts"] = _int(slot.get("circle_inserts"), 0) + 1
    slot["step"] = step
    slot["spoke_at"] = now.isoformat(timespec="seconds")
    slot["spoke_text"] = str(decision.get("why") or "")
    slot["spoke_anchor"] = list(decision.get("anchor") or [])[:4]
    stamps = [s for s in (slot.get("inserts") or []) if isinstance(s, str)]
    stamps.append(now.isoformat(timespec="seconds"))
    slot["inserts"] = stamps[-20:]
    slot.pop("muted_until", None)


def note_taken(state: Any, gid: int, now: datetime) -> int:
    """有人接了她的话（回她、@她、顺着她说）→ 台阶 +1。返回新台阶。"""
    slot = _slot(state, gid)
    if slot is None:
        return 0
    step = min(3, _int(slot.get("step"), 0) + 1)
    slot["step"] = step
    slot["taken_at"] = now.isoformat(timespec="seconds")
    slot["ignored"] = 0
    slot.pop("cooldown_until", None)
    slot.pop("muted_until", None)
    return step


def note_ignored(state: Any, gid: int, now: datetime, cfg: Any = None) -> int:
    """插了没人接 → 退一档 + 进冷却；连着两次退场。返回新台阶。"""
    opt = settings(cfg)
    slot = _slot(state, gid)
    if slot is None:
        return 0
    ignored = _int(slot.get("ignored"), 0) + 1
    slot["ignored"] = ignored
    step = max(0, _int(slot.get("step"), 0) - 1)
    slot["step"] = step
    if ignored >= 2:
        slot["muted_until"] = (
            now + timedelta(minutes=float(opt["backoff_minutes"]))
        ).isoformat(timespec="seconds")
        slot["ignored"] = 0
    else:
        slot["cooldown_until"] = (
            now + timedelta(minutes=float(opt["ignore_cooldown_minutes"]))
        ).isoformat(timespec="seconds")
    return step


def reset_circle(state: Any, gid: int) -> None:
    """话题换了：台阶归零、重新旁听（保留冷却，别一换话题就复活）。"""
    slot = _slot(state, gid)
    if slot is None:
        return
    slot["step"] = 0
    slot["circle_sig"] = ""
    slot["circle_inserts"] = 0


def anchor_ok(text: str, anchor: list[str], *, need: int = 2) -> bool:
    """搭腔有没有接上他们的词（太少就说明她在自说自话）。"""
    words = [w for w in (anchor or []) if w]
    if not words:
        return True
    body = str(text or "")
    hit = sum(1 for w in words if w and w in body)
    return hit >= max(1, min(int(need or 1), len(words)))


def snapshot(
    state: Any,
    gid: int,
    history: list[dict[str, Any]],
    *,
    self_id: int = 0,
    cfg: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """给控制台看的一格：现在在聊什么、她在第几档、为什么没说话。"""
    opt = settings(cfg)
    now = now or datetime.now()
    info = circle(history, None, self_id, options=opt, now=now)
    decision = decide(info, None, state=state, gid=gid, cfg=cfg, now=now)
    slot = slot_of(state, gid)
    return {
        "gid": gid,
        "enabled": opt["enabled"],
        "step": int(decision.get("step") or 0),
        "step_label": STEP_LABEL.get(int(decision.get("step") or 0), "旁听"),
        "active": bool(info.get("active")),
        "speakers": [str(v) for v in list((info.get("names") or {}).values())[:3]],
        "topic": info.get("topic") or "",
        "gap": info.get("gap"),
        "why": decision.get("why") or "",
        "inserts_hour": inserts_last_hour(state, gid, now),
        "inserts_circle": inserts_in_circle(state, gid, info.get("signature") or ""),
        "cooling_seconds": int(math.ceil(cooling(state, gid, now))),
        "ignored": _int(slot.get("ignored"), 0),
        "spoke_at": slot.get("spoke_at") or "",
        "taken_at": slot.get("taken_at") or "",
        "anchor": list(info.get("anchor") or [])[:4],
    }