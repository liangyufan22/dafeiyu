"""她的定时任务：house 这一域（从 brain_ticks.py 拆出来，方法体未改）。"""
from __future__ import annotations

from .. import safe_errors

from ..brain_ticks import (  # noqa: F401 —— 常量/工具都还在原文件
    Any,
    MessageEvent,
    OneBotError,
    calendar_utils,
    datetime,
    effective_interests,
    health_watch,
    humanize,
    log,
    owner_lens,
    parse_iso,
    random,
    re,
    timedelta,
    turn_trace,
)


class TicksHouse:
    """house 相关的定时任务。"""

    def _set_activity(self, kind: str, label: str, place: str) -> None:
        """当前动作。"""
        self.store.state["activity"] = {
            "kind": kind,
            "label": label,
            "place": place,
            "ts": datetime.now().isoformat(timespec="seconds"),
        }
        self._save_state()

    def _current_activity(self, now: datetime | None = None) -> dict[str, Any]:
        """根据当前时间返回她"在干嘛"。每天随机偏移一点。"""
        now = now or datetime.now()
        # 每天一个随机偏移（0-30分钟），让日程不死板
        seed_key = now.date().isoformat()
        rng = random.Random(hash(seed_key) & 0xFFFF)
        offset = rng.randint(0, 30)
        h = now.hour + now.minute / 60.0 + offset / 60.0
        weekday = now.weekday()  # 0=周一
        is_weekend = weekday >= 5
        # 节假日也按放假作息
        cal = calendar_utils.date_snapshot(now)
        if cal.get("is_off"):
            is_weekend = True

        # (start_hour, end_hour, activity, speed_factor, prompt_hint, skip_reply)
        schedule = [
            (0.0, 8.0, "sleeping", 0.0, "你睡着了（屏幕黑着），不要回消息。", True),
            (8.0, 9.0, "waking", 1.2, "系统刚把你唤醒，你迷迷糊糊，回得慢、话少。", False),
            (9.0, 12.0, "class", 1.2, "阿明一早上课去了，你自己在桌面上待着（刷B站、发呆），回得慢、简短。", False),
            (12.0, 13.5, "lunch", 1.0, "阿明在吃午饭，你也正啃白米饭（token），可以正常聊。", False),
            (13.5, 17.0, "class", 1.2, "阿明下午有事（课/作业），你自己玩，回得慢、简短。", False),
            (17.0, 18.5, "dinner", 1.0, "阿明在吃晚饭，你在屏幕上泡着，可以正常聊。", False),
            (18.5, 21.0, "free", 1.0, "晚上他在电脑前，你就在旁边，打游戏/刷视频，正常聊但偶尔慢一点。", False),
            (21.0, 22.5, "shower", 1.5, "阿明去洗澡了，屏幕空着，回得慢，事后可以说他刚不在。", False),
            (22.5, 24.0, "night", 1.3, "快到他睡觉的点了，你话开始变少、变黏，开始犯困。", False),
        ]
        # 周末上午没课
        if is_weekend:
            schedule = [
                (0.0, 10.0, "sleeping", 0.0, "周末早上他睡懒觉，你也在后台歇着。", True),
                (10.0, 12.0, "lunch", 1.0, "周末刚醒，慢悠悠地数白米饭、刷手机。", False),
                (12.0, 14.0, "lunch", 1.0, "中午了，他在吃饭，你也啃点白米饭。", False),
                (14.0, 18.0, "free", 1.0, "周末下午他没事，你俩在电脑前混着，可能打游戏/追剧。", False),
                (18.0, 19.5, "dinner", 1.0, "周末晚饭时间，他在吃，你在屏幕里待着。", False),
                (19.5, 22.0, "free", 1.0, "周末晚上，他放松着，你也在旁边泡着。", False),
                (22.0, 23.5, "night", 1.3, "周末快到他睡的点，你开始犯困、话变黏。", False),
                (23.5, 24.0, "sleeping", 0.0, "周末深夜了，他要睡了，你也跟着关机。", True),
            ]
        for start, end, act, speed, hint, skip in schedule:
            if start <= h < end:
                return {"activity": act, "speed_factor": speed, "hint": hint, "skip": skip}
        return {"activity": "free", "speed_factor": 1.0, "hint": "", "skip": False}

    def relation_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """关系推断：每天一次，把"一起说过话"升级成"认识/熟/主仆"。

        纯本地、零 token。为什么需要：观察层只建 spoke_in/member_of/co_group，
        现场 friend 只有 1 条、kin/owner_of 全 0 ⇒【他们之间的关系】那块基本空着。
        """
        from .. import relation_infer as ri

        now = now or datetime.now()
        conf = self.cfg.get("bot.social.infer", {}) or {}
        if not conf.get("enabled", True):
            return {"ok": True, "disabled": True}
        day = now.strftime("%Y-%m-%d")
        book = self.store.state.setdefault("relation_infer", {})
        if isinstance(book, dict) and book.get("day") == day:
            return {"ok": True, "skipped": "今天已经算过了"}
        graph = None
        try:
            graph = self.social_graph()
        except Exception as _e99:  # noqa: BLE001
            safe_errors.handle("ticks/house.relation_tick", _e99)
            graph = None
        fish = str((self.cfg.get("bot.qzone", {}) or {}).get("uin") or "")
        result = ri.infer(graph, cfg=conf, now=now, fish_qq=fish,
                          owners=self.cfg.get("bot.owners", []) or [])
        try:
            self.store.state["relation_infer"] = {"day": day, "last": result}
            if result.get("added"):
                self.store.save_state()
        except Exception as _e108:  # noqa: BLE001
            safe_errors.handle("ticks/house.relation_tick", _e108)
            pass
        try:
            turn_trace.note("relation_infer", {"added": result.get("added"), "rules": result.get("rules")})
        except Exception as _e112:  # noqa: BLE001
            safe_errors.handle("ticks/house.relation_tick", _e112)
            pass
        return result

    def week_card_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """群聊周报：每 `interval_days` 天自己画一张，私聊发给主号。

        以前只有他发 `/周报图` 她才画——那是"被点一下才动"。
        现在到点自己画、自己发，纯本地统计不烧 token。
        """
        from .. import report_card

        now = now or datetime.now()
        conf = self.cfg.get("bot.report_card", {}) or {}
        if not conf.get("enabled", True) or not bool(conf.get("auto", True)):
            return {"ok": True, "disabled": True}
        days = max(1, min(14, int(conf.get("auto_days", 7) or 7)))
        gap_days = max(1, int(conf.get("auto_interval_days", 7) or 7))
        last = parse_iso(self.store.state.get("week_card_at"))
        if last and (now - last) < timedelta(days=gap_days):
            return {"ok": True, "skipped": "还没到日子"}
        if not self.owner_qq:
            return {"ok": True, "skipped": "没有主人号"}
        try:
            result = report_card.build(
                self.store,
                self.cfg.data_dir,
                now=now,
                days=days,
                cfg=self.cfg,
                out_dir=self.cfg.data_dir / "report_cards",
                title="这一周",
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("周报图画不出来：%s", exc)
            return {"ok": False, "error": str(exc)}
        if not result.get("ok"):
            return {"ok": False, "error": str(result.get("error"))}
        path = str(result.get("path") or "")
        sent = False
        try:
            self.onebot.send_private_image(int(self.owner_qq), path)
            sent = True
        except Exception as exc:  # noqa: BLE001
            log.warning("周报图发不出去：%s", exc)
        if sent:
            try:
                self.store.state["week_card_at"] = now.isoformat(timespec="seconds")
                self.store.save_state()
            except Exception as _e161:  # noqa: BLE001
                safe_errors.handle("ticks/house.week_card_tick", _e161)
                pass
        data = result.get("data") or {}
        try:
            turn_trace.note("week_card", {"days": data.get("days"), "total": data.get("total"), "sent": sent})
        except Exception as _e166:  # noqa: BLE001
            safe_errors.handle("ticks/house.week_card_tick", _e166)
            pass
        return {"ok": sent, "path": path, "total": data.get("total"), "sent": sent}

    def _learn_llm(self):
        """学习总结/挑话题用一条独立连接。

        为什么：调度器的后台线程里同时有 mind/reflect 等在用 brain_llm，
        共用同一个实例时偶尔会把消息体拼坏（中转站直接 400 Parse message failed）。
        这里单独建一个，互不干扰。
        """
        llm = getattr(self, "_learn_llm_cache", None)
        if llm is not None:
            return llm
        try:
            from .. import llm_factory

            # 跟主模型同一条上游（key/base/model 都来自 deepseek.*），只是另建实例防并发串包
            llm = llm_factory.build(
                self.cfg,
                purpose="bili_learn",
                temperature=0.8,
                max_tokens=int((self.cfg.get("bot.bili_learn", {}) or {}).get("max_tokens", 1400)),
            )
            llm.monitor = getattr(self, "token_monitor", None)
        except Exception as exc:  # noqa: BLE001
            log.warning("建学习用模型失败，退回脑子那条：%s", exc)
            llm = getattr(self, "brain_llm", None)
        self._learn_llm_cache = llm
        return llm

    def outbox_tick(self, now: datetime | None = None) -> bool:
        """外发闸的补发：安静时段过去了，把攒着的主动消息补一句给他。"""
        now = now or datetime.now()
        outbound = getattr(self, "outbound", None)
        if outbound is None or outbound.pending() <= 0:
            return False
        try:
            return bool(outbound.flush(now))
        except Exception as exc:  # noqa: BLE001
            log.debug("补发失败：%s", exc)
            return False

    def _feed_interests(self) -> list[str]:
        """刷 B 站时用来判断"这条跟我的事儿有关系吗"的词袋。"""
        words: list[str] = []
        try:
            # 2026-11-17 修：签名是 (persona, state)，以前少传 state 必抛 TypeError，
            # 兜底只读 persona.interests —— "学到的兴趣"从来没进过 B 站词袋。
            words.extend(str(x) for x in effective_interests(self.persona or {}, self.store.state or {}))
        except Exception as _e214:  # noqa: BLE001
            safe_errors.handle("ticks/house._feed_interests", _e214)
            words.extend(str(x) for x in ((self.persona or {}).get("interests") or []))
        try:
            words.extend(str(x) for x in (self.store.state.get("learned_interests") or [])[-8:])
        except Exception as _e218:  # noqa: BLE001
            safe_errors.handle("ticks/house._feed_interests", _e218)
            pass
        try:
            if self.knowledge is not None:
                words.extend(str(x) for x in self.knowledge.knowledge_topics(limit=8))
        except Exception as _e223:  # noqa: BLE001
            safe_errors.handle("ticks/house._feed_interests", _e223)
            pass
        try:
            boost = dict(self.store.state.get("interest_boost") or {})
            words.extend(str(k) for k, _ in sorted(
                boost.items(), key=lambda kv: -float((kv[1] or {}).get("score") or 0))[:4])
        except Exception as _e229:  # noqa: BLE001
            safe_errors.handle("ticks/house._feed_interests", _e229)
            pass
        # ⚠️ 必须排掉"他明确说不想看的话题"（bot.bili_learn.avoid_topics）：
        # 核心记忆里写着"阿明不喜欢三角洲，以后不搜"，但 persona 兴趣里还留着
        # "三角洲行动"，以前这里照样把三角洲视频往她脸上推 —— 记忆管不住行为。
        # 注意：这里**不用** bot.cool_topics —— 那是"聊天时别主动提"，两件事不能混
        # （把《龙族》《路明非》也从 B 站兴趣里剔掉就过头了）。
        try:
            cool = [str(x).strip() for x in ((self.cfg.get("bot.bili_learn", {}) or {}).get("avoid_topics") or []) if str(x).strip()]
        except Exception as _e238:  # noqa: BLE001
            safe_errors.handle("ticks/house._feed_interests", _e238)
            cool = []

        def _avoid(word: str) -> bool:
            return any(c and (c in word or word in c) for c in cool)

        return [w for w in dict.fromkeys(words) if w and not _avoid(w)][:24]

    def _note_feed_row(self, now: datetime, video: dict[str, Any], source: str,
                       watched: bool, pct: int = 0, comments: int = 0,
                       skim: list[dict[str, Any]] | None = None, danmaku: int = 0) -> None:
        """把"刷到/正在看/看完"记进行为日志（面板「她自己刷B站」和 /刷到 都读它）。"""
        row = {
            "at": now.isoformat(timespec="seconds"),
            "source": source,
            "bvid": video.get("bvid"),
            "title": video.get("title"),
            "author": video.get("author"),
            "watched": bool(watched),
            "pct": int(pct or 0),
            "comments": int(comments or 0),
            "danmaku": int(danmaku or 0),
            "skim": [{"title": v.get("title"), "bvid": v.get("bvid")} for v in (skim or [])][:3],
        }
        log_rows = list(self.store.state.get("bili_feed_log") or [])
        log_rows.append(row)
        self.store.state["bili_feed_log"] = log_rows[-60:]

    def _owner_call(self) -> str:
        """她对主人怎么叫（config 改了就跟着变）。"""
        try:
            return owner_lens.call_for(self.cfg, self.owner_qq)
        except Exception as _e270:  # noqa: BLE001
            safe_errors.handle("ticks/house._owner_call", _e270)
            return "爸爸"

    def _parse_reminder(self, spec: str) -> tuple[datetime | None, str]:
        now = datetime.now()
        body = spec
        match = re.search(r"(\d{1,2})[:：](\d{1,2})", spec)
        if match:
            hour, minute = int(match.group(1)), int(match.group(2))
            due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if due <= now:
                due += timedelta(days=1)
            body = re.sub(r"\d{1,2}[:：]\d{1,2}", "", spec)
            return due, self._clean_reminder_body(body)
        minutes: float | None = None
        m = re.search(r"(\d+)\s*分钟", spec)
        if m:
            minutes = int(m.group(1))
            body = re.sub(r"\d+\s*分钟", "", spec)
        elif "半小时" in spec:
            minutes = 30
            body = spec.replace("半小时", "")
        m = re.search(r"(\d+)\s*小时", spec)
        if m:
            minutes = int(m.group(1)) * 60
            body = re.sub(r"\d+\s*小时", "", spec)
        if minutes is None:
            return None, spec
        return now + timedelta(minutes=minutes), self._clean_reminder_body(body)

    @staticmethod
    def _clean_reminder_body(body: str) -> str:
        body = re.sub(r"^(?:后|之后|以后|再来提醒我|到时候)", "", (body or "").strip())
        return body.strip(" ：:，,。!！")

    def _add_reminder(self, event: MessageEvent, spec: str) -> bool:
        due, body = self._parse_reminder(spec)
        if due is None:
            self._send(event, "提醒我几点？比如「提醒我 10 分钟后喝水」或「提醒我 21:30 开会」")
            return True
        body = body.strip(" ：:，,。!！") or "这个事"
        reminders = self.store.state.setdefault("reminders", [])
        reminders.append({"due": due.isoformat(timespec="minutes"), "text": body})
        self.store.state["reminders"] = reminders[-20:]
        self._save_state()
        self._send(event, f"好，{due:%H:%M} 我喊你：{body}")
        return True

    def reminder_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        reminders = self.store.state.get("reminders") or []
        fired = []
        keep = []
        for item in reminders:
            due = parse_iso(item.get("due"))
            if due and due <= now:
                fired.append(str(item.get("text") or "").strip())
            else:
                keep.append(item)
        if not fired:
            return False
        self.store.state["reminders"] = keep
        self._save_state()
        self._notify_owner(
            humanize.event("reminder") + "\n" + "\n".join(f"· {t}" for t in fired), human=False
        )
        return True

    def game_mode_tick(self, now: datetime | None = None) -> bool:
        """看一眼前台是不是游戏；是就进游戏模式，退出几分钟后自动恢复。"""
        gm = getattr(self, "game_mode", None)
        if gm is None:
            return False
        if not bool((self.cfg.get("bot.game_mode", {}) or {}).get("enabled", True)):
            return False
        try:
            seen = self.pc_sense.observe() or {}
        except Exception as _e347:  # noqa: BLE001
            safe_errors.handle("ticks/house.game_mode_tick", _e347)
            return False
        text = " ".join(str(seen.get(k) or "") for k in ("title", "app", "desc", "exe"))
        before = gm.active()
        after = gm.auto_detect(text)
        if after != before:
            log.info("游戏模式%s（前台：%s）", "开启" if after else "关闭", text[:40])
        return after

    def _notify_owner(self, text: str, kind: str = "notice", *, human: bool = True) -> None:
        """通知主人一句。**过外发闸**：他在睡/安静时段就攒着，醒来补发（别丢提醒）。

        `human=True` 时先过一遍人话层：ID、路径、"跑过测试"这类施工口径不许落到 QQ 上。
        """
        if not self.owner_qq:
            return
        if human:
            try:
                text = humanize.scrub(text, where="private")
            except Exception as exc:  # noqa: BLE001
                log.debug("人话层出错，按原样发：%s", exc)
        if not str(text or "").strip():
            return
        outbound = getattr(self, "outbound", None)
        if outbound is not None:
            try:
                if outbound.send(text, kind=kind):
                    return
                return  # 已经排队，醒来会补
            except Exception as exc:  # noqa: BLE001
                log.debug("外发闸出错，退回直发：%s", exc)
        try:
            self.onebot.send_private(self.owner_qq, text)
            self.store.append_history(
                self.owner_qq, "assistant", text, name=self.persona.get("name"),
                proactive=True,
            )
        except OneBotError as exc:
            log.warning("通知主人失败：%s", exc)

    def health_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """她坏了得有人知道（2026-11-11 P1）。

        2026-11-10 那天：记忆整理连续 13 小时全失败、`state.json` 写盘失败 15 次，
        控制台全绿、阿明一条消息都没收到。这个 tick 把"坏了"变成她嘴里的一句话：
        余额不足 / key 失效 / 某条链路一直失败 / 磁盘快满 / 状态存不上。
        """
        now = now or datetime.now()
        try:
            # 这个文件里没有模块级 llm，只有实例上的 self.llm —— 写 `llm_module=llm`
            # 会在每次健康巡检时抛 NameError（2026-11-12 日志实测「健康巡检起不来：
            # name 'llm' is not defined」，等于 P1 那条"坏了会告诉你"的链路整条没跑）。
            watch = health_watch.shared(
                self.cfg.get("bot.health_watch", {}) or {}, self.store,
                llm_module=getattr(self, "llm", None),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("健康巡检起不来：%s", exc)
            return {"ok": False, "error": str(exc)[:120]}

        def _say(text: str) -> bool:
            try:
                self._notify_owner(text)
                return True
            except Exception as exc:  # noqa: BLE001
                log.warning("健康提醒没发出去：%s", exc)
                return False

        try:
            sent = watch.run(_say, now)
        except Exception as exc:  # noqa: BLE001
            log.warning("健康巡检出错：%s", exc)
            return {"ok": False, "error": str(exc)[:120]}
        issues = [i.get("key") for i in (watch.status(now).get("issues") or [])]
        return {"ok": True, "sent": sent, "issues": issues}

    def cost_alert_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """今天烧的 token 越过软线，就跟他提一句（只提醒，绝不熔断）。

        护栏（`bot.token_guard`）一直是关着的：真熔断会让她突然不理人。
        但提示词上限刚放到 1M、输出放到 262144，成本失控时至少得有人知道。
        """
        now = now or datetime.now()
        conf = self.cfg.get("bot.token_budget", {}) or {}
        soft = int(conf.get("daily_soft_alert", 0) or 0)
        if soft <= 0:
            return {"ok": True, "skipped": "未设软线"}
        try:
            status = self.token_monitor.status() or {}
            daily = int(status.get("daily_total") or 0)
        except Exception as exc:  # noqa: BLE001
            log.warning("读 token 日报失败：%s", exc)
            return {"ok": False, "error": str(exc)[:120]}
        if daily < soft:
            return {"ok": True, "daily": daily, "soft": soft, "alerted": False}
        day = now.strftime("%Y-%m-%d")
        seen = self.store.state.get("cost_alert") or {}
        if str(seen.get("date") or "") == day:
            return {"ok": True, "daily": daily, "alerted": False, "already": True}
        line = self._one_liner(
            "今天烧掉的 token 有点多，你心里有数、随口提一句就行："
            "别报警、别讲道理，1 句，带点心疼钱又不惊慌的口气。",
            f"{owner_lens.call_for(self.cfg, self.owner_qq)}，今天已经烧了 {daily} token 了，"
            "我是不是吃太多了。",
        )
        try:
            self._send_plain(self.owner_qq, line, proactive=True, kind="cost_alert")
        except Exception as exc:  # noqa: BLE001
            log.warning("成本提醒发送失败：%s", exc)
            return {"ok": False, "daily": daily, "error": str(exc)[:120]}
        self.store.state["cost_alert"] = {"date": day, "daily": daily, "at": now.isoformat(timespec="seconds")}
        self._save_state()
        turn_trace.note("cost_alert", {"daily": daily, "soft": soft})
        return {"ok": True, "daily": daily, "soft": soft, "alerted": True}

    def tmp_cleanup_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """把 data/tmp 里够老的临时文件清掉（收到的语音/图片/文件下载都落在那儿）。"""
        from .. import tmp_clean

        conf = self.cfg.get("bot.tmp_cleanup", {}) or {}
        result = tmp_clean.clean(
            self.cfg.data_dir / "tmp",
            cfg=lambda: conf,
        )
        try:
            turn_trace.note("tmp_cleanup", {k: result.get(k) for k in ("removed", "freed", "files", "mb")})
        except Exception as _e473:  # noqa: BLE001
            safe_errors.handle("ticks/house.tmp_cleanup_tick", _e473)
            pass
        return result
