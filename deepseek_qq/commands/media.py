# -*- coding: utf-8 -*-
"""B站/出书/读字/周报/头像签名昵称（2026-11-15 从 brain_commands.py 机械拆出，方法体没改）"""

from __future__ import annotations

from .. import safe_errors

import random
import time
from datetime import datetime, timedelta
from pathlib import Path
import logging
import re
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
from ..brain_commands import OneBotError, Path, WebError, aesthetic, bili_url, datetime, log, parse_iso, random, time, timedelta, web


class MediaCommands:

    def _cmd_bili_listen(self, arg: str) -> str:
        """现场听一条 B 站视频的声音（本地听写，带时间预算）。"""
        from ..bili_audio import listen_bvid

        text = str(arg or "").strip()
        if not text:
            return "给我个 BV 号或者视频链接，我戴上耳机听"
        # BV 号 / b23 短链的认法统一在 bili_url 里（2026-11-06 整合，以前这里抄了一份）
        bvid = bili_url.from_text(text)
        if not bvid:
            return "我认不出这是哪条视频，把 BV 号给我吧"

        feed = (self.cfg.get("bot.bili_feed", {}) or {})
        aconf = feed.get("audio", {}) or {}
        rec = listen_bvid(
            bvid,
            Path(self.cfg.data_dir) / "bili_audio",
            credential=feed.get("credential") or None,
            model_dir=(aconf.get("model_dir") or None),
            max_minutes=float(aconf.get("max_minutes", 5) or 5),
            budget_seconds=float(aconf.get("budget_seconds", 35) or 35),
            target_chars=int(aconf.get("target_chars", 1200) or 1200),
        )
        if not rec.get("ok"):
            return f"没听清（{bvid}）：{rec.get('error') or '听不出来'}"
        said = str(rec.get("text") or "")
        heard = str(rec.get("heard") or "")
        head = f"听完了 {bvid}" + (f"，听到约 {heard}" if heard else "")
        if rec.get("cached"):
            head = f"这条我之前听过 {bvid}" + (f"（约 {heard}）" if heard else "")
        return head + "：\n" + said[:600]
    def _cmd_make_book(self, arg: str, event=None) -> str:
        """把日记排成一本 docx 发出去。不调模型，只排版真日记。"""
        from .. import books

        if event is None:
            return "这个要在聊天里发才有意义（我得把书发给你）"
        if not self._is_owner(event.user_id):
            return "我的日记只给阿明看，别人不行"
        text = str(arg or "").strip() or "这个月"
        try:
            result = books.build(
                getattr(self, "diary", None),
                getattr(self, "office_dir", self.cfg.data_dir / "files"),
                arg=text,
                cfg=self.cfg,
            )
        except Exception as exc:  # noqa: BLE001 - 出书炸了也得回一句话
            log.warning("出书异常：%s", exc)
            return "书没装订出来，我待会儿再试试"
        if not result.get("ok"):
            return str(result.get("error") or "书没做出来")
        try:
            if event.is_group and event.group_id:
                self.onebot.upload_group_file(event.group_id, str(result["path"]))
            else:
                self.onebot.upload_private_file(event.user_id, str(result["path"]))
        except Exception as exc:  # noqa: BLE001
            log.warning("发书失败：%s", exc)
            return f"书装好了（{result.get('days')} 天）但我发不出去，你到电脑上看看？"
        try:
            from .. import turn_trace

            turn_trace.note("book", {"days": result.get("days"), "label": result.get("label")})
        except Exception as _e102:  # noqa: BLE001
            safe_errors.handle("commands/media._cmd_make_book", _e102)
            pass
        return f"装订好了：{result.get('label')}，{result.get('days')} 天，{result.get('chars')} 字。给你。"
    def _cmd_read_text(self, event=None) -> str:
        """读图里的字：认当前这条消息的图，也认引用回复的那张。"""
        if event is None:
            return "这个要带图才行：把带字的图发给我，或者引用那条图再发 /读字"
        extra = None
        reply_id = str(getattr(event, "reply_id", "") or "")
        if reply_id and not event.images:
            try:
                payload = self.onebot.get_msg(reply_id)
            except Exception as exc:  # noqa: BLE001
                log.warning("取被引用的消息失败：%s", exc)
                payload = {}
            for segment in payload.get("message") or []:
                if isinstance(segment, dict) and segment.get("type") == "image":
                    extra = dict(segment.get("data") or {})
                    break
        if not event.images and not extra:
            return "图呢？把带字的图发给我，或者引用那张图再发 /读字"
        text = self._ocr_event(event, extra)
        if not text:
            return "这张图里我没看出字来（也可能是糊了）"
        return "图上写的是：\n" + text
    def _cmd_week_card(self, arg: str, event=None) -> str:
        """画一张这一周的群报图发出去。纯本地统计，不调模型。"""
        from .. import report_card

        if event is None:
            return "这个要在聊天里发才有意义（我得把图发出去）"
        raw = str(arg or "").strip()
        days = 7
        title = ""
        for word, value in (("过去两周", 14), ("两周", 14), ("两周", 14), ("这个月", 30), ("一个月", 30), ("今天", 1), ("昨天", 1), ("上周", 7)):
            if word in raw:
                days = value
                title = word
                break
        if raw.isdigit():
            days = max(1, min(60, int(raw)))
        try:
            result = report_card.build(
                getattr(self, "store", None),
                self.cfg.data_dir,
                days=days,
                cfg=self.cfg,
                out_dir=self.cfg.data_dir / "report_cards",
                title=title and f"{title}" or "",
            )
        except Exception as exc:  # noqa: BLE001 - 画图炸了也得回一句话
            log.warning("周报图异常：%s", exc)
            return "这张图没画出来，我待会儿再试试"
        if not result.get("ok"):
            return str(result.get("error") or "这张图没画出来")
        try:
            if event.is_group and event.group_id:
                self.onebot.send_group_image(event.group_id, str(result["path"]))
            else:
                self.onebot.send_private_image(event.user_id, str(result["path"]))
        except Exception as exc:  # noqa: BLE001
            log.warning("发周报图失败：%s", exc)
            return "图画好了但我发不出去，你到电脑上看看？"
        data = result.get("data") or {}
        try:
            from .. import turn_trace

            turn_trace.note("report_card", {"days": data.get("days"), "total": data.get("total")})
        except Exception as _e170:  # noqa: BLE001
            safe_errors.handle("commands/media._cmd_week_card", _e170)
            pass
        return f"喏，{data.get('days')} 天里你们说了 {data.get('total')} 条。给你。"
    def _cmd_avatar(self, arg: str) -> str:
        if not arg:
            ok = self.maybe_change_avatar(force=True)
            return "换好了，看看" if ok else "图库里没图，先往 data/avatars 放几张"
        path: Path | None = None
        if arg.startswith(("http://", "https://")):
            dest = self.cfg.data_dir / "tmp" / f"avatar_{int(time.time())}.img"
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                web.download(arg, dest)
            except WebError as exc:
                return f"图下不下来：{exc}"
            path = dest
        else:
            path = Path(arg)
            if not path.is_absolute():
                path = self.cfg.root / path
        if not path or not path.exists():
            return "找不到这张图"
        if path.stat().st_size > 8 * 1024 * 1024:
            return "图太大了，换张小的"
        with path.open("rb") as handle:
            head = handle.read(12)
        is_image = (
            head.startswith(b"\xff\xd8\xff")
            or head.startswith(b"\x89PNG")
            or head.startswith(b"GIF8")
            or (head.startswith(b"RIFF") and head[8:12] == b"WEBP")
        )
        if not is_image:
            return "这不像图片（要 jpg / png / gif / webp）"
        aesthetic_settings = self.cfg.get("bot.aesthetic", {}) or {}
        if aesthetic_settings.get("enabled", True):
            ok, reason, score = aesthetic.judge_avatar(
                path, self.llm, int(aesthetic_settings.get("min_score", 60))
            )
            if not ok:
                return f"这张不适合当头像：{reason}"
        try:
            self.onebot.set_avatar(str(path))
        except OneBotError as exc:
            return f"换不了：{exc}"
        self.store.state["current_avatar"] = path.name
        self.store.state["last_avatar_at"] = datetime.now().isoformat(timespec="seconds")
        self._save_state()
        return "换好了，看看"
    def _cmd_signature(self, arg: str) -> str:
        if not arg:
            return "签名写什么？"
        info = self.onebot.login_info(cache_seconds=0)
        nickname = str(info.get("nickname") or self.persona.get("name") or "大肥鱼")
        try:
            self.onebot.set_profile(nickname, arg)
        except OneBotError as exc:
            return f"改不了：{exc}"
        return "签名换了"
    def _cmd_nickname(self, arg: str) -> str:
        if not arg:
            return "改成什么？"
        try:
            self.onebot.set_profile(arg)
        except OneBotError as exc:
            return f"改不了：{exc}"
        from ..persona import save_persona

        self.persona["name"] = arg.strip()[:20]
        save_persona(self.cfg.persona_path, self.persona)
        return f"行，以后叫{arg.strip()[:20]}"
    def _avatar_files(self) -> list[Path]:
        settings = self.cfg.get("bot.profile", {}) or {}
        folder = Path(str(settings.get("avatar_dir", "data/avatars")))
        if not folder.is_absolute():
            folder = self.cfg.root / folder
        if not folder.exists():
            return []
        allowed = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
        return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in allowed)
    def maybe_change_avatar(self, now: datetime | None = None, force: bool = False) -> bool:
        """从图库里挑一张换上。默认一天最多一次，每次只有 50% 概率。"""
        settings = self.cfg.get("bot.profile", {}) or {}
        if not force and not settings.get("auto_avatar", True):
            return False
        if not self.owner_qq:
            return False
        now = now or datetime.now()
        last_check = parse_iso(self.store.state.get("last_avatar_check_at"))
        if not force and last_check and (now - last_check) < timedelta(hours=1):
            return False
        self.store.state["last_avatar_check_at"] = now.isoformat(timespec="seconds")
        self._save_state()

        last = parse_iso(self.store.state.get("last_avatar_at"))
        if not force and last and (now - last) < timedelta(
            hours=float(settings.get("avatar_change_hours", 24))
        ):
            return False
        if not force and random.random() > float(settings.get("avatar_chance", 0.5)):
            return False

        files = self._avatar_files()
        if not files:
            return False
        current = self.store.state.get("current_avatar")
        choices = [p for p in files if p.name != current] or files
        aesthetic_settings = self.cfg.get("bot.aesthetic", {}) or {}
        pick = None
        for candidate in random.sample(choices, k=min(5, len(choices))):
            if not aesthetic_settings.get("enabled", True):
                pick = candidate
                break
            ok, reason, score = aesthetic.judge_avatar(
                candidate, self.llm, int(aesthetic_settings.get("min_score", 60))
            )
            log.info("头像审美：%s score=%s fit=%s %s", candidate.name, score, ok, reason)
            if ok:
                pick = candidate
                break
        if not pick:
            return False
        try:
            self.onebot.set_avatar(str(pick))
        except OneBotError as exc:
            log.warning("自动换头像失败：%s", exc)
            return False
        self.store.state["current_avatar"] = pick.name
        self.store.state["last_avatar_at"] = now.isoformat(timespec="seconds")
        self._save_state()
        log.info("头像已更换：%s", pick.name)
        return True
