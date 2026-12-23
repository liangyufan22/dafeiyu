"""关系推断：把"一起说过话"升级成"认识/熟/主仆"，让【他们之间的关系】不再空着。

## 为什么要有这一层

`social_graph.observe()` 是纯 SQL 的观察层：它只建 `spoke_in`（谁在哪个群说过话）、
`member_of`（谁在哪个群）、`co_group`（同群发言的人互相连一条弱边）。
这三类是**结构**关系，不是**人际**关系。真机现场（2026-11-14）：

    spoke_in 600 / member_of 600 / co_topic 119 / co_group 50 / rival 2 / friend 1
    kin 0 / boss_of 0 / owner_of 0

于是 `social_context` 里那块【他们之间的关系】基本是空的——她能认出"这个人是谁"，
但说不出"这两个人熟不熟"。群里最有用的那句话恰恰是后者。

## 三条规则（都只用已有数据，零 token）

1. **knows（她认识他）**：她对他有 ≥`knows_min_facts` 条事实 → 连 `p:她 -> p:他`。
   这填的是"她自己认识谁"，不是"谁认识谁"。
2. **owner_of（谁是主人）**：`bot.owners` 里的人 →连 `p:主人 -owner_of-> p:她`。
   权重按 `owner_lens` 的 weight 走（主号 1.0、姐姐 0.6），排序时自然主号靠前。
3. **friend（熟了）**：`co_group` 权重 ≥ `friend_min`（默认 1.5，约等于在同一个群
   一起露过 5 次面；现场最大权重只有 2.4，所以门槛定在 1.5）→补一条 `friend` 边。权重不覆盖原 co_group，另起一条，
   因为它语义不同：co_group 是"同过框"，friend 是"熟了"。

推断出的边一律带 `prov="infer:<规则>:<来源权重>"`，可追溯、可撤销；
重复跑是幂等的（`add_edge(bump=False)` 只补不累加）。

## 为什么不做 king/kin

`kin`（亲属）、`boss_of`（上下级）这类**只能从人嘴里听到**，绝不能靠"同群次数"
猜——猜错比空着更糟。它们由 `social_extract` 的 LLM 提炼层写，这层不碰。
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_CFG = {
    "enabled": True,
    "friend_min": 1.5,      # co_group 到多少算"熟了"（现场最大才 2.4，6.0 永远不触发）
    "friend_max": 1.5,      # 推断出的 friend 边权重上限
    "knows_min_facts": 1,   # 她对他有几条事实才算"认识"
    "limit": 400,           # 单次最多处理多少条候选（防爆）
}


def settings(cfg: Any) -> dict[str, Any]:
    """把配置合成一份能用的 dict（认 `bot.social.infer`，坏值一律回默认）。"""
    out = dict(DEFAULT_CFG)
    raw: Any = {}
    if cfg is not None:
        try:
            if callable(cfg):
                raw = cfg()
            elif isinstance(cfg, dict):
                raw = cfg
        except Exception:  # noqa: BLE001
            raw = {}
    if not isinstance(raw, dict):
        raw = {}
    for key, default in DEFAULT_CFG.items():
        value = raw.get(key, default)
        try:
            out[key] = bool(value) if isinstance(default, bool) else type(default)(value)
        except (TypeError, ValueError):
            out[key] = default
    if out["friend_min"] <= 0:
        out["friend_min"] = DEFAULT_CFG["friend_min"]
    if out["limit"] <= 0:
        out["limit"] = DEFAULT_CFG["limit"]
    return out


def _fish_id(graph: Any, fish_qq: str) -> str:
    """她自己的节点 id（`p:100000000`）。"""
    return f"p:{fish_qq}" if fish_qq else ""


def own_rel(graph: Any, src: str, dst: str, rel: str) -> float:
    """查一条边现有权重（不 bump），没有就 0。"""
    if not src or not dst:
        return 0.0
    try:
        row = graph.conn.execute(
            "SELECT weight FROM edge WHERE src=? AND dst=? AND rel=? AND valid_to=''",
            (src, dst, rel),
        ).fetchone()
    except Exception:  # noqa: BLE001
        return 0.0
    return float(row["weight"]) if row else 0.0


def infer(
    graph: Any,
    *,
    cfg: Any = None,
    now: datetime | None = None,
    fish_qq: str = "",
    owners: Any = (),
) -> dict[str, Any]:
    """跑一轮推断，返回 `{ok, added, skipped, rules, errors}`。"""
    conf = settings(cfg)
    if not conf.get("enabled", True) or graph is None:
        return {"ok": True, "disabled": True, "added": 0, "skipped": 0, "rules": {}}
    now = now or datetime.now()
    me = _fish_id(graph, str(fish_qq or ""))
    added = {"knows": 0, "owner_of": 0, "friend": 0}
    skipped = {"knows": 0, "owner_of": 0, "friend": 0}
    errors: list[str] = []

    # ---- 规则 1：她认识谁（她有关于他的事实） ----
    if me and int(conf["knows_min_facts"]) > 0:
        try:
            rows = graph.conn.execute(
                "SELECT about, COUNT(*) AS n FROM fact"
                " WHERE valid_to='' AND about LIKE 'p:%' GROUP BY about LIMIT ?",
                (int(conf["limit"]),),
            ).fetchall()
        except Exception as exc:  # noqa: BLE001
            rows = []
            errors.append(f"knows:{exc}")
        for row in rows:
            about = str(row["about"] or "")
            if not about or about == me:
                continue
            if int(row["n"] or 0) < int(conf["knows_min_facts"]):
                continue
            if own_rel(graph, me, about, "knows") > 0:
                skipped["knows"] += 1
                continue
            try:
                graph.add_edge(me, about, "knows", weight=0.8,
                               prov={"infer": "knows", "facts": int(row["n"])}, now=now, bump=False)
                added["knows"] += 1
            except Exception as exc:  # noqa: BLE001
                errors.append(f"knows:{exc}")

    # ---- 规则 2：谁是主人 ----
    if me:
        for index, uid in enumerate(list(owners or ())):
            try:
                uid_s = str(int(uid))
            except (TypeError, ValueError):
                continue
            src = f"p:{uid_s}"
            if src == me:
                continue
            if own_rel(graph, src, me, "owner_of") > 0:
                skipped["owner_of"] += 1
                continue
            weight = 1.0 if index == 0 else 0.6   # 主号第一，其余主人低一档
            try:
                graph.add_edge(src, me, "owner_of", weight=weight,
                               prov={"infer": "owner_of", "index": index}, now=now, bump=False)
                added["owner_of"] += 1
            except Exception as exc:  # noqa: BLE001
                errors.append(f"owner_of:{exc}")

    # ---- 规则 3：熟了（co_group 够厚） ----
    try:
        rows = graph.conn.execute(
            "SELECT src,dst,weight FROM edge WHERE rel='co_group' AND valid_to=''"
            " AND weight>=? ORDER BY weight DESC LIMIT ?",
            (float(conf["friend_min"]), int(conf["limit"])),
        ).fetchall()
    except Exception as exc:  # noqa: BLE001
        rows = []
        errors.append(f"friend:{exc}")
    for row in rows:
        src, dst = str(row["src"]), str(row["dst"])
        weight = min(float(conf["friend_max"]), float(row["weight"]) / 4.0)
        done = False
        for a, b in ((src, dst), (dst, src)):
            if own_rel(graph, a, b, "friend") > 0:
                skipped["friend"] += 1
                done = True
                break
            try:
                graph.add_edge(a, b, "friend", weight=weight,
                               prov={"infer": "friend", "co_group": round(float(row["weight"]), 2)},
                               now=now, bump=False)
                added["friend"] += 1
                done = True
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(f"friend:{exc}")
                done = True
                break
        if not done:
            continue

    total = sum(added.values())
    if total:
        log.info("关系推断：新增 knows %d / owner_of %d / friend %d",
                 added["knows"], added["owner_of"], added["friend"])
    return {
        "ok": not errors,
        "added": total,
        "skipped": sum(skipped.values()),
        "rules": added,
        "errors": errors[:6],
        "at": now.isoformat(timespec="seconds"),
    }


def status(graph: Any, *, cfg: Any = None, fish_qq: str = "") -> dict[str, Any]:
    """给控制台：现在图里各关系各多少条。"""
    conf = settings(cfg)
    out: dict[str, Any] = {"ok": True, "enabled": bool(conf.get("enabled", True)), "config": conf}
    if graph is None:
        out["ok"] = False
        out["error"] = "人物图还没建起来"
        return out
    try:
        rows = graph.conn.execute(
            "SELECT rel, COUNT(*) AS n FROM edge WHERE valid_to='' GROUP BY rel ORDER BY n DESC"
        ).fetchall()
        out["by_rel"] = {str(r["rel"]): int(r["n"]) for r in rows}
        if fish_qq:
            out["fish"] = str(fish_qq)
            out["knows"] = int(out["by_rel"].get("knows") or 0)
    except Exception as exc:  # noqa: BLE001
        out["ok"] = False
        out["error"] = str(exc)
    return out
