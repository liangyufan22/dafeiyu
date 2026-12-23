# -*- coding: utf-8 -*-
"""QQ 空间定时抓取与面板（2026-11-15 从 brain_mind.py 机械拆出，方法体没改）"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
import logging
import random
import threading
import time
from .. import qzone, turn_trace, vision
from ..dialogue_planner import DialoguePlanner
from ..intent_gate import IntentGate
from .. import health_watch, llm
from ..llm import LLMError, parse_json
from .. import llm as _llm_module
from ..moment_quality import (
    day_material,
    learning_material,
    too_similar,
    window_due,
)
from ..self_build import clean_intent
from ..self_build import extract as extract_build
from ..onebot import MessageEvent, OneBotError
from ..persona import build_system_prompt, effective_interests, effective_traits, load_persona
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
REFLECT_BACKOFF_SECONDS = 1800
REFLECT_BACKOFF_MAX = 6 * 3600
REFLECT_FALLBACK_AFTER = 3
from ..brain_mind import Any, Path, datetime, json, log, parse_iso, qzone, timedelta, vision
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class MindQzone:

    def _qzone_file(self) -> Path:
        return self.cfg.data_dir / "qzone" / "feed.json"
    def qzone_posts(self) -> list[dict[str, Any]]:
        path = self._qzone_file()
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []
    def qzone_tick(self, now: datetime | None = None, force: bool = False) -> dict[str, Any]:
        """读自己的 QQ 空间说说，新说说配图会过视觉；失败只记录，不编。"""
        now = now or datetime.now()
        settings = self.cfg.get("bot.qzone", {}) or {}
        if not settings.get("enabled", True) and not force:
            return {"ok": False, "error": "QQ 动态读取已关闭", "posts": self.qzone_posts()}
        state_q = self.store.state.get("qzone") or {}
        last = parse_iso(state_q.get("last_fetch"))
        if not force and last and (now - last) < timedelta(hours=float(settings.get("interval_hours", 2))):
            return {"ok": True, "posts": self.qzone_posts(), "skipped": True}
        # 上次刚失败过就先别撞：NapCat 一断，这里原本每 2 小时刷一条告警
        failed_at = parse_iso(state_q.get("last_attempt"))
        backoff = float(settings.get("fail_backoff_minutes", 30))
        if not force and state_q.get("last_error") and failed_at and (now - failed_at) < timedelta(minutes=backoff):
            return {"ok": True, "posts": self.qzone_posts(),
                    "skipped": True, "reason": "上次拉取失败，退避中"}
        uin = int(self.store.state.get("self_id") or self.cfg.get("onebot.self_id", 0) or 0)
        if not uin:
            return {"ok": False, "error": "没有机器人 QQ 号", "posts": self.qzone_posts()}
        try:
            fresh = qzone.fetch_feed(
                self.onebot, uin, count=int(settings.get("max_posts", 10))
            )
        except Exception as exc:  # noqa: BLE001
            self.store.state["qzone"] = {
                **(self.store.state.get("qzone") or {}),
                "last_error": str(exc),
                "last_attempt": now.isoformat(timespec="seconds"),
            }
            self._save_state()
            log.warning("QQ 动态读取失败：%s", exc)
            return {"ok": False, "error": str(exc), "posts": self.qzone_posts()}

        old = self.qzone_posts()
        old_ids = {str(item.get("id")) for item in old if item.get("id")}
        new_posts = [item for item in fresh if str(item.get("id")) not in old_ids]
        if settings.get("recognize_images", True):
            max_images = max(1, min(int(settings.get("max_images_per_post", 2)), 4))
            for post in new_posts:
                descs: list[str] = []
                for image in (post.get("images") or [])[:max_images]:
                    path = self._fetch_image({"url": image.get("url", "")})
                    if not path:
                        continue
                    try:
                        desc = vision.describe(
                            path,
                            self.llm,
                            "用 1~2 句中文客观描述这张 QQ 空间配图：主体、场景、画面文字和氛围。看不清的不要编。",
                            max_side=int(self.cfg.get("bot.vision.max_side", 1024)),
                        )
                        if desc:
                            descs.append(desc)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("QQ 动态配图识别失败：%s", exc)
                    finally:
                        try:
                            path.unlink()
                        except OSError as exc:
                            _se.handle("mind_parts/qzone.py::MindQzone.qzone_tick::1", exc, level="log")
                if descs:
                    post["image_desc"] = "；".join(descs)
        merged = (new_posts + old)[:50]
        path = self._qzone_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.store.state["qzone"] = {
            "last_fetch": now.isoformat(timespec="seconds"),
            "last_error": "",
            "count": len(merged),
            "new_count": len(new_posts),
        }
        self._save_state()
        log.info("QQ 动态读取：%s 条，新 %s 条", len(merged), len(new_posts))
        return {"ok": True, "posts": merged, "new": new_posts, "new_count": len(new_posts)}
