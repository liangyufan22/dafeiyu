"""发送前审核 + 安慰资源库：防止不合时宜的话发出去。"""

from __future__ import annotations

import json
import logging
import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)
DIR = Path("data/comfort_resources")
APPROVED = DIR / "approved.json"
AVOID = DIR / "avoid.json"
LEARNED = DIR / "learned.jsonl"


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def resources() -> tuple[dict[str, list[str]], list[str]]:
    approved = _read_json(APPROVED, {})
    avoid = _read_json(AVOID, [])
    if not isinstance(approved, dict):
        approved = {}
    if not isinstance(avoid, list):
        avoid = []
    learned: dict[str, list[str]] = {}
    try:
        for line in LEARNED.read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            text = str(item.get("text") or "").strip()
            if text:
                learned.setdefault(str(item.get("kind") or "soft"), []).append(text)
    except (OSError, json.JSONDecodeError) as exc:
        _se.handle("comfort_guard.py::resources::1", exc, level="log")
    for kind, lines in learned.items():
        approved.setdefault(kind, [])
        approved[kind] = list(dict.fromkeys(approved[kind] + lines))
    return approved, [str(x) for x in avoid]


def evaluate(
    reply: str,
    assessment: dict[str, Any] | None = None,
    plan: dict[str, Any] | None = None,
    material: str = "",
    recent: list[str] | None = None,
) -> dict[str, Any]:
    text = (reply or "").strip()
    approved, avoid = resources()
    issues: list[str] = []
    if not text:
        issues.append("空消息")
    for word in avoid:
        if word and word in text:
            issues.append(f"禁止词：{word}")
    if text.count("?") + text.count("？") > 1:
        issues.append("问号太多")
    if plan and not plan.get("ask") and ("?" in text or "？" in text):
        issues.append("提案要求这一条不问问题")
    state = assessment or {}
    if (state.get("risk") or int(state.get("distress") or 0) >= 65) and re.search(
        r"哈哈|笑死|好耶|开心|冲|起飞|太棒了", text
    ):
        issues.append("对方很难受时语气太欢快")
    for old in (recent or [])[-3:]:
        if old and len(old) > 8 and SequenceMatcher(None, text, old).ratio() > 0.82:
            issues.append("和最近说过的话太像")
            break
    if len(text) > 260:
        issues.append("太长")
    return {"ok": not issues, "issues": issues, "score": max(0, 100 - 18 * len(issues))}


def safe_line(assessment: dict[str, Any] | None = None, plan: dict[str, Any] | None = None) -> str:
    approved, _ = resources()
    state = assessment or {}
    if state.get("risk") or int(state.get("distress") or 0) >= 65:
        pool = approved.get("ack") or approved.get("soft") or ["我在，先陪你缓一会儿"]
    elif plan and plan.get("ask"):
        pool = approved.get("questions") or approved.get("soft") or ["你现在最想说的是哪一段呀？"]
    else:
        pool = approved.get("soft") or approved.get("ack") or ["我在，先陪你缓一会儿"]
    return pool[0] if pool else "我在，先陪你缓一会儿"


def learn(text: str, kind: str = "soft") -> None:
    value = re.sub(r"\s+", " ", (text or "").strip())[:160]
    if len(value) < 4:
        return
    approved, avoid = resources()
    if any(word and word in value for word in avoid):
        return
    DIR.mkdir(parents=True, exist_ok=True)
    try:
        with LEARNED.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"text": value, "kind": kind}, ensure_ascii=False) + "\n")
    except OSError as exc:
        log.debug("安慰资源学习写入失败：%s", exc)
