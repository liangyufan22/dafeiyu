# -*- coding: utf-8 -*-
"""群管理：踢人 / 禁言 / 解禁 / 群公告 / 新人招呼。

她 2026-10 起在一堆群里是管理员，可是手里没有一把能用的工具 —— 广告号被放进来
那次，只能干看着。这里把 NapCat 的几个群管理接口包成"能带回执的人话"：

- 只认阿明（命令发起来的人）；
- 她自己不是管理员 / 群主时，明确回"我不是管理员，动不了"，而不是装作踢了；
- 绝不动群主、管理员、以及阿明本人；
- 每次动作都记进 `data/group_admin.jsonl`，出事能查。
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
    "max_ban_minutes": 4320,  # 最多禁三天
    "notice_max_chars": 300,
    "greet": True,
    "greet_per_group_per_day": 3,
    "cache_seconds": 300,
}

ROLE_CN = {"owner": "群主", "admin": "管理员", "member": "群员"}

_QQ = re.compile(r"\d{5,12}")

# 新人招呼：不要再从写死的四句里随机抽了。群事件走 GroupGreet 现场生成；
# `greet_line` 只留一个兼容测试/无模型环境的最小兜底。
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


def parse_target(arg: str) -> tuple[int, str]:
    """从一段话里抠出 QQ 号，剩下的当附加信息。"""
    text = str(arg or "")
    match = _QQ.search(text)
    if not match:
        return 0, text.strip()
    qq = int(match.group())
    rest = (text[: match.start()] + " " + text[match.end():]).strip(" ，,：:")
    return qq, rest


def parse_minutes(arg: str) -> int:
    """「10」=10 分钟，「1小时」=60，「1天」=1440，「2h」=120。认不出回 0。"""
    text = str(arg or "").strip().lower()
    match = re.search(r"(\d+(?:\.\d+)?)\s*(分钟|分|min|小时|时|h|天|d|秒|s)?", text)
    if not match:
        return 0
    try:
        num = float(match.group(1))
    except ValueError:
        return 0
    unit = (match.group(2) or "分钟").lower()
    if unit in ("秒", "s"):
        return max(1, int(round(num / 60)))
    if unit in ("小时", "时", "h"):
        return int(round(num * 60))
    if unit in ("天", "d"):
        return int(round(num * 1440))
    return int(round(num))


def human_minutes(minutes: int) -> str:
    minutes = int(minutes or 0)
    if minutes <= 0:
        return "解开了"
    if minutes % 1440 == 0:
        return f"{minutes // 1440} 天"
    if minutes % 60 == 0:
        return f"{minutes // 60} 小时"
    return f"{minutes} 分钟"


class GroupAdmin:
    """群里的那双手。所有方法都返回 `{"ok": bool, "text": str}`，好直接回话。"""

    def __init__(self, onebot: Any, cfg: Any, store: Any = None, self_id: int = 0) -> None:
        self.onebot = onebot
        self.cfg = cfg
        self.store = store
        self.self_id = int(self_id or 0)
        self._members: dict[tuple[int, int], tuple[float, dict[str, Any]]] = {}
        self._log_path: Path | None = None

    # ── 配置
    def _conf(self) -> dict[str, Any]:
        conf = dict(DEFAULTS)
        try:
            got = self.cfg.get("bot.group_admin", {}) or {}
            if isinstance(got, dict):
                conf.update(got)
        except Exception as exc:  # noqa: BLE001
            _se.handle("group_admin.py::GroupAdmin._conf::1", exc, level="silent")
        return conf

    def enabled(self) -> bool:
        return bool(self._conf().get("enabled", True))

    def owner_qq(self) -> int:
        try:
            return int(self.cfg.get("bot.owner_qq", 0) or 0)
        except Exception:  # noqa: BLE001
            return 0

    # ── 成员信息（带缓存，别每次问 NapCat）
    def member(self, group_id: int, user_id: int, refresh: bool = False) -> dict[str, Any]:
        key = (int(group_id), int(user_id))
        conf = self._conf()
        ttl = max(1.0, float(conf.get("cache_seconds") or 300))
        hit = self._members.get(key)
        now = time.time()
        if hit and not refresh and now - hit[0] < ttl:
            return hit[1]
        info: dict[str, Any] = {}
        getter = getattr(self.onebot, "get_group_member_info", None)
        if callable(getter):
            try:
                data = getter(int(group_id), int(user_id))
                if isinstance(data, dict):
                    info = data
            except Exception:  # noqa: BLE001
                info = {}
        self._members[key] = (now, info)
        return info

    def role(self, group_id: int, user_id: int, refresh: bool = False) -> str:
        info = self.member(group_id, user_id, refresh=refresh)
        role = str((info or {}).get("role") or "").strip().lower()
        return role or "member"

    def can_manage(self, group_id: int) -> bool:
        """她自己在这个群里有没有管理权限。"""
        if not self.self_id:
            try:
                self.self_id = int(self.cfg.get("onebot.self_id", 0) or 0)
            except Exception:  # noqa: BLE001
                self.self_id = 0
        if not self.self_id:
            return False
        return self.role(group_id, self.self_id) in ("admin", "owner")

    # ── 留痕
    def _log(self, action: str, **fields: Any) -> None:
        try:
            if self._log_path is None:
                base = getattr(self.cfg, "data_dir", None)
                if base is None:
                    return
                self._log_path = Path(base) / "group_admin.jsonl"
            row = {
                "at": datetime.now().isoformat(timespec="seconds"),
                "action": action,
                **{k: v for k, v in fields.items() if v not in (None, "")},
            }
            with self._log_path.open("a", encoding="utf-8") as fp:
                fp.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception as exc:  # noqa: BLE001
            _se.handle("group_admin.py::GroupAdmin._log::1", exc, level="silent")

    # ── 动作
    def _guard(self, group_id: int, user_id: int, verb: str) -> str:
        """返回空串 = 可以动手；否则是不许动的原因（人话）。"""
        if not self.enabled():
            return "群管理我关着呢，阿明没给我开"
        if not int(group_id or 0):
            return "得告诉我群号：/踢人 群号 QQ号"
        if not int(user_id or 0):
            return "得告诉我 QQ 号"
        owner = self.owner_qq()
        if owner and int(user_id) == owner:
            return "那是阿明，我不动他"
        if self.self_id and int(user_id) == int(self.self_id):
            return "那是我自己呀"
        if not self.can_manage(int(group_id)):
            return "我不是这个群的管理员，动不了"
        role = self.role(int(group_id), int(user_id))
        if role in ("owner", "admin"):
            return f"对方是{ROLE_CN.get(role, '管理员')}，我动不了"
        return ""

    def kick(self, group_id: int, user_id: int, reason: str = "") -> dict[str, Any]:
        group_id, user_id = int(group_id or 0), int(user_id or 0)
        why = self._guard(group_id, user_id, "踢")
        if why:
            return {"ok": False, "text": why}
        try:
            self.onebot.set_group_kick(group_id, user_id, False)
        except Exception as exc:  # noqa: BLE001
            self._log("kick_failed", group_id=group_id, user_id=user_id, error=str(exc)[:120])
            return {"ok": False, "text": f"没踢动：{str(exc)[:60]}"}
        self._log("kick", group_id=group_id, user_id=user_id, reason=reason)
        tail = f"，原因：{reason}" if reason else ""
        return {"ok": True, "text": f"踢了 {user_id}{tail}"}

    def ban(self, group_id: int, user_id: int, minutes: int) -> dict[str, Any]:
        group_id, user_id = int(group_id or 0), int(user_id or 0)
        minutes = int(minutes or 0)
        conf = self._conf()
        cap = max(1, int(conf.get("max_ban_minutes") or 4320))
        if minutes <= 0:
            return self.unban(group_id, user_id)
        minutes = min(minutes, cap)
        why = self._guard(group_id, user_id, "禁言")
        if why:
            return {"ok": False, "text": why}
        try:
            self.onebot.set_group_ban(group_id, user_id, minutes * 60)
        except Exception as exc:  # noqa: BLE001
            self._log("ban_failed", group_id=group_id, user_id=user_id, error=str(exc)[:120])
            return {"ok": False, "text": f"没禁成：{str(exc)[:60]}"}
        self._log("ban", group_id=group_id, user_id=user_id, minutes=minutes)
        return {"ok": True, "text": f"把 {user_id} 禁言 {human_minutes(minutes)}"}

    def unban(self, group_id: int, user_id: int) -> dict[str, Any]:
        group_id, user_id = int(group_id or 0), int(user_id or 0)
        if not self.enabled():
            return {"ok": False, "text": "群管理我关着呢，阿明没给我开"}
        if not group_id or not user_id:
            return {"ok": False, "text": "得告诉我群号和他的 QQ 号"}
        if not self.can_manage(group_id):
            return {"ok": False, "text": "我不是这个群的管理员，动不了"}
        try:
            self.onebot.set_group_ban(group_id, user_id, 0)
        except Exception as exc:  # noqa: BLE001
            self._log("unban_failed", group_id=group_id, user_id=user_id, error=str(exc)[:120])
            return {"ok": False, "text": f"没解开：{str(exc)[:60]}"}
        self._log("unban", group_id=group_id, user_id=user_id)
        return {"ok": True, "text": f"把 {user_id} 的解开了"}

    def notice(self, group_id: int, text: str) -> dict[str, Any]:
        group_id = int(group_id or 0)
        body = str(text or "").strip()
        conf = self._conf()
        cap = max(20, int(conf.get("notice_max_chars") or 300))
        if not body:
            return {"ok": False, "text": "公告写点什么？/群公告 内容"}
        if len(body) > cap:
            body = body[:cap].rstrip() + "…"
        if not self.enabled():
            return {"ok": False, "text": "群管理我关着呢，阿明没给我开"}
        if not self.can_manage(group_id):
            return {"ok": False, "text": "我不是这个群的管理员，发不了公告"}
        try:
            self.onebot.send_group_notice(group_id, body)
        except Exception as exc:  # noqa: BLE001
            self._log("notice_failed", group_id=group_id, error=str(exc)[:120])
            return {"ok": False, "text": f"公告没发出去：{str(exc)[:60]}"}
        self._log("notice", group_id=group_id, chars=len(body))
        return {"ok": True, "text": f"公告发出去了：{body[:40]}"}

    # ── 新人招呼
    def greet_line(self, nickname: str = "") -> str:
        """无模型环境的最小兜底；真正的群招呼在 GroupGreet 里现场生成。"""
        name = str(nickname or "").strip()
        if name and len(name) <= 12:
            return f"{name}，来啦"
        return "来啦"

    def greet_allowed(self, group_id: int) -> bool:
        """同一个群一天招呼太多次就烦人，给个闸。"""
        conf = self._conf()
        if not conf.get("greet", True):
            return False
        cap = max(0, int(conf.get("greet_per_group_per_day") or 0))
        if cap <= 0:
            return False
        state = getattr(self.store, "state", None)
        if not isinstance(state, dict):
            return True
        book = state.setdefault("group_greet_new", {})
        today = f"{datetime.now():%Y-%m-%d}"
        if book.get("day") != today:
            book.clear()
            book["day"] = today
            book["counts"] = {}
        counts = book.setdefault("counts", {})
        used = int(counts.get(str(group_id)) or 0)
        if used >= cap:
            return False
        counts[str(group_id)] = used + 1
        return True