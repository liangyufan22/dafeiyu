# -*- coding: utf-8 -*-
"""P5 页面流程（2026-11-19）。

把多条页面动作串成一个**有边界的小流程**：
- 打开 http/https 网页；
- 按可见文字点唯一元素；
- 按标签填唯一输入框；
- 等页面出现指定文字。

它不是自主规划器：流程由主人显式给出，步骤最多 20 条；任何一步失败就停，
不会“继续猜下一步”。也不碰密码框、不自动登录、不绕过验证码。
"""

from __future__ import annotations

import re
import time
from typing import Any

MAX_ACTIONS = 20
MAX_WAIT_SECONDS = 20.0


def parse_script(text: str) -> list[dict[str, str]]:
    """把 `打开 URL | 点击 登录 | 输入 账号=... | 看到 课程` 解析成动作列表。"""
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("流程是空的")
    actions: list[dict[str, str]] = []
    for piece in re.split(r"[|｜]", raw):
        item = piece.strip()
        if not item:
            continue
        head, _, rest = item.partition(" ")
        act = head.strip().lower()
        body = rest.strip()
        if act in ("打开", "打开网址", "打开网页", "open", "openurl", "open_url"):
            if not body:
                raise ValueError("打开缺网址")
            actions.append({"kind": "open", "url": body})
        elif act in ("点击", "点", "click"):
            if not body:
                raise ValueError("点击缺文字")
            actions.append({"kind": "click", "text": body})
        elif act in ("输入", "填", "fill", "type"):
            if "=" in body:
                label, _, value = body.partition("=")
            else:
                label, _, value = body.partition(" ")
            label, value = label.strip(), value.strip()
            if not label or not value:
                raise ValueError("输入要写成 标签=内容")
            actions.append({"kind": "type", "label": label, "text": value})
        elif act in ("看到", "等", "等待", "wait", "see"):
            if not body:
                raise ValueError("看到缺文字")
            actions.append({"kind": "wait", "text": body})
        else:
            raise ValueError(f"不认识的动作：{head}")
    if not actions:
        raise ValueError("流程是空的")
    if len(actions) > MAX_ACTIONS:
        raise ValueError(f"流程最多 {MAX_ACTIONS} 步")
    return actions


class BrowserFlow:
    """一个 BrowserFlow 复用一个 PcDesktop；所有动作仍走原权限/审计。"""

    def __init__(self, desktop: Any):
        self.desktop = desktop

    def run(self, actions: list[dict[str, Any]] | None) -> dict[str, Any]:
        rows = list(actions or [])
        if not rows:
            return {"ok": False, "error": "流程是空的"}
        if len(rows) > MAX_ACTIONS:
            return {"ok": False, "error": f"流程最多 {MAX_ACTIONS} 步"}
        log: list[dict[str, Any]] = []
        for index, action in enumerate(rows, 1):
            if not isinstance(action, dict):
                return {"ok": False, "error": f"第 {index} 步不是动作", "step": index,
                        "log": log}
            kind = str(action.get("kind") or "").strip().lower()
            try:
                if kind == "open":
                    result = self.desktop.open_url(str(action.get("url") or ""))
                elif kind == "click":
                    result = self.desktop.page_click(str(action.get("text") or ""))
                elif kind == "type":
                    result = self.desktop.page_type(
                        str(action.get("label") or ""), str(action.get("text") or ""))
                elif kind == "wait":
                    result = self._wait_text(str(action.get("text") or ""),
                                             float(action.get("wait_seconds") or 8))
                else:
                    return {"ok": False, "error": f"第 {index} 步动作不认识：{kind}",
                            "step": index, "log": log}
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": f"第 {index} 步失败：{exc}",
                        "step": index, "log": log}
            if not isinstance(result, dict) or not result.get("ok"):
                error = str((result or {}).get("error") or "动作返回失败")
                return {"ok": False, "error": f"第 {index} 步失败：{error}",
                        "step": index, "log": log}
            summary = {"step": index, "kind": kind, "ok": True}
            if result.get("message"):
                summary["message"] = str(result["message"])[:80]
            if result.get("url"):
                summary["url"] = str(result["url"])[:160]
            log.append(summary)
        try:
            page = self.desktop.page_info()
        except Exception:  # noqa: BLE001
            page = {}
        return {
            "ok": True,
            "steps": len(log),
            "title": str((page or {}).get("title") or ""),
            "url": str((page or {}).get("url") or ""),
            "text": str((page or {}).get("text") or "")[:400],
            "log": log,
        }

    def _wait_text(self, wanted: str, wait_seconds: float) -> dict[str, Any]:
        needle = str(wanted or "").strip()
        if not needle:
            return {"ok": False, "error": "等什么文字"}
        try:
            wait = max(0.5, min(MAX_WAIT_SECONDS, float(wait_seconds)))
        except (TypeError, ValueError):
            wait = 8.0
        deadline = time.monotonic() + wait
        last: dict[str, Any] = {}
        while True:
            try:
                last = self.desktop.page_info()
            except Exception as exc:  # noqa: BLE001
                last = {"ok": False, "error": f"读页面失败：{exc}"}
            if isinstance(last, dict) and last.get("ok"):
                text = str(last.get("text") or "")
                if needle.casefold() in text.casefold():
                    return {"ok": True, "message": f"看到「{needle}」", "url": last.get("url") or ""}
            if time.monotonic() >= deadline:
                break
            time.sleep(0.3)
        return {"ok": False,
                "error": f"等了 {int(wait)} 秒没看到「{needle}」"
                         + (f"：{last.get('error')}" if last.get("error") else "")}
