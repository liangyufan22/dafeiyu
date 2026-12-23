# -*- coding: utf-8 -*-
"""消息主线：批处理、听进记忆、群聊台阶闸、一轮真正的处理（2026-11-15 从 brain_handlers.py 机械拆出，方法体没改）"""

from __future__ import annotations

from .. import safe_errors

import random
import re
import threading
from datetime import datetime, timedelta
from .. import group_context
from ..onebot import MessageEvent
from ..brain_util import (
    parse_iso,
)
from ..brain_handlers import log
from ..brain_pc import is_pc_command, is_pc_quick_word


class ChatHandlers:
    STOP_HINT = re.compile(
        r"(?:不用|不要|别|停止|不许).{0,12}(?:给|跟|和|找).{0,12}(?:发|聊|烦|问)"
        r"|(?:不用|不要|别).{0,6}(?:再)?(?:发|烦|问)"
    )
    COOL_HINT = re.compile(r"别乱发|别问了|不想说|我还没看完|我在忙|我在修|别烦|换个话题|你怎么这样")
    # 主人嫌她主动消息刷屏：这不是普通聊天，要把“主动开口”停一段时间。
    OWNER_QUIET = re.compile(
        r"(?:鱼|你).{0,4}(?:话|说话|消息).{0,4}(?:好多|真多|太多|太频繁)"
        r"|(?:别|少|不要|不许).{0,4}(?:主动|发|刷屏|嘀嘀)"
        r"|(?:鱼|你).{0,4}(?:太吵|吵死)"
        r"|安静点|闭嘴吧"
    )
    GROUP_ORDER = re.compile(
        r"(去喷|去凶|去骂|去怼|去收拾|喷一下|凶一下|开启狂暴|狂暴模式|停止狂暴)"
    )

    # 电脑回执不是闲聊：这些命令的回复走 speech_out/voice_guard 的 pc 通道。
    # 清单在 brain_pc.PC_COMMANDS，避免这里再抄一份。


    def handle_message(self, event: MessageEvent) -> None:
        # 情绪记忆：和讨厌的人聊天→情绪变差
        if event.user_id != self.owner_qq:
            try:
                att = self.attitudes.effective(event.user_id, self.persona, self.store.state)
                if float(att.get("anger", 0)) > 50:
                    mood = self.store.state.get("mood") or {}
                    mood["valence"] = max(-1.0, float(mood.get("valence", 0)) - 0.02)
                    mood["energy"] = max(0.0, float(mood.get("energy", 0.6)) - 0.01)
                    self.store.set_mood(
                        float(mood.get("valence", 0)),
                        float(mood.get("energy", 0.6)),
                        None,
                    )
            except Exception as _e42:
                safe_errors.handle("handlers/chat.handle_message", _e42)
                pass

        if not self._should_batch(event):
            self._handle_message_now(event)
            return
        key = f"{event.group_id or 0}:{event.user_id}"
        settings = self.cfg.get("bot.burst", {}) or {}
        wait = max(0.4, float(settings.get("wait_seconds", 2.2)))
        limit = max(1, int(settings.get("max_messages", 8)))
        with self._burst_lock:
            item = self._bursts.setdefault(key, {"events": [], "timer": None, "generation": 0})
            item["events"].append(event)
            item["generation"] = int(item.get("generation", 0)) + 1
            generation = item["generation"]
            if item.get("timer"):
                try:
                    item["timer"].cancel()
                except Exception as _e60:  # noqa: BLE001
                    safe_errors.handle("handlers/chat.handle_message", _e60)
                    pass
            delay = wait if len(item["events"]) < limit else 0.05
            timer = threading.Timer(delay, self._flush_burst, args=(key, generation))
            timer.daemon = True
            item["timer"] = timer
            timer.start()
    def _should_batch(self, event: MessageEvent) -> bool:
        settings = self.cfg.get("bot.burst", {}) or {}
        if not settings.get("enabled", True):
            return False
        text = (event.text or "").strip()
        if not text or event.images or event.voice or event.sticker:
            return False
        if text.startswith(("/", "／")):
            return False
        if self._is_owner(event.user_id) and (
            re.fullmatch(r"\d{5,12}", text) or self._is_send_now(text)
        ):
            return False
        return True
    def _flush_burst(self, key: str, generation: int) -> None:
        with self._burst_lock:
            item = self._bursts.get(key)
            if not item or int(item.get("generation", 0)) != generation:
                return
            self._bursts.pop(key, None)
            events = list(item.get("events") or [])
        if not events:
            return
        base = events[-1]
        texts: list[str] = []
        for event in events:
            text = (event.text or "").strip()
            if text and text not in texts:
                texts.append(text)
        if not texts:
            return
        base.text = "\n".join(texts)
        base.batched = len(events)
        self._handle_message_now(base)
    def _hear_memory(self, event: MessageEvent) -> None:
        """"记住，……"这种话，她自己真记下来；"你记错了，其实是……"就改掉。

        2026-11-06（阿明："大肥鱼也不能自己修改记忆内容"）：以前这类话全靠模型
        自由发挥，嘴上说"记下了"，`facts.jsonl` 一个字没变。现在先真落库再说。
        只认**主人**的私聊，且不拦聊天——话照常回，只是记忆先更新。
        """
        try:
            text = str(event.text or "").strip()
            if not text or text.startswith(("/", "／")):
                return
            from ..memory_edit import MemoryEditor

            editor = MemoryEditor(hub=getattr(self, "memory_hub", None))
            remember = editor.hears_remember(text)
            if remember:
                result = editor.remember(remember, category="其他", importance=0.75)
                log.info("她自己记住一条：%s → %s", remember[:30], result.get("action"))
                try:
                    from .. import turn_trace

                    turn_trace.note("memory_remember", {"text": remember[:60], "action": result.get("action")})
                except Exception as _e123:  # noqa: BLE001
                    safe_errors.handle("handlers/chat._hear_memory", _e123)
                    pass
                return
            correction = editor.hears_correction(text)
            if correction:
                rows = editor.search(correction[:20], limit=1)
                if not rows:
                    editor.remember(correction, category="其他", importance=0.8)
                    log.info("她说不对，按新说法记下：%s", correction[:30])
                else:
                    editor.edit(rows[0]["id"], correction)
                    log.info("她自己改了记忆 %s：%s", rows[0]["id"], correction[:30])
                try:
                    from .. import turn_trace

                    turn_trace.note("memory_correct", {"text": correction[:60]})
                except Exception as _e139:  # noqa: BLE001
                    safe_errors.handle("handlers/chat._hear_memory", _e139)
                    pass
        except Exception as exc:  # noqa: BLE001
            log.warning("听记忆指令失败：%s", exc)
    def _record_group_chat(self, event: MessageEvent) -> None:
        """只把这条群消息记进流水（不回复），让她知道群里刚才在聊什么。"""
        if not (event.is_group and event.group_id):
            return
        try:
            self.store.append_group(
                event.group_id,
                "user",
                event.text,
                name=event.nickname,
                user_id=event.user_id,
                message_id=event.message_id,
                reply_id=event.reply_id,
                at_targets=group_context._at_targets(event),
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("记群聊流水失败：%s", exc)
    def _group_talked_to_other(
        self, event: MessageEvent, gid: int, self_id: int, mentioned: bool
    ) -> tuple[bool, str]:
        """他这句话是不是冲着群里**别人**说的（@ 了别人 / 引用别人的话 / 点名别人）。

        返回 (是不是, 对象名字)。用 `group_context.analyze()` 判断——它认得 @、引用回复、
        点名和代词回指，比只盯 `@qq` 稳。
        """
        if mentioned:
            return False, ""
        try:
            history = self.store.group_history(gid, 20)
            refs = group_context.analyze(
                event, history, int(self_id or 0), int(getattr(self, "owner_qq", 0) or 0)
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("判断这句话说给谁失败：%s", exc)
            return False, ""
        if str(refs.get("addressed") or "") != "someone":
            return False, ""
        # 只认**明确**冲着别人去的：@ 了别人、或者引用别人的话。
        # "点名"和"代词回指"太容易误伤——他跟她说"他今天没来"，不该被当成在跟别人聊。
        if str(refs.get("basis") or "") not in ("被 @", "引用回复"):
            return False, ""
        target = int(refs.get("target_qq") or 0)
        if not target or target == int(self_id or 0) or target == int(event.user_id or 0):
            return False, ""
        return True, str(refs.get("target_name") or target)
    def _group_turn_opt(self) -> dict:
        try:
            from .. import group_turn

            return group_turn.settings(self.cfg)
        except Exception as exc:  # noqa: BLE001
            log.debug("读群聊台阶配置失败：%s", exc)
            return {}
    def _group_turn_history(self, gid: int) -> list:
        try:
            opt = self._group_turn_opt() or {}
            want = max(6, int(opt.get("window") or 8) + 2)
            return self.store.group_history(gid, want)
        except Exception as exc:  # noqa: BLE001
            log.debug("读群聊流水失败：%s", exc)
            return []
    def _group_turn_known(self, event: MessageEvent, gid: int) -> bool:
        """她是不是真知道点这帮人不知道的（本地检索，不花 token）。"""
        text = str(event.text or "").strip()
        if len(text) < 6:
            return False
        try:
            bank = getattr(self.store, "bank", None)
            if bank is None:
                return False
            hits = bank.recall_hits(text, limit=3, reinforce=False)
            for hit in hits or []:
                score = float(hit.get("score") or 0)
                if score >= 0.35:
                    return True
        except Exception as exc:  # noqa: BLE001
            log.debug("查群聊话题记忆失败：%s", exc)
        return False
    def _group_turn_allow(self, event: MessageEvent, gid: int, now: datetime) -> bool:
        """这一步要不要开口。返回 True 时把提示段挂到 self._group_turn_pending。

        台阶 0 只记流水；台阶 1 附和一句；台阶 2 补一句有料；台阶 3 正常聊。
        """
        from .. import group_turn

        key = str(gid)
        opt = group_turn.settings(self.cfg)
        state = self.store.state
        # 上一句插了话、一直没人接：退一档，记她"被无视"了
        self._group_turn_housekeeping(gid, now, opt)
        info = group_turn.circle(
            self._group_turn_history(gid), event, int(self.store.state.get("self_id") or 0),
            options=opt, now=now,
        )
        att = self.attitudes.effective(event.user_id, self.persona, state)
        warmth = float(att.get("warmth", 0.55))
        battery = float((state.get("social_extra") or {}).get("battery", 0.7))
        mood = float((state.get("mood") or {}).get("valence", 0.5) or 0.5)
        known = self._group_turn_known(event, gid)
        decision = group_turn.decide(
            info, event, state=state, gid=gid, cfg=self.cfg,
            warmth=warmth, known_hit=known, battery=battery, mood=mood, now=now,
        )
        # 骂到她头上：该顶回去就顶回去，不受台阶限制
        sharp = float(att.get("sharpness", 0.5))
        if not decision.get("speak") and self._insult_score(event.text) and sharp >= 0.4:
            decision = {"step": 1, "speak": True, "why": "有人骂她，回一句",
                        "anchor": list(info.get("anchor") or [])}
        if not decision.get("speak"):
            self._record_group_chat(event)
            self._note_group_turn_why(gid, decision, now)
            log.info("群 %s：%s（%s）", gid, decision.get("why"),
                     group_turn.STEP_LABEL.get(int(decision.get("step") or 0), "旁听"))
            return False
        last = parse_iso((state.get("group_last_reply") or {}).get(key))
        cooldown = timedelta(minutes=max(0.0, float(self.cfg.get("bot.group_cooldown_minutes", 5))))
        # 正式聊（step 3）以前会无条件放行，结果同一群 25 秒里能连插 5 句，
        # 群友的感受就是“鱼话好多”。普通群聊现在一律受冷却约束；
        # @ / 被 @ 后的续聊走的是另一条分支，不会被这里挡。
        if last and (now - last) < cooldown:
            self._record_group_chat(event)
            log.info("群 %s：刚说过话，缓一缓再说", gid)
            return False
        self._group_turn_pending = {
            "gid": gid,
            "step": int(decision.get("step") or 1),
            "hint": group_turn.hint(info, decision),
            "anchor": list(decision.get("anchor") or [])[:4],
            "why": decision.get("why") or "",
            "signature": str(info.get("signature") or ""),
            "message_id": str(getattr(event, "message_id", "") or ""),
            "at": now.isoformat(timespec="seconds"),
        }
        # 生成/发送成功后再记“真的插过话”（见 _group_turn_commit）。
        # 以前在这里就先 note_spoke：模型随后判断“这轮不接”，
        # 群里却已经进入 20 分钟冷却，表现就是“她越来越不说话”。
        self._group_turn_candidate = dict(self._group_turn_pending)
        log.info("群 %s：插一句（%s）——%s", gid,
                 group_turn.STEP_LABEL.get(int(decision.get("step") or 0), "搭腔"),
                 decision.get("why"))
        return True

    def _group_turn_commit(self, gid: int, pending: dict) -> None:
        """她真正发出这句后，才把台阶/额度记账。"""
        if not pending:
            return
        try:
            from .. import group_turn

            decision = {
                "step": int(pending.get("step") or 1),
                "why": str(pending.get("why") or ""),
                "anchor": list(pending.get("anchor") or [])[:4],
            }
            info = {
                "signature": str(pending.get("signature") or ""),
                "anchor": list(pending.get("anchor") or [])[:4],
            }
            state = self.store.state
            group_turn.note_spoke(
                state, gid, decision, info, datetime.now()
            )
            state.setdefault("group_last_reply", {})[str(gid)] = datetime.now().isoformat(
                timespec="seconds"
            )
            self._save_state()
            log.debug("群 %s：插话已发出，台阶记账完成", gid)
        except Exception as exc:  # noqa: BLE001
            log.debug("群聊台阶记账失败：%s", exc)
    def _note_group_turn_why(self, gid: int, decision: dict, now: datetime) -> None:
        """把"为什么没接"记进 state，控制台能看最近 20 次。"""
        try:
            rows = list(self.store.state.get("group_turn_why") or [])
            rows.append({
                "at": now.isoformat(timespec="seconds"),
                "gid": gid,
                "step": int(decision.get("step") or 0),
                "why": str(decision.get("why") or "")[:60],
            })
            self.store.state["group_turn_why"] = rows[-20:]
        except Exception as exc:  # noqa: BLE001
            log.debug("记群聊台阶原因失败：%s", exc)
    def _group_turn_housekeeping(self, gid: int, now: datetime, opt: dict) -> None:
        """插过话但一直没人接 → 退一档、进冷却（她会自己变乖）。"""
        try:
            from .. import group_turn

            slot = group_turn.slot_of(self.store.state, gid)
            spoke = parse_iso(slot.get("spoke_at"))
            taken = parse_iso(slot.get("taken_at"))
            if not spoke:
                return
            if taken and taken >= spoke:
                return
            if (now - spoke) < timedelta(minutes=8):
                return
            step = group_turn.note_ignored(self.store.state, gid, now, self.cfg)
            slot = group_turn.slot_of(self.store.state, gid)
            slot["spoke_at"] = ""
            self._save_state()
            self.self_model.note_action("insert_ignored", "插了一句没人接，退回去听着", now)
            log.info("群 %s：插的话没人接，退回台阶 %s", gid, step)
        except Exception as exc:  # noqa: BLE001
            log.debug("群聊台阶收尾失败：%s", exc)
    def _group_turn_taken(self, gid: int, now: datetime) -> None:
        """有人回她/@她 → 台阶 +1。"""
        try:
            from .. import group_turn

            step = group_turn.note_taken(self.store.state, gid, now)
            self._save_state()
            log.info("群 %s：有人接话了，台阶升到 %s", gid, step)
        except Exception as exc:  # noqa: BLE001
            log.debug("群聊台阶升级失败：%s", exc)
    def _handle_message_now(self, event: MessageEvent) -> None:
        self_id = int(self.store.state.get("self_id") or 0)
        # 每条新消息先清掉上一轮的群聊插入候选，避免上一轮模型判断不接、
        # 下一轮却把旧的“插一句”错记成已经发出去。
        self._group_turn_pending = None
        self._group_turn_candidate = None
        if self_id and event.user_id == self_id:
            return
        if self._is_manual_blocked(event.user_id) and not self._is_owner(event.user_id):
            return
        if (
            self._is_owner(event.user_id)
            and str(event.text or "").strip()
            and not str(event.text or "").strip().startswith(("/", "／"))
            and self.OWNER_QUIET.search(str(event.text or ""))
        ):
            # 2026-11-23：小夏 说“鱼话好多”后，鱼不能只回一句“知道了”，
            # 然后继续定时刷。把她的主动消息静默 6 小时；她仍可正常 @/私聊。
            until = datetime.now() + timedelta(hours=6)
            self.store.state.setdefault("owner_proactive_mute", {})[
                str(int(event.user_id))] = until.isoformat(timespec="seconds")
            self._save_state()
            log.info("主人说嫌主动消息多，静默到 %s：%s", until.isoformat(timespec="minutes"),
                     str(event.text)[:40])
        if self._sleep_active():
            self.catch_up.record(event, "sleep")
        if self._sleep_nag(event):
            return
        explicit_owner_command = (
            self._is_owner(event.user_id)
            and event.is_private
            and str(event.text or "").strip().startswith(("/", "／"))
        )
        if self._sleep_active() and not explicit_owner_command and not event.is_group:
            return
        # 日程：睡觉时段对陌生人不回，对主人还是回但慢
        activity = self._current_activity()
        if activity.get("skip") and not self._is_owner(event.user_id):
            self.catch_up.record(event, "activity")
            log.info("日程：%s 时段，忽略陌生人消息", activity.get("activity"))
            return
        # 不搞"已读不回"式的长时间延迟；正常人忙也会先回一句，而不是把消息吞掉。
        if event.is_private:
            owner = self._is_owner(event.user_id)
            if not owner:
                if self._is_blocked_bot(event.user_id):
                    return
                bot_reason = self._looks_like_bot(event)
                if bot_reason:
                    self._block_bot(event, bot_reason)
                    log.info("忽略私聊机器人 %s：%s", event.user_id, bot_reason)
                    return
            if owner:
                self.psychology.owner_replied()
            if not owner:
                if not (self.cfg.get("bot.friend_chat", {}) or {}).get("enabled", True):
                    log.info("好友聊天总开关关闭，忽略：%s", event.user_id)
                    return
                if not self.friend_plans.chat_enabled(event.user_id):
                    log.info("这个好友的聊天开关关闭：%s", event.user_id)
                    return
            if not owner and not self.cfg.get("bot.allow_other_private", False):
                if not self._proxy_allowed(event.user_id):
                    log.info("忽略非主人的私聊：%s", event.user_id)
                    return
            if not owner:
                log.info("收到其他私聊：%s", event.user_id)
                if not self._other_chat_allowed(event):
                    return
            self._note_insult(event)
            self._note_positive(event)
            self._note_negative(event)
            self._note_jealous(event)
            self._touch_human(event, datetime.now())
            self._hear_memory(event)
            if not owner:
                # 他回话了：她上一次主动找他的话就不再算"没回"，也不用再憋着
                try:
                    self.friend_initiative.note_replied(event.user_id)
                except Exception as exc:  # noqa: BLE001
                    log.debug("标记好友已回失败：%s", exc)
        else:
            gid = event.group_id or 0
            blocked = {int(g) for g in (self.cfg.get("bot.group_blocklist") or [])}
            if gid in blocked:
                return
            if not self.cfg.get("bot.group_reply_all", True):
                allowed = {int(g) for g in (self.cfg.get("bot.group_whitelist") or [])}
                if gid not in allowed:
                    return
            if self._is_blocked_bot(event.user_id):
                return
            bot_reason = self._looks_like_bot(event)
            if bot_reason:
                self._block_bot(event, bot_reason)
                return
            self._note_insult(event)
            self._touch_human(event, datetime.now())
            self_id = event.self_id or int(self.cfg.get("onebot.self_id", 0) or 0)
            names = [str(n) for n in (self.cfg.get("bot.group_mention_names") or []) if n]
            name_hit = any(name in event.text for name in names)
            mentioned = (bool(self_id) and f"@{self_id}" in event.text) or name_hit
            now = datetime.now()
            key = str(gid)
            rage = self._rage_group(gid, now)
            rage_settings = self.cfg.get("bot.rage", {}) or {}
            rage_trigger = str(rage_settings.get("trigger") or "开启狂暴模式")
            if self._is_owner(event.user_id) and mentioned and "停止狂暴模式" in event.text:
                (self.store.state.get("rage_groups") or {}).pop(str(gid), None)
                self._save_state()
                self._send(event, "行，收了")
                return
            if self._is_owner(event.user_id) and mentioned and rage_settings.get("enabled", True) and rage_trigger in event.text:
                self._activate_rage(gid, now)
                self._send(event, "妈的，狂暴模式开了。你说喷谁我喷谁，其他人少来沾边。")
                return
            rage_limit = int(rage_settings.get("max_replies", 0))
            rage_force = bool(
                rage and (rage_limit <= 0 or int(rage.get("count", 0)) < rage_limit)
            )
            bot_ids = list((self.store.state.get("group_bot_msgs") or {}).get(key) or [])
            reply_to_bot = bool(event.reply_id and event.reply_id in bot_ids)
            engaged_until = parse_iso((self.store.state.get("group_engaged") or {}).get(key))
            engaged_user = int((self.store.state.get("group_engaged_user") or {}).get(key) or 0)
            engaged_ids = list(
                (self.store.state.get("group_engaged_msg_ids") or {}).get(key) or []
            )
            engaged = bool(engaged_until and now < engaged_until)
            addressed = mentioned or reply_to_bot
            # 2026-11-06 修（阿明："不能接群友的话"）：以前"同一个人连聊 N 轮"和
            # "本小时说满 8 句"这两道闸连**被点名**也拦——群友 @ 她、或者直接回她
            # 那条消息，她照样不理。点名是明确找她，必须优先：这两道闸只挡她自己凑话。
            if not rage_force and not addressed and not self._group_pair_allowed(event):
                log.debug("群 %s 与 %s 连续对话达到上限，先不接", event.group_id, event.user_id)
                return
            engaged_reply = False
            if engaged and not addressed:
                if event.user_id == engaged_user:
                    # 刚被 @ 过的人接着说话，只保证她有权判断这一轮；
                    # 不再强制她开口，接不接仍由她自己看语境决定。
                    engaged_reply = True
                elif event.reply_id and event.reply_id in engaged_ids:
                    engaged_reply = True

            event.mentioned = mentioned or reply_to_bot or engaged_reply
            # 2026-11-06 修（阿明：「我 @ 别人讲话，她也插一句，以为我在跟她聊天」）：
            # 这句话是冲着群里**别人**说的，不是叫她。以前"在跟别人说话"那道闸只挡群友
            # （`brain_reply.py` 里写着 `and not is_owner`），主人 @ 别人她照样抢答。
            to_others, other_name = self._group_talked_to_other(event, gid, self_id, mentioned)
            order_hit = bool(self.GROUP_ORDER.search(event.text or ""))
            if to_others:
                event.mentioned = False
                engaged_reply = False
                if self._is_owner(event.user_id) and order_hit:
                    # 主人下的直接指令（"去喷他"）：@ 的是别人也照样执行
                    event.mentioned = True
                    addressed = True
                else:
                    if self._is_owner(event.user_id):
                        # 他人在、醒着（只是在跟别人说话）——别让"他是不是睡了"的判断失真
                        self.store.state["last_user_at"] = datetime.now().isoformat(
                            timespec="seconds")
                        self.store.state["unanswered_proactive"] = 0
                        self._save_state()
                    log.info(
                        "群 %s：他在跟 %s 说话，不是叫她，这轮不接", gid, other_name
                    )
            if (
                not self._is_owner(event.user_id)
                and not rage_force
                and not addressed
                and not engaged_reply
                and not self._group_rate_allowed(gid, now, relaxed=addressed)
            ):
                log.info("群 %s 达到小时/每日发言上限，先不说", gid)
                return
            if rage_force:
                addressed = True
                if not self._is_owner(event.user_id):
                    self.attitudes.add_anger(event.user_id, 80, event.nickname)
            if addressed or engaged_reply or rage_force:
                # 不再在入口用随机数替她拒 @：别人 @ 她、主人 @ 后继续说话，
                # 都只表示“这轮是在找她”，接不接交给下面的群判断/模型自己看语境。
                minutes = float(self.cfg.get("bot.group_engaged_minutes", 5))
                state = self.store.state.setdefault("group_engaged", {})
                state[key] = (now + timedelta(minutes=minutes)).isoformat(timespec="seconds")
                if addressed:
                    self.store.state.setdefault("group_engaged_user", {})[key] = event.user_id
                    self.store.state.setdefault("group_engaged_msg_ids", {})[key] = []
                    self._group_turn_taken(gid, now)
                self._save_state()
            else:
                # 2026-11-06（阿明：「群里有人聊天的时候也会硬插」）：
                # 以前是**对每一条群消息独立掷一次骰子**，她既不知道这句是说给谁的，
                # 也不知道那两个人正在聊。现在改成台阶制：先旁听，等他们停手才搭一句，
                # 有人接才往上走一档，没人接就退回来。逻辑全在 group_turn.py 里。
                away = self.store.state.get("away_mode") or {}
                if away.get("active") and now < parse_iso(away.get("until")):
                    return
                if (
                    self._sleep_active(now)
                    and not self._is_owner(event.user_id)
                    and random.random() > 0.05
                ):
                    # 睡着时普通群友只留 5% 概率；主人（含第二个主人）的话
                    # 仍放行到群判断层，由她自己看语境决定接不接。
                    return
                if not self._group_turn_allow(event, gid, now):
                    return
            if rage_force:
                self._note_rage_reply(gid)
            event.text = event.text.replace(f"@{self_id}", "").strip()
            if not event.text:
                event.text = "（在群里 @ 了你，没说话）"

        if event.voice:
            if not self.cfg.get("bot.voice.enabled", False):
                event.text = "（发了条语音，语音功能没开，打字吧）"
            else:
                transcript = self._transcribe_voice(event)
                if transcript:
                    event.text = f"（语音）{transcript}"
                else:
                    event.text = "（发了条语音，我没听清）"

        if not self.store.is_new_message(event.message_id):
            return

        # v5：群聊旁听也要进生活流。以前只有叫到她、真的走 _reply 的群消息才被记录，
        # 工作区 percept=0，她根本不知道群里发生过什么。这里记录所有群消息，
        # 打上 ambient；如果后面真的回她，_reply 里的 record_message 会被 _life_logged 跳过。
        if event.is_group and event.group_id:
            try:
                life = getattr(self, "life", None)
                if life is not None:
                    life.record_message("in", event, ambient=True)
            except Exception as exc:  # noqa: BLE001
                log.debug("记录群聊旁听事件失败：%s", exc)

        if event.is_group and event.group_id:
            self.store.append_group(
                event.group_id,
                "user",
                event.text,
                name=event.nickname,
                user_id=event.user_id,
                message_id=event.message_id,
                reply_id=event.reply_id,
                at_targets=group_context._at_targets(event),
            )
            key = str(event.group_id)
            engaged_user = int(
                (self.store.state.get("group_engaged_user") or {}).get(key) or 0
            )
            if event.user_id == engaged_user and event.message_id:
                ids = list(
                    (self.store.state.get("group_engaged_msg_ids") or {}).get(key) or []
                )
                ids.append(str(event.message_id))
                self.store.state.setdefault("group_engaged_msg_ids", {})[key] = ids[-20:]
                self._save_state()

        is_owner = self._is_owner(event.user_id)
        self.store.people.observe(
            event.user_id,
            event.nickname,
            event.group_id,
            event.text,
            is_owner=is_owner,
        )
        # 共享人物图：零成本建点连边（纯 SQL），让她第一句话就认识这个人
        self.social_observe(event, is_owner=is_owner)
        if is_owner:
            self.store.state["last_user_at"] = datetime.now().isoformat(timespec="seconds")
            self.store.state["unanswered_proactive"] = 0
            # 他回话了：把她上次主动开口记成"被回了"——哪类由头好用，靠这个学
            try:
                from .. import continuity, talk_material, turn_frame

                owner_offer = continuity.active_offer(self.store, event.user_id)
                owner_frame = turn_frame.resolve(
                    event.text,
                    self.store.history(int(event.user_id or 0), 10),
                    owner_offer,
                    is_owner=True,
                )
                keep_pending = bool(
                    is_owner
                    and owner_frame.get("mode") in ("answer_offer", "self_continue")
                )
                talk_material.note_owner_reply(
                    self.store.state, datetime.now(), cfg=self.cfg, keep=keep_pending
                )
                # 对方没有接这个话头（是在说别的事），旧 offer 立即作废；
                # 不能等下一轮“你说”再把它翻出来。接话轮则留着，回复后消费。
                if is_owner and not keep_pending:
                    continuity.clear_offer(
                        self.store, int(event.user_id or 0),
                        reason="owner changed topic",
                    )
            except Exception as exc:  # noqa: BLE001
                log.debug("记主动消息的回应失败：%s", exc)
            # 第一次说话的时间（相处天数用它算；以前没人写，relationship_depth 里那半截恒为 0）
            self.store.state.setdefault(
                "first_user_at", datetime.now().isoformat(timespec="seconds"))
            # 主人来了→社交需求和无聊感下降
            drives = self.store.state.setdefault("drives", {})
            drives["social_need"] = 0.0
            drives["boredom"] = 0.0
            self.store.state["drives"] = drives
            self._save_state()

        if event.images and not event.sticker:
            self._describe_event_image(event)
        if getattr(event, "videos", None):
            self._describe_event_video(event)
        if event.files:
            self._describe_event_file(event)
            event.text = event.text.replace("[文件]", "").strip() or "（他发来一个文件）"
        self._remember_comfort_material(event)

        with self._user_lock(event.user_id):
            if is_owner and event.is_private and not event.text.startswith(("/", "／")):
                # 这两条会改变她的行为（停止外发 / 话题冷却）。
                # 词表只用来判断"要不要花一次便宜的分类调用"，真正拍板的是模型：
                # 他说"我在忙"是陈述、但意思是"别打扰"，所以看 quiet 而不是看关键词。
                if self.STOP_HINT.search(event.text) or self.COOL_HINT.search(event.text):
                    verdict = self.intent_gate.classify(event.text)
                    if self.STOP_HINT.search(event.text) and (
                        verdict.get("is_command") or verdict.get("quiet")
                    ):
                        return self._stop_outreach(event, event.text)
                    if verdict.get("quiet"):
                        for kw in (self.cfg.get("bot.cool_topics") or []):
                            self._cool_topic(kw, 12)
                    else:
                        log.info("他提到'别烦/换话题'，但模型判断不是这个意思（%s/%.2f），不降频：%s",
                                 verdict.get("speech_act"), float(verdict.get("confidence") or 0),
                                 event.text[:24])
                if is_pc_quick_word(event.text):
                    pc_intent = getattr(self, "pc_intent_reply", None)
                    if callable(pc_intent):
                        try:
                            pc_reply = pc_intent(event.text)
                        except Exception as exc:  # noqa: BLE001
                            safe_errors.handle("handlers/chat.pc_quick", exc, level="silent")
                            pc_reply = None
                        if pc_reply:
                            self._send(event, pc_reply, record=True, channel="pc")
                            return
                # “你看下我屏幕/屏幕上是什么”直接接成真实观察，不让模型猜。
                screen_intent = getattr(self, "pc_screen_intent", None)
                if callable(screen_intent):
                    try:
                        screen_reply = screen_intent(event.text, event)
                    except Exception as exc:  # noqa: BLE001
                        safe_errors.handle("handlers/chat.pc_screen", exc, level="silent")
                        screen_reply = None
                    if screen_reply:
                        self._send(event, screen_reply, record=True, channel="pc")
                        return
                # 鼠标/键盘也走同一条权限+审计链路；只认带坐标/明确动作的主人私聊。
                control_intent = getattr(self, "pc_control_intent", None)
                if callable(control_intent):
                    try:
                        control_reply = control_intent(event.text, event)
                    except Exception as exc:  # noqa: BLE001
                        safe_errors.handle("handlers/chat.pc_control", exc, level="silent")
                        control_reply = None
                    if control_reply:
                        self._send(event, control_reply, record=True, channel="pc")
                        return
                pending = self.store.state.get("pending_action")
                if pending and re.fullmatch(r"\d{5,12}", event.text.strip()):
                    qq, name_or_error = self._resolve_friend(event.text.strip())
                    if qq:
                        target = {
                            "qq": qq,
                            "name": name_or_error or str(qq),
                            "brief": str(pending.get("instruction") or ""),
                        }
                        message = str(pending.get("message") or "").strip()
                        if not message:
                            message = self._generate_opening(
                                target["name"], str(pending.get("instruction") or "")
                            )
                        self.store.state.pop("pending_action", None)
                        self._set_active_target(qq, target["name"], target["brief"])
                        self._send_active_message(event, target, message)
                        return
                if self._active_target() and (
                    re.fullmatch(r"\d{5,12}", event.text.strip()) or self._is_send_now(event.text)
                ):
                    if self._handle_active_target(event):
                        return
                if self._maybe_instruction(event):
                    return
                if self._maybe_skill(event):
                    return
                if self._handle_active_target(event):
                    return
            if is_owner and event.is_private and event.text.startswith(("/", "／")):
                raw_cmd = event.text.lstrip("/／").strip()
                if raw_cmd.startswith("状态") and raw_cmd[2:].strip():
                    from .. import qq_status
                    status_reply = qq_status.handle_command(self.onebot, raw_cmd[2:].strip())
                    if status_reply:
                        self._send(event, status_reply, record=True)
                    return
                reply = self._handle_command(event.text, event)
                if reply:
                    self._send(event, reply, record=True,
                               channel="pc" if is_pc_command(event.text) else "chat")
                    return
                # 没有这个命令：别装死，交给她正常回一句（"这个我没了""没这功能"都行）
                log.info("不认识的命令，交给她正常回话：%s", event.text[:24])
                self._reply(event)
                return
            # 有表情包就去认（以前要求"文字必须为空"才认，所以"哈哈[表情]"这种就漏了）
            if event.sticker:
                self._describe_sticker(event)
                self._reply(event)
                return
            if is_owner and event.is_private:
                from .. import qq_status
                natural_reply = qq_status.handle_natural(self.onebot, event.text)
                if natural_reply:
                    self._send(event, natural_reply, record=True)
                    return
            if self._maybe_recall(event):
                return
            if self._maybe_draw(event):
                return
            self._reply(event)
