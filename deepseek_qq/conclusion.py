"""归纳结论层：跨主题、跨时间才看得出的规律。

定位
----
Honcho（plastic-labs）把关于一个人的记忆结论分成三类：

- **explicit**    他直接说过的（"我不吃香菜"）
- **deductive**   从单条事实能推出来的（"他说周三要交作业" → "周三别烦他"）
- **inductive**   跨多条、跨时间才成立的规律（"他周三晚上通常不回消息"）

本系统里前两类已经被覆盖：`MemoryBank.facts` 存 explicit，`consolidate_nightly()`
把同主题的 ≥2 条经历压成事实（deductive）。空白的是 inductive——它不能从任何
单独一条事实推出来，只能"看过一段时间之后"才浮现。

这也是 Honcho 的 deriver workers 真正做的事：不是把消息存起来，是从里面提取
"这个人是什么样的"。

设计约束
--------
- **只读** MemoryBank，不写它的任何文件。本模块整个删掉，系统照常跑。
- 独立存储 `data/conclusions.jsonl`（最多 60 条）和 `data/conclusions.meta.json`。
- 触发：距上次 ≥7 天 **或** 新增活跃事实 ≥25 条，且不在凌晨 3 点前（避开夜间提炼）。
- 合并：2-gram Jaccard ≥0.55 视为同一条，抬 confidence、并证据、不新增（Mem0 式冲突消解）。

参考文献
--------
- Honcho: https://honcho.dev/docs/v3/documentation/introduction/overview
- Mem0, arXiv:2504.19413（add / update / merge，不是纯 append）
- Zep / Graphiti, arXiv:2501.13956（事实带时间维度）
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

MAX_CONCLUSIONS = 60
MIN_FACTS_FOR_RUN = 25
WEEKLY_GAP_DAYS = 7
EARLIEST_HOUR = 3
MERGE_OVERLAP = 0.75      # 字面兜底：只有几乎同一句话才合并，语义去重交给模型逐字复用

_SYSTEM = (
    "你在写自己的『相处结论页』——不是记流水账，是从一段时间的记录里看出规律。\n"
    "只有同时满足下面三条才写：\n"
    "1. 至少两条独立经历指向同一件事；\n"
    "2. 能用来预测下一次。『对方周三晚上通常不回消息，因为要交作业』可以，『对方很忙』不行；\n"
    "3. 不是已有结论的重复。\n"
    "**如果新证据加强的是某条已有结论，就把那条的 text 逐字复制过来，只把 confidence 提高**；\n"
    "只有确实是新规律时才写新的句子。\n"
    "输出 JSON：{\"conclusions\":[{\"text\":\"…\",\"confidence\":0.0,\"evidence\":[\"…\"]}]}\n"
    "最多 3 条，第一人称，每条不超过 40 字。没有就返回 {\"conclusions\":[]}。"
)


# --------------------------------------------------------------------------- #
# 存储
# --------------------------------------------------------------------------- #
def path_of(cfg: Any = None, bank: Any = None) -> Path:
    """结论文件的位置：优先跟 bank 的目录走（每个 scope 各存各的），其次 cfg.data_dir。"""
    bank_dir = getattr(bank, "dir", None) if bank is not None else None
    if bank_dir:
        return Path(bank_dir).parent / "conclusions.jsonl"
    base = None
    try:
        base = getattr(cfg, "data_dir", None) if cfg is not None else None
    except Exception:  # noqa: BLE001
        base = None
    root = Path(base) if base else Path(__file__).resolve().parent.parent / "data"
    return root / "conclusions.jsonl"


def _meta_path(path: Path) -> Path:
    return path.with_name("conclusions.meta.json")


def load(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    items: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and str(row.get("text") or "").strip():
                items.append(row)
    except OSError as exc:
        log.warning("读结论文件失败：%s", exc)
    return items


def save(path: Path, items: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".jsonl.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for row in items:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    tmp.replace(path)


def _load_meta(path: Path) -> dict[str, Any]:
    meta_path = _meta_path(path)
    if not meta_path.exists():
        return {}
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_meta(path: Path, meta: dict[str, Any]) -> None:
    meta_path = _meta_path(path)
    meta_path.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------- #
# 触发判断
# --------------------------------------------------------------------------- #
def _active_facts(bank: Any) -> list[dict[str, Any]]:
    return [f for f in getattr(bank, "facts", []) or [] if f.get("status") == "active"]


def due(path: Path, bank: Any, now: datetime | None = None) -> tuple[bool, str]:
    """该不该跑一次归纳，以及为什么。返回 (bool, 原因)。"""
    now = now or datetime.now()
    facts = _active_facts(bank)
    total = len(facts)
    if total < MIN_FACTS_FOR_RUN:
        return False, f"活跃事实只有 {total} 条，还不够看出规律"
    if int(now.hour) < EARLIEST_HOUR:
        return False, "凌晨 3 点前不跑，避开夜间提炼"

    meta = _load_meta(path)
    last_raw = str(meta.get("last_run_at") or "")
    if not last_raw:
        return True, f"第一次归纳（{total} 条事实）"
    try:
        last = datetime.fromisoformat(last_raw)
    except ValueError:
        return True, "上次时间戳坏了，重跑"
    days = max(0, (now - last).days)
    delta = total - int(meta.get("facts_at_last_run", 0) or 0)
    if days < WEEKLY_GAP_DAYS and delta < MIN_FACTS_FOR_RUN:
        return False, f"距上次 {days} 天、新增 {delta} 条，都没到阈值"
    return True, f"距上次 {days} 天、新增 {delta} 条"


# --------------------------------------------------------------------------- #
# 归纳
# --------------------------------------------------------------------------- #
def _recent_episodes(bank: Any, limit: int = 40) -> list[dict[str, Any]]:
    rows = [e for e in getattr(bank, "episodes", []) or [] if not e.get("archived")]
    rows.sort(key=lambda e: str(e.get("ts") or ""))
    return rows[-limit:]


def _brief_episode(ep: dict[str, Any]) -> str:
    stamp = str(ep.get("ts") or "")[:10]
    body = str(ep.get("summary") or ep.get("text") or "").strip().replace("\n", " ")
    return f"[{stamp}] {body[:160]}"


def _prompt_user(bank: Any, existing: list[dict[str, Any]]) -> str:
    eps = _recent_episodes(bank, 40)
    facts = _active_facts(bank)[-60:]
    parts = ["最近的经历："]
    parts += [f"- {_brief_episode(e)}" for e in eps] or ["- （无）"]
    parts.append("\n已知事实：")
    parts += [f"- [{f.get('category', '其他')}] {str(f.get('text', ''))[:120]}" for f in facts] or ["- （无）"]
    parts.append("\n已有结论（不要重复，加强了就给更高 confidence）：")
    parts += [f"- ({round(float(i.get('confidence', 0.5)), 2)}) {i.get('text')}" for i in existing] or ["- （无）"]
    return "\n".join(parts)


def derive(llm: Any, bank: Any, existing: list[dict[str, Any]], now: datetime | None = None) -> list[dict[str, Any]]:
    """让模型归纳一次。失败返回空列表，不抛异常——归纳不是关键路径。"""
    if llm is None:
        return []
    user = _prompt_user(bank, existing)
    try:
        raw = llm.chat(
            [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user}],
            purpose="conclusions",
            json_mode=True,
            temperature=0.5,
            # 主模型是 thinking 系，600 会被思考吃满、正文 0 字符（实测过），
            # 参照 reflect 的 1400 再加一档
            max_tokens=2000,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("归纳结论失败：%s", exc)
        return []
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (json.JSONDecodeError, TypeError):
        log.warning("归纳结论返回的不是 JSON：%s", str(raw)[:200])
        return []
    rows = data.get("conclusions") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or "").strip()
        if len(text) < 6:
            continue
        try:
            conf = max(0.3, min(0.95, float(row.get("confidence", 0.6))))
        except (TypeError, ValueError):
            conf = 0.6
        evidence = [str(e)[:120] for e in (row.get("evidence") or []) if str(e).strip()][:3]
        out.append({"text": text[:80], "confidence": round(conf, 3), "evidence": evidence})
    return out[:3]


# --------------------------------------------------------------------------- #
# 冲突消解
# --------------------------------------------------------------------------- #
def _grams(text: str, n: int = 2) -> set[str]:
    body = "".join(c for c in str(text) if not c.isspace())
    if len(body) < n:
        return {body} if body else set()
    return {body[i : i + n] for i in range(len(body) - n + 1)}


def _overlap(a: str, b: str) -> float:
    ga, gb = _grams(a), _grams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def merge(existing: list[dict[str, Any]], fresh: list[dict[str, Any]], now: datetime | None = None) -> dict[str, int]:
    """把新结论并进旧列表：像就强化，不像就新增；超限按 confidence×新鲜度截断。"""
    now = now or datetime.now()
    stamp = now.isoformat(timespec="seconds")
    added = updated = 0
    for item in fresh:
        text = str(item.get("text") or "").strip()
        if len(text) < 6:
            continue
        conf = float(item.get("confidence", 0.6))
        evidence = list(item.get("evidence") or [])
        best: dict[str, Any] | None = None
        score = 0.0
        for old in existing:
            got = _overlap(str(old.get("text") or ""), text)
            if got > score:
                best, score = old, got
        if best is not None and score >= MERGE_OVERLAP:
            best["confidence"] = round(min(0.95, max(float(best.get("confidence", 0.5)), conf) + 0.05), 3)
            best["evidence"] = list(dict.fromkeys(list(best.get("evidence") or []) + evidence))[:6]
            best["reinforce"] = int(best.get("reinforce", 1)) + 1
            best["updated_at"] = stamp
            updated += 1
        else:
            existing.append(
                {
                    "text": text,
                    "confidence": round(conf, 3),
                    "evidence": evidence,
                    "status": "active",
                    "created_at": stamp,
                    "updated_at": stamp,
                    "reinforce": 1,
                }
            )
            added += 1
    if len(existing) > MAX_CONCLUSIONS:
        def weight(row: dict[str, Any]) -> float:
            try:
                age = max(0, (now - datetime.fromisoformat(str(row.get("updated_at") or stamp))).days)
            except ValueError:
                age = 0
            return float(row.get("confidence", 0.5)) * math.exp(-age / 180.0)

        existing.sort(key=weight, reverse=True)
        del existing[MAX_CONCLUSIONS:]
    return {"added": added, "updated": updated, "total": len(existing)}


# --------------------------------------------------------------------------- #
# 对外
# --------------------------------------------------------------------------- #
def tick(brain: Any, now: datetime | None = None) -> dict[str, Any]:
    """调度器入口。brain 上只要有 store.bank / brain_llm / cfg 就能跑。"""
    now = now or datetime.now()
    bank = getattr(getattr(brain, "store", None), "bank", None)
    llm = getattr(brain, "brain_llm", None) or getattr(brain, "llm", None)
    cfg = getattr(brain, "cfg", None)
    if bank is None or llm is None:
        return {"ok": False, "skipped": "没有 bank 或 llm"}

    path = path_of(cfg, bank)
    ok, why = due(path, bank, now)
    if not ok:
        return {"ok": True, "skipped": why}

    existing = load(path)
    fresh = derive(llm, bank, existing, now)
    stat = merge(existing, fresh, now=now)
    save(path, existing)
    _save_meta(
        path,
        {
            "last_run_at": now.isoformat(timespec="seconds"),
            "facts_at_last_run": len(_active_facts(bank)),
            "last_reason": why,
            "last_result": stat,
        },
    )
    log.info("归纳结论：新增 %s 条、强化 %s 条，共 %s 条", stat["added"], stat["updated"], stat["total"])
    return {"ok": True, "reason": why, **stat}


def format_for_prompt(items: list[dict[str, Any]] | None = None, *, path: Path | None = None,
                      limit: int = 6, min_conf: float = 0.5) -> str:
    """给 system prompt 用的一段文本；没有可用结论时返回空串。"""
    rows = items if items is not None else load(path or path_of())
    alive = [r for r in rows if r.get("status", "active") == "active" and float(r.get("confidence", 0)) >= min_conf]
    alive.sort(key=lambda r: float(r.get("confidence", 0)), reverse=True)
    alive = alive[:limit]
    if not alive:
        return ""
    lines = ["（你之前归纳出的规律，不是他刚说的——可以拿来预判，别当事实复述）"]
    lines += [f"- {r.get('text')}" for r in alive]
    return "\n".join(lines)
