# -*- coding: utf-8 -*-
"""本地梗百科（只读）。

词库来自 `dsh-memewiki` 的 `data/memewiki/memes.db`（6792 条），
但这里不接 DSH，也不把 6792 条灌进 `kb.sqlite`：

- 梗库单独一张表，查不到就不注入；
- 只有“像在问梗”才查（“梗 / 出处 / 名场面 / 表情包 …”），
  或者问题里直接出现了某个已知词条，才放行；
- 一次最多带 1 条，避免把普通聊天刷成梗百科。

`knowledge_router.lookup()` 在 B 档常识库之前调用这里；
`ToolKit` 另外注册一个 `meme.lookup`，给 PC 任务链路用。
"""

from __future__ import annotations

import re
import sqlite3
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "data" / "memewiki" / "memes.db"

# 明确在问梗/出处。单独一个“什么意思”不够，必须再命中一个已知词条才放行。
_HINT = re.compile(
    r"梗|梗图|meme|名场面|表情包|黑话|出处|来源|什么梗|啥梗|玩梗|"
    r"怎么用|怎么来的|什么来头|科普一下"
)
_SOFT_HINT = re.compile(r"什么意思|啥意思|是什么|是谁|怎么火|为什么火")
_STEM = re.compile(r"(是什么意思|啥意思|是什么|是谁|怎么火|为什么火).*$")
_SPLIT = re.compile(r"[、,，;；/|]+")
_SPACE = re.compile(r"\s+")
_PUNCT = re.compile(r"[^\w\u4e00-\u9fff]+", re.UNICODE)
_SENTENCE = re.compile(r"[。！？!?\n]")
_PREFIX = re.compile(r"^(来源|含义|概述|释义|定义)[\s:：]+")

_lock = threading.Lock()
_cache: dict[str, Any] = {"key": None, "rows": []}


def available(path: Path | str | None = None) -> bool:
    """词库在不在。"""
    target = Path(path or DEFAULT_PATH)
    try:
        return target.is_file() and target.stat().st_size > 0
    except OSError:
        return False


def _norm(text: Any) -> str:
    """比对用：小写、去空白、去标点。"""
    value = str(text or "").strip().lower()
    value = _SPACE.sub("", value)
    return _PUNCT.sub("", value)


def _clean(text: Any, limit: int) -> str:
    """给提示词用的短文本：压成一行，按字数截断。"""
    value = _SPACE.sub(" ", str(text or "")).strip()
    if limit > 0 and len(value) > limit:
        value = value[: max(0, limit - 1)].rstrip("，,。.;；：:、 ") + "…"
    return value


def _strip_prefix(text: Any) -> str:
    value = _SPACE.sub(" ", str(text or "")).strip()
    return _PREFIX.sub("", value).strip()


def _first_sentence(text: Any, limit: int) -> str:
    """取第一句，顺手剥掉“来源/含义/概述”这类字段前缀。"""
    value = _strip_prefix(text)
    if not value:
        return ""
    return _clean(_SENTENCE.split(value, maxsplit=1)[0], limit)


def _rest_sentences(text: Any, limit: int) -> str:
    """第一句之后的内容，给“怎么用”用。"""
    value = _strip_prefix(text)
    if not value:
        return ""
    parts = _SENTENCE.split(value, maxsplit=1)
    return _clean(parts[1], limit) if len(parts) > 1 else ""


def _tokens(text: str) -> list[str]:
    """复用常识库的 jieba 切词，保证两套检索的口径一致。"""
    try:
        from .kb_store import _tokens as kb_tokens

        return kb_tokens(text)
    except Exception:  # noqa: BLE001
        raw = re.findall(r"[A-Za-z]+|[\u4e00-\u9fff]{2,}", str(text or "").lower())
        return [item for item in raw if len(item) >= 2][:12]


def _load_rows(path: Path) -> list[dict[str, Any]]:
    """整库读进内存。6792 条、17MB，只读一次；词库换了 mtime 会自动重载。"""
    stat = path.stat()
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    with _lock:
        if _cache.get("key") == key:
            return _cache["rows"]

    conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        conn.execute("PRAGMA query_only=ON")
        raw_rows = conn.execute(
            "SELECT title, slug, tags, usage, origin, other, summary, aliases FROM memes"
        ).fetchall()
    finally:
        conn.close()

    rows: list[dict[str, Any]] = []
    for title, slug, tags, usage, origin, other, summary, aliases in raw_rows:
        title_text = str(title or "").strip()
        if not title_text:
            continue
        alias_list = [item.strip() for item in _SPLIT.split(str(aliases or "")) if item.strip()]
        rows.append(
            {
                "title": title_text,
                "slug": str(slug or ""),
                "tags": str(tags or ""),
                "usage": str(usage or ""),
                "origin": str(origin or ""),
                "other": str(other or ""),
                "summary": str(summary or ""),
                "title_norm": _norm(title_text),
                "alias_norm": tuple(_norm(item) for item in alias_list if _norm(item)),
                "tag_norm": _norm(tags),
                "summary_norm": _norm(summary),
            }
        )

    with _lock:
        _cache["key"] = key
        _cache["rows"] = rows
    return rows


def _score(row: dict[str, Any], query_norm: str, tokens: list[str]) -> float:
    """一条词条和这句话有多像。0~1，越高越像。"""
    title = row["title_norm"]
    if not title:
        return 0.0
    if query_norm == title:
        return 1.0
    for alias in row["alias_norm"]:
        if query_norm == alias:
            return 0.99

    score = 0.0
    stem = _STEM.sub("", query_norm)
    if len(stem) >= 2:
        if stem == title:
            score = max(score, 0.97)
        for alias in row["alias_norm"]:
            if stem == alias:
                score = max(score, 0.96)

    if len(title) >= 2 and title in query_norm:
        # 两字标题容易误伤（“沙发”“顶帖”），三字以上更可信
        score = max(score, 0.94 if len(title) >= 3 else 0.88)
    elif len(title) == 1 and query_norm.startswith(title) and (
        _HINT.search(query_norm) or _SOFT_HINT.search(query_norm)
    ):
        # “囧是什么意思”这类单字词条，只认句首
        score = 0.94

    for alias in row["alias_norm"]:
        if len(alias) >= 2 and alias in query_norm:
            score = max(score, 0.92 if len(alias) >= 3 else 0.86)
        elif len(alias) == 1 and query_norm.startswith(alias) and (
            _HINT.search(query_norm) or _SOFT_HINT.search(query_norm)
        ):
            score = max(score, 0.90)

    if not tokens:
        return score

    total = float(len(tokens))
    title_hits = sum(1 for token in tokens if token in title)
    alias_hits = sum(1 for token in tokens if any(token in alias for alias in row["alias_norm"]))
    tag_hits = sum(1 for token in tokens if token in row["tag_norm"])
    summary_hits = sum(1 for token in tokens if token in row["summary_norm"])
    token_score = (
        0.62 * (title_hits / total)
        + 0.18 * (alias_hits / total)
        + 0.12 * (tag_hits / total)
        + 0.08 * (summary_hits / total)
    )
    return max(score, token_score)


def _format(rows: list[dict[str, Any]], max_chars: int) -> str:
    lines: list[str] = []
    for row in rows:
        lines.append(f"【梗百科】{row['title']}")
        one = _first_sentence(row["usage"], 150) or _first_sentence(row["summary"], 150)
        if one:
            lines.append(f"一句话：{one}")
        rest = _rest_sentences(row["usage"], 170)
        if rest:
            lines.append(f"怎么用：{rest}")
        origin = _first_sentence(row["origin"], 150)
        if origin:
            lines.append(f"出处：{origin}")
    text = "\n".join(lines).strip()
    if max_chars > 0 and len(text) > max_chars:
        text = text[: max(0, max_chars - 1)].rstrip("，,。.;；：:、 ") + "…"
    return text


def lookup(
    text: str,
    *,
    top: int = 1,
    min_score: float = 0.55,
    max_chars: int = 600,
    path: Path | str | None = None,
) -> dict[str, Any] | None:
    """查一条梗。不像在问梗、或者没命中，就返回 None。"""
    value = _SPACE.sub(" ", str(text or "")).strip()
    if not value:
        return None
    query_norm = _norm(value)
    if not query_norm:
        return None

    hard_hint = bool(_HINT.search(query_norm))
    soft_hint = bool(_SOFT_HINT.search(query_norm))
    if not hard_hint and not soft_hint:
        return None

    target = Path(path or DEFAULT_PATH)
    if not available(target):
        return None

    try:
        rows = _load_rows(target)
    except (OSError, sqlite3.Error):
        return None

    tokens = _tokens(value)
    limit = max(1, int(top or 1))
    threshold = max(0.0, min(1.0, float(min_score)))
    scored: list[tuple[float, dict[str, Any]]] = []
    for row in rows:
        score = _score(row, query_norm, tokens)
        if score >= threshold:
            scored.append((score, row))
    if not scored:
        return None
    scored.sort(key=lambda item: (-item[0], len(item[1]["title"]), item[1]["title"]))

    # 只有“什么意思/是什么”这类软提示时，必须是非常像的命中才放行，
    # 否则“你是什么意思”也会被随便一条梗接住。
    if not hard_hint and scored[0][0] < 0.90:
        return None

    picked = [row for _, row in scored[:limit]]
    block = _format(picked, max_chars)
    if not block:
        return None
    return {
        "ok": True,
        "titles": [row["title"] for row in picked],
        "rows": picked,
        "score": round(scored[0][0], 3),
        "block": block,
    }


def stats(path: Path | str | None = None) -> dict[str, Any]:
    """面板/自检用：词库多少条、多大。"""
    target = Path(path or DEFAULT_PATH)
    if not target.is_file():
        return {"ok": True, "available": False, "rows": 0, "bytes": 0, "path": str(target)}
    conn = sqlite3.connect(target.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    try:
        rows = int(conn.execute("SELECT count(*) FROM memes").fetchone()[0])
    finally:
        conn.close()
    return {
        "ok": True,
        "available": True,
        "rows": rows,
        "bytes": target.stat().st_size,
        "path": str(target),
    }
