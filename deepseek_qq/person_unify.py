"""把外层名片（people.json）同步进内层个人记忆库，两层合一。

以前是两套：
- 外层 `data/memory/people.json`：597 个人、54 个学过、每人最多 10 条 fact；
- 内层 `data/memory_people/<qq>/memory/`：134 个目录、347 条 fact。
两边没有共同主键，只在"学成的那一刻"同步后 3 条 —— 所以同一个人，
私聊里记得的和群里名片上写的能对不上。

这个模块只做一件事：把名片上的 impression / relation / facts **单向**搬进个人库
（个人库是唯一真相，名片以后只当缓存）。重复调用不会重复写：
`add_fact` 自带 `_similar` 合并，且这里先用 `_has` 判一遍。
"""
from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

MAX_FACTS = 10


def _has(bank: Any, text: str) -> bool:
    key = str(text or "").strip()
    if not key:
        return True
    for item in getattr(bank, "facts", []) or []:
        if str(item.get("text") or "").strip() == key:
            return True
    return False


def sync_card(hub: Any, qq: int, people: Any, *, now=None) -> dict:
    """把一个人的名片搬进他的个人库；返回 {qq, added, skipped}。"""
    out = {"qq": int(qq), "added": 0, "skipped": 0}
    if hub is None or people is None:
        return out
    try:
        profile = people.get(int(qq)) or {}
    except Exception:  # noqa: BLE001
        return out
    if not profile:
        return out
    texts: list[str] = []
    impression = str(profile.get("impression") or "").strip()
    relation = str(profile.get("relation") or "").strip()
    name = str(profile.get("name") or "").strip()
    if impression:
        texts.append(impression)
    if relation:
        texts.append(f"关系：{relation}")
    for fact in list(profile.get("facts") or [])[:MAX_FACTS]:
        text = str(fact or "").strip()
        if text:
            texts.append(text)
    if not texts:
        return out
    try:
        scope = hub.person_scope(int(qq))
    except Exception:  # noqa: BLE001
        return out
    if not scope:
        return out
    bank = getattr(scope, "bank", None)
    if bank is None:
        return out
    for text in texts:
        if _has(bank, text):
            out["skipped"] += 1
            continue
        try:
            # add_fact 只有 (text, category, importance, source, origin)，没有 topics
            bank.add_fact(text, importance=0.55, source="people_card")
            out["added"] += 1
        except Exception as exc:  # noqa: BLE001
            log.debug("名片同步失败 qq=%s: %s", qq, exc)
            out["skipped"] += 1
    if out["added"]:
        try:
            bank._save_all()
        except Exception:  # noqa: BLE001
            log.debug("名片同步后保存失败 qq=%s", qq)
    return out


BACK_SOURCES = ("person_lazy", "group", "hub", "act")


def merge_back(hub: Any, qq: int, people: Any, *, now=None, limit: int = 6) -> dict:
    """反向：个人库里（lazy / 群聊提炼 / 动作）学到的，回写名片 facts。

    以前只有名片 → 个人库一个方向，所以"她在私聊里学到的"永远不进档案页。
    """
    out = {"qq": int(qq), "added": 0, "skipped": 0}
    if hub is None or people is None:
        return out
    try:
        scope = hub.person_scope(int(qq))
    except Exception:  # noqa: BLE001
        return out
    bank = getattr(scope, "bank", None) if scope else None
    if bank is None:
        return out
    try:
        profile = people.get(int(qq)) or {}
    except Exception:  # noqa: BLE001
        return out
    if not profile:
        return out
    have = [str(x or "").strip() for x in (profile.get("facts") or [])]
    seen = {x for x in have if x}
    fresh: list[str] = []
    try:
        rows = list(getattr(bank, "facts", []) or [])
    except Exception:  # noqa: BLE001
        rows = []
    for row in reversed(rows):
        if not isinstance(row, dict):
            continue
        if str(row.get("source") or "") not in BACK_SOURCES:
            continue
        text = str(row.get("text") or "").strip()
        if not text or text in seen:
            continue
        try:
            from . import people_gate

            ok, cleaned = people_gate.gate(text, 100, kind="fact")
        except Exception:  # noqa: BLE001
            ok, cleaned = True, text
        if not ok or not cleaned:
            out["skipped"] += 1
            continue
        fresh.append(cleaned)
        seen.add(text)
        if len(fresh) >= max(1, int(limit)):
            break
    if not fresh:
        return out
    merged = (have + fresh)[-MAX_FACTS:]
    try:
        if people.remember(int(qq), facts=fresh, now=now):
            out["added"] = len(fresh)
    except Exception as exc:  # noqa: BLE001
        log.debug("回写名片失败 qq=%s: %s", qq, exc)
    if not out["added"]:
        out["skipped"] += len(fresh)
    _ = merged
    return out


def sync_all(hub: Any, people: Any, *, limit: int = 200) -> dict:
    """批量同步（按消息数从多到少）。"""
    total = {"people": 0, "added": 0, "skipped": 0}
    # export() 只给前 50 条且是列表，这里要全量，直接读内部字典
    cards = getattr(people, "people", None)
    if not isinstance(cards, dict):
        cards = {}
    rows = []
    for qq, profile in (cards or {}).items():
        if not isinstance(profile, dict):
            continue
        if profile.get("is_owner"):
            continue
        count = int(profile.get("message_count") or 0)
        if count < 3:
            continue
        rows.append((count, int(qq)))
    rows.sort(reverse=True)
    for _, qq in rows[:limit]:
        got = sync_card(hub, qq, people)
        total["people"] += 1
        total["added"] += got["added"]
        total["skipped"] += got["skipped"]
    return total
