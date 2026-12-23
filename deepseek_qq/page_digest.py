# -*- coding: utf-8 -*-
"""P9 页面读取/题目提取（2026-11-19）。

只做结构化读取：标题、地址、正文、编号题/选项。
不生成答案、不自动提交；写出的文件只是证据。
"""

from __future__ import annotations

import re
from typing import Any

MAX_TEXT = 4000
MAX_QUESTIONS = 30

_Q_RE = re.compile(
    r"^(?:第[一二三四五六七八九十百0-9]+题|[0-9]+[.、)）]|"
    r"[（(][0-9]+[）)]|[一二三四五六七八九十]+、)"
)
_OPT_RE = re.compile(r"^[A-FＡ-Ｆ][.、)）]\s*(.+)$")
# 页面正文有时把多道题压在一行：`1. ...？2. ...？`。只在问号/句号/分号后
# 紧跟题号时断行，避免把正文里的普通数字误切成题。
_INLINE_Q_BREAK = re.compile(
    r"(?<=[？?。！!；;])(?=(?:第[一二三四五六七八九十百0-9]+题|"
    r"[0-9]{1,2}[.、)）]|[（(][0-9]+[）)]))"
)
# `A. 80 B. 443` 这类挤在一行的选项，只在 A-F 标记前断。
_INLINE_OPT_BREAK = re.compile(r"(?:(?<=[？?。！!；;])|(?<=\s))(?=[A-FＡ-Ｆ][.、)）]\s*)")


def _split_inline_questions(text: str) -> str:
    text = _INLINE_Q_BREAK.sub("\n", str(text or ""))
    return _INLINE_OPT_BREAK.sub("\n", text)


def digest_page(info: dict[str, Any]) -> dict[str, Any]:
    """把 page_info 的正文切成标题行、题目和选项。"""
    if not isinstance(info, dict) or not info.get("ok"):
        return {"ok": False, "error": str((info or {}).get("error") or "页面没读到")}
    text = str(info.get("text") or "")[:MAX_TEXT]
    line_text = _split_inline_questions(text)
    lines = [" ".join(line.split()) for line in line_text.splitlines()]
    lines = [line for line in lines if line]
    questions: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in lines:
        if _Q_RE.match(line):
            if len(questions) >= MAX_QUESTIONS:
                break
            current = {"stem": line[:300], "options": []}
            questions.append(current)
            continue
        opt = _OPT_RE.match(line)
        if opt and current is not None:
            current["options"].append(line[:240])
    return {
        "ok": True,
        "title": str(info.get("title") or "")[:160],
        "url": str(info.get("url") or "")[:300],
        "text": text,
        "lines": len(lines),
        "questions": questions,
        "question_count": len(questions),
        "numbered_count": sum(1 for line in lines if _Q_RE.match(line)),
    }


def render_digest(result: dict[str, Any]) -> str:
    if not result.get("ok"):
        return f"页面读取失败：{result.get('error') or '未知原因'}"
    lines = [f"页面：{result.get('title') or '(无标题)'}",
             f"地址：{result.get('url') or ''}",
             f"正文 {result.get('lines')} 行；识别 {result.get('question_count')} 道编号题。"]
    questions = result.get("questions") or []
    for index, item in enumerate(questions[:10], 1):
        lines.append(f"{index}. {item.get('stem')}")
        for opt in (item.get("options") or [])[:6]:
            lines.append(f"   {opt}")
    if len(questions) > 10:
        lines.append(f"……还有 {len(questions) - 10} 道，见保存文件。")
    return "\n".join(lines)
