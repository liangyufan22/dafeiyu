# -*- coding: utf-8 -*-
"""记忆相关命令（记住/记忆/改记忆/隐私/他是谁）（2026-11-15 从 brain_commands.py 机械拆出，方法体没改）"""

from __future__ import annotations

from .. import safe_errors

import re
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
from ..brain_commands import Path, re


class MemoryCommands:

    @staticmethod
    def _parse_table_arg(arg: str) -> tuple[str, list[str], list[list[str]]]:
        """/表格 标题|列1,列2|第一行,第二行 → (标题, 表头, 数据行)。"""
        parts = [p.strip() for p in (arg or "").split("|") if p.strip()]
        if not parts:
            return "", [], []
        title = parts[0]
        header = [c.strip() for c in parts[1].split(",")] if len(parts) > 1 else []
        rows = [[c.strip() for c in chunk.split(",")] for chunk in parts[2:]]
        return title, header, rows
    def _memory_editor(self):
        """她自己改记忆的小工具（记住/忘记/改一条）。"""
        from ..memory_edit import MemoryEditor

        hub = getattr(self, "memory_hub", None)
        bank = getattr(self.store, "bank", None)
        return MemoryEditor(bank=bank, hub=hub)
    def _cmd_memory_add(self, arg: str) -> str:
        """"记住，我不吃香菜" → 真记下来。"""
        text = str(arg or "").strip()
        if not text:
            return "记什么？说完「记住」再给我一句话"
        result = self._memory_editor().remember(text)
        if not result.get("ok"):
            return str(result.get("error") or "没记下来")
        if result.get("action") == "merged":
            return f"好，这条我脑子里本来有，我补全了：{text[:40]}"
        return f"记下了：{text[:40]}"
    def _cmd_memory_forget(self, arg: str) -> str:
        text = str(arg or "").strip()
        if not text:
            return "忘掉什么？给我个关键词"
        result = self._memory_editor().forget(text)
        if not result.get("ok"):
            return str(result.get("error") or "忘不掉")
        removed = int(result.get("removed") or 0)
        if not removed:
            return f"我翻了一遍，没有跟「{text}」有关的事——是不是换个词说？"
        return f"好，跟「{text}」有关的 {removed} 条我放进回收站了，反悔了还能捞回来"
    def _cmd_memory(self, arg: str) -> str:
        """`/记忆` 看她最近记着的事，`/记忆 关键词` 查。"""
        editor = self._memory_editor()
        key = str(arg or "").strip()
        rows = editor.search(key, limit=6) if key else []
        if not key:
            bank = editor.bank
            facts = list(getattr(bank, "facts", []) or [])[-5:] if bank is not None else []
            if not facts:
                return "我脑子里还空着"
            lines = ["我最近记着这些："]
            for item in facts:
                lines.append(f"· {str(item.get('text') or '')[:60]}")
            lines.append("想看某件事就发 /记忆 关键词")
            return "\n".join(lines)
        if not rows:
            return f"跟「{key}」有关的事我一时想不起来"
        lines = [f"跟「{key}」有关的，我记着 {len(rows)} 条："]
        for row in rows:
            lines.append(f"[{row['kind'][:4]}] {row['id'] or '?'} {row['text'][:52]}")
        lines.append("要改就发 /改记忆 编号 新的说法；要删就发 /记忆删 编号")
        return "\n".join(lines)
    def _cmd_memory_edit(self, arg: str) -> str:
        """`/改记忆 f-1a2b3c 新的说法`。"""
        body = str(arg or "").strip()
        parts = body.split(None, 1)
        if len(parts) < 2:
            return "用法：/改记忆 编号 新的说法（编号用 /记忆 关键词 查）"
        mid, new_text = parts[0], parts[1]
        if mid in ("删", "delete", "drop"):
            result = self._memory_editor().forget_id(new_text.strip())
        else:
            result = self._memory_editor().edit(mid, new_text)
        if not result.get("ok"):
            return str(result.get("error") or "没改成")
        if result.get("kind"):
            return f"改好了：{str(result.get('text') or '')[:40]}"
        return "好了，那条我忘掉了（还在回收站里）"
    def _cmd_privacy(self, arg: str) -> str:
        """`/隐私` 看现在哪些事不能说；`/隐私 隐藏 关键词` 把它设成保密。

        三档（2026-11-14 阶段二）：
          公开 public —— 群里也能说
          私聊 owner  —— 群里知道有这回事，但不当细节复述
          保密 secret —— 谁问都只能说"这个不方便说"
        """
        graph = self.social_graph() if hasattr(self, "social_graph") else None
        if graph is None:
            return "人物图还没建好，等一会再试"
        from .. import privacy_lens

        body = str(arg or "").strip()
        parts = body.split(None, 1)
        action = parts[0] if parts else ""
        key = parts[1].strip() if len(parts) > 1 else ""
        level_of = {"隐藏": "secret", "保密": "secret", "secret": "secret",
                    "私聊": "owner", "owner": "owner",
                    "公开": "public", "public": "public"}
        if action in level_of and key:
            level = level_of[action]
            rows = graph.conn.execute(
                "SELECT id, text FROM fact WHERE valid_to='' AND text LIKE ? LIMIT 20", (f"%{key}%",)
            ).fetchall()
            if not rows:
                return f"没找到带「{key}」的事，换个词试试"
            changed = 0
            for row in rows:
                if graph.conn.execute("SELECT privacy FROM fact WHERE id=?", (row["id"],)).fetchone()["privacy"] != level:
                    graph.conn.execute("UPDATE fact SET privacy=? WHERE id=?", (level, row["id"]))
                    changed += 1
            graph.conn.commit()
            label = {"secret": "保密", "owner": "只能私聊说", "public": "可以公开"}[level]
            return f"好，带「{key}」的 {len(rows)} 条事里改了 {changed} 条，现在是：{label}"

        panel = privacy_lens.panel(graph, cfg=self.cfg.get("bot.privacy", {}) or {})
        counts = panel.get("counts") or {}
        lines = [
            f"现在记着的事：可以公开 {counts.get('public', 0)} 条、只能私聊 {counts.get('owner', 0)} 条、"
            f"谁问都不能说 {counts.get('secret', 0)} 条。"
        ]
        recent = panel.get("recent") or []
        if recent:
            lines.append("其中这些是收着的：")
            for item in recent[:5]:
                tag = "保密" if item["privacy"] == "secret" else "私聊"
                lines.append(f"· [{tag}] {item['text'][:40]}")
        lines.append("要收紧就发 /隐私 隐藏 关键词；要放开就发 /隐私 公开 关键词；只私下说发 /隐私 私聊 关键词")
        return "\n".join(lines)
    def _cmd_who(self, arg: str) -> str:
        """`/他是谁 [QQ号]`：她对某个人的认知，从名片到印象全摊开。

        2026-11-14 C-2：顺手把"随用随学"写进这一句——查谁就把谁学一遍（有额度闸），
        所以这个命令不只是看，也能补。
        """
        from .. import people_card, person_lazy

        body = str(arg or "").strip()
        qq = 0
        m = re.search(r"(\d{5,12})", body)
        if m:
            qq = int(m.group(1))
        if not qq:
            return "跟我说个 QQ 号：/他是谁 12345678"
        prof = self.store.people.get(qq) or {}
        if not prof:
            return f"QQ {qq} 我没见过，也没记过。"
        got = {}
        try:
            got = person_lazy.ensure(
                qq, self.store.people,
                hub=getattr(self, "memory_hub", None),
                llm=getattr(self, "llm", None),
                cfg=self.cfg, why="你问他",
                data_dir=Path(self.store.dir),
            )
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("commands/memory._cmd_who", exc)
            got = {"reason": type(exc).__name__}
        # 现学过就重新读一遍档案——不然命中的是学之前的旧 dict，刚学的东西显示不出来
        prof = self.store.people.get(qq) or prof
        rule = people_card.for_qq(self.store.people, qq)
        lines = [f"QQ {qq}："]
        if rule:
            lines.append(rule)
        facts = list(prof.get("facts") or [])[-5:]
        if facts:
            lines.append("知道的事：" + "；".join(facts))
        if prof.get("impression"):
            lines.append(f"印象：{prof['impression']}")
        if prof.get("relation"):
            lines.append(f"关系：{prof['relation']}")
        lines.append(f"说过 {int(prof.get('message_count') or 0)} 条；最近一次 {str(prof.get('last_seen') or '')[:16]}")
        if got.get("learned"):
            lines.append("（这次现学了一下）")
        elif got.get("reason") == "over_budget":
            lines.append("（今天的现学额度用完了，先给这些）")
        return "\n".join(lines)
