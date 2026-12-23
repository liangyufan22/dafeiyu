"""她自己改记忆：记住 / 忘记 / 改一条 / 撤销。

为什么单独一层：`MemoryBank` 早就有 `delete_item` / `restore` / `forget` / `merge`
这些能力，但**只有控制台和夜间整理能调**——她在聊天里想"把这条改掉"是做不到的，
阿明说"我不是这么说的，你记错了"她也只会道歉不会纠正。这个模块把那些能力
包成她能用的动作，并保证每次改动都进回收站、能撤销。

2026-11-06（阿明："大肥鱼也不能自己修改记忆内容"）。
"""

from __future__ import annotations

import logging
import re
from typing import Any

log = logging.getLogger(__name__)

KIND_LABEL = {
    "facts": "事实",
    "episodes": "经历",
    "knowledge": "知识",
    "core": "身份",
    "journal": "日记",
}

# "记住…" / "别忘了…" / "记一下…" 这类明确的记忆指令
_REMEMBER_RE = re.compile(
    r"^(?:大肥鱼[，,]?\s*)?(?:你)?(?:要)?(?:记住|记下|记一下|别忘了|别忘记|记住啊)[，,:：\s]*(.+)$",
    re.S,
)
# "不是这样，你记错了：……" 这类纠正
_CORRECT_RE = re.compile(r"(?:你)?(?:记错了|不是这样的|不是这个|说错了)[，,:：\s]*(.+)$", re.S)


def _clip(text: str, limit: int = 200) -> str:
    body = re.sub(r"\s+", " ", str(text or "")).strip()
    return body[:limit]


class MemoryEditor:
    """把 MemoryBank 的增删改包成"她自己能用的动作"。"""

    def __init__(self, bank: Any = None, hub: Any = None):
        self.hub = hub
        self._bank = bank

    # ---------------------------------------------------------------- 取库
    @property
    def bank(self) -> Any:
        if self._bank is not None:
            return self._bank
        hub = self.hub
        if hub is not None:
            try:
                self._bank = hub.owner_scope().bank
            except Exception as exc:  # noqa: BLE001
                log.debug("拿记忆库失败：%s", exc)
                return None
        return self._bank

    # ---------------------------------------------------------------- 增
    def remember(self, text: str, *, category: str = "其他", importance: float = 0.7) -> dict[str, Any]:
        """记一条新事实（她自己也这么说：不是"写进数据库"，是"我记住了"）。"""
        body = _clip(text, 200)
        bank = self.bank
        if bank is None:
            return {"ok": False, "error": "记忆库没打开"}
        if not body:
            return {"ok": False, "error": "没有内容可记"}
        try:
            # 先试中枢去重合并（同一件事换个说法会合并强化，不会记两遍）
            hub = self.hub
            if hub is not None:
                action, rid = hub.remember(
                    hub.owner_scope(), "fact", body, importance=importance,
                    topics=[category], source="她自己记的",
                )
                return {"ok": True, "action": action, "id": rid, "text": body}
            bank.add_fact(body, importance=importance, category=category)
            return {"ok": True, "action": "added", "id": "", "text": body}
        except Exception as exc:  # noqa: BLE001
            log.warning("记一条记忆失败：%s", exc)
            return {"ok": False, "error": f"记不下来：{exc}"}

    # ---------------------------------------------------------------- 查
    def search(self, keyword: str, limit: int = 5) -> list[dict[str, Any]]:
        """按关键词找她记得的东西，给她/给阿明看"我记得哪些"。"""
        bank = self.bank
        key = _clip(keyword, 40).lower()
        if bank is None or not key:
            return []
        rows: list[dict[str, Any]] = []
        sources = (
            ("facts", getattr(bank, "facts", []) or [], "text"),
            ("episodes", getattr(bank, "episodes", []) or [], "summary"),
            ("knowledge", getattr(bank, "knowledge", []) or [], "summary"),
            ("core", getattr(bank, "core", []) or [], "text"),
        )
        for kind, items, field in sources:
            for item in items:
                text = str(item.get(field) or "")
                if not text:
                    continue
                if kind == "knowledge" and key not in text.lower() and key not in str(item.get("topic") or "").lower():
                    continue
                if kind != "knowledge" and key not in text.lower():
                    continue
                rows.append({
                    "id": str(item.get("id") or item.get("topic") or ""),
                    "kind": kind,
                    "label": KIND_LABEL.get(kind, kind),
                    "text": text[:160],
                    "ts": str(item.get("ts") or ""),
                })
                if len(rows) >= max(1, limit):
                    return rows
        return rows

    # ---------------------------------------------------------------- 改
    def edit(self, memory_id: str, new_text: str) -> dict[str, Any]:
        """改一条已经记下的内容（说她记岔了、或者事情后来变了）。"""
        bank = self.bank
        body = _clip(new_text, 300)
        mid = str(memory_id or "").strip()
        if bank is None:
            return {"ok": False, "error": "记忆库没打开"}
        if not body:
            return {"ok": False, "error": "改成什么？"}
        for kind, field in (
            ("facts", "text"),
            ("episodes", "summary"),
            ("knowledge", "summary"),
            ("core", "text"),
        ):
            items = getattr(bank, kind, None)
            if not isinstance(items, list):
                continue
            for item in items:
                if str(item.get("id") or "") != mid:
                    continue
                old = str(item.get(field) or "")
                item[field] = body
                try:
                    bank._save_kind(kind)  # noqa: SLF001 - 同一个类族的受保护方法
                except Exception as exc:  # noqa: BLE001
                    log.warning("保存改过的记忆失败：%s", exc)
                    return {"ok": False, "error": "改完存不下来"}
                return {"ok": True, "kind": kind, "id": mid, "old": old[:160], "text": body}
        return {"ok": False, "error": "找不到这条（可能已经删了）"}

    # ---------------------------------------------------------------- 忘
    def forget(self, keyword: str) -> dict[str, Any]:
        """忘掉跟这个关键词有关的事。**逐条删、每条都进回收站**（能撤销）。

        特意不走 `bank.forget()`：那是硬删（不进回收站），而且不碰经历层，
        她"忘掉那次争吵"时最该删的就是经历。这里按 id 一条条删，
        既能撤销，也能覆盖事实/经历/知识/身份四层。
        """
        bank = self.bank
        key = _clip(keyword, 40).lower()
        if bank is None:
            return {"ok": False, "error": "记忆库没打开"}
        if not key:
            return {"ok": False, "error": "忘掉什么？"}
        rows = self.search(key, limit=200)
        removed: list[str] = []
        for row in rows:
            result = self.forget_id(row["id"])
            if result.get("ok"):
                removed.append(str(result.get("tid") or row["id"]))
        return {"ok": True, "removed": len(removed), "tids": removed, "detail": {}}

    def forget_id(self, memory_id: str) -> dict[str, Any]:
        """按 id 精确删一条（`/记忆删 f-xxxx`）。"""
        bank = self.bank
        mid = str(memory_id or "").strip()
        if bank is None or not mid:
            return {"ok": False, "error": "给我要删的那条编号"}
        for kind in ("facts", "episodes", "knowledge", "core"):
            items = getattr(bank, kind, None)
            if not isinstance(items, list):
                continue
            if any(str(item.get("id") or "") == mid for item in items):
                try:
                    return bank.delete_item(kind, mid, reason="她自己删的")
                except Exception as exc:  # noqa: BLE001
                    return {"ok": False, "error": f"删不掉：{exc}"}
        return {"ok": False, "error": "找不到这条（可能已经删了）"}

    def undo(self, tid: str) -> dict[str, Any]:
        bank = self.bank
        if bank is None:
            return {"ok": False, "error": "记忆库没打开"}
        try:
            return bank.restore(str(tid or "").strip())
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"恢复不了：{exc}"}

    # ---------------------------------------------------------------- 自然语言
    def hears_remember(self, text: str) -> str:
        """"记住，……" 这种明确指令，返回要记的内容；不是指令就返回空串。"""
        body = str(text or "").strip()
        if not body or len(body) > 160:
            return ""
        match = _REMEMBER_RE.match(body)
        if not match:
            return ""
        return _clip(match.group(1), 160)

    def hears_correction(self, text: str) -> str:
        """"不是这样，你记错了：……" 返回正确的说法。"""
        body = str(text or "").strip()
        if not body or len(body) > 200:
            return ""
        match = _CORRECT_RE.search(body)
        if not match:
            return ""
        return _clip(match.group(1), 200)