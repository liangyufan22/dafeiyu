"""回复流水：deliver 这一块（从 brain_reply.py 整块搬出，方法体未改）。"""
from __future__ import annotations

from .. import safe_errors

import logging

from ..brain_reply import (  # noqa: F401 —— 模块级常量/工具还在原文件
    Any,
    BUILD_HINT,
    MessageEvent,
    OneBotError,
    WebError,
    _looks_kicked,
    clean_intent,
    compute_typing_delay,
    datetime,
    extract_build,
    log,
    parse_iso,
    random,
    re,
    recall_mod,
    speech_out,
    strip_build,
    threading,
    time,
    timedelta,
    turn_trace,
    voice_guard,
    voice_scene,
    web,
)


class ReplyDeliver:
    """deliver。"""

    @staticmethod
    def _inject_typo(text: str) -> str:
        """在中文文本里随机制造一个同音字/打字错误，用于困了打错字的场景。"""
        typo_map = {
            "的": ["地", "得"], "是": ["事"], "在": ["再"], "了": ["啦"],
            "我": ["窝"], "你": ["泥"], "好": ["号"], "不": ["步"],
            "这": ["着"], "那": ["哪"], "就": ["救"], "都": ["豆"],
            "会": ["回"], "能": ["弄"], "想": ["像"], "说": ["硕"],
        }
        chars = list(text)
        candidates = [i for i, c in enumerate(chars) if c in typo_map]
        if not candidates:
            return text
        i = random.choice(candidates)
        chars[i] = random.choice(typo_map[chars[i]])
        return "".join(chars)

    def _kick_reflection(self) -> None:
        """聊得够久时在后台整理记忆，别等空闲。"""
        pending = int(self.store.state.get("reflection_pending", 0))
        every = max(4, int(self.cfg.get("bot.reflection_every", 12)))
        if pending < every or self._reflecting:
            return
        self._reflecting = True

        def worker() -> None:
            try:
                self.reflect_if_due(force=False)
            except Exception:  # noqa: BLE001
                log.exception("后台整理记忆失败")
            finally:
                self._reflecting = False

        threading.Thread(target=worker, name="reflect", daemon=True).start()

    @staticmethod
    def _message_ids(result: Any) -> list[str]:
        items = result if isinstance(result, list) else [result]
        out = []
        for item in items:
            if isinstance(item, dict):
                mid = str(item.get("message_id") or "")
                if mid:
                    out.append(mid)
        return out

    # 群里有人对她说“喊你主人/你爸爸”时，回复应该 @ 主人，而不是 @ 传话的人。
    # 2026-12-08 事故：一句“爸爸”@ 到了“一日一寄真君¿”头上，对方回“我又不是你主人”。
    # 2026-12-17 事故：阿诺问“你爹给你多少生活费”——只是问她爹、并不是让她喊爹，
    #   旧规则只要看到“你爹/你爸/你爸爸”，就把 @ 改给主人，于是给阿诺的回答
    #   「这个不方便说哦」@ 成了阿明（群里显示 @25-软件工程-MX）。
    # 治本：@ 谁由“这轮回复在冲谁说话”决定，不是由入站消息里有没有“你爹”决定——
    #   只有 ①对方在让她喊/叫主人，且 ②她这轮回复确实在用称呼喊主人（以“爸爸/主人/爸/爹”开头），
    #   两条同时成立才把 @ 给主人；问到、聊到主人，一律 @ 当前说话人。
    _ASK_CALL_OWNER_RE = re.compile(
        r"(?:喊|叫|称呼)[^，。！？!?…\n]{0,4}你[^，。！？!?…\n]{0,3}(?:主人|爸爸|老爸|爹|爸)"
    )
    _CALL_OWNER_VOCATIVE_RE = re.compile(r"^\s*(?:主人|爸爸|老爸|爹|爸)")

    def _group_reply_at(self, event: MessageEvent, reply_text: str = "") -> int:
        """这条群回复该 @ 谁：默认当前说话人；她真在喊主人时才改 @ 主人。

        返回 0 表示“不 @ 任何人”：她在喊主人但主人不在本群时，宁可没有 at，
        也不能把 at 落到传话人头上。
        """
        uid = int(getattr(event, "user_id", 0) or 0)
        if not event.is_group or not event.group_id:
            return uid
        owner = int(getattr(self, "owner_qq", 0) or 0)
        if not owner or uid == owner:
            return uid
        body = str(getattr(event, "text", "") or "")
        asked_to_call = bool(self._ASK_CALL_OWNER_RE.search(body))
        calling_owner = bool(self._CALL_OWNER_VOCATIVE_RE.match(str(reply_text or "")))
        if not (asked_to_call and calling_owner):
            return uid
        try:
            info = self.onebot.get_group_member_info(int(event.group_id), owner)
        except Exception as exc:  # noqa: BLE001
            log.debug("查主人是否在本群失败，这条不 @ 人：%s", exc)
            return 0
        if isinstance(info, dict) and int(info.get("user_id") or 0) == owner:
            return owner
        return 0

    def _recall_remember(self, event: MessageEvent, ids: list[str], text: str) -> None:
        """记下她刚发的话（带 message_id），好让她四十秒内能收回。"""
        book = getattr(self, "recall_book", None)
        if book is None or not ids:
            return
        try:
            key = recall_mod.key_for(
                group_id=int(event.group_id or 0) if event.is_group else 0,
                user_id=int(event.user_id or 0),
            )
            book.remember(key, ids, text, to=int(event.user_id or 0))
        except Exception as exc:  # noqa: BLE001
            log.debug("记撤回簿时出错（不影响发送）：%s", exc)

    def _send(self, event: MessageEvent, text: str, record: bool = False,
              voice: bool = False, channel: str = "chat") -> None:
        text = strip_build(text)  # 保底：<build> 标签绝不能漏到 QQ 上
        # 注意：trace 的结账挪到所有出口闸之后（P4，2026-11-10）——以前在这里 finish()，
        # 后面 eq_guard / variety 的 note() 全落空，面板里永远看不到"闸改了什么"。
        # 她说要睡/关屏了，就顺手让 B 站系统收敛（这是"她的话约束她做的事"）
        self._note_rest_intent(text)
        # 出口：一条管线、四类规则（P2，2026-11-12）。
        # 以前这里是 11 道平铺的改写，而且"判死"就是静默 return ——
        # 日志里「这句刚说过，群里就不重复了」65 次，那正是她"在群里装死"的来源。
        # 现在统一走 speech_out：身份 / 事实 / 格式 / 语气 四类，
        # 该删空的时候先请模型换一句，换不出来才认命。
        try:
            from .. import speech_out

            self._last_scope = (f"group:{event.group_id}" if event.is_group
                                else f"dm:{event.user_id}")
            outcome = speech_out.run(
                text,
                speech_out.BrainHooks(self, event),
                is_group=bool(event.is_group),
                channel=channel,
                cfg=self.cfg.get("bot.speech_out", {}) or {},
                rewrite=lambda raw, why: self._rephrase(raw, why, event),
            )
            text = outcome.text
            if outcome.acts:
                turn_trace.note("speech_out", outcome.summary())
            if outcome.dropped or not (text or "").strip():
                log.info("出口没有可发的话（%s）：%s", outcome.reason,
                         str(getattr(event, "text", ""))[:40])
                # 这是"她看过了决定不说"的一种，不是失败。以前裸 return，
                # 被下一轮清算成 no_reply，面板上就变成"她今天又失败了很多次"。
                turn_trace.dismiss(f"出口拦下：{outcome.reason or '空话'}")
                return
        except Exception as _oexc:  # noqa: BLE001
            log.debug("出口管线出错，按原样发：%s", _oexc)
        # 她开口了：这一轮的回合追踪在这里结账（多气泡时只记第一条）
        try:
            turn_trace.finish(
                text,
                prep_ms=int(getattr(self, "_phase_ms", {}).get("prep", 0) or 0),
                llm_ms=int(getattr(self, "_turn_llm_ms", 0) or 0),
            )
        except Exception as _texc:  # noqa: BLE001
            log.debug("回合追踪结账失败（不影响发消息）：%s", _texc)
        if voice and self._voice_enabled(event) and self._send_voice(
                event, text, emotion=(getattr(self, "_turn_read", {}) or {}).get("emotion", "")):
            if record:
                if event.is_group and event.group_id:
                    self.store.append_group(
                        event.group_id,
                        "assistant",
                        text,
                        name=self.persona.get("name"),
                    )
                else:
                    self.store.append_history(
                        event.user_id, "assistant", text, name=self.persona.get("name")
                    )
            self.store.state["last_bot_at"] = datetime.now().isoformat(timespec="seconds")
            self.store.state["last_error"] = ""
            self._save_state()
            return
        result: Any = None
        chunk_ids: list[str] = []
        sent = 0
        chunks = [text] if channel == "pc" else self._split_bubbles(text, event)
        if channel != "pc":
            chunks = self._outlet_polish_chunks(chunks, event)
        reply_at = (
            self._group_reply_at(event, text)
            if (event.is_group and event.mentioned) else 0
        )
        try:
            for ci, chunk in enumerate(chunks):
                if event.is_group and event.group_id:
                    if event.mentioned:
                        if reply_at == int(event.user_id or 0):
                            result = self.onebot.send_group_reply(
                                event.group_id, event.user_id, chunk, channel=channel)
                        else:
                            result = self.onebot.send_group_reply(
                                event.group_id, event.user_id, chunk,
                                channel=channel, at_qq=reply_at)
                    else:
                        result = self.onebot.send_group(
                            event.group_id, chunk, channel=channel)
                else:
                    result = self.onebot.send_private(
                        event.user_id, chunk, channel=channel)
                if result:
                    sent += 1
                chunk_ids.extend(self._message_ids(result))
                if ci < len(chunks) - 1:
                    time.sleep(random.uniform(1.0, 2.5))
        except OneBotError as exc:
            log.error("发送失败：%s", exc)
            self.store.state["last_error"] = f"{datetime.now():%H:%M} 发送失败：{exc}"
            if event.is_group and event.group_id and _looks_kicked(str(exc)):
                self._note_group_left(event.group_id, str(exc))
            self._save_state()
            return
        if not sent:
            # 出口把每一条都拦下了（空话/系统回声/上游错误话术）：不记账，别让她以为自己说过
            log.warning("这一轮一条都没发出去（被出口拦下），不记历史：%s", text[:40])
            return
        first_id = self._remember_group_bot_msg(event.group_id, result) if event.is_group else ""
        self._recall_remember(event, chunk_ids, text)
        if record:
            if event.is_group and event.group_id:
                self.store.append_group(
                    event.group_id,
                    "assistant",
                    text,
                    name=self.persona.get("name"),
                    message_id=first_id,
                )
            else:
                self.store.append_history(event.user_id, "assistant", text, name=self.persona.get("name"))
        self.store.state["last_bot_at"] = datetime.now().isoformat(timespec="seconds")
        self.store.state["last_error"] = ""
        self._save_state()
        # 自主性内核 v3：真正发出去的这句话进事件流（不是“想发”，是“已发”）。
        try:
            life = getattr(self, "life", None)
            if life is not None:
                life.record_message("out", event, text)
        except Exception as exc:  # noqa: BLE001
            log.debug("记录已发消息事件失败：%s", exc)
        try:
            body = getattr(self, "pet_body", None)
            if body is not None:
                body.chat_replied(text)
        except Exception as exc:  # noqa: BLE001
            log.debug("桌面身体聊天回应失败：%s", exc)

    def _media_claim_safe(self, text: str, event: MessageEvent) -> str:
        """她说"画好了/发你了"，可这一轮根本没产图 —— 那是编的，得改口。

        底线上写着"不假装记得没发生过的事"，但出口以前没人管：10-31 那天还没画画
        功能，她跟着捧一句就编出了"万圣小南瓜画得歪歪的"。
        """
        try:
            stamp = getattr(self, "_last_media", None)
            key = f"group:{event.group_id}" if event.is_group else f"private:{event.user_id}"
            media = bool(stamp and stamp[1] == key and (time.time() - stamp[0]) < 180)
            line = voice_guard.fake_claim_line(
                text, media=media, where="group" if event.is_group else "private"
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("查有没有假装发图时出错，按原样发：%s", exc)
            return text
        if not line:
            return text
        log.info("她说发了图但其实没有（原文：%s），改口：%s", text[:60], line)
        try:
            turn_trace.note("fake_claim", {"said": text[:80], "fixed": line})
        except Exception as _e216:  # noqa: BLE001
            safe_errors.handle("reply/deliver._media_claim_safe", _e216)
            pass
        return line

    def _pond_hint(self) -> str:
        """只在鱼塘真的有数据时提一句，别占没用的 token。"""
        pond = getattr(self, "bili_pond", None)
        if pond is None or not pond.available():
            return ""
        try:
            if not pond.memory_items() and not pond.latest_report(1):
                return ""
        except Exception as _e228:  # noqa: BLE001
            safe_errors.handle("reply/deliver._pond_hint", _e228)
            return ""
        learn_ok = bool(getattr(getattr(self, "bili_learn", None), "available", lambda: False)())
        lines = [
            "\n【B站鱼塘（跟你是同一套记忆、同一个人格）】",
            "- 你在另一边替阿明刷 B 站，它的记忆和日记会进你自己的记忆；/鱼塘 能看日报。",
            "- 书架/读书/找书这套已经下线了：别再答应帮人看小说、报书单；问到就说那个功能没了。",
        ]
        if learn_ok:
            lines += [
            "- **你自己能上 B 站学**，两条路：/去学 <话题>（鱼塘取字幕）、/学 bilibili <话题>（你自己抓页面）；",
            "  你能读字幕、也能自己抽帧看画面（抽 9 张拼成一张自己看），只是听不见声音——别说「我看不了」。",
                "- 他问「你这些东西哪学的/你在看B站吗」，照实说：你自己去 B 站搜的、读的字幕，别说上不了号。",
            "- **B站权限是完整的**：能搜、能读字幕、能点赞/收藏、能评论、能发弹幕、能私信、能发动态。",
            "  但要不要动手由你自己判断——点赞/收藏必须说得出为什么，评论得有具体内容，不刷量、不喊广告。",
            ]
        return "\n".join(lines)

    def _deliver_group_say(self, raw: str, is_owner: bool = False) -> str:
        """模型写了 [[GROUP: 群名 | 内容]] 就去那个群发一遍，再把标签从正文剥掉。

        他让她"去某某群说句话"时，这是她真的能做到的路径；
        群里其他人想借她的嘴去别处喊话 —— 不执行。
        """
        text = str(raw or "")
        if "[[GROUP" not in text:
            return text
        pattern = re.compile(
            r"\[\[GROUP[:：]\s*([^|\]]{1,40})\s*\|\s*(.{1,400}?)\s*\]\]", re.S
        )
        matches = list(pattern.finditer(text))
        if not matches:
            return text

        from .. import group_judge

        groups: list[dict[str, Any]] = []
        try:
            groups = self.onebot.get_group_list() or []
        except Exception as exc:  # noqa: BLE001
            log.warning("拿群列表失败，跨群发言取消：%s", exc)

        for match in matches:
            name = match.group(1).strip()
            body = match.group(2).strip()
            if not is_owner:
                log.info("非主人要求去别的群发言，不执行：%s → %s", name, body[:30])
                continue
            target = group_judge.resolve_group(name, groups)
            gid = int((target or {}).get("group_id") or 0)
            if not gid:
                log.warning("找不到群「%s」，这趟没发出去", name)
                continue
            try:
                self.onebot.send_group(gid, body)
                log.info("按他的吩咐去群 %s（%s）说了：%s", gid,
                         (target or {}).get("group_name") or name, body[:40])
                try:
                    self.store.append_history(
                        gid, "assistant", body, name=self.persona.get("name"), proactive=True
                    )
                except Exception as _e289:  # noqa: BLE001
                    safe_errors.handle("reply/deliver._deliver_group_say", _e289)
                    pass
            except Exception as exc:  # noqa: BLE001
                log.warning("去群 %s 发言失败：%s", gid, exc)
        return pattern.sub("", text).strip()

    def _build_hint(self, is_owner: bool) -> str:
        """只在主人私聊时给她这条旁注：让他一句话就能让她改自己。"""
        if not is_owner:
            return ""
        # 说说发了几条这件事她以前根本不知道，被问就瞎猜（2026-10-28 反馈）
        try:
            today = int((self.store.state.get("daily") or {}).get("moments", 0))
            cap = int((self.cfg.get("bot.moments", {}) or {}).get("max_per_day", 3))
            recent = self.store.recent_moment_texts(1)
            line = (f"\n\n【今天说说】已经发了 {today} 条（一天最多 {cap} 条）。"
                    + (f"最近一条：{recent[0][:50]}" if recent else "还没发。")
                    + "他问起就照实说，别猜。")
        except Exception as _e307:  # noqa: BLE001
            safe_errors.handle("reply/deliver._build_hint", _e307)
            line = ""
        if not bool(self.cfg.get("bot.self_build.enabled", True)):
            return line.strip()
        return BUILD_HINT + line

    def _diary_block(self, now: datetime | None = None) -> str:
        """你最近写的日记（一天一篇的那本）。没写就是空字符串。"""
        diary = getattr(self, "diary", None)
        if diary is None:
            return ""
        try:
            days = int((self.cfg.get("bot.diary", {}) or {}).get("inject_days", 3))
            chars = int((self.cfg.get("bot.diary", {}) or {}).get("inject_chars", 500))
            text = diary.recent_context(days=days, max_chars=chars, now=now)
        except Exception as exc:  # noqa: BLE001
            log.warning("日记上下文拼装失败：%s: %s", type(exc).__name__, exc)
            return ""
        return ("\n\n" + text) if text else ""

    def _maybe_self_build(self, event: MessageEvent, text: str) -> str:
        """看她这轮回复里有没有 <build> 任务：有就派人去写，正文照常发。

        判断在她（模型）手里：是不是"让她改自己"由她读语境决定，代码不认关键词。
        """
        clean, intent = extract_build(text)
        if not intent:
            return clean
        intent = clean_intent(intent)
        if len(intent) < 6:
            log.info("她标了要改自己，但没说清做什么，忽略：%s", intent)
            return clean
        ok, why = self.build_gate.allow(datetime.now(), self._is_owner(event.user_id))
        if not ok:
            log.info("她想动手（%s），先拦住：%s", intent[:40], why)
            return clean
        self.build_gate.note()
        log.info("他在聊天里让她改自己，她接了：%s", intent[:70])
        threading.Thread(target=self.run_self_build, args=(intent,),
                         name="self-build", daemon=True).start()
        return clean

    def _human_build_line(self, line: str, fallback: str) -> str:
        """她要说的话里混进施工细节，就换成人话。"""
        text = str(line or "").strip()
        if not text:
            return fallback
        if any(word in text for word in self._BUILD_JARGON):
            log.info("施工播报含技术词，换成人话：%s", text[:60])
            return fallback
        return text

    def _deliver(self, event: MessageEvent, text: str, sticker_hint: str = "") -> None:
        """带延迟、正在输入、偶尔分气泡的发送。"""
        settings = self.cfg.get("bot.humanize", {}) or {}
        # 她要是接了活（<build>），这里剥离标签并派后台施工，正文照常发
        text = self._maybe_self_build(event, text)
        # 什么时候开口说话：①他发的语音 ②她自己想出声（刚睡醒/深夜/太软/日子/偶尔）
        want_voice = bool(event.voice)
        voice_why = "他发的是语音"
        if not want_voice:
            try:
                scene_ok, scene_why = voice_scene.should_voice(
                    state=self.store.state,
                    now=datetime.now(),
                    text=text,
                    is_owner=self._is_owner(event.user_id),
                    is_group=bool(event.is_group),
                    mentioned=bool(getattr(event, "mentioned", False)),
                    read=getattr(self, "_turn_read", None),
                    plan=getattr(self, "_turn_plan", None),
                    cfg=self.cfg,
                )
                if scene_ok:
                    want_voice, voice_why = True, scene_why
                    turn_trace.note("voice_scene", scene_why)
            except Exception as exc:  # noqa: BLE001
                log.warning("语音场景判断失败：%s: %s", type(exc).__name__, exc)
        if not want_voice and not bool(event.voice):
            # 这一轮她打字了：只记"上次是文字"，用来避免连着发语音
            try:
                voice_scene.note_typed(self.store.state, datetime.now())
            except Exception as _e389:  # noqa: BLE001
                safe_errors.handle("reply/deliver._deliver", _e389)
                pass
        if want_voice and self._voice_enabled(event):
            # 她自己挑的时机才计数（"回他的语音"不算她主动开口）
            if not bool(event.voice):
                try:
                    voice_scene.note_sent(self.store.state, datetime.now(), voice_why)
                except Exception as _e396:  # noqa: BLE001
                    safe_errors.handle("reply/deliver._deliver", _e396)
                    pass
            self._send(event, text, record=True, voice=True)
            return
        if event.is_group:
            group_settings = self.cfg.get("bot.group_humanize", {}) or {}
            if group_settings.get("enabled", True):
                delay = compute_typing_delay(
                    text, self.store.state.get("mood"), datetime.now(), group_settings
                )
                delay = self._human_delay(delay)
                delay = self._remaining_delay(delay)
                if delay > 0.2:
                    log.info("群聊思考 %.1f 秒（%s 字）", delay, len(text))
                    time.sleep(delay)
            # 群聊消耗社交电池（比私聊消耗多）
            _h = self.store.state.setdefault("human", {})
            _h["social_battery"] = max(0.0, float(_h.get("social_battery", 0.7)) - 0.01)
            chunks = self._attitude_chunks(event, text, group_settings)
            # 2026-11-17 修：这里**不再**预先整形。`_send()` 里已经有一道
            # `_split_bubbles + _outlet_polish_chunks`，两条一起跑等于给同一句话
            # 收两遍标点、掷两次"称呼移位"、跑两次颜文字配额——
            # 实测会把逗号删得比设计的更多，句子读起来更噎。
            for index, chunk in enumerate(chunks):
                if index:
                    low, high = group_settings.get("bubble_gap_seconds", [0.8, 2.0])
                    time.sleep(random.uniform(float(low), float(high)))
                self._send(event, chunk, record=True)
            self._note_group_pair_reply(event)
            self._note_group_rate(event.group_id or 0, datetime.now())
            if sticker_hint:
                self._send_sticker(event, sticker_hint, reply_text=text)
            return
        if not settings.get("enabled", True):
            self._send(event, self._outlet_polish_chunks([text], event)[0], record=True)
            self._note_other_chat(event)
            if sticker_hint:
                self._send_sticker(event, sticker_hint, reply_text=text)
            return

        delay = compute_typing_delay(
            text, self.store.state.get("mood"), datetime.now(), settings
        )
        act = self._current_activity()
        delay *= float(act.get("speed_factor", 1.0))
        delay *= self._machine_speed_factor()
        delay = self._human_delay(delay)
        chunks = [text]
        if settings.get("multi_bubble", True):
            chunks = self._attitude_chunks(event, text, settings)
        chunks = self._outlet_polish_chunks(chunks, event)
        cps = max(1.0, float(settings.get("chars_per_second", 4.5)))
        typing_tail = min(3.5, max(1.0, len(text) / cps * 0.8))
        # 模型自己的耗时已经算进去了：中转站慢的时候，不要再让人干等一次“打字延迟”
        delay = self._remaining_delay(delay)
        log.info(
            "拟人延迟 %.1f 秒（%s 字，activity=%s，模型 %.1f 秒）",
            delay, len(text), act.get("activity"), self._turn_llm_ms / 1000,
        )
        if delay > typing_tail:
            time.sleep(delay - typing_tail)

        # 打错字：低能量、真短句、且不含数字/链接/问号时，才小概率发生。
        # 2026-11-06 修：以前撤回错版之后不再补发正版，那句话就凭空消失了；
        # 顺手把条件收紧——认真写的短句（带数字/链接/问号）绝不换成错字版。
        mood = self.store.state.get("mood") or {}
        energy = float(mood.get("energy", 0.6))
        typo_text = None
        if (
            energy < 0.35
            and 6 < len(text) <= 20
            and len(chunks) == 1
            and not re.search(r"\d|https?://|/|？|\?", text)
            and random.random() < 0.08
        ):
            typo_text = self._inject_typo(text)

        try:
            sent = 0
            for index, chunk in enumerate(chunks):
                if settings.get("typing_indicator", True):
                    self.onebot.set_typing(event.user_id, True)
                # 每段“打字”时间同样扣掉已花掉的等待，别在模型之后又补一段
                chunk_delay = self._remaining_delay(min(3.0, max(0.6, len(chunk) / cps * 0.6)))
                if chunk_delay > 0.2:
                    time.sleep(chunk_delay)
                # 模拟想词：typing 中途关一下再开（只在长消息、且还有时间预算时）
                if len(chunk) > 20 and random.random() < 0.4 and self._remaining_delay(3.0) > 1.5:
                    time.sleep(random.uniform(0.5, 1.2))
                    if settings.get("typing_indicator", True):
                        self.onebot.set_typing(event.user_id, False)
                        time.sleep(random.uniform(0.3, 0.8))
                        self.onebot.set_typing(event.user_id, True)
                        time.sleep(random.uniform(0.4, 1.0))
                send_text = chunk
                if typo_text and index == 0:
                    send_text = typo_text
                result = self.onebot.send_private(event.user_id, send_text)
                if result:
                    sent += 1
                else:
                    # 出口把这一条整条丢了（上游错误话术/系统回声/占位符）。
                    # 记一笔就好，别假装发过——下面会按"有没有发出去"决定记不记历史。
                    log.warning("这一条被出口拦下了没发：%s", send_text[:40])
                if typo_text and index == 0 and result:
                    # 撤回错版
                    time.sleep(random.uniform(1.5, 3.0))
                    mid = None
                    for r in result:
                        if isinstance(r, dict):
                            mid = r.get("message_id")
                            break
                    if mid:
                        self.onebot.delete_msg(mid)
                    # 撤回错版之后必须把正版补上，不然这句话就没了（2026-11-06 修）
                    time.sleep(random.uniform(0.6, 1.2))
                    if settings.get("typing_indicator", True):
                        self.onebot.set_typing(event.user_id, True)
                        time.sleep(random.uniform(0.4, 0.9))
                    self.onebot.send_private(event.user_id, chunk)
                if settings.get("typing_indicator", True):
                    self.onebot.set_typing(event.user_id, False)
                if index < len(chunks) - 1:
                    low, high = settings.get("bubble_gap_seconds", [0.8, 2.4])
                    time.sleep(random.uniform(float(low), float(high)))
        except OneBotError as exc:
            log.error("发送失败：%s", exc)
            self.store.state["last_error"] = f"{datetime.now():%H:%M} 发送失败：{exc}"
            self._save_state()
            return

        if sticker_hint:
            self._send_sticker(event, sticker_hint, reply_text=text)

        if not sent:
            # 一条都没出去：别写历史（否则下一轮她会以为自己说过，还会接自己的话）
            log.warning("私聊这一轮一条都没发出去，不记入历史：%s", text[:40])
            self._note_other_chat(event)
            return
        # 2026-11-17 修：私聊主路径以前**不结账**回合追踪（只有群聊/语音/命令走 `_send` 才结），
        # 结果面板「回合回放」里几乎看不到主人的私聊——而那才是最该看的。
        try:
            turn_trace.finish(
                text,
                prep_ms=int(getattr(self, "_phase_ms", {}).get("prep", 0) or 0),
                llm_ms=int(getattr(self, "_turn_llm_ms", 0) or 0),
            )
        except Exception as _texc:  # noqa: BLE001
            log.debug("回合追踪结账失败（不影响发消息）：%s", _texc)
        self.store.append_history(
            event.user_id, "assistant", text, name=self.persona.get("name")
        )
        self._note_other_chat(event)
        self.store.state["last_bot_at"] = datetime.now().isoformat(timespec="seconds")
        self.store.state["last_error"] = ""
        self._save_state()

        # D8: "对了！突然想起…" —— 聊完后补一句带记忆的话。**额度在 _replay_budget 里管**
        # （一天 1 次、间隔 4 小时、同一件 7 天不重复），不再靠 5% 随机——随机等于没节制。
        # “对了！突然想起…” 是回复后的第二条消息。它是否允许，不由本模块
        # 再判一次，而由这一轮的 TurnFrame 统一决定：接话轮/回“你说”时
        # `allow_memory_interject=False`，主回复发完就结束，不再起第二条。
        frame = getattr(self, "_turn_frame", {}) or {}
        if (event.is_private and self._is_owner(event.user_id)
                and not self._current_activity().get("skip")
                and frame.get("allow_memory_interject", True)):
            self._maybe_interject_memory(event)

    def _replay_budget(self, now: datetime) -> dict[str, Any]:
        """记忆回放的额度账本：一天最多几次、间隔多久、哪条最近说过。

        `state["memory_interject"] = {"day": "YYYY-MM-DD", "count": 0,
                                      "last_at": iso, "prints": {指纹: iso}}`
        """
        cfg = self.cfg.get("bot.memory_replay", {}) or {}
        per_day = int(cfg.get("per_day", 1))
        gap_hours = float(cfg.get("gap_hours", 4))
        forget_days = float(cfg.get("forget_days", 7))
        book = self.store.state.setdefault("memory_interject", {})
        day = f"{now:%Y-%m-%d}"
        if book.get("day") != day:
            book["day"] = day
            book["count"] = 0
        prints = {}
        for key, stamp in (book.get("prints") or {}).items():
            when = parse_iso(stamp)
            if when and (now - when) < timedelta(days=forget_days):
                prints[str(key)] = stamp
        book["prints"] = prints
        return {"book": book, "per_day": per_day, "gap_hours": gap_hours}

    @staticmethod
    def _replay_worth(text: str) -> bool:
        """这条记忆值不值得当"我突然想起来"说出来。

        审计里最难看的一条：她把核心记忆里的指令「要特别记住李雨菡」当往事念出来，
        他只能回一句"这个事就不要再提了"。指令、别人的记忆、笔记式的记录，都不算经历。
        """
        body = str(text or "").strip()
        if len(body) < 6:
            return False
        if re.search(
            r"要特别记住|特别记住|记住|记得|提醒我|别忘|以后要|下次见|务必|一定|"
            r"人类记忆|不是我真正经历|数据里|笔记|指令|"
            r"用户要求我|第一人称|随口补一句|提示词|系统提示",
            body,
        ):
            return False
        return True

    def _memory_to_first_person(self, text: str) -> str:
        """把笔记里的第三人称收拾成第一人称；仍像念笔记的就丢掉。"""
        body = str(text or "").strip().strip('"“”')
        if not body:
            return ""
        name = str(self.persona.get("name") or "大肥鱼")
        body = body.replace(f"逗{name}", "逗我").replace(f"对{name}", "对我")
        body = body.replace(f"{name}说", "我说").replace(f"{name}觉得", "我觉得")
        body = body.replace(f"{name}喜欢", "我喜欢").replace(f"{name}讨厌", "我讨厌")
        body = body.replace(f"{name}", "我")
        # 还在念笔记的特征：带"记忆/记录/笔记/条目"或整句是第三人称"他…她…"
        if any(k in body for k in ("记忆里", "记录显示", "笔记", "条目", "档案")):
            return ""
        if any(k in body for k in ("用户要求我", "第一人称", "随口补一句", "提示词", "系统提示", "蓝鲸娘")):
            return ""
        if body.count("他") >= 2 and "我" not in body:
            return ""
        return body[:120]

    def _web_context(self, query: str, max_pages: int = 2) -> tuple[str, list[str]]:
        try:
            results = web.search(query, count=int(self.cfg.get("bot.web.max_results", 5)))
        except WebError as exc:
            log.warning("搜索失败：%s", exc)
            return "", []
        if not results:
            return "", []
        usable = [item for item in results if not web.is_low_value_url(item["url"], query)] or results
        lines = ["搜索结果："]
        for item in usable[:4]:
            lines.append(f"- {item['title']}：{item['description']}")
        sources = [item["url"] for item in usable]
        budget = int(self.cfg.get("bot.web.fetch_chars", 2500))
        for item in usable[:1]:
            try:
                page = web.fetch(item["url"], max_chars=budget, timeout=8)
            except WebError as exc:
                log.debug("抓取失败 %s：%s", item["url"], exc)
                continue
            lines.append(f"\n【{page['title']}】\n{page['text'][:budget]}")
        return "\n".join(lines), sources

    def _group_left(self, group_id: int | None) -> bool:
        return bool(group_id and str(group_id) in (self.store.state.get("left_groups") or {}))

    def _save_error_stat(self, kind: str, exc: Any) -> None:
        """把出错归类记一笔（面板/`/体检` 都能看），只留最近 20 条。"""
        try:
            rows = list(self.store.state.get("error_log") or [])
            rows.append({
                "at": datetime.now().isoformat(timespec="seconds"),
                "kind": str(kind)[:20],
                "error": f"{type(exc).__name__}: {exc}"[:160],
            })
            self.store.state["error_log"] = rows[-20:]
        except Exception as _e626:  # noqa: BLE001
            safe_errors.handle("reply/deliver._save_error_stat", _e626)
            pass

    def _send_plain(self, user_id: int, text: str, proactive: bool = False,
                    kind: str = "", style_checked: bool = False,
                    expect_owner_mark: str = "") -> bool:
        """给主人的一句通知（她自己做事之后的告知），走和正常回复一样的安全过滤。

        `proactive=True` 时先过外发闸：她在睡/安静时段就先攒着（`outbound.defer`），
        醒来再补一句 —— 之前这里没有任何闸，是"睡着以后还收到自改播报"的根因。
        `expect_owner_mark` 是主动生成开始时的 `last_user_at`：生成期间主人又说话，
        这条主动消息就不发（见 proactive_race）。
        """
        text = (text or "").strip()
        if not text:
            return False
        if proactive and expect_owner_mark:
            try:
                from .. import proactive_race
                if proactive_race.owner_spoke_since(
                        expect_owner_mark,
                        str(self.store.state.get("last_user_at") or "")):
                    log.info("主动直发：生成期间主人又说话了，这条不发")
                    return False
            except Exception as _e_race:  # noqa: BLE001
                safe_errors.handle("reply/deliver._send_plain::race_start", _e_race)
        # 2026-11-16：上游错误话术不许当"她说的话"发出去。
        # 中转站偶尔把「模型请求失败，请稍后重试或更换模型」当正文返回，
        # 以前它会被 capability/mandarin 等 safes 放行、直接进聊天。
        try:
            from ..llm import looks_like_error_text
            if looks_like_error_text(text):
                log.warning("拦下一条上游错误话术，未发送：%s", text[:60])
                return False
        except Exception as _e_errtext:  # noqa: BLE001
            safe_errors.handle("reply/deliver._send_plain::errtext", _e_errtext)
        # 2026-11-17：孤儿 URL 兜底。直发路径（B站分享兜底 / 鱼塘 / 醒来补发）
        # 不经过 outlet_polish，voice_guard 旧版又会把 https:// 削成裸 http，
        # 结果 QQ 里只剩一个 http。这里统一抹掉半截链接，完整链接保留。
        try:
            from .. import outlet_polish as _op
            text = _op.strip_broken_url(text)
            if not text:
                return False
        except Exception as _e_broken:  # noqa: BLE001
            safe_errors.handle("reply/deliver._send_plain::broken_url", _e_broken)
        # 注意：这里**不能**先写 trace —— 下面外发闸可能把话攒起来不发，
        # 以前那样写会在面板里留下一条"她主动开口"的假记录（同一条会出现两次）。
        # trace 统一挪到真发成功之后。
        # 主动外发一律过闸（2026-11-17 修）：以前只对**主号**过闸，
        # 第二主人那条路径完全不看睡眠/安静时段——她睡着以后照样给 小夏 发。
        # 被挡时只有主号进补发队列（队列是按主号 flush 的，第二主人的话进去会串台）。
        # 2026-11-23：主动直发也要看“这个人是不是刚被静默”。
        # `/主动 关` 以前只在 `_owner_targets()` 里挡，意识循环却直接拿主号
        # 调 `_send_plain()`，于是主号关了它还能继续自己开口。
        if proactive:
            try:
                from ..reply.context import _owner_proactive_ready_for
                if not _owner_proactive_ready_for(
                        self, int(user_id),
                        primary=int(user_id) == int(self.owner_qq or 0),
                ):
                    log.info("这个人刚被主人静默了，主动直发不发：uid=%s", user_id)
                    return False
            except Exception as _e_owner_mute:  # noqa: BLE001
                safe_errors.handle("reply/deliver._send_plain::owner_mute", _e_owner_mute)
        if proactive:
            outbound = getattr(self, "outbound", None)
            if outbound is not None:
                ok, why = outbound.check(kind=kind or "notice")
                if not ok:
                    # 意识循环的"她突然想说话"（kind=proactive）被挡就**不攒**：
                    # 那是一个念头，不是"要告诉你的话"；攒一夜早上倒出来最像机器。
                    keep = (kind or "notice") != "proactive"
                    if int(user_id) == int(self.owner_qq or 0) and keep:
                        outbound.defer(text, kind=kind or "notice")
                    else:
                        log.info("外发被挡（%s），这条不补发：%s", why, text[:40])
                    return False
        # 2026-11-20：直发路径（意识循环/主动通知）以前绕过 voice_profile，
        # 鱼八股的安慰模板和缺问号会直接从这条路出去。这里补上同一套出口改写。
        # 放在外发闸之后：被挡进 outbox 时保留原话，真正 flush 时 outbound.send 还会再修一次。
        try:
            from .. import voice_profile as _vp
            text = _vp.repair(text)
            if not style_checked:
                styled = _vp.style_rewrite(
                    text, getattr(self, "llm", None), context=f"主动直发：{kind or 'proactive'}",
                    proactive=True,
                )
                if styled == "":
                    log.info("主动直发只剩模板骨架，拆完没内容，这句不发：%s", text[:60])
                    return False
                if styled and styled != text:
                    log.info("直发消息鱼八股结构改写：%s -> %s", text[:50], styled[:50])
                    text = _vp.repair(styled)
        except Exception as _e_voice:  # noqa: BLE001
            safe_errors.handle("reply/deliver._send_plain::voice_repair", _e_voice)
        # 2026-11-28：直发路径也走统一事实账本。以前只有聊天 `_send()` 走
        # speech_out，主动消息/B站分享/Qzone 通知/补发完全绕过事实闸。
        try:
            from .. import grounding as _g
            ledger = getattr(self, "grounding", None)
            if ledger is not None:
                clean, problems = _g.enforce(text, ledger)
                if problems:
                    log.info("直发消息含无证据经历，删掉后再发：%s",
                             "；".join(v.reason for v in problems[:2]))
                text = clean
                if not text:
                    log.info("直发消息删完无证据经历后没剩内容，不发")
                    return False
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("reply/deliver._send_plain::grounding", exc)
        if proactive:
            try:
                from .. import voice_profile as _vp_generic
                if _vp_generic.is_generic_proactive(text):
                    log.info("主动消息只有“在吗/忙啥”的空开场，这条不发：%s", text[:50])
                    return False
            except Exception as _e_generic:  # noqa: BLE001
                safe_errors.handle("reply/deliver._send_plain::generic", _e_generic)
        # 2026-11-23：主动消息按人防复读。同一个人最近已经用过两次的开头/尾巴
        # （姐姐～ / 蹭蹭 / 同一个表情）就拆掉；整句重复则这一条不发。
        if proactive:
            try:
                from .. import voice_profile as _vp2
                rows = self.store.history(int(user_id), 8) or []
                recent = [str((r or {}).get("text") or "") for r in rows
                          if str((r or {}).get("role") or "") == "assistant"][-6:]
                text = _vp2.vary_for_user(text, recent)
                if not text:
                    log.info("主动消息和最近一句完全重复，这条不发")
                    return False
            except Exception as _e_vary:  # noqa: BLE001
                safe_errors.handle("reply/deliver._send_plain::vary", _e_vary)
        try:
            event = MessageEvent(user_id=int(user_id), text=text, nickname=self.owner_name, self_id=0)
            safe = self._capability_safe(text)
            safe = self._mandarin_safe(safe)
            safe = self._time_safe(safe)
            safe = self._owner_loyalty_safe(safe, event)
            # 出口前最后再查一次：上面的鱼八股改写可能花几秒，主人恰好在这时说话。
            if proactive and expect_owner_mark:
                from .. import proactive_race
                if proactive_race.owner_spoke_since(
                        expect_owner_mark,
                        str(self.store.state.get("last_user_at") or "")):
                    log.info("主动直发：出口前发现主人刚说话，这条不发")
                    return False
            self.onebot.send_private(int(user_id), safe)
            if proactive:
                # 真发出去了才算一轮（面板"回合回放"里能看出这句是她自己起的头）。
                # 这里不能用 turn_trace.begin()：begin() 会把**当前线程**正在进行的
                # 那一轮当成"没结账"清算成 no_reply（比如聊天中途插一条通知）。
                # 直接建一条独立记录，不碰上下文。
                try:
                    trace = turn_trace.Trace("proactive", user="（她主动开口）", speaker="大肥鱼")
                    trace.set("mood", self.store.state.get("mood"))
                    trace.finish(safe)
                except Exception as _e662:  # noqa: BLE001
                    safe_errors.handle("reply/deliver._send_plain", _e662)
                    pass
            self.store.append_history(int(user_id), "assistant", safe,
                                      name=self.persona.get("name"), proactive=bool(proactive))
            self.store.state["last_bot_at"] = datetime.now().isoformat(timespec="seconds")
            if proactive:
                self.store.state["last_proactive_at"] = self.store.state["last_bot_at"]
                # 主动次数在真正发出去时统一记一笔；`proactive_tick` 不再重复 bump。
                try:
                    self.store.bump("proactive", datetime.now())
                except Exception as _e_bump:  # noqa: BLE001
                    safe_errors.handle("reply/deliver._send_plain::bump", _e_bump)
                # 记着"我说了几次他还没回"，linker.attitudes_sync 会拿它调她的温度和耐心
                self.store.state["unanswered_proactive"] = int(
                    self.store.state.get("unanswered_proactive") or 0) + 1
            self._save_state()
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("通知发送失败：%s", exc)
            # 发送失败别丢：塞回 outbox，等她下次能发的时候一起补上。
            # （NapCat 的 `NTEvent … sendMsg` 拒收不是"她不想说"，是通道问题）
            outbound = getattr(self, "outbound", None)
            if outbound is not None:
                try:
                    outbound.requeue(text, kind=kind or "notice", reason=str(exc))
                except Exception as _e682:  # noqa: BLE001
                    safe_errors.handle("reply/deliver._send_plain", _e682)
                    pass
            return False

    def _send_owner_plain(self, text: str, kind: str = "notice") -> bool:
        """主动跟主人说一句话（B站分享 / 鱼塘报告 / 醒来补发 都走这里）。

        默认只发**主号**（`_owner_targets()` 决定，2026-11-06 起不再抄送第二主人，
        免得两个人的私聊混成一份）；要抄送全部主人得开 `bot.proactive_all_owners`。
        注意分工：**能不能发**由 `outbound.Outbound` 判断，这里只负责"发出去并记一笔"。
        别在这个函数里再加一套睡眠/安静判断——两套闸必然互相打架。
        """
        sent_any = False
        targets = self._owner_targets()
        # 两个人各写各的：`bot.proactive.per_owner` 关掉就回到"发同一句"的老行为。
        per_owner = bool(self.cfg.get("bot.proactive.per_owner", True)) and len(targets) > 1
        first_text = ""
        for uid in targets:
            outgoing = text
            if per_owner:
                try:
                    made = self._compose_for_owner(uid, kind, base_text=text, avoid=first_text)
                except Exception:  # noqa: BLE001
                    made = ""
                    log.warning("给 %s 单独写稿失败，退回同一句", uid, exc_info=True)
                if made:
                    outgoing = made
                if not first_text:
                    first_text = outgoing
            ok = self._send_plain(uid, outgoing, proactive=True, kind=kind)
            sent_any = sent_any or ok
        return sent_any
