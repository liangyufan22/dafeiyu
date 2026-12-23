# -*- coding: utf-8 -*-
"""好友、项目、小游戏命令（2026-11-15 从 brain_commands.py 机械拆出，方法体没改）"""

from __future__ import annotations

from .. import safe_errors

from datetime import datetime
import logging
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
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
from ..brain_commands import OneBotError, datetime
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class FriendCommands:

    def _friend_initiative(self):
        return getattr(self, "friend_initiative", None)
    def _friend_lookup(self, body: str) -> tuple[int, str]:
        """把「名字」或「QQ号」认成人。"""
        body = str(body or "").strip()
        if not body:
            return 0, ""
        try:
            qq = int(body)
            return qq, str(qq)
        except ValueError as exc:
            _se.handle("commands/friends.py::FriendCommands._friend_lookup::1", exc, level="log")
        try:
            for key, plan in (self.friend_plans.all() or {}).items():
                name = str((plan or {}).get("name") or "")
                if name and (body in name or name in body):
                    return int(key), name
        except Exception as _e56:  # noqa: BLE001
            safe_errors.handle("commands/friends._friend_lookup", _e56)
            pass
        for qq, info in self._friend_map().items():
            name = str(info.get("remark") or info.get("nickname") or "")
            if name and (body in name or name in body):
                return int(qq), name
        return 0, ""
    def _cmd_friend_initiative(self, arg: str) -> str:
        """`/找谁聊` 看她现在想找谁；`/找谁聊 名字` 直接让她去找这个人。"""
        initiative = self._friend_initiative()
        if initiative is None:
            return "我还没学会自己找人聊"
        body = str(arg or "").strip()
        if body:
            qq, name = self._friend_lookup(body)
            if not qq:
                return f"朋友里没找到「{body}」——发 /找谁聊 看看都有谁"
            extra = (
                f"【你自己想找他】阿明点了你一下，正好你也有点想{name}。\n"
                "1~2 句，像朋友之间随手发 QQ，别发'在吗/在干嘛'，不要客服腔，不提 AI。"
                "不要说'是阿明让我来的'，也不聊阿明的私事。"
                "\n" + self.attitudes.prompt_text(qq, name, self.persona, self.store.state)
            )
            text = self._compose_friend_message(qq, name, extra, purpose="friend_initiative")
            if not text:
                return f"想跟{name}说点什么，可我这会儿脑子空空的"
            try:
                self.onebot.send_private(qq, text)
            except OneBotError as exc:
                return f"话说出来了，但没发出去：{exc}"
            self.store.append_history(
                qq, "assistant", text, name=self.persona.get("name"), proactive=True
            )
            initiative.mark_sent(qq, name, "asked", datetime.now(), detail="阿明点的")
            return f"发给{name}了：{text}"
        cands = initiative.candidates(
            datetime.now(),
            friends=self._friend_map(),
            drives=(self.drives.snapshot() if getattr(self, "drives", None) else {}),
            attitude=self.attitudes.effective(
                int(self.store.state.get("owner_qq") or 0), self.persona, self.store.state
            ),
        )
        blocked = initiative.blocked_reason(datetime.now())
        if not cands:
            return "这会儿谁也没特别想找……等我想起来再说"
        lines = [f"我现在想找这 {len(cands)} 个人聊聊："]
        for item in cands[:5]:
            lines.append(
                f"· {item['name']}（{item['qq']}）{item['score']:.2f}｜{item['reason_label']}"
                f"｜{item['detail'][:40]}｜他 {item['idle_hours']:.0f} 小时没说话了"
            )
        if blocked:
            lines.append(f"（但现在先不发：{blocked}）")
        lines.append("想让我现在就去找谁，就发 /找谁聊 名字")
        return "\n".join(lines)
    def _cmd_friend_block(self, arg: str) -> str:
        """`/别找他 名字` —— 她就不再主动找这个人。"""
        body = str(arg or "").strip()
        if not body:
            return "别找谁？说个名字或 QQ 号"
        qq, name = self._friend_lookup(body)
        if not qq:
            return f"朋友里没找到「{body}」"
        self.friend_plans.update(qq, {"chat_enabled": False, "name": name})
        return f"好，以后我不主动找{name}了（想恢复就把 chat_enabled 打开）"
    def _cmd_project(self, arg: str) -> str:
        """`/项目` 看她在干什么、计划走到哪；`/项目 新 <标题>` 让她起一个项目。

        2026-11-14 阶段三：她自己干活改成"项目制"——一件大事算一个项目，
        有计划清单、有存档、干到一半还能接着干。
        """
        try:
            from .. import project_book
            from pathlib import Path

            book = project_book.ProjectBook(Path(self.store.dir), self.cfg.get("bot.self_dev", {}) or {})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("commands/friends._cmd_project", exc)
            return f"项目档案打不开：{type(exc).__name__}"
        body = str(arg or "").strip()
        if body.startswith("新"):
            title = body[1:].strip() or "没起名字的活"
            item = book.open(title[:40], intent=title)
            return f"好，我把它当项目做了：{item['title']}（{item['id']}）。我会自己排计划，做完告诉你。"
        status = book.status()
        cur = status.get("current")
        if not cur:
            near = status.get("recent") or []
            lines = ["手上现在没有在做的项目。"]
            if near:
                lines.append("最近的：")
                for row in near[:3]:
                    lines.append(f"· [{row['status']}] {row['title']}（改了 {row['changed']} 个文件，计划 {row['plan']}）")
            lines.append("要我开工就说 /项目 新 想做什么")
            return "\n".join(lines)
        lines = [status.get("brief") or f"在做：{cur['title']}"]
        recent = status.get("recent") or []
        if len(recent) > 1:
            lines.append("之前做过的：")
            for row in recent[1:4]:
                lines.append(f"· [{row['status']}] {row['title']}")
        return "\n".join(lines)
    def _cmd_play(self, arg: str, event=None) -> str:
        """她自己玩一局小游戏（本地逻辑，不花 token），把成绩念给你听。"""
        from .. import play as play_mod

        book = getattr(self, "play_book", None)
        if book is None:
            book = play_mod.PlayBook(self.cfg.data_dir, self.cfg)
            try:
                self.play_book = book
            except Exception as _e167:  # noqa: BLE001
                safe_errors.handle("commands/friends._cmd_play", _e167)
                pass
        want = str(arg or "").strip()
        name = ""
        for key in play_mod.GAMES:
            if key and key in want:
                name = key
                break
        if not book.enabled():
            return "玩游戏这个已经删了。"
        got = book.play_one(rng=None, game=name)
        if not got.get("ok"):
            return str(got.get("error") or "这局没玩成")
        try:
            from .. import turn_trace

            turn_trace.note("play", {"manual": True, "game": got.get("game"), "score": got.get("score")})
        except Exception as _e184:  # noqa: BLE001
            safe_errors.handle("commands/friends._cmd_play", _e184)
            pass
        line = book.line(got)
        if got.get("record"):
            best = book.stats().get("games") or []
            top = next((row for row in best if row.get("game") == got.get("game")), {})
            return f"{line}！这是我的最好成绩了。"
        return line
