"""别复读：记着她最近说过什么，同一句话不连着说第二遍。

2026-11-06：阿明说"最近重复的话好多"。查日志是真的——同一句垫场话（"等下哦，
我刚才走神了"）3 天里出现 32 次，同一句"刚刷到个视频…"换了 5 个人各说一遍。
模型自己没有"我刚说过什么"的记忆，提示词里也没有这块，于是同样的处境就吐出同样的句子。

这里做两件事，都不额外花钱：
1. `prompt_hint()` 把最近说过的话写进提示词（"别重复、别同一个开头"），让它自己避开；
2. `dup_of()` 在出口再兜一层：真的一样就换个说法，群里干脆不说（说两遍同一句最伤）。

只用标准库，纯函数式，好测。
"""
from __future__ import annotations

import random
import re
from datetime import datetime, timedelta
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
from . import topic_guard

LOG_KEY = "say_log"
LOG_MAX = 30
# 私聊主动开口单独留一份：群聊流量大，30 条的 say_log 会被群消息冲掉，
# 结果跨天的“群里……/喂爸爸……”开场白查不到历史，去重形同虚设。
PRIVATE_LOG_KEY = "private_say_log"
PRIVATE_LOG_MAX = 40
HINT_LIMIT = 6
HINT_CHARS = 46

# 括号动作/颜文字、"嗯，"这类纯语气开头，比较重复前先抹掉
_KAOMOJI = re.compile(r"[(（][^()（）]{1,18}[)）]")
_PUNCT = re.compile(r"[\s，。、！？!?,.~～…—-]+")
_OPENERS = ("嗯，", "唔，", "欸，", "诶嘿，", "噢，")


def norm(text: str) -> str:
    """去掉颜文字、标点、空格，只留下"说了什么"。"""
    body = _KAOMOJI.sub("", str(text or ""))
    return _PUNCT.sub("", body)


def _parse_at(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)[:19])
    except Exception:  # noqa: BLE001
        return None


def recent(
    state: dict[str, Any],
    now: datetime | None = None,
    *,
    hours: float = 6.0,
    limit: int = HINT_LIMIT,
    scope: str | None = None,
) -> list[dict[str, Any]]:
    """最近说过的话。

    scope="private" 时优先读私聊专用日志，避免群聊把私聊记录挤出窗口；
    旧数据没有 private_say_log 时，回退到 say_log 再按 scope 过滤。
    """
    now = now or datetime.now()
    span = timedelta(hours=float(hours))
    source = list(state.get(PRIVATE_LOG_KEY) or []) if scope == "private" else []
    if not source:
        source = list(state.get(LOG_KEY) or [])
    rows = []
    for item in source:
        if not isinstance(item, dict):
            continue
        at = _parse_at(item.get("at"))
        text = str(item.get("text") or "").strip()
        if not text or at is None:
            continue
        if now - at > span:
            continue
        row_scope = str(item.get("scope") or "")
        if scope and row_scope and row_scope != scope:
            continue
        rows.append({"text": text, "at": at, "scope": row_scope})
    rows.sort(key=lambda r: r["at"], reverse=True)
    return rows[: max(1, int(limit))]


def _bigrams(text: str) -> set[str]:
    body = norm(text)
    if len(body) < 2:
        return {body} if body else set()
    return {body[i : i + 2] for i in range(len(body) - 1)}


def similar(a: str, b: str, *, threshold: float = 0.8) -> bool:
    """是否算"同一句话"：一字不差，或者字面几乎一样。"""
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ga, gb = _bigrams(a), _bigrams(b)
    if not ga or not gb:
        return False
    overlap = len(ga & gb) / max(1, min(len(ga), len(gb)))
    return overlap >= threshold


def dup_of(text: str, state: dict[str, Any], now: datetime | None = None, *, hours: float = 6.0, scope: str | None = None) -> str:
    """跟最近说过的撞车了就把撞上的那句返回（便于日志），没有返回空串。

    太短的不算（"好嘞""嗯"这种本来就会重复，拦掉反而假）。
    """
    if len(norm(text)) < 6:
        return ""
    for row in recent(state, now, hours=hours, limit=10, scope=scope):
        if similar(text, row["text"]):
            return row["text"]
    return ""


def note(
    text: str,
    state: dict[str, Any],
    now: datetime | None = None,
    *,
    scope: str = "chat",
    anchor: str = "",
    kind: str = "",
    topics: Any = None,
) -> None:
    body = str(text or "").strip()
    if len(norm(body)) < 2:
        return
    now = now or datetime.now()
    rows = [r for r in list(state.get(LOG_KEY) or []) if isinstance(r, dict)]
    row: dict[str, Any] = {
        "text": body[:120],
        "at": now.isoformat(timespec="seconds"),
        "scope": str(scope or "chat"),
    }
    if anchor:
        row["anchor"] = str(anchor)[:60]
    if kind:
        row["kind"] = str(kind)[:16]
    if topics:
        try:
            row["topics"] = [str(t) for t in list(topics)[:8]]
        except Exception as exc:  # noqa: BLE001
            _se.handle("variety.py::note::1", exc, level="silent")
    rows.append(row)
    state[LOG_KEY] = rows[-LOG_MAX:]
    if str(scope or "") == "private":
        private_rows = [r for r in list(state.get(PRIVATE_LOG_KEY) or []) if isinstance(r, dict)]
        private_rows.append(dict(row))
        state[PRIVATE_LOG_KEY] = private_rows[-PRIVATE_LOG_MAX:]


def anchor_used(anchor: str, state: dict[str, Any], now: datetime | None = None, *, hours: float = 24.0) -> str:
    """这个由头最近是不是已经用过了（用过就返回当时那句话，好写日志）。

    2026-11-07：她连着三天拿"毛毛雨"当开场，`dup_of()` 挡不住——
    因为字面不一样，讲的是同一件事。所以按**锚点**再拦一道。
    """
    key = str(anchor or "").strip()
    if not key:
        return ""
    now = now or datetime.now()
    span = timedelta(hours=float(hours))
    for row in list(state.get(LOG_KEY) or []):
        if not isinstance(row, dict) or str(row.get("anchor") or "") != key:
            continue
        at = _parse_at(row.get("at"))
        if at is not None and now - at <= span:
            return str(row.get("text") or "")
    return ""


def topic_conflict(
    text: str,
    state: dict[str, Any],
    now: datetime | None = None,
    *,
    hours: float = 24.0,
    threshold: float = 0.42,
    scope: str | None = None,
) -> str:
    """跟最近说过的话是不是在讲"同一件事"（不是同一句）。撞了就返回撞上的那句。"""
    from . import voice_topics

    body = str(text or "").strip()
    if len(norm(body)) < 10:
        return ""
    now = now or datetime.now()
    span = timedelta(hours=float(hours))
    for row in recent(state, now, hours=hours, limit=12, scope=scope):
        at = row["at"]
        if now - at > span:
            continue
        if voice_topics.same_topic(body, row["text"], threshold=threshold):
            return row["text"]
    return ""


# 固定开场白：同一个开头连着出现，比“同一件事”更像复读。
# 2026-12-08：她一天里反复“群里……”“喂爸爸……”“刚在B站看了……”，
# topic_conflict 抓不住（事情不同、字面不同），但用户一眼就看出是模板。
_OPENER_PREFIXES = (
    "群里", "刚在", "刚刷", "刚看", "刚翻", "刚有",
    "喂爸", "爸爸", "爸，", "爸—", "爸-",
)


def opener_conflict(
    text: str,
    state: dict[str, Any],
    now: datetime | None = None,
    *,
    hours: float = 48.0,
    scope: str | None = "private",
    limit: int = 8,
) -> str:
    """最近几条是不是同一个固定开头；撞了返回撞上的那句。

    只拦“开头模板”，不拦正常语气词；太短的句子不拦，避免把“嗯”也算复读。
    """
    body = str(text or "").strip()
    if len(norm(body)) < 4:
        return ""
    head = norm(body)[:4]
    for row in recent(state, now, hours=hours, limit=limit, scope=scope):
        other = norm(row["text"])[:4]
        if not other or len(other) < 2:
            continue
        if head == other:
            return row["text"]
        for prefix in _OPENER_PREFIXES:
            if head.startswith(prefix) and other.startswith(prefix):
                return row["text"]
    return ""


def vary(text: str, kaomoji: list[str] | None = None, rng: random.Random | None = None) -> str:
    """撞车了换个说法：能换颜文字就换，否则换个语气词开头。

    2026-11-17 修：以前最后一行是 `return "换个说法——" + body if False else body`
    （死代码，永远原样返回）。撞车 + 本来就用语气词开头时，等于"改写没成功"，
    上层只好把整句丢掉——她又一次"不说话"。现在换一个不同的语气词，
    实在换不出来才返回空串让上层认命。
    """
    rng = rng or random.Random()
    body = str(text or "").strip()
    pools = [k for k in (kaomoji or []) if k and k in body]
    if pools:
        others = [k for k in (kaomoji or []) if k not in body]
        if others:
            return body.replace(pools[0], rng.choice(others), 1)
    used = [o for o in _OPENERS if body.startswith(o)]
    if used:
        # 已经是语气词开头：换成另一个没在用的语气词，别原样返回
        fresh = [o for o in _OPENERS if o not in used]
        if fresh:
            return rng.choice(fresh) + body[len(used[0]):]
        return ""
    return rng.choice(_OPENERS) + body


def prompt_hint(
    state: dict[str, Any],
    now: datetime | None = None,
    *,
    limit: int = HINT_LIMIT,
    scope: str | None = None,
) -> str:
    """塞进提示词的那一小块：你刚说过什么，别再一模一样地说。"""
    rows = recent(state, now, limit=limit, scope=scope)
    # 她自己的游戏旧话不能当“别重复”的样本：越提醒越容易把 2048 带回嘴里。
    rows = [row for row in rows if not topic_guard.is_game_echo(row.get("text") or "")]
    if not rows:
        return ""
    lines = []
    for row in rows:
        body = row["text"].replace("\n", " ").strip()
        lines.append("- " + (body[:HINT_CHARS] + ("…" if len(body) > HINT_CHARS else "")))
    return (
        "【你刚说过的】\n"
        "你自己最近说过这些，别照抄、也别换个词说同一件事：\n"
        + "\n".join(lines)
    )