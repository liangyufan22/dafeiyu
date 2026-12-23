"""把共享人物图拼成"她现在看见的这段上下文"。

分四块，顺序固定，越靠后越次要（超预算时从后往前丢）：

    【你现在看见的人】      说话的人 + 主人身份卡 + 跟他有关的几个人
    【他们之间的关系】      这些人之间谁跟谁有关系（同事/常一起说话/主仆…）
    【关于他们的事（可以说）】按当前听众过滤后的事实
    【这个群的近况】        群里谁最活跃、群氛围

为什么要单开一层：`memory_bank.context_for_prompt()` 负责"她自己的记忆"（自传体），
这一层负责"关于别人的事"（关系网）。两者注入位置不同、预算不同、过滤规则也不同
（记忆按作用域，关系网按听众）。

预算默认 800 字符，由 `prompt_budget` 的 extra 槽提供；超了从【群的近况】往回丢，
**主人身份卡永不丢**——那是她认主的根。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from . import social_graph as sg
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

DEFAULT_BUDGET = 800
MIN_BUDGET = 200
MAX_PEOPLE = 4          # 【你现在看见的人】最多列几个
MAX_FACTS = 8           # 【关于他们的事】最多几条
MAX_REL_LINES = 6

DEFAULT_LENS = {"name": "阿明", "call": "爸爸"}


def _owner_public_line(graph: Any, lens: dict | None, *, owner_ids: set[str], now: datetime | None = None) -> str:
    """他不在说话时，群里能说出口的那一两句（全公开档）。"""
    conf = lens or DEFAULT_LENS
    name = str(conf.get("name") or DEFAULT_LENS["name"])
    call = str(conf.get("call") or DEFAULT_LENS["call"])
    main = ""
    for oid in owner_ids:
        try:
            card = graph.card(oid, audience="group", now=now)
        except Exception:  # noqa: BLE001
            continue
        if card and card.get("name"):
            main = oid
            break
    facts: list[str] = []
    if main:
        try:
            for item in graph.facts(f"p:{main}", audience="group", limit=6, now=now):
                if item.get("kind") == "identity":
                    continue
                body = _clip(item.get("text"), 46)
                if body:
                    facts.append(body)
                if len(facts) >= 2:
                    break
        except Exception as exc:  # noqa: BLE001
            _se.handle("social_context.py::_owner_public_line::1", exc, level="silent")
    mine = {}
    if main:
        try:
            mine = (conf.get("profiles") or {}).get(str(main)) or {}
        except AttributeError:
            mine = {}
    name = str((mine or {}).get("name") or name)
    call = str((mine or {}).get("call") or call)
    pronoun = str((mine or {}).get("pronoun") or "他")
    line = f"【群里的主人】{name} 是我主人，我喊{pronoun}「{call}」——这层关系{pronoun}允许公开，谁问都能说。"
    if facts:
        line += "\n- " + "；".join(facts)
    return line


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rstrip() + "…"


def _blocksite(graph: sg.SocialGraph, now: datetime, *, query: str, speaker_uid: int | str | None,
               group_id: int | str | None, audience: str, lens: dict[str, Any] | None) -> list[tuple[str, str]]:
    lens = lens or DEFAULT_LENS
    blocks: list[tuple[str, str]] = []
    people: list[dict[str, Any]] = []

    # ---------- 0 跳：说话的人 ----------
    speaker_line = ""
    if speaker_uid:
        try:
            card = graph.card(speaker_uid, audience=audience, now=now)
        except Exception as exc:  # noqa: BLE001
            log.debug("取说话人档案失败：%s", exc)
            card = {}
        if card:
            name = card.get("name") or str(speaker_uid)
            mine = {}
            try:
                mine = (lens.get("profiles") or {}).get(str(speaker_uid)) or {}
            except AttributeError:
                mine = {}
            if mine:
                # 说话人是主人：写清楚"我怎么叫他 + 什么关系"，别只写笼统的"我主人"
                pronoun = str(mine.get("pronoun") or "他")
                call = str(mine.get("call") or "")
                rel_text = str(mine.get("relation") or "我的主人")
                tag = ""
                rel = f"我喊{pronoun}「{call}」，{rel_text}" if call else rel_text
            else:
                tag = "我主人" if card.get("is_owner") else ""
                rel = str((card.get("meta") or {}).get("relation") or "")
            extra = "、".join(x for x in (tag, rel) if x)
            speaker_line = f"- {name}（QQ {speaker_uid}）" + (f"：{extra}" if extra else "")
            people.append({"id": f"p:{speaker_uid}", "name": name})

    # ---------- 1 跳：同一个群的人 + 跟他有关系的人 ----------
    links: list[str] = []
    if group_id:
        try:
            mates = graph.group_people(group_id, exclude=[p["id"] for p in people], limit=MAX_PEOPLE)
        except Exception as exc:  # noqa: BLE001
            log.debug("取群成员失败：%s", exc)
            mates = []
        for item in mates:
            people.append({"id": item["id"], "name": item["name"]})
            links.append(f"- {item['name']}（在这个群说过话）")
    if speaker_uid and len(people) <= MAX_PEOPLE:
        try:
            neigh = graph.neighbors(speaker_uid, group=group_id, hops=1, limit=MAX_PEOPLE + 4, now=now)
        except Exception as exc:  # noqa: BLE001
            log.debug("取邻居失败：%s", exc)
            neigh = []
        for item in neigh:
            if not str(item["id"]).startswith("p:"):
                continue
            if any(p["id"] == item["id"] for p in people):
                continue
            rels = "、".join(_rel_word(r) for r in item["rels"][:2])
            people.append({"id": item["id"], "name": item["name"]})
            links.append(f"- {item['name']}（{rels}）")
            if len(people) > MAX_PEOPLE:
                break

    # 主人身份卡：他本人在场时才给（群里认主靠这段）
    card_text = ""
    owner_ids = {str(x) for x in _owner_ids(lens)}
    if speaker_uid and str(speaker_uid) in owner_ids:
        card_text = graph.identity_card(speaker_uid, lens=lens)

    head: list[str] = []
    if card_text:
        head.append(card_text)
        head.append("")
    elif audience in ("group", "shared") and owner_ids:
        # 2026-11-14 阶段二：他不在说话的时候，群里也得知道"她有个主人、叫什么、能喊什么"。
        # 只给公开档（identity + public 事实），私聊里的事一条都不许进来。
        try:
            line = _owner_public_line(graph, lens, owner_ids=owner_ids, now=now)
        except Exception as exc:  # noqa: BLE001
            log.debug("取主人公开信息失败：%s", exc)
            line = ""
        if line:
            head.append(line)
            head.append("")
    if speaker_line or links:
        head.append("【你现在看见的人】")
        if speaker_line:
            head.append(speaker_line)
        head.extend(links)
    if head:
        blocks.append(("people", "\n".join(head).strip()))

    # ---------- 关系 ----------
    if len(people) >= 2:
        try:
            rel_lines = _relation_lines(graph, people, group_id=group_id, now=now)
        except Exception as exc:  # noqa: BLE001
            log.debug("取关系失败：%s", exc)
            rel_lines = []
        if rel_lines:
            blocks.append(("relations", "【他们之间的关系】\n" + "\n".join(rel_lines)))

    # ---------- 事实：只讲"这几个人"的事，别扯到群里其他陌生人 ----------
    people_ids = {p["id"] for p in people[:MAX_PEOPLE]}
    name_of = {p["id"]: p["name"] for p in people}
    facts: list[dict[str, Any]] = []
    # 群里也要把 owner 档递给她（阿明 2026-11-14 决定：她知道、但不许说），
    # 所以检索时用 owner 档视野，取回来再按档位分成两块——一块"可以说"，一块"知道但不说"。
    look = "owner" if audience in ("group", "shared") else audience
    try:
        if query:
            for item in graph.search(query, audience=look, limit=MAX_FACTS * 2, now=now):
                if item.get("about") in people_ids:
                    facts.append(item)
    except Exception as exc:  # noqa: BLE001
        log.debug("检索事实失败：%s", exc)
    for pid in [p["id"] for p in people[:MAX_PEOPLE]]:
        if len(facts) >= MAX_FACTS:
            break
        try:
            for item in graph.facts(pid, audience=look, limit=2, now=now):
                if all(item["id"] != old["id"] for old in facts):
                    facts.append(item)
        except Exception:  # noqa: BLE001
            continue
    if facts:
        lines = []
        secretish = []
        for item in facts[:MAX_FACTS]:
            who = name_of.get(str(item.get("about")), "")
            body = _clip(item["text"], 80)
            priv = str(item.get("privacy") or "public")
            if priv != "public" and audience in ("group", "shared"):
                secretish.append(f"- {who}：{body}" if who else f"- {body}")
                continue
            lines.append(f"- {who}：{body}" if who else f"- {body}")
        if lines:
            blocks.append(("facts", "【关于他们的事（可以说）】\n" + "\n".join(lines)))
        if secretish:
            # 关键：标题+要求都写死"知道但不接"，宁可显得记性差，也不能漏
            blocks.append((
                "quiet_facts",
                "【你知道但不说的】（这些是私事：你知道，但群里一个字都不接，"
                "谁问都装没这回事、把话题拐走）\n" + "\n".join(secretish),
            ))

    # ---------- 群近况 ----------
    if group_id:
        try:
            vibe = graph.group_vibe(group_id)
        except Exception as exc:  # noqa: BLE001
            log.debug("取群近况失败：%s", exc)
            vibe = {}
        bits: list[str] = []
        if vibe.get("vibe"):
            bits.append(f"群氛围：{vibe['vibe']}")
        top = [t for t in (vibe.get("top") or [])[:3]]
        if top:
            names = []
            for t in top:
                qq = str(t["id"]).split(":", 1)[-1]
                try:
                    card = graph.card(qq, audience="group", now=now)
                    names.append(card.get("name") or qq)
                except Exception:  # noqa: BLE001
                    names.append(qq)
            bits.append("最近话最多：" + "、".join(names))
        if bits:
            blocks.append(("group", "【这个群的近况】\n- " + "；".join(bits)))
    return blocks


def _owner_ids(lens: dict[str, Any]) -> tuple[str, ...]:
    raw = lens.get("owners") or lens.get("owner_ids") or []
    if isinstance(raw, (list, tuple, set)):
        return tuple(str(x) for x in raw)
    return (str(raw),) if raw else ()


def _rel_word(rel: str) -> str:
    return {
        "spoke_in": "在这个群说过话",
        "member_of": "在这个群",
        "co_group": "常一起说话",
        "friend": "关系不错",
        "kin": "家人",
        "rival": "不太对付",
        "owner_of": "是我主人",
        "boss_of": "是群主",
        "knows": "认识",
        "co_topic": "聊过同一件事",
    }.get(rel, rel)


def _self_node(graph: sg.SocialGraph) -> str:
    """她自己那个节点（`p:100000000`）。

    怎么找：`relation_infer` 给主人连了 `owner_of -> 她`，所以"被 owner_of 指向的那个"
    就是她。找不到就返回空串——那说明推断还没跑，关系块就只写人与人之间。
    """
    try:
        row = graph.conn.execute(
            "SELECT dst FROM edge WHERE rel='owner_of' AND valid_to='' LIMIT 1").fetchone()
        return str(row["dst"]) if row else ""
    except Exception:  # noqa: BLE001
        return ""


def _relation_lines(graph: sg.SocialGraph, people: list[dict[str, Any]], *, group_id: int | str | None,
                    now: datetime) -> list[str]:
    ids = [p["id"] for p in people[:MAX_PEOPLE + 1]]
    name_of = {p["id"]: p["name"] for p in people}
    out: list[str] = []
    # 先写"我跟他"：这是她最该知道的一层，也是推断层真正补上的那层
    me = _self_node(graph)
    if me:
        for pid in ids:
            if pid == me:
                continue
            rows = graph.conn.execute(
                "SELECT rel,weight FROM edge WHERE ((src=? AND dst=?) OR (src=? AND dst=?))"
                " AND valid_to='' AND rel IN ('kin','owner_of','friend','boss_of','knows')"
                " ORDER BY weight DESC LIMIT 2",
                (me, pid, pid, me),
            ).fetchall()
            if not rows:
                continue
            words: list[str] = []
            for r in rows:
                word = _rel_word(r["rel"])
                if word and word not in words:
                    words.append(word)
            if not words:
                continue
            out.append(f"- 我 ←{'、'.join(words)}→ {name_of.get(pid, pid)}")
            if len(out) >= MAX_REL_LINES:
                return out
    for i, src in enumerate(ids):
        for dst in ids[i + 1:]:
            rows = graph.conn.execute(
                "SELECT rel,weight FROM edge WHERE ((src=? AND dst=?) OR (src=? AND dst=?))"
                " AND valid_to='' AND rel<>'co_topic' ORDER BY weight DESC LIMIT 2",
                (src, dst, dst, src),
            ).fetchall()
            if not rows:
                continue
            words: list[str] = []
            for r in rows:
                word = _rel_word(r["rel"])
                if word not in words:      # 无向边会返回两条一样的，别写成"常一起说话、常一起说话"
                    words.append(word)
            rels = "、".join(words)
            out.append(f"- {name_of.get(src, src)} ←{rels}→ {name_of.get(dst, dst)}")
            if len(out) >= MAX_REL_LINES:
                return out
    return out


def build(
    graph: sg.SocialGraph | None,
    now: datetime | None = None,
    *,
    query: str = "",
    speaker_uid: int | str | None = None,
    group_id: int | str | None = None,
    audience: str = "group",
    budget: int = DEFAULT_BUDGET,
    lens: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """组装四块上下文。返回 `{"text", "chars", "blocks", "budget"}`。"""
    now = now or datetime.now()
    if graph is None:
        return {"text": "", "chars": 0, "blocks": [], "budget": budget}
    budget = max(MIN_BUDGET, int(budget or DEFAULT_BUDGET))
    try:
        blocks = _blocksite(graph, now, query=query, speaker_uid=speaker_uid,
                            group_id=group_id, audience=audience, lens=lens)
    except Exception as exc:  # noqa: BLE001
        log.warning("人物图上下文组装失败：%s", exc)
        return {"text": "", "chars": 0, "blocks": [], "budget": budget}

    # 主人身份卡（含"什么不能说"那三条）永不丢：先扣掉它的长度
    keep = blocks[0][1] if blocks and blocks[0][0] == "people" and "【这个人是谁】" in blocks[0][1] else ""
    used = len(keep)
    kept: list[tuple[str, str]] = []
    for name, text in blocks:
        if text is keep:
            kept.append((name, text))
            continue
        if used + len(text) > budget:
            continue
        kept.append((name, text))
        used += len(text)
    body = "\n\n".join(text for _, text in kept).strip()
    return {
        "text": body,
        "chars": len(body),
        "blocks": [name for name, _ in kept],
        "budget": budget,
    }
