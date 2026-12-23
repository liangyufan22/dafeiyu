# -*- coding: utf-8 -*-
"""把"合并转发的聊天记录"解析成人能读的文字。

NapCat/OneBot 里，群分享的聊天记录通常是：
1. `{"type":"forward","data":{"id":"<resid>"}}`
2. 或者一张卡片 `{"type":"json","data":{"data":"{...,"app":"com.tencent.multimsg","meta":{...}}"}}`

两种都靠 `get_forward_msg` 取节点，返回形如
`{"messages":[{"sender":{"nickname":"张三"},"time":1699999,"message":[{"type":"text","data":{"text":"在吗"}}]}]}`
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any

MULTIMSG_APP = "com.tencent.multimsg"


def forward_id_from_segments(message: Any) -> str:
    """从消息段里找出聊天记录的 id（没有就返回空串）。"""
    if not isinstance(message, list):
        return ""
    for seg in message:
        if not isinstance(seg, dict):
            continue
        kind = str(seg.get("type") or "")
        data = seg.get("data") or {}
        if kind == "forward":
            fid = str(data.get("id") or data.get("resid") or "")
            if fid:
                return fid
        if kind == "json":
            raw = data.get("data")
            if isinstance(raw, str):
                try:
                    obj = json.loads(raw)
                except json.JSONDecodeError:
                    continue
            elif isinstance(raw, dict):
                obj = raw
            else:
                continue
            app = str(obj.get("app") or "")
            meta = obj.get("meta") or {}
            news = (meta.get("news") or {}) if isinstance(meta, dict) else {}
            if MULTIMSG_APP in app or "chatrecord" in app or news.get("appid") == 900100017:
                for key in ("resid", "id", "fileid"):
                    fid = str(news.get(key) or obj.get(key) or "")
                    if fid:
                        return fid
    return ""


def _seg_text(seg: Any) -> str:
    if not isinstance(seg, dict):
        return ""
    kind = str(seg.get("type") or "")
    data = seg.get("data") or {}
    if kind == "text":
        return str(data.get("text") or "")
    if kind == "at":
        return f"@{data.get('qq') or '某人'}"
    if kind == "image":
        summary = str(data.get("summary") or "")
        return f"[图片{'：' + summary if summary and summary != '[图片]' else ''}]"
    if kind == "face":
        return "[表情]"
    if kind in ("mface", "marketface"):
        return "[表情包]"
    if kind == "record":
        return "[语音]"
    if kind == "video":
        return "[视频]"
    if kind in ("json", "xml"):
        return "[卡片]"
    return ""


def _nodes(payload: Any) -> list[dict[str, Any]]:
    """兼容几种返回形状。"""
    if isinstance(payload, dict):
        for key in ("messages", "data", "message", "nodes"):
            value = payload.get(key)
            if isinstance(value, list) and value:
                payload = value
                break
            if isinstance(value, dict):
                return _nodes(value)
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    return []


def parse_forward(payload: Any, max_nodes: int = 40, max_chars: int = 1800) -> list[dict[str, Any]]:
    """把 get_forward_msg 的返回解析成 [{name, time, text}]。"""
    rows: list[dict[str, Any]] = []
    for node in _nodes(payload)[:max_nodes]:
        sender = node.get("sender") or {}
        name = str(
            sender.get("card") or sender.get("nickname") or sender.get("name")
            or node.get("nickname") or "某人"
        )[:20]
        stamp = ""
        ts = node.get("time") or node.get("timestamp") or node.get("ts")
        if isinstance(ts, (int, float)) and ts > 0:
            try:
                stamp = datetime.fromtimestamp(float(ts)).strftime("%m-%d %H:%M")
            except (OSError, ValueError):
                stamp = ""
        content = node.get("message")
        if isinstance(content, list):
            text = "".join(_seg_text(seg) for seg in content)
        else:
            text = str(node.get("content") or node.get("text") or node.get("raw_message") or "")
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            continue
        rows.append({"name": name, "time": stamp, "text": text[:300]})
    return rows


def render(rows: list[dict[str, Any]], max_chars: int = 1800) -> str:
    """排成一段可读的转述文本。"""
    if not rows:
        return ""
    parts = []
    total = 0
    for row in rows:
        head = row["name"] + (f"({row['time']})" if row.get("time") else "")
        line = f"{head}：{row['text']}"
        if total + len(line) > max_chars:
            parts.append("……（后面还有，先看这些）")
            break
        parts.append(line)
        total += len(line)
    return "\n".join(parts)


def summarize_rows(rows: list[dict[str, Any]], limit: int = 8) -> str:
    """给记忆用的一句话摘要：谁跟谁在聊什么。"""
    if not rows:
        return ""
    names: list[str] = []
    for row in rows:
        if row["name"] not in names:
            names.append(row["name"])
    head = "、".join(names[:4])
    sample = "；".join(f"{row['text'][:24]}" for row in rows[:limit])
    return f"聊天记录里 {head} 在聊：{sample}"[:300]
