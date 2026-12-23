# -*- coding: utf-8 -*-
"""P11 场景图 / Set-of-Mark（2026-11-19）。

把 UIA 快照（可选 OCR 文本）变成“带编号的元素表”：
- 每个元素有 ref、序号、类型、文字、bbox、是否可点/可输入、来源；
- 运行时只按 ref 操作，不猜坐标；
- OCR 只作为补充文本，不能覆盖 UIA 的可点击元素；
- 密码框永远不进入可输入候选。

这是给“UIA 不完整的窗口”（Canvas、游戏、远程桌面、部分 Electron）留的视觉回退接口。
真正点击仍由 PcDesktop.ui.act 走 UIA；只有 OCR-only 元素才允许 bbox 中心坐标。
"""

from __future__ import annotations

import re
from typing import Any

_CLICK_TYPES = ("button", "link", "menuitem", "tabitem", "tab", "listitem", "treeitem",
                "checkbox", "radio", "combobox", "splitbutton")
_TYPE_TYPES = ("edit", "document", "textbox", "combobox", "spinner", "text")


def _kind(node: dict[str, Any]) -> str:
    text = " ".join(str(node.get(k) or "") for k in ("type", "class", "automation_id")).casefold()
    for word in _CLICK_TYPES:
        if word in text:
            return "click"
    for word in _TYPE_TYPES:
        if word in text:
            return "type"
    return "read"


def _bbox(node: dict[str, Any]) -> dict[str, int]:
    try:
        return {k: int(node.get(k) or 0) for k in ("x", "y", "w", "h")}
    except (TypeError, ValueError):
        return {}


def build_scene(snapshot: dict[str, Any], *, ocr_text: str = "", screenshot: str = "",
                limit: int = 100) -> dict[str, Any]:
    """返回 {ok, snapshot_id, window, source, elements, text, screenshot}。"""
    if not isinstance(snapshot, dict) or not snapshot.get("ok"):
        return {"ok": False, "error": str((snapshot or {}).get("error") or "没有 UIA 快照")}
    nodes = list(snapshot.get("nodes") or [])
    elements: list[dict[str, Any]] = []
    for node in nodes:
        if len(elements) >= max(1, int(limit)):
            break
        if node.get("offscreen"):
            continue
        label = str(node.get("name") or node.get("value") or "").strip()
        if node.get("password"):
            label = label or "(密码框)"
        bbox = _bbox(node)
        kind = _kind(node)
        if node.get("password"):
            kind = "read"
        actions: list[str] = []
        if kind == "click":
            actions.append("click")
        if kind == "type" and not node.get("password"):
            actions.append("type")
        if not actions:
            actions.append("read")
        elements.append({
            "idx": len(elements) + 1,
            "ref": str(node.get("ref") or f"scene:{len(elements)}"),
            "label": label[:160],
            "type": str(node.get("type") or "")[:60],
            "kind": kind,
            "actions": actions,
            "bbox": bbox,
            "enabled": bool(node.get("enabled", True)),
            "password": bool(node.get("password")),
            "source": "uia",
        })
    # OCR-only 行：只作为可读候选，不自动变成点击目标；需要坐标时显式标 source=ocr。
    ocr = str(ocr_text or "").strip()
    if ocr and len(elements) < max(1, int(limit)):
        for line in ocr.splitlines()[:20]:
            clean = re.sub(r"\s+", " ", line).strip()
            if not clean:
                continue
            elements.append({
                "idx": len(elements) + 1,
                "ref": f"ocr:{len(elements) + 1}",
                "label": clean[:160],
                "type": "OCRText",
                "kind": "read",
                "actions": ["read"],
                "bbox": {},
                "enabled": True,
                "password": False,
                "source": "ocr",
            })
            if len(elements) >= max(1, int(limit)):
                break
    return {
        "ok": True,
        "snapshot_id": str(snapshot.get("snapshot_id") or snapshot.get("id") or ""),
        "window": str(snapshot.get("window") or ""),
        "source": "uia+ocr" if ocr else "uia",
        "elements": elements,
        "screenshot": str(screenshot or ""),
        "text": "\n".join(
            f"[{item['idx']}] {item['label']}"
            + (" [密码框]" if item["password"] else "")
            for item in elements
        )[:4000],
        "count": len(elements),
    }


def find_element(scene: dict[str, Any], ref: str = "", idx: int = 0) -> dict[str, Any] | None:
    for item in (scene or {}).get("elements") or []:
        if ref and str(item.get("ref")) == str(ref):
            return item
        if idx and int(item.get("idx") or 0) == int(idx):
            return item
    return None


def render_scene(scene: dict[str, Any], *, limit: int = 18) -> str:
    if not scene.get("ok"):
        return f"场景没看成：{scene.get('error') or '未知'}"
    lines = [f"场景：{scene.get('window') or '(无标题)'}｜{scene.get('count')} 个元素｜{scene.get('source')}"]
    for item in (scene.get("elements") or [])[:max(1, int(limit))]:
        mark = " [密码框，不碰]" if item.get("password") else ""
        actions = "/".join(item.get("actions") or [])
        lines.append(f"[{item.get('idx')}] {item.get('label') or '(无名)'} "
                     f"({item.get('type') or '?'}；{actions}){mark}")
    if int(scene.get("count") or 0) > int(limit):
        lines.append(f"……还有 {int(scene['count']) - int(limit)} 个元素")
    return "\n".join(lines)
