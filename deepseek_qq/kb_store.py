"""本地常识库里最底层的一张表：三元组 + FTS5 全文检索。

为什么不用向量：现有记忆检索（`memory_bank.py`）就是纯词法 + IDF，够用；
再引一个几百 MB 的 embedding 依赖，启动慢、占内存、还没法解释"为什么这条相关"。
FTS5 是 Python 自带 `sqlite3` 就有的（SQLite ≥ 3.9），零新增依赖。

表结构：
    triples(id, subject, relation, object, source, conf)   人看得懂的原文
    triples_fts(tokens, subject, relation, object)         jieba 切好的词，用来匹配

检索分两步（对应 Zep / Graphiti 那套 recall → rerank 的思路，只是不做向量）：
    1. FTS5 用 OR 拉候选（recall，宁多勿漏）
    2. 自己在 Python 里算"命中了查询里几个词"的覆盖率再排序（precision）

一条都不命中、或者命中率太低，就**返回空**——宁可不说，也别给她一条不相干的常识。
"""

from __future__ import annotations

from . import safe_errors

import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "data" / "knowledge" / "kb.sqlite"

# 查询里这些词不算"信息量"，命中它们不代表相关
STOP = {
    "的", "了", "是", "在", "和", "与", "也", "就", "都", "吗", "呢", "啊", "吧",
    "我", "你", "他", "她", "它", "这", "那", "个", "一个", "什么", "怎么", "为什么",
    "请问", "知道", "一下", "告诉", "能不能", "可以", "有", "没有", "是不是", "请问",
}

# 命中了也不代表相关的口水词（只靠它们对上，就是在乱配）
GENERIC = {
    "时候", "怎么办", "怎么", "为什么", "哪里", "什么", "是不是", "可以", "这样", "那样",
    "的话", "知道", "告诉", "一下", "一个", "我们", "你们", "他们", "现在", "今天",
    "应该", "需要", "觉得", "感觉", "问题", "事情", "东西",
}

_lock = threading.Lock()
_jieba = None
_jieba_ready = False


def _tokens(text: str) -> list[str]:
    """切词：优先 jieba，没有就退化成"中文二元组 + 英文单词"。"""
    global _jieba, _jieba_ready
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    if not value:
        return []
    if not _jieba_ready:
        _jieba_ready = True
        try:
            import jieba

            jieba.setLogLevel(60)
            _jieba = jieba
        except Exception as _e61:  # noqa: BLE001
            safe_errors.handle("kb_store._tokens", _e61, level="notice")
            _jieba = None
    out: list[str] = []
    if _jieba is not None:
        try:
            pieces = list(_jieba.cut(value))
        except Exception as _e67:  # noqa: BLE001
            safe_errors.handle("kb_store._tokens", _e67, level="notice")
            pieces = []
    else:
        pieces = []
    if not pieces:
        pieces = re.findall(r"[A-Za-z]+|[\u4e00-\u9fa5]", value)
    for piece in pieces:
        token = piece.strip().lower()
        if not token or token in STOP:
            continue
        if len(token) == 1 and not re.match(r"[0-9a-z]", token):
            continue
        out.append(token)
    return out


def _connect(path: Path | str | None = None) -> sqlite3.Connection:
    target = Path(path or DEFAULT_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def ensure(path: Path | str | None = None) -> bool:
    """建表。FTS5 不可用就返回 False，调用方据此降级成"只走规则"。"""
    with _lock:
        conn = _connect(path)
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS triples("
                "id INTEGER PRIMARY KEY, subject TEXT, relation TEXT, object TEXT,"
                "source TEXT, conf REAL)"
            )
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS triples_fts "
                    "USING fts5(tokens, subject, relation, object, tokenize='unicode61')"
                )
            except sqlite3.OperationalError:
                conn.close()
                return False
            conn.commit()
            return True
        finally:
            try:
                conn.close()
            except Exception as _e114:  # noqa: BLE001
                safe_errors.handle("kb_store.ensure", _e114, level="notice")
                pass


def add(rows: Iterable[dict[str, Any]], path: Path | str | None = None) -> int:
    """批量入库。每条 `{subject, relation, object, source?, conf?}`，重复的（三项全同）跳过。"""
    items = []
    for row in rows:
        subject = str(row.get("subject") or "").strip()
        relation = str(row.get("relation") or "").strip()
        obj = str(row.get("object") or "").strip()
        if not (subject and relation and obj):
            continue
        items.append(
            (
                subject[:120],
                relation[:40],
                obj[:200],
                str(row.get("source") or "local")[:40],
                float(row.get("conf") or 1.0),
            )
        )
    if not items:
        return 0
    ensure(path)
    added = 0
    with _lock:
        conn = _connect(path)
        try:
            for subject, relation, obj, source, conf in items:
                exists = conn.execute(
                    "SELECT id FROM triples WHERE subject=? AND relation=? AND object=?",
                    (subject, relation, obj),
                ).fetchone()
                if exists:
                    continue
                cur = conn.execute(
                    "INSERT INTO triples(subject, relation, object, source, conf)"
                    " VALUES(?,?,?,?,?)",
                    (subject, relation, obj, source, conf),
                )
                rid = int(cur.lastrowid)
                tokens = " ".join(_tokens(f"{subject} {relation} {obj}"))
                conn.execute(
                    "INSERT INTO triples_fts(rowid, tokens, subject, relation, object)"
                    " VALUES(?,?,?,?,?)",
                    (rid, tokens, subject, relation, obj),
                )
                added += 1
            conn.commit()
        finally:
            conn.close()
    return added


def stats(path: Path | str | None = None) -> dict[str, Any]:
    target = Path(path or DEFAULT_PATH)
    if not target.exists():
        return {"ok": True, "rows": 0, "bytes": 0, "sources": {}}
    conn = _connect(target)
    try:
        try:
            rows = int(conn.execute("SELECT count(*) FROM triples").fetchone()[0])
        except sqlite3.OperationalError:
            rows = 0
        sources: dict[str, int] = {}
        try:
            for name, num in conn.execute(
                "SELECT source, count(*) FROM triples GROUP BY source ORDER BY 2 DESC"
            ):
                sources[str(name)] = int(num)
        except sqlite3.OperationalError as exc:
            _se.handle("kb_store.py::stats::1", exc, level="log")
        return {
            "ok": True,
            "rows": rows,
            "bytes": target.stat().st_size,
            "sources": sources,
            "path": str(target),
        }
    finally:
        conn.close()


def search(
    text: str,
    *,
    top: int = 3,
    min_score: float = 0.25,
    path: Path | str | None = None,
) -> list[dict[str, Any]]:
    """查一条常识。返回 [{subject, relation, object, source, conf, score, text}]。"""
    tokens = _tokens(text)
    if not tokens:
        return []
    conn = _connect(path)
    try:
        try:
            rows = conn.execute("SELECT count(*) FROM triples").fetchone()
        except sqlite3.OperationalError:
            return []
        if not rows or not int(rows[0]):
            return []
        match = " OR ".join(f'"{tok}"' for tok in tokens)
        try:
            hits = conn.execute(
                "SELECT t.id, t.subject, t.relation, t.object, t.source, t.conf,"
                " bm25(triples_fts) AS rank"
                " FROM triples_fts JOIN triples t ON t.id = triples_fts.rowid"
                " WHERE triples_fts MATCH ? ORDER BY rank LIMIT ?",
                (match, max(top * 6, 12)),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
    finally:
        conn.close()

    want = set(tokens)
    # 有信息量的词：不是口水词、且至少两个字（"医院""难过""春节"这种才配当依据）
    content = {tok for tok in want if tok not in GENERIC and len(tok) >= 2} or want
    scored: list[dict[str, Any]] = []
    for rid, subject, relation, obj, source, conf, rank in hits:
        blob = f"{subject} {relation} {obj}".lower()
        got = {tok for tok in want if tok in blob}
        if not got:
            continue
        # 只靠口水词对上的一律不算（曾把"医院—在—生病的时候去"配给"别人难过的时候怎么办"）
        if not any(tok in content for tok in got):
            continue
        hit_content = {tok for tok in content if tok in blob}
        coverage = len(hit_content) / max(1, len(content))
        if coverage < 0.5:
            continue
        score = round(coverage * 0.72 + min(1.0, 1.3 / (1.0 + abs(float(rank or 0)))) * 0.28, 3)
        if score < min_score:
            continue
        scored.append(
            {
                "id": int(rid),
                "subject": subject,
                "relation": relation,
                "object": obj,
                "source": source,
                "conf": float(conf or 1.0),
                "score": score,
                "hit": sorted(got),
                "text": f"{subject} — {relation} — {obj}",
            }
        )
    scored.sort(key=lambda row: (-row["score"], -row["conf"]))
    return scored[:top]


def clear(path: Path | str | None = None) -> None:
    ensure(path)
    with _lock:
        conn = _connect(path)
        try:
            conn.execute("DELETE FROM triples")
            conn.execute("DELETE FROM triples_fts")
            conn.commit()
        finally:
            conn.close()