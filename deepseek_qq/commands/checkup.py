# -*- coding: utf-8 -*-
"""系统体检、表情库盘点、时长解析（2026-11-15 从 brain_commands.py 机械拆出，方法体没改）"""

from __future__ import annotations

from .. import safe_errors

import re
from datetime import datetime
from pathlib import Path
import logging
import random
import time
from datetime import datetime, timedelta
from typing import Any
from .. import bili_url
from .. import bili_pond
from ..bili_voice import make_learn_reply, status_line, tool_summary
from .. import aesthetic, curriculum, meme, web
from .. import office
from ..onebot import MessageEvent, OneBotError
from ..persona import effective_interests, effective_traits, mood_sentence
from ..web import WebError
log = logging.getLogger(__name__)
from ..brain_util import (
    HELP_TEXT,
    clean_reply,
    clean_task_reply,
    compact_chat,
    compute_typing_delay,
    human_gap,
    in_quiet_hours,
    parse_iso,
    split_bubbles,
)
from ..brain_commands import Path, datetime, re


class CheckupCommands:

    def _system_checkup(self) -> str:
        """一眼看清系统现在怎么样：调度、记忆、B站、token、报错。"""
        lines: list[str] = []
        try:
            sched = getattr(self, "scheduler", None)
            if sched is not None and hasattr(sched, "status"):
                st = sched.status()
                runs = st.get("last_runs") or {}
                total = st.get("task_count") or len(runs)
                lines.append(f"调度：{total} 个任务" + ("" if runs else "（刚启动，还没跑过一轮）"))
                for key in ("mind", "bili_pond", "bili_learn", "moment_tick", "catch_up"):
                    if runs.get(key):
                        lines.append(f"  - {key}: {runs[key][11:16]}")
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("commands/checkup._system_checkup", exc)
            lines.append(f"调度读取失败：{exc}")

        try:
            bank = getattr(self.store, "bank", None)
            if bank is not None:
                stats = bank.stats() if hasattr(bank, "stats") else {}
                lines.append(
                    "记忆：知识 {k} / 日记 {j} / 事实 {f} / 核心 {c}".format(
                        k=stats.get("knowledge", "?"), j=stats.get("journal", "?"),
                        f=stats.get("facts", "?"), c=stats.get("core", "?"))
                )
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("commands/checkup._system_checkup", exc)
            lines.append(f"记忆读取失败：{exc}")

        try:
            learn = getattr(self, "bili_learn", None)
            if learn is not None and learn.available():
                tools = learn.tools()
                lines.append(f"B站：{len(tools)} 个工具可用")
                import os
                audit = Path(self.cfg.data_dir).parent / "data" / "bili_actions.jsonl"
                if audit.exists():
                    rows = audit.read_text(encoding="utf-8").splitlines()[-200:]
                    lines.append(f"  最近 200 次 B 站动作里，最后一条：{rows[-1][:60] if rows else '（还没动过手）'}")
                _ = os  # 保持导入被用掉
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("commands/checkup._system_checkup", exc)
            lines.append(f"B站读取失败：{exc}")

        try:
            logs = (Path(self.cfg.data_dir) / "bot.log").read_text(encoding="utf-8", errors="replace")
            tail = logs.splitlines()[-600:]
            bad = [x for x in tail if " WARNING " in x or " ERROR " in x]
            lines.append(f"最近 600 行日志里：告警/报错 {len(bad)} 条")
            if bad:
                lines.append("  " + bad[-1].split("|", 1)[-1].strip()[:70])
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("commands/checkup._system_checkup", exc)
            lines.append(f"日志读取失败：{exc}")

        return "\n".join(lines) if lines else "体检没拿到数据"
    def _sticker_inventory(self) -> str:
        """报一下表情库现状：哪个分类几张、哪些还空着、怎么加。"""
        ext = (".png", ".jpg", ".jpeg", ".gif", ".webp")
        try:
            root = self._sticker_dir("")
        except Exception as _e97:  # noqa: BLE001
            safe_errors.handle("commands/checkup._sticker_inventory", _e97)
            return "表情库路径读不出来"
        rows: list[str] = []
        total = 0
        has: dict[str, int] = {}
        if root.exists():
            for folder in sorted(root.iterdir()):
                if not folder.is_dir() or folder.name.startswith("_"):
                    continue
                count = len([p for p in folder.glob("*") if p.suffix.lower() in ext])
                if count:
                    has[folder.name] = count
                    total += count
        if not total:
            return "表情库还是空的：面板「系统 → 表情包库」粘个链接就能收，或者 /表情 收藏 <图片链接>"
        rows.append(f"表情库 {total} 张，{len(has)} 个分类：")
        rows.append("、".join(f"{name} {count}" for name, count in sorted(has.items())))
        missing = [c for c in getattr(self, "STICKER_CATEGORIES", set()) if c not in has]
        if missing:
            rows.append("还没有的：" + "、".join(sorted(missing)))
        rows.append("用法：/表情 哈哈哈（按心情挑一张）、/表情 收藏 <链接>、/表情 库")
        return "\n".join(rows)
    @staticmethod
    def _parse_duration(arg: str) -> int:
        match = re.fullmatch(r"(\d+)\s*([smhd]?)", arg.strip().lower())
        if not match:
            return 3600
        value = int(match.group(1))
        unit = match.group(2) or "m"
        return value * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    @staticmethod
    def _weekday(now: datetime) -> str:
        return "周" + "一二三四五六日"[now.weekday()]

    def _cmd_windows(self, arg: str, event=None) -> str:
        """报出本机现在开着哪些窗口（前台那个排第一）。"""
        if event is not None and not self._is_owner(getattr(event, "user_id", 0)):
            return "这个只给阿明看，别人不行"
        computer = getattr(self, "computer", None)
        if computer is None:
            return "我这台机器上看不了窗口"
        try:
            limit = int(arg.strip()) if arg.strip().isdigit() else 12
            info = computer.list_windows(limit=max(1, min(limit, 20)))
        except Exception as exc:  # noqa: BLE001 - 列窗口炸了也要回一句
            safe_errors.handle("commands/checkup._cmd_windows", exc)
            return "窗口没数出来：%s" % type(exc).__name__
        if not isinstance(info, dict):
            return "窗口没数出来"
        if not info.get("ok"):
            return str(info.get("message") or "窗口没数出来")
        rows = [str(info.get("message") or "")]
        for i, win in enumerate(info.get("windows") or [], 1):
            title = str((win or {}).get("title") or "").strip() or "（没标题）"
            mark = "（前台）" if title == (info.get("active") or "") else ""
            rows.append("%s. %s%s" % (i, title[:30], mark))
        return chr(10).join(rows)
