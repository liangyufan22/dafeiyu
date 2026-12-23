# -*- coding: utf-8 -*-
"""说说：什么时候发、发什么（2026-11-15 从 brain_mind.py 机械拆出，方法体没改）"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
import json
import logging
import threading
import time
from .. import qzone, turn_trace, vision, qzone_photos, qzone_client
from ..dialogue_planner import DialoguePlanner
from ..intent_gate import IntentGate
from .. import health_watch, llm
from ..llm import LLMError, parse_json
from .. import llm as _llm_module
from ..moment_quality import (
    day_material,
    learning_material,
    too_similar,
    unbacked_moment_claim,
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
from ..brain_mind import Any, LLMError, OneBotError, Path, build_system_prompt, datetime, day_material, learning_material, log, parse_iso, parse_json, random, timedelta, too_similar, vision, window_due


class MindMoments:

    def _last_moment_time(self) -> datetime | None:
        last = parse_iso(self.store.state.get("last_moment_at"))
        with self.store.lock:
            recent = [m.get("ts") for m in self.store.moments if m.get("ok") and m.get("ts")]
        if recent:
            newest = parse_iso(max(recent))
            if newest and (last is None or newest > last):
                last = newest
        return last
    def moment_due(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        if self._sleep_active(now):
            return False
        m = self.cfg.get("bot.moments", {})
        if not m.get("enabled", True):
            return False
        self.store.roll_day(now)
        per_day = int(m.get("max_per_day", 2))
        if per_day > 0 and int(self.store.state["daily"].get("moments", 0)) >= per_day:
            return False
        # 固定 21:30 → 窗口内随机（同一天取到的是同一个时刻，不会每 30 秒跳）
        if not window_due(now, m.get("daily_at", "21:30"), float(m.get("window_hours", 2.5))):
            return False
        last = self._last_moment_time()
        if last:
            if last.date() == now.date():
                return False
            gap_hours = float(m.get("min_gap_hours", 20))
            if gap_hours > 0 and (now - last) < timedelta(hours=gap_hours):
                return False
        attempt = parse_iso(self.store.state.get("last_moment_attempt_at"))
        if attempt and (now - attempt) < timedelta(hours=2):
            return False
        return True
    def moment_tick(self, now: datetime | None = None) -> bool:
        """除了每天固定时间，她自己也会偶尔发一条。"""
        now = now or datetime.now()
        if self._sleep_active(now):
            return False
        m = self.cfg.get("bot.moments", {}) or {}
        if not m.get("enabled", True):
            return False
        life = getattr(self, "life", None)
        if life is not None and not getattr(life, "permissions", {}).get("moment", True):
            return False
        check = parse_iso(self.store.state.get("last_moment_check_at"))
        minutes = float(m.get("random_check_minutes", 30))
        if check and (now - check) < timedelta(minutes=minutes):
            return False
        self.store.state["last_moment_check_at"] = now.isoformat(timespec="seconds")
        self._save_state()

        self.store.roll_day(now)
        per_day = int(m.get("max_per_day", 3))
        if per_day > 0 and int(self.store.state["daily"].get("moments", 0)) >= per_day:
            return False
        last = self._last_moment_time()
        if last and (now - last) < timedelta(hours=float(m.get("min_gap_hours", 8))):
            return False
        if random.random() > float(m.get("auto_chance", 0.12)):
            return False
        return bool(self.publish_moment(now=now).get("ok"))
    def publish_moment(
        self,
        manual: str | None = None,
        now: datetime | None = None,
        image_path: str | Path | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        now = now or datetime.now()
        self._set_activity("moment", "在发说说", "post")
        m_cfg = self.cfg.get("bot.moments", {}) or {}
        enabled = m_cfg.get("enabled", True)
        if not enabled and not manual:
            return {"ok": False, "error": "说说功能已关闭"}

        # 所有自动发布都从这里过：一天几条、隔多久，在这里说了算。
        # 以前限额只写在 moment_tick 里，她自己（意识循环）和"一句话触发"那两条路
        # 绕过了闸门，于是能发十条以上（2026-10-28 反馈）。
        # 2026-12-17：闸门挪进锁里面——调度线程（moment_tick / moment_due）和意识循环
        # （mind 在线程池里）可能同时进来，放锁外检查会被两边同时放行、一天多发一条。
        with self._moment_guard:
            self.store.roll_day(now)
            today = int((self.store.state.get("daily") or {}).get("moments", 0))
            per_day = int(m_cfg.get("max_per_day", 3))
            gap_hours = float(m_cfg.get("min_gap_hours", 2.5))
            if not force:
                if per_day > 0 and today >= per_day:
                    return {"ok": False, "error": f"今天已经发了 {today} 条，够了"}
                last = self._last_moment_time()
                if last and gap_hours > 0 and (now - last) < timedelta(hours=gap_hours):
                    left = gap_hours - (now - last).total_seconds() / 3600
                    return {"ok": False, "error": f"刚发过，还得等 {left:.1f} 小时"}
            self.store.state["last_moment_attempt_at"] = now.isoformat(timespec="seconds")
            self._save_state()

            raw_image = str(image_path or self.cfg.get("bot.moments.image_path", "") or "").strip()
            selected = Path(raw_image) if raw_image else None
            if selected and not selected.is_absolute():
                selected = self.cfg.root / selected
            image_desc = ""
            if selected and selected.is_file() and self.cfg.get("bot.vision.enabled", True):
                try:
                    image_desc = vision.describe(
                        selected,
                        self.llm,
                        "用 2~3 句中文客观描述这张图，重点说画面主体、场景、光线和氛围；"
                        "如果图里有文字，读出来。看不清的不要编。",
                        max_side=int(self.cfg.get("bot.vision.max_side", 1024)),
                    )
                except Exception as exc:  # noqa: BLE001
                    log.warning("说说配图识别失败：%s", exc)

            content = (manual or "").strip()
            if not content:
                content = self._generate_moment(now, image_desc=image_desc)
            content = content.strip().strip("'\"")
            if not content:
                return {"ok": False, "error": "没想出要写什么"}
            if len(content) > 400:
                content = content[:400].rstrip() + "…"
            if self._contains_private(content):
                return {"ok": False, "error": "这条涉及隐私，没发"}
            if self._capability_safe(content) != content:
                return {"ok": False, "error": "这条像在承诺做不到的事，没发"}
            # 统一事实闸：手工正文和模型生成的正文都走同一本证据账本。
            try:
                from .. import grounding as _g
                ledger = getattr(self, "grounding", None)
                if ledger is not None:
                    problems = _g.check_text(content, ledger, now=now)
                    if problems:
                        log.info("说说正文含无来源经历，没发：%s",
                                 "、".join(v.reason for v in problems[:3]))
                        return {"ok": False, "content": content,
                                "error": "正文含无来源经历：" + "；".join(
                                    v.reason for v in problems[:2])}
            except Exception as exc:  # noqa: BLE001
                log.debug("说说事实闸出错：%s", exc)

            images: list[str] = []
            photo_used = ""
            if selected and selected.is_file():
                images.append(f"file:///{selected.as_posix().lstrip('/')}")
            elif selected:
                log.warning("说说配图不存在：%s", selected)
            elif bool(m_cfg.get("auto_photo", True)):
                # 2026-11-18 根源修复：没手工指定图时，按刚写好的文案自动配一张。
                # 只从 qzone_photos 的白名单里选——每一张都是核对过的蓝色鲸鱼娘，
                # 且用标签/场景词跟正文对齐，不是随便塞一张。
                try:
                    history = list(self.store.state.get("qzone_photo_history") or [])
                    picked = qzone_photos.pick(content, recent_ids=history)
                    if picked:
                        photo_path = Path(picked["path"])
                        images.append(f"file:///{photo_path.as_posix().lstrip('/')}")
                        photo_used = str(picked["id"])
                        self.store.state["qzone_photo_history"] = (history + [photo_used])[-12:]
                        self._save_state()
                except Exception as exc:  # noqa: BLE001 - 配图失败不能挡住发说说
                    log.warning("说说自动配图失败：%s", exc)

            ugc_right = int(self.cfg.get("bot.moments.ugc_right", 1))
            private = ugc_right == 64
            data: dict[str, Any] | None = None
            photo_error = ""
            photo_used_now = ""
            if images:
                # 带图这条路仍先试 NapCat 的旧扩展；它不通就退回 H5 纯文字，
                # 并把“图没发出去”如实留在结果里，不冒充带图成功。
                try:
                    data = self.onebot.send_qzone(
                        content, images=images, ugc_right=ugc_right,
                    )
                    if not isinstance(data, dict) or not str(data.get("tid") or "").strip():
                        raise OneBotError("NapCat 发说说没返回 tid")
                    photo_used_now = photo_used
                except Exception as exc:  # noqa: BLE001
                    photo_error = str(exc)
                    log.warning("NapCat 带图发说说失败，改走 H5 纯文字：%s", exc)
                    data = None
            if data is None:
                try:
                    data = self.qzone_read_channel().client().publish_mood(
                        content, private=private,
                    )
                except qzone_client.QzoneError as exc:
                    self.store.add_moment(content, ok=False, error=str(exc))
                    log.error("发说说失败：%s", exc)
                    return {
                        "ok": False,
                        "content": content,
                        "error": str(exc),
                        "photo_error": photo_error,
                        "hint": "空间写接口需要 NapCat 在线并已登录；Cookie 失效时先重新登录 QQ。",
                    }

            tid = str((data or {}).get("tid", "")) if isinstance(data, dict) else ""
            self.store.add_moment(content, tid=tid, ok=True)
            self.store.state["recent_moments"] = self.store.recent_moment_texts(3)
            self.store.bump("moments", now)
            log.info("说说已发布 tid=%s：%s", tid, content[:40])

            if self.cfg.get("bot.moments.notify_owner", True) and self.owner_qq:
                # 2026-11-17：这是主动通知，要走同一条外发出口（安静时段/静音/错误话术都管）。
                # 以前裸 send_private，凌晨发了条说说也会照样推给他。
                try:
                    self._send_plain(
                        int(self.owner_qq), "刚在空间发了条，没写什么大事。",
                        proactive=True, kind="moment",
                    )
                except Exception as exc:  # noqa: BLE001
                    log.warning("说说通知发送失败：%s", exc)
            return {
                "ok": True, "content": content, "tid": tid,
                "photo": photo_used_now,
                "photo_error": photo_error,
            }
    def _generate_moment(self, now: datetime, image_desc: str = "") -> str:
        m_cfg = self.cfg.get("bot.moments", {}) or {}
        recent = self.store.recent_moment_texts(7)
        material_lines = []
        day_info = day_material(self.store.state)
        if day_info:
            material_lines.append(day_info)
        if bool(m_cfg.get("use_learning", True)):
            learned = learning_material(self.store.state)
            if learned:
                material_lines.append("今天在B站看到/学到的：\n" + learned)
        material = "\n".join(material_lines)
        history = self.store.history(self.owner_qq, 12) if self.owner_qq else []
        transcript = "\n".join(
            f"{'我' if item.get('role') == 'assistant' else self.owner_name}：{item.get('text', '')}"
            for item in history[-8:]
        )
        ground_block = ""
        try:
            from .. import grounding as _g
            ledger = getattr(self, "grounding", None)
            if ledger is not None:
                ground_block = _g.prompt_block(ledger, now=now)
        except Exception as exc:  # noqa: BLE001
            log.warning("说说拼接地层失败，先不带证据：%s", exc)
            ground_block = ""
        system = build_system_prompt(
            self.persona,
            self.store.state,
            self.store.bank,
            now,
            mode="moment",
            query=transcript,
            extra=(ground_block + "\n" if ground_block else "") +
            '只输出 JSON，格式：{"content":"说说正文","reason":"为什么想发这个"}。'
            "这是公开空间，不要写那个人的姓名、QQ、学校、住址、行程、关系、聊天内容或照片；只写你自己的日常。",
        )
        user = (
            f"现在是 {now:%m月%d日 %H:%M}（{self._weekday(now)}）。\n"
            f"你今天已经发了 {int((self.store.state.get('daily') or {}).get('moments', 0))} 条说说"
            f"（上限 {int(m_cfg.get('max_per_day', 3))} 条）。\n"
            f"你最近发过的说说：\n" + ("\n".join(f"- {t}" for t in recent) or "（还没发过）") + "\n\n"
            f"最近和{self.owner_name}聊的：\n{transcript or '（没什么）'}\n\n"
            + (f"这条说说配的图：{image_desc}\n正文要像真的在说这张图，但别写成图片说明。\n\n" if image_desc else "")
            + (f"\n你可以参考的今天的情况：\n{material}\n" if material else "")
            + "写一条此刻你真的想发的说说。能用【今天的情况】【最近聊天】里的具体事，就写那件事；"
            "没有真实由头，就写此刻的情绪或念头，绝对不要编“刚看了/刚去了/刚吃了/刚读了/刚玩了”"
            "这类没发生过的经历。别重复最近发过的主题，要有具体感，别空泛。"
        )
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="moment",
                json_mode=True,
                temperature=1.2,
            )
        except LLMError as exc:
            log.error("生成说说失败：%s", exc)
            return ""
        data = parse_json(raw)
        content = str(data.get("content") or "").strip() or raw.strip()
        # 去重：和最近说说太像就重写一次，还像就不发（省得像复读机）
        threshold = float(m_cfg.get("dedupe_similarity", 0.45))
        rewrites = int(m_cfg.get("max_rewrites", 1))
        for attempt in range(max(0, rewrites)):
            dup, score = too_similar(content, recent, threshold)
            if not dup:
                break
            log.info("这条说说和之前太像（相似度 %.2f），重写一次", score)
            try:
                raw = self.llm.chat(
                    [{"role": "system", "content": system},
                     {"role": "user", "content": user + f"\n\n（刚才那版和以前太像了：{content[:40]}…换个角度，写具体点）"}],
                    purpose="moment",
                    json_mode=True,
                    temperature=1.3,
                )
                data = parse_json(raw)
                content = str(data.get("content") or "").strip() or content
            except Exception as exc:  # noqa: BLE001
                log.info("重写说说失败：%s", exc)
                break
        dup, score = too_similar(content, recent, threshold)
        if dup:
            log.info("这条说说最后还是像旧的（%.2f），这次不发", score)
            return ""
        # 输出级事实闸：提示词已经说“别编经历”，但模型仍会把“刚想再放/浏览器卡”写成日常。
        # 没有今天真实素材支撑，就重写一次；还编就不发，宁可少一条说说。
        problems = unbacked_moment_claim(content, material)
        if problems:
            log.info("这条说说有没来源的经历（%s），重写一次", "、".join(problems))
            try:
                raw = self.llm.chat(
                    [{"role": "system", "content": system},
                     {"role": "user", "content": user + "\n\n刚才那版写了没有真实来源的经历（"
                      + "、".join(problems)
                      + "）。这次只写此刻的情绪，或【今天的情况】【最近聊天】里确实有的事；"
                        "不要写设备卡顿、浏览器、加载失败，也不要把一遍说成二刷/重看。"}],
                    purpose="moment",
                    json_mode=True,
                    temperature=1.0,
                )
                data = parse_json(raw)
                content = str(data.get("content") or "").strip() or content
            except Exception as exc:  # noqa: BLE001
                log.info("改说说失败：%s", exc)
            problems = unbacked_moment_claim(content, material)
        # 统一证据账本再核一次：旧闸只看"素材文本"，这里看真实事件和时间。
        try:
            from .. import grounding as _g
            ledger = getattr(self, "grounding", None)
            if ledger is not None:
                gverdicts = _g.check_text(content, ledger, now=now)
                if gverdicts:
                    log.info("这条说说被统一事实闸拦下：%s",
                             "、".join(v.reason for v in gverdicts[:2]))
                    return ""
        except Exception as exc:  # noqa: BLE001
            log.debug("说说统一事实闸出错：%s", exc)
        if problems:
            log.info("这条说说仍有没来源的经历（%s），这次不发", "、".join(problems))
            return ""
        return content
