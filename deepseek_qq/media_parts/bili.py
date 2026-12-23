# -*- coding: utf-8 -*-
"""媒体与文件：语音、图片、表情包、办公文档、查文档、搜索

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import random
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import bili_url
from .. import asr, office, video_watch, vision, web
from ..llm import LLMError, parse_json
from .. import office
from ..mcp_client import MCPClient, MCPError
from ..onebot import MessageEvent, OneBotError
from ..persona import build_system_prompt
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


class MediaBili:
    def _bili_bvid_in(self, text: str) -> str:
        """从一句话里认出 B 站视频（BV 号 / b23 短链）。

        认法统一在 `deepseek_qq/bili_url.py`：2026-11-06 之前这个正则全项目抄了 6 份，
        还各写各的短链跳转（有的连 UA 都不带、被 403）。
        """
        return bili_url.from_text(text)

    def _bili_vision(self):
        """懒建 BiliVision（抽帧 + 视觉模型）。"""
        cached = getattr(self, "_bili_vision_obj", None)
        if cached is not None:
            return cached
        from ..bili_vision import BiliVision

        conf = self.cfg.get("bot.bili_feed", {}) or {}
        vconf = conf.get("vision", {}) or {}
        try:
            obj = BiliVision(
                cache_dir=Path(self.cfg.data_dir) / "bili_frames",
                credential=conf.get("credential") or None,
                frames=int(vconf.get("frames", 9) or 9),
                cols=int(vconf.get("cols", 3) or 3),
                max_side=int(vconf.get("max_side", 1280) or 1280),
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("建 BiliVision 失败：%s", exc)
            return None
        self._bili_vision_obj = obj
        return obj

    def _bili_frame_summary(self, bvid: str) -> str:
        """真看一眼画面：抽几帧拼成一张图 → 视觉模型说画面里在发生什么。

        字幕只说"说了什么"，画面才说"在演什么"。缓存命中不算额度。
        """
        bvid = str(bvid or "").strip()
        if not bvid:
            return ""
        conf = self.cfg.get("bot.bili_feed", {}) or {}
        vconf = conf.get("vision", {}) or {}
        if not vconf.get("enabled", True):
            return ""
        if not self.cfg.get("bot.vision.enabled", True):
            return ""
        obj = self._bili_vision()
        if obj is None:
            return ""
        hit = str(obj.cached(bvid).get("summary") or "").strip()
        if hit:
            return hit
        today = datetime.now().date().isoformat()
        rec = self.store.state.get("bili_frame_day")
        if not isinstance(rec, dict) or str(rec.get("date") or "") != today:
            rec = {"date": today, "count": 0}
        cap = int(vconf.get("per_day", 8) or 0)
        if cap and int(rec.get("count") or 0) >= cap:
            log.info("今天看画面的额度用完了（%s/%s）", rec.get("count"), cap)
            return ""
        res = obj.watch(bvid, self.llm)
        if not res.get("ok"):
            log.info("没看成画面（%s）：%s", bvid, res.get("error"))
            return ""
        rec["count"] = int(rec.get("count") or 0) + 1
        self.store.state["bili_frame_day"] = rec
        return str(res.get("summary") or "").strip()

    def _bili_frame_block(self, bvid: str) -> str:
        """包一层标题的画面块（拼进提示词用）。"""
        summary = self._bili_frame_summary(bvid)
        if not summary:
            return ""
        return "【画面（你真看到的）】\n" + summary

    def _bili_audio(self):
        """懒建 BiliAudio（下载声音 + 本地听写）。"""
        cached = getattr(self, "_bili_audio_obj", None)
        if cached is not None:
            return cached
        from ..bili_audio import BiliAudio

        conf = self.cfg.get("bot.bili_feed", {}) or {}
        aconf = conf.get("audio", {}) or {}
        try:
            obj = BiliAudio(
                cache_dir=Path(self.cfg.data_dir) / "bili_audio",
                credential=conf.get("credential") or None,
                model_dir=(aconf.get("model_dir") or None),
                max_minutes=float(aconf.get("max_minutes", 5) or 5),
                budget_seconds=float(aconf.get("budget_seconds", 35) or 35),
                target_chars=int(aconf.get("target_chars", 1200) or 1200),
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("建 BiliAudio 失败：%s", exc)
            return None
        self._bili_audio_obj = obj
        return obj

    def _bili_audio_block(self, bvid: str) -> str:
        """真戴上耳机听一遍：字幕拿不到的时候，声音里说的话就是唯一的内容。

        没字幕的视频（纯口头讲解、歌词、访谈）她以前只有简介和弹幕，等于没看过。
        Vosk 小模型在本机约 3 倍速，按 `budget_seconds` 认到哪里算哪里，不卡死回合；
        认出来的字缓存进 data/bili_audio/<bvid>.json，同一条不重认。
        """
        bvid = str(bvid or "").strip()
        if not bvid:
            return ""
        conf = self.cfg.get("bot.bili_feed", {}) or {}
        aconf = conf.get("audio", {}) or {}
        if not aconf.get("enabled", True):
            return ""
        obj = self._bili_audio()
        if obj is None:
            return ""
        hit = obj.cached(bvid)
        if str(hit.get("text") or "").strip():
            return obj.block(bvid, cap=int(aconf.get("block_chars", 700) or 700))
        ok, _reason = obj.available()
        if not ok:
            return ""
        today = datetime.now().date().isoformat()
        rec = self.store.state.get("bili_audio_day")
        if not isinstance(rec, dict) or str(rec.get("date") or "") != today:
            rec = {"date": today, "count": 0}
        cap = int(aconf.get("per_day", 6) or 0)
        if cap and int(rec.get("count") or 0) >= cap:
            log.info("今天听声音的额度用完了（%s/%s）", rec.get("count"), cap)
            return ""
        res = obj.listen(bvid)
        if not res.get("ok"):
            log.info("没听成声音（%s）：%s", bvid, res.get("error"))
            return ""
        rec["count"] = int(rec.get("count") or 0) + 1
        self.store.state["bili_audio_day"] = rec
        return obj.block(bvid, cap=int(aconf.get("block_chars", 700) or 700))

    def _bili_on_demand(self, text: str) -> str:
        """他丢来一条 B 站视频 → 当场把**内容**读回来（字幕优先）塞进这一轮提示词。

        以前"看视频"只发生在她自己刷的时候；他把链接发过来，她没有任何入口
        去把内容拿回来，只能拿简介和弹幕硬答。
        """
        learn = getattr(self, "bili_learn", None)
        if learn is None:
            return ""
        try:
            if not learn.available():
                return ""
        except Exception:  # noqa: BLE001
            return ""
        bvid = self._bili_bvid_in(text)
        if not bvid:
            return ""
        conf = self.cfg.get("bot.bili_feed", {}) or {}
        cap = int(conf.get("on_demand_chars", 2000) or 2000)
        try:
            data = learn.look(bvid)
        except Exception as exc:  # noqa: BLE001
            log.info("按需看视频失败（%s）：%s", bvid, exc)
            return ""
        if not data or not data.get("ok"):
            return ""
        title = str(data.get("title") or "").strip()
        author = str(data.get("author") or "").strip()
        minutes = float(data.get("minutes") or 0)
        head = f"【你刚看过这条 B 站视频（字幕/画面/简介），下面是你看的时候记下的】《{title}》"
        if author:
            head += f" UP：{author}"
        if minutes:
            head += f"，约 {int(round(minutes))} 分钟"
        lines = [head]
        # 画面：字幕只说"说了什么"，画面才说"在演什么"。
        frames = self._bili_frame_summary(bvid)
        if frames:
            lines.append("画面（你真看到的，按时间顺序）：\n" + frames)
        subtitle = str(data.get("subtitle") or "").strip()
        if data.get("from_subtitle") and subtitle:
            lines.append("视频里说的话（字幕，节选）：\n" + subtitle)
        else:
            desc = str(data.get("description") or "").strip()
            lines.append("这条没有能读的字幕，只看到简介：" + (desc[:400] if desc else "（空的）"))
            # 没字幕就只能靠耳朵：下载声音、本地听写，听到多少算多少。
            heard = self._bili_audio_block(bvid)
            if heard:
                lines.append(heard)
        danmaku = [str(d) for d in (data.get("danmaku") or [])][:15]
        if danmaku:
            lines.append("弹幕里在说：" + "、".join(danmaku))
        comments = [str(c) for c in (data.get("comments") or [])][:6]
        if comments:
            lines.append("评论区：\n" + "\n".join("· " + c for c in comments))
        lines.append("——以上都是你刚看过自己记下的：他问什么就按这些答，"
                     "具体一点，能引原话就把原话带出来。")
        block = "\n".join(lines)
        if len(block) > cap:
            block = block[:cap] + "…"
        log.info("按需看过一条 B 站视频（%s）：字幕 %s 字，画面 %s 字",
                 bvid, len(subtitle), len(frames))
        return block

    def _bili_owner_uid(self) -> int:
        """阿明的 B 站 UID（bot.bili_learn.owner_uid）。"""
        try:
            return int((self.cfg.get("bot.bili_learn", {}) or {}).get("owner_uid") or 0)
        except (TypeError, ValueError):
            return 0

    def _bili_dm_owner(self, text: str, reason: str = "") -> dict[str, Any]:
        """在 B 站里给阿明发一条私信（配额内）。"""
        uid = self._bili_owner_uid()
        if not uid:
            return {"ok": False, "error": "没配阿明的 B 站 UID"}
        learn = getattr(self, "bili_learn", None)
        if learn is None:
            return {"ok": False, "error": "B站通道没起来"}
        conf = self.cfg.get("bot.bili_learn", {}) or {}
        daily = self.store.state.setdefault("daily", {})
        used = int(daily.get("bili_dm", 0) or 0)
        cap = int(conf.get("dm_share_per_day", 2) or 0)
        if cap > 0 and used >= cap:
            return {"ok": False, "error": f"今天B站私信份额用完了（{used}/{cap}）"}
        try:
            out = learn.dm(uid, text)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)[:120]}
        daily["bili_dm"] = used + 1
        self.store.state["bili_dm_last"] = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "text": str(text)[:120], "reason": str(reason)[:60],
        }
        self._save_state()
        log.info("B站私信发给阿明（uid %s）：%s", uid, str(text)[:40])
        return {"ok": True, "uid": uid}

    def _bili_at_owner(self, bvid: str, text: str) -> dict[str, Any]:
        """在他自己的视频/动态下评论 @ 他（配额内）。"""
        uid = self._bili_owner_uid()
        if not uid:
            return {"ok": False, "error": "没配阿明的 B 站 UID"}
        learn = getattr(self, "bili_learn", None)
        if learn is None:
            return {"ok": False, "error": "B站通道没起来"}
        conf = self.cfg.get("bot.bili_learn", {}) or {}
        daily = self.store.state.setdefault("daily", {})
        used = int(daily.get("bili_at", 0) or 0)
        cap = int(conf.get("at_comment_per_day", 2) or 0)
        if cap > 0 and used >= cap:
            return {"ok": False, "error": f"今天B站评论@份额用完了（{used}/{cap}）"}
        try:
            out = learn.reply(bvid, text)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)[:120]}
        daily["bili_at"] = used + 1
        self.store.state["bili_at_last"] = {
            "at": datetime.now().isoformat(timespec="seconds"),
            "bvid": str(bvid), "text": str(text)[:120],
        }
        self._save_state()
        log.info("B站评论@阿明（%s）：%s", bvid, str(text)[:40])
        return {"ok": True, "bvid": str(bvid)}

    def _send_owner_image(self, path: Path, caption: str = "给你个小惊喜") -> bool:
        if not self.owner_qq:
            return False
        try:
            self.onebot.send_private_image(self.owner_qq, str(path))
        except OneBotError as exc:
            log.warning("小惊喜图片发送失败：%s", exc)
            return False
        try:
            rel = path.resolve().relative_to(self.cfg.data_dir.resolve()).as_posix()
        except ValueError:
            rel = ""
        self.store.append_history(
            self.owner_qq,
            "assistant",
            caption or "[小惊喜]",
            image=rel,
            proactive=True,
            name=self.persona.get("name"),
        )
        self.store.state["last_bot_at"] = datetime.now().isoformat(timespec="seconds")
        self._save_state()
        return True
