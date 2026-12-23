# -*- coding: utf-8 -*-
"""说错话能当场改口。

为什么要有这个：`voice_guard` 只管"发之前"，可有些话是发出去才觉得不对的
（"你编的吧？""说岔了吧"）。`onebot.delete_msg` 一直躺在那里没人用，于是她
只能用"对不起我错了"来解释，而不能真的把那句话收回来说清楚。

这里的规矩（都是硬的）：
- 只撤回**她自己**刚发的消息，按 message_id，不猜；
- 有时间窗（默认 45 秒）——过了就算历史，不装没说过；
- 每小时有额度（默认 3 次），防止被人拿"撤回"当玩具；
- 只有主人，或者"她刚才那句话回的那个人"能触发；
- 每一笔都记进 `data/recall.json` 和日志，撤回不是抹痕迹。
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

DEFAULTS = {
    "enabled": True,
    "window": 45.0,
    "max_per_hour": 3,
    "keep": 12,
    "log": True,
}

# "你编的吧" / "说错了" / "重说" —— 这些是她该收回话的信号
_HINT = re.compile(
    r"(你(这|那)?(句|条)?话?(是不是|有没有|该不会)?(是|在)?(编|瞎编|胡诌|乱说|瞎说|蒙|猜)"
    r"|编的吧|编的\b|瞎编|胡编|胡说八道|胡说\b"
    r"|说错了|讲错了|说岔了|说反了|说糊了|记错了"
    r"|你重说|重新说|再说一遍|再说一次|重讲"
    r"|撤回|收回去|收回|删掉那句|删了那句|别这么说"
    r"|不对吧|你骗我|骗人的吧|别(瞎|乱)说)"
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

# 纯命令不在这里管（/撤回 交给命令分派）
_CMD = ("/", "／")

# 这些"撤回"其实是在说别人的消息/在聊功能，别乱动自己的
_OTHERS = re.compile(
    r"(撤回(这条|他的|别人的|那条)|撤回消息|撤回功能|撤回.{0,3}(设置|配置|按钮|权限|次数|机制))"
)


def wants_recall(text: str) -> bool:
    """这句话是不是在说"你刚才说错了"。"""
    body = str(text or "").strip()
    if not body or body.startswith(_CMD):
        return False
    if len(body) > 60:  # 太长的句子多半在讲道理，不是在纠正她
        return False
    if _OTHERS.search(body):
        return False
    return bool(_HINT.search(body))


class RecallBook:
    """记着她刚才说了什么（带 message_id），好让她能收回。"""

    def __init__(self, data_dir: Path | str, cfg: Any = None) -> None:
        self.path = Path(data_dir) / "recall.json"
        self._cfg = cfg
        self.data: dict[str, Any] = {"keys": {}, "hits": 0, "days": {}}
        self._load()

    # ── 配置
    def setting(self, key: str) -> Any:
        conf = dict(DEFAULTS)
        try:
            if callable(self._cfg):
                conf.update(self._cfg() or {})
            elif isinstance(self._cfg, dict):
                conf.update(self._cfg)
        except Exception as exc:  # noqa: BLE001
            _se.handle("recall.py::RecallBook.setting::1", exc, level="silent")
        return conf.get(key, DEFAULTS.get(key))

    def enabled(self) -> bool:
        return bool(self.setting("enabled"))

    def window(self) -> float:
        return max(5.0, float(self.setting("window") or 45.0))

    # ── 存盘
    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self.data.update(raw)
        except Exception as exc:  # noqa: BLE001
            _se.handle("recall.py::RecallBook._load::1", exc, level="silent")
        if not isinstance(self.data.get("keys"), dict):
            self.data["keys"] = {}
        if not isinstance(self.data.get("days"), dict):
            self.data["days"] = {}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(
                json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as exc:  # noqa: BLE001
            _se.handle("recall.py::RecallBook._save::1", exc, level="silent")

    # ── 记账
    def remember(self, key: str, ids: list[str], text: str, to: int = 0) -> None:
        """她刚发出去一句，把 message_id 记下来。"""
        ids = [str(i) for i in (ids or []) if str(i or "").strip()]
        if not ids:
            return
        rows = list((self.data.get("keys") or {}).get(key) or [])
        rows.append(
            {
                "ids": ids,
                "text": str(text or "")[:300],
                "to": int(to or 0),
                "at": datetime.now().isoformat(timespec="seconds"),
                "ts": time.time(),
            }
        )
        keep = max(2, int(self.setting("keep") or 12))
        self.data.setdefault("keys", {})[key] = rows[-keep:]
        self._save()

    def last(self, key: str, within: float | None = None) -> dict[str, Any] | None:
        """这个会话里她最后发的那条（在时间窗内）。"""
        rows = list((self.data.get("keys") or {}).get(key) or [])
        if not rows:
            return None
        row = rows[-1]
        span = self.window() if within is None else float(within)
        try:
            age = time.time() - float(row.get("ts") or 0)
        except Exception:  # noqa: BLE001
            return None
        if age > span:
            return None
        return row

    def drop(self, key: str) -> None:
        """收回过了，这条不再留着（防止反复撤同一条）。"""
        rows = list((self.data.get("keys") or {}).get(key) or [])
        if rows:
            rows.pop()
        self.data.setdefault("keys", {})[key] = rows
        self._save()

    def forget(self, key: str) -> dict[str, Any] | None:
        """拿走最后一条（给 /撤回 用）。"""
        rows = list((self.data.get("keys") or {}).get(key) or [])
        if not rows:
            return None
        row = rows.pop()
        self.data.setdefault("keys", {})[key] = rows
        self._save()
        return row

    # ── 额度
    def spend(self, key: str, hourly: dict[str, list[float]] | None = None) -> bool:
        """领一次撤回额度。`hourly` 外部可传，默认用自己记的。"""
        limit = max(0, int(self.setting("max_per_hour") or 0))
        if limit <= 0:
            return False
        now = time.time()
        book = hourly if hourly is not None else self.data.setdefault("hourly", {})
        marks = [float(t) for t in (book.get(key) or []) if now - float(t) < 3600]
        if len(marks) >= limit:
            book[key] = marks
            return False
        marks.append(now)
        book[key] = marks
        self._save()
        return True

    def log(self, key: str, entry: dict[str, Any], why: str = "") -> None:
        """撤回要留痕：撤了什么、为什么、谁让撤的。"""
        day = f"{datetime.now():%Y-%m-%d}"
        days = self.data.setdefault("days", {})
        days[day] = int(days.get(day) or 0) + 1
        self.data["hits"] = int(self.data.get("hits") or 0) + 1
        self.data["last"] = {
            "key": key,
            "text": str(entry.get("text") or "")[:160],
            "ids": entry.get("ids") or [],
            "why": str(why or "")[:120],
            "at": datetime.now().isoformat(timespec="seconds"),
        }
        self._save()
        if not bool(self.setting("log")):
            return
        try:
            path = self.path.parent / "recall_log.jsonl"
            with path.open("a", encoding="utf-8") as fp:
                fp.write(
                    json.dumps(
                        {
                            "at": datetime.now().isoformat(timespec="seconds"),
                            "key": key,
                            "why": str(why or "")[:120],
                            "text": str(entry.get("text") or "")[:300],
                            "ids": entry.get("ids") or [],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
            if path.stat().st_size > 400_000:
                lines = path.read_text(encoding="utf-8").splitlines()[-1500:]
                path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            _se.handle("recall.py::RecallBook.log::1", exc, level="silent")

    # ── 读数
    def stats(self) -> dict[str, Any]:
        keys = self.data.get("keys") or {}
        return {
            "enabled": self.enabled(),
            "window": self.window(),
            "max_per_hour": int(self.setting("max_per_hour") or 0),
            "chats": len(keys),
            "hits": int(self.data.get("hits") or 0),
            "today": int((self.data.get("days") or {}).get(f"{datetime.now():%Y-%m-%d}") or 0),
            "days": dict(sorted((self.data.get("days") or {}).items())[-14:]),
            "last": self.data.get("last") or None,
        }

    def recent(self, limit: int = 10) -> list[dict[str, Any]]:
        """最近几条她说过、还能收回的话（面板/命令用）。"""
        out: list[dict[str, Any]] = []
        for key, rows in (self.data.get("keys") or {}).items():
            for row in rows[-3:]:
                item = dict(row)
                item["key"] = key
                out.append(item)
        out.sort(key=lambda r: float(r.get("ts") or 0), reverse=True)
        return out[: max(1, int(limit))]


def key_for(*, group_id: int = 0, user_id: int = 0) -> str:
    return f"group:{int(group_id)}" if int(group_id or 0) else f"private:{int(user_id or 0)}"


def recall_note() -> str:
    """插进她这一轮输入里的那句话：别解释机制，直接改口。"""
    return "（我上一条说错了，已经把它撤回来了。现在用本来那句话的语气重新说，不要解释「撤回」这件事，也不要道歉个没完）"