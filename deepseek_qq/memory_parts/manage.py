"""MemoryBank 分片（机械拆出，逻辑未改）。"""

from __future__ import annotations

from ..affect_dynamics import tag as affect_tag

import json
import logging
import math
import re
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable


from . import helpers_core as hc
from .helpers_core import (  # noqa: F401
    log,
    FACT_CATEGORIES,
    MAX_FACTS,
    MAX_EPISODES,
    MAX_JOURNAL,
    MAX_CORE,
    MAX_KNOWLEDGE,
    _prune,
    CONTEXT_CAPS,
    CONTEXT_CORE_LIMIT,
    CONTEXT_MIN_MATCH,
    _TIMELINE_STOP,
    _MEMORY_ASK,
    CONTEXT_POOL,
    _CONTEXT_CONFIGURED,
    configure,
    context_settings,
    _CJK_RUN,
    _LATIN,
    normalize,
    tokens,
    SYNONYM_GROUPS,
    _TAG_INDEX,
    TAG_WEIGHT,
    GROUP_NOISE_PENALTY,
    EXTERNAL_ORIGINS,
    ORIGIN_LABEL,
    EXTERNAL_PENALTY,
    origin_of,
    origin_tag,
    _is_group_noise,
    tags_of,
    _similar,
    _recency,
    _new_id,
    _load_list,
    _write,
    _write_list,
    _why_line,
)


class MemManage:
    MANAGE_KINDS = ("core", "facts", "episodes", "journal", "knowledge")

    def _items_of(self, kind: str) -> list[dict[str, Any]]:
        if kind == "core":
            return self.core
        if kind == "facts":
            return self.facts
        if kind == "episodes":
            return self.episodes
        if kind == "journal":
            return self.journal
        if kind == "knowledge":
            return self.knowledge
        raise KeyError(kind)

    def _save_kind(self, kind: str) -> None:
        """按类落盘。core 是单个 json，其余是 jsonl。"""
        # 2026-11-06 修：update_item / delete_item / merge / purge 全走这里，
        # 以前只落盘不 bump 版本号 → 改过的记忆搜不到新词（索引缓存还拿旧的）。
        self._text_rev = int(getattr(self, "_text_rev", 0) or 0) + 1
        with self.lock:
            if kind == "core":
                data = {"items": self.core}
                tmp = self.core_path.with_suffix(".tmp")
                tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
                tmp.replace(self.core_path)
                return
            paths = {
                "facts": self.facts_path,
                "episodes": self.episodes_path,
                "journal": self.journal_path,
                "knowledge": self.knowledge_path,
            }
            path = paths[kind]
            tmp = path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                for item in self._items_of(kind):
                    fh.write(json.dumps(item, ensure_ascii=False) + "\n")
            tmp.replace(path)

    @staticmethod
    def _item_text(kind: str, item: dict[str, Any]) -> str:
        if kind == "knowledge":
            return f"{item.get('topic', '')}：{item.get('summary', '')}"
        if kind == "episodes":
            return str(item.get("summary") or "")
        return str(item.get("text") or "")

    def items(self, kind: str, query: str = "", limit: int = 200,
              include_archived: bool = False) -> list[dict[str, Any]]:
        """列出某一类记忆（按时间倒序，带上可编辑的 id）。"""
        rows = list(self._items_of(kind))
        out: list[dict[str, Any]] = []
        q = str(query or "").strip()
        for index, item in enumerate(rows):
            if not isinstance(item, dict):
                continue
            if not include_archived and item.get("archived"):
                continue
            text = self._item_text(kind, item)
            if q and q not in text:
                continue
            out.append({
                "kind": kind,
                "id": str(item.get("id") or f"#{index}"),
                "index": index,
                "text": text[:600],
                "ts": str(item.get("ts") or item.get("date") or ""),
                "importance": float(item.get("importance") or 0),
                "strength": float(item.get("strength") or 0),
                "category": str(item.get("category") or item.get("source") or ""),
                "raw": {k: v for k, v in item.items() if k in (
                    "id", "text", "summary", "topic", "reason", "date", "ts",
                    "category", "importance", "source", "topics", "strength")},
            })
        out.sort(key=lambda r: r["ts"], reverse=True)
        return out[: max(1, int(limit))]

    def _find(self, kind: str, key: str) -> tuple[int, dict[str, Any]] | None:
        rows = self._items_of(kind)
        key = str(key)
        for index, item in enumerate(rows):
            if not isinstance(item, dict):
                continue
            if str(item.get("id") or f"#{index}") == key:
                return index, item
        if key.startswith("#"):
            try:
                index = int(key[1:])
            except ValueError:
                return None
            if 0 <= index < len(rows) and isinstance(rows[index], dict):
                return index, rows[index]
        return None

    def update_item(self, kind: str, key: str, fields: dict[str, Any]) -> dict[str, Any]:
        """改一条记忆。只允许改文本类字段，别把 id/时间戳改乱。"""
        if kind not in self.MANAGE_KINDS:
            return {"ok": False, "error": f"不认识的类型：{kind}"}
        found = self._find(kind, key)
        if not found:
            return {"ok": False, "error": "找不到这条记忆（可能已经删了）"}
        index, item = found
        editable = ("text", "summary", "topic", "reason", "category", "date")
        changed = []
        with self.lock:
            rows = self._items_of(kind)
            target = dict(rows[index])
            for field in editable:
                if field not in fields:
                    continue
                value = str(fields.get(field) or "").strip()
                if not value:
                    continue
                if kind == "knowledge" and field == "text":
                    continue   # 知识用 topic/summary 两个字段
                if target.get(field) == value:
                    continue
                target[field] = value
                changed.append(field)
            if not changed:
                return {"ok": False, "error": "没有实际改动（或者字段名不对）"}
            rows[index] = target
            self._save_kind(kind)
        return {"ok": True, "kind": kind, "id": str(target.get("id") or key), "changed": changed,
                "text": self._item_text(kind, target)[:400]}

    def delete_item(self, kind: str, key: str, reason: str = "") -> dict[str, Any]:
        """删一条记忆 —— 先进回收站，能撤销（core 用 remove_core 更稳，也留一份在回收站）。"""
        if kind not in self.MANAGE_KINDS:
            return {"ok": False, "error": f"不认识的类型：{kind}"}
        if kind == "core":
            found = self._find("core", key)
            if not found:
                return {"ok": False, "error": "找不到这条核心记忆"}
            _, item = found
            ok = self.remove_core(str(item.get("text") or ""))
            tid = self._to_trash("core", item, reason or "手动删")
            return {"ok": bool(ok), "kind": "core", "tid": tid,
                    "text": str(item.get("text") or "")[:200]}
        found = self._find(kind, key)
        if not found:
            return {"ok": False, "error": "找不到这条记忆（可能已经删了）"}
        index, item = found
        removed_text = self._item_text(kind, item)[:200]
        tid = self._to_trash(kind, item, reason or "手动删")
        with self.lock:
            rows = self._items_of(kind)
            rows.pop(index)
            self._save_kind(kind)
        return {"ok": True, "kind": kind, "tid": tid, "text": removed_text}

    TRASH_MAX = 400

    def _save_trash(self) -> None:
        with self.lock:
            if not self._trash:
                self.trash_path.unlink(missing_ok=True)
                return
            tmp = self.trash_path.with_suffix(".tmp")
            with tmp.open("w", encoding="utf-8") as fh:
                for row in self._trash:
                    fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            tmp.replace(self.trash_path)

    def _to_trash(self, kind: str, item: dict[str, Any], reason: str = "") -> str:
        """记一条回收站。tid 短、按时间递增，面板上够用来点撤销。"""
        tid = f"t{datetime.now():%m%d%H%M%S}{uuid.uuid4().hex[:4]}"
        with self.lock:
            self._trash.append({
                "tid": tid,
                "kind": kind,
                "item": dict(item),
                "reason": reason[:60],
                "at": datetime.now().isoformat(timespec="seconds"),
            })
            if len(self._trash) > self.TRASH_MAX:
                del self._trash[: len(self._trash) - self.TRASH_MAX]
            self._save_trash()
        return tid

    def trash(self, limit: int = 100) -> list[dict[str, Any]]:
        """回收站列表（新的在前）。文本预览按类还原，方便一眼认出是哪条。"""
        out: list[dict[str, Any]] = []
        for row in reversed(self._trash):
            kind = str(row.get("kind") or "")
            item = row.get("item") or {}
            try:
                text = self._item_text(kind, item)
            except Exception:  # noqa: BLE001
                text = str(item.get("text") or item.get("summary") or "")
            out.append({
                "tid": row.get("tid"),
                "kind": kind,
                "reason": row.get("reason") or "",
                "at": row.get("at") or "",
                "text": text[:400],
            })
            if len(out) >= max(1, int(limit)):
                break
        return out

    def trash_stats(self) -> int:
        return len(self._trash)

    def restore(self, tid: str) -> dict[str, Any]:
        """从回收站捡回来：塞回原类别的末尾（core 走 add_core，避免重复文本）。"""
        tid = str(tid or "").strip()
        with self.lock:
            hit = next((row for row in self._trash if str(row.get("tid")) == tid), None)
            if hit is None:
                return {"ok": False, "error": "回收站里没这条（可能已经清掉了）"}
            self._trash = [row for row in self._trash if str(row.get("tid")) != tid]
            self._save_trash()
        kind = str(hit.get("kind") or "")
        item = dict(hit.get("item") or {})
        try:
            if kind == "core":
                text = str(item.get("text") or "").strip()
                ok = self.add_core(text, reason=str(item.get("reason") or "回收站恢复"))
            else:
                rows = self._items_of(kind)
                rows.append(item)
                self._save_kind(kind)
                ok = True
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"ok": bool(ok), "kind": kind, "tid": tid,
                "text": str(item.get("text") or item.get("summary") or "")[:200]}

    def purge(self, tid: str = "", days: int = 0) -> dict[str, Any]:
        """彻底删：给 tid 删一条，或给 days 删掉 N 天以前的（0 = 全清）。"""
        with self.lock:
            before = len(self._trash)
            if tid:
                self._trash = [row for row in self._trash if str(row.get("tid")) != str(tid)]
            elif days > 0:
                cut = datetime.now() - timedelta(days=int(days))
                kept = []
                for row in self._trash:
                    try:
                        at = datetime.fromisoformat(str(row.get("at") or ""))
                    except ValueError:
                        kept.append(row)
                        continue
                    if at >= cut:
                        kept.append(row)
                self._trash = kept
            else:
                self._trash = []
            self._save_trash()
            return {"ok": True, "removed": before - len(self._trash), "left": len(self._trash)}

    def merge(self, kind: str, keys: Iterable[str], text: str = "",
              category: str = "", topic: str = "") -> dict[str, Any]:
        """把几条同主题的记忆合成一条，原来那几条进回收站（能撤销）。

        面板上勾几条 → 合并；夜里提炼走的是 hub 那条路（不动这里）。
        """
        kind = str(kind or "").strip()
        if kind not in self.MANAGE_KINDS:
            return {"ok": False, "error": f"不认识的类型：{kind}"}
        if kind == "core":
            return {"ok": False, "error": "核心记忆别合并，一条一条管更清楚"}
        found: list[tuple[str, dict[str, Any], str]] = []
        for key in list(keys or [])[:20]:
            hit = self._find(kind, str(key))
            if hit is None:
                continue
            _, item = hit
            found.append((str(item.get("id") or key), item, self._item_text(kind, item)))
        if len(found) < 2:
            return {"ok": False, "error": "至少勾两条才叫合并"}
        merged = str(text or "").strip()
        if not merged:
            seen: list[str] = []
            for _, _, one in found:
                clean = re.sub(r"\s+", " ", one.strip())
                if clean and clean not in seen:
                    seen.append(clean)
            merged = "；".join(seen)
        merged = merged[: 180 if kind == "facts" else 600]
        if len(merged) < 2:
            return {"ok": False, "error": "合并后的内容是空的"}
        if kind == "facts":
            ok = self.add_fact(merged, category=category or "其他", source="合并")
        elif kind == "episodes":
            ok = self.add_episode(merged, topics=[t for t in (category, "合并") if t], kind="merge")
        elif kind == "journal":
            ok = self.add_journal(merged)
        else:
            ok = self.add_knowledge(
                topic=topic or merged[:20], summary=merged, source="合并",
            )
        if not ok:
            return {"ok": False, "error": "合并后的内容和已有的太像，没写进去"}
        tids = [self._to_trash(kind, item, f"合并进「{merged[:24]}」") for _, item, _ in found]
        for key, _, _ in found:
            self.delete_item_silent(kind, key)
        return {"ok": True, "kind": kind, "merged_from": [k for k, _, _ in found],
                "text": merged[:300], "tids": tids}

    def delete_item_silent(self, kind: str, key: str) -> bool:
        """合并时用：只从列表里摘掉，不再重复塞回收站。"""
        found = self._find(kind, key)
        if not found:
            return False
        index, _ = found
        with self.lock:
            rows = self._items_of(kind)
            rows.pop(index)
            self._save_kind(kind)
        return True

    def explain(self, kind: str, key: str, query: str = "") -> dict[str, Any]:
        """把"这条记忆凭什么被想起来"拆开给他看：多新、多重要、多牢、命中了哪些词/近义 tag。

        面板上点「为什么」就是这个：以前只能看到一句"她记得"，说不清凭据。
        """
        if kind not in self.MANAGE_KINDS:
            return {"ok": False, "error": f"不认识的类型：{kind}"}
        found = self._find(kind, key)
        if not found:
            return {"ok": False, "error": "找不到这条记忆（可能已经删了）"}
        _, item = found
        now = datetime.now()
        text = self._item_text(kind, item)
        stamp = str(item.get("ts") or item.get("date") or "")
        try:
            age_days = round((now - datetime.fromisoformat(stamp)).total_seconds() / 86400.0, 2)
        except (ValueError, TypeError):
            age_days = None
        q = str(query or "").strip()
        q_tokens = tokens(q) if q else set()
        d_tokens = tokens(text)
        hits = sorted(q_tokens & d_tokens)
        q_tags = tags_of(q) if q else set()
        d_tags = tags_of(text)
        tag_hits = sorted(q_tags & d_tags)
        return {
            "ok": True,
            "kind": kind,
            "id": str(item.get("id") or key),
            "text": text[:600],
            "age_days": age_days,
            "recency": round(_recency(stamp, now), 3) if stamp else 0.0,
            "strength": round(float(item.get("strength") or 0), 3),
            "importance": round(float(item.get("importance") or 0), 3),
            "query": q,
            "token_hits": hits[:12],
            "tag_hits": tag_hits[:8],
            "tags": sorted(d_tags)[:8],
            "source": str(item.get("source") or item.get("category") or ""),
            "why": _why_line(age_days, item, hits, tag_hits),
        }

    def manage_stats(self) -> dict[str, Any]:
        return {kind: len(self._items_of(kind)) for kind in self.MANAGE_KINDS}
