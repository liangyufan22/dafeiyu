"""她的定时任务：social 这一域（从 brain_ticks.py 拆出来，方法体未改）。"""
from __future__ import annotations

from .. import safe_errors
from .. import topic_guard

from ..brain_ticks import (  # noqa: F401 —— 常量/工具都还在原文件
    Any,
    LLMError,
    OneBotError,
    OneBotNotFriend,
    _guest_terms_in,
    _is_ack_only,
    _strip_guest_terms,
    build_system_prompt,
    clean_reply,
    datetime,
    log,
    parse_iso,
    parse_json,
    people_care,
    re,
    timedelta,
    turn_trace,
)


class TicksSocial:
    """social 相关的定时任务。"""

    def group_trace_tick(self, now=None):
        """每天算一次"她在群里像不像机器"，报告落盘；不调模型、不发消息。"""
        from datetime import datetime as _dt

        now = now or _dt.now()
        conf = self.cfg.get("bot.social.trace", {}) or {}
        if not conf.get("enabled", True):
            return {"ok": True, "skipped": "关着"}
        today = now.strftime("%Y-%m-%d")
        try:
            book = self.store.state.setdefault("group_trace", {})
            if not isinstance(book, dict):
                book = {}
                self.store.state["group_trace"] = book
            if book.get("day") == today and conf.get("once_per_day", True):
                return {"ok": True, "skipped": "今天算过了"}
        except Exception as _e44:  # noqa: BLE001
            safe_errors.handle("ticks/social.group_trace_tick", _e44)
            book = {}
        try:
            from tools import group_trace_check as gtc
        except Exception as _e48:  # noqa: BLE001
            safe_errors.handle("ticks/social.group_trace_tick", _e48)
            gtc = None
        if gtc is None:
            return {"ok": False, "error": "找不到自检工具"}
        result = gtc.check(days=int(conf.get("days", 7)), data_dir=self.cfg.data_dir, now=now)
        try:
            path = self.cfg.data_dir / "group_trace_report.md"
            path.write_text(gtc.report_text(result) + chr(10), encoding="utf-8")
        except OSError as exc:
            log.warning("机器味报告写不进去：%s", exc)
        try:
            book["day"] = today
            book["verdict"] = result.get("verdict")
            book["problems"] = [r["label"] for r in (result.get("problems") or [])]
            book["at"] = result.get("at")
            self.store.save_state()
        except Exception as exc:  # noqa: BLE001
            log.warning("机器味记账失败：%s", exc)
        turn_trace.note("group_trace", {"verdict": result.get("verdict"),
                                        "problems": book.get("problems") or []})
        return {"ok": True, "verdict": result.get("verdict"), "problems": book.get("problems") or []}

    def social_extract_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """群聊提炼：每个群每天一次，把"群里聊的事"抽成事实与关系写进人物图。

        观察层（`social_observe`，零 token）负责骨架，这一层负责肉。
        成本上限写死在 `bot.social.extract`：一次一个往返、最多 6 个群、600 token 输出。
        """
        from .. import social_extract as sx

        now = now or datetime.now()
        conf = self.cfg.get("bot.social.extract", {}) or {}
        if not conf.get("enabled", True):
            return {"ok": True, "disabled": True}
        graph = None
        try:
            graph = self.social_graph()
        except Exception as _e85:  # noqa: BLE001
            safe_errors.handle("ticks/social.social_extract_tick", _e85)
            graph = None
        # memory_hub 是装配时挂上的属性（MemoryHub 实例），不是方法
        _hub = getattr(self, "memory_hub", None)
        result = sx.run(self.store, graph, getattr(self, "llm", None), self.store.state,
                        cfg=conf, now=now, hub=_hub)
        try:
            turn_trace.note("social_extract", {k: result.get(k) for k in ("groups", "facts", "relations")})
        except Exception as _e93:  # noqa: BLE001
            safe_errors.handle("ticks/social.social_extract_tick", _e93)
            pass
        if result.get("groups"):
            self.store.save_state()
        return result

    def social_learning_tick(self, now: datetime | None = None) -> bool:
        """从主人、朋友和群聊里慢速学习话题/语气，微调性格漂移。"""
        now = now or datetime.now()
        settings = self.cfg.get("bot.social_learning", {}) or {}
        if not settings.get("enabled", True) or self._sleep_active(now):
            return False
        last = parse_iso(self.store.state.get("social_learning_last_at"))
        if last and (now - last) < timedelta(hours=float(settings.get("interval_hours", 12))):
            return False
        lines: list[str] = []
        owner_name = self.owner_name or "主人"
        for item in self.store.history(self.owner_qq or 0, 30)[-24:]:
            text = str(item.get("text") or "").strip()
            if not text or self._contains_private(text):
                continue
            who = "我" if item.get("role") == "assistant" else owner_name
            lines.append(f"{who}：{text[:160]}")
        for qq_text, profile in list((self.store.people.people or {}).items()):
            if len(lines) >= 45:
                break
            try:
                qq = int(qq_text)
            except (TypeError, ValueError):
                continue
            if not qq or qq == self.owner_qq:
                continue
            history = self.store.history(qq, 16)[-10:]
            if not history:
                continue
            name = str((profile.get("names") or [qq])[-1])
            for item in history:
                text = str(item.get("text") or "").strip()
                if not text or self._contains_private(text):
                    continue
                who = "我" if item.get("role") == "assistant" else name
                lines.append(f"{who}：{text[:140]}")
        for gid, bank in list(self._group_banks.items())[:4]:
            for episode in bank.active_episodes()[-3:]:
                summary = str(episode.get("summary") or "").strip()
                if summary:
                    lines.append(f"群{gid}：{summary[:160]}")
        for gid in self.store.group_ids()[:3]:
            for item in self.store.group_history(gid, 12)[-8:]:
                text = str(item.get("text") or "").strip()
                if not text or self._contains_private(text):
                    continue
                who = "我" if item.get("role") == "assistant" else str(item.get("name") or "群友")
                lines.append(f"群{gid} {who}：{text[:120]}")
        if len(lines) < 8:
            return False
        transcript = "\n".join(lines[-36:])[:3500]
        traits = list((self.persona.get("traits") or {}).keys())
        system = (
            "你在观察大肥鱼最近和主人、朋友、群友的聊天。不要复述隐私，不要编造。\n"
            "除了话题和性格，还要观察他们怎么说话：句子长短、口语词、网络用语、"
            "标点/表情习惯、接梗方式、直接还是委婉。\n"
            "只输出 JSON："
            '{"interests":["最近反复出现、她可能喜欢的话题，最多3个"],'
            '"traits":{"性格名":0.01},'
            '"style":{"summary":"他们的说话方式，30字内","sentence":"短句为主/中长句/看情况",'
            '"tone":"直接/委婉/爱吐槽/温和","slang":["自然的口头禅或网络词，最多4个"],'
            '"emoji":"少/中/多，常用哪种"},'
            '"note":"一句话说明最近聊天带来的性格变化"}。\n'
            f"可调整的性格名只能是：{'、'.join(traits)}；"
            "每项变化只能在 -0.02~0.02，大部分时候留空对象，不要为了变而变。"
            "style 只学语气和节奏，不学他们的身份、立场或隐私，也不能把大肥鱼变成别人。"
        )
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": transcript}],
                purpose="social_learning",
                json_mode=True,
                temperature=0.45,
                max_tokens=400,
            )
        except LLMError as exc:
            log.warning("社交学习失败：%s", exc)
            return False
        data = parse_json(raw)
        if not data:
            return False
        learned = list(self.store.state.get("learned_interests") or [])
        for item in (data.get("interests") or [])[:3]:
            text = str(item).strip()[:30]
            if text and topic_guard.is_game_text(text):
                continue  # 游戏不进“新兴趣”，避免下一轮又被兴趣块带回提示词
            if text and text not in learned:
                learned.append(text)
        self.store.state["learned_interests"] = learned[-10:]
        drift = self.store.state.setdefault("trait_drift", {})
        base = self.persona.get("traits") or {}
        for name, value in (data.get("traits") or {}).items():
            if name not in base:
                continue
            try:
                delta = max(-0.02, min(0.02, float(value)))
            except (TypeError, ValueError):
                continue
            drift[name] = round(max(-0.25, min(0.25, float(drift.get(name, 0)) + delta)), 3)
        style = data.get("style")
        if isinstance(style, dict):
            current_style = dict(self.store.state.get("social_style") or {})
            summary = str(style.get("summary") or "").strip()
            if summary and not self._contains_private(summary):
                current_style["summary"] = summary[:220]
            for key in ("sentence", "tone", "emoji"):
                value = str(style.get(key) or "").strip()
                if value:
                    current_style[key] = value[:40]
            slang = [
                str(item).strip()[:20]
                for item in (style.get("slang") or [])
                if str(item).strip() and not self._contains_private(str(item))
            ]
            if slang:
                current_style["slang"] = list(dict.fromkeys(slang))[:8]
            current_style["updated_at"] = now.isoformat(timespec="seconds")
            self.store.state["social_style"] = current_style
        note = str(data.get("note") or "").strip()
        if note:
            self.store.state["value_note"] = note[:120]
        self.store.state["social_learning_last_at"] = now.isoformat(timespec="seconds")
        self.store.bump("social_learning", now)
        self._save_state()
        log.info("社交学习完成：兴趣 %s，性格漂移 %s", self.store.state["learned_interests"][-3:], drift)
        return True

    def _compose_friend_message(
        self,
        qq: int,
        name: str,
        extra: str,
        *,
        purpose: str = "friend_daily",
        now: datetime | None = None,
        history_limit: int = 6,
        temperature: float = 1.05,
        extra_in_user: bool = False,
    ) -> str:
        """给某个好友写一句话：带上这人自己的记忆、态度、最近的聊天。

        生成之后再过隐私闸和能力闸——好友那边不能知道阿明的私事，
        也不能被她当成"能做的事"糊弄。生成失败返回空串，绝不发半成品。
        """
        now = now or datetime.now()
        history = self.store.history(qq, max(2, int(history_limit)) + 2)
        bank = self._person_bank(qq)
        system = build_system_prompt(
            self.persona,
            self.store.state,
            bank,
            now,
            mode="guest",
            query=f"（给{name}发一条日常消息）",
            speaker={"name": name, "id": qq, "is_owner": False, "people": {}},
            extra="" if extra_in_user else extra,
            memory_personal=bool(bank is not None),
        )
        messages: list[dict[str, str]] = [{"role": "system", "content": system}]
        for item in history:
            role = "assistant" if item.get("role") == "assistant" else "user"
            text = str(item.get("text") or "")
            if not text:
                continue
            if role == "assistant" or self._contains_private(text):
                continue
            if item.get("name") and role == "user":
                text = f"{item['name']}：{text}"
            messages.append({"role": role, "content": text})
        messages = messages[:1] + messages[1:][-max(2, int(history_limit)):]
        if extra_in_user:
            # 由头 + 要求贴着最后一句出现，她才照着自己想说的说（放进 system 尾巴容易被她忽略）
            messages.append(
                {
                    "role": "user",
                    "content": (
                        f"{extra}\n\n（现在就把这句话发过去，像平时发 QQ 那样说一两句就行）"
                    ),
                }
            )
        else:
            messages.append({"role": "user", "content": "（发一条日常消息）"})
        text = ""
        for attempt in range(2):
            try:
                raw = self.llm.chat(
                    messages, purpose=purpose, temperature=temperature if not attempt else 0.9
                )
            except LLMError as exc:
                log.warning("给 %s 写消息失败：%s", name, exc)
                return ""
            text = clean_reply(raw, self.persona.get("name", ""))
            if not text:
                return ""
            if _guest_terms_in(text):
                # 把他专用的称呼漏到好友这边了（"爸，鱼刚刷到…"）——先剥掉，剥完还脏就重写
                cleaned = _strip_guest_terms(text, name)
                if cleaned and not _guest_terms_in(cleaned):
                    log.warning("给 %s 写的话里带了「爸爸/主人」，已剥掉称呼", name)
                    text = cleaned
                else:
                    log.warning("给 %s 写的话里带了「爸爸/主人」，重写一次", name)
                    text = ""
                    continue
            if not _is_ack_only(text):
                break
            # 她只回了个「OK」——这不是话，重写一次，还这样就不发
            log.warning("给 %s 写出来的只有应答词（%s），重写一次", name, text[:12])
            text = ""
        if not text:
            return ""
        text = self._privacy_text(text)
        text = self._capability_safe(text)
        return text

    def _friend_map(self) -> dict[int, dict[str, Any]]:
        try:
            friends = self.onebot.get_friend_list()
        except OneBotError as exc:
            log.warning("好友列表读取失败：%s", exc)
            return {}
        result: dict[int, dict[str, Any]] = {}
        for item in friends:
            try:
                qq = int(item.get("user_id") or 0)
            except (TypeError, ValueError):
                continue
            if qq:
                result[qq] = item
        return result

    def friend_daily_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        if self._sleep_active(now):
            return False
        settings = self.cfg.get("bot.friend_daily", {}) or {}
        if not settings.get("enabled", True) or not self.owner_qq:
            return False
        life = getattr(self, "life", None)
        if life is not None and not getattr(life, "permissions", {}).get("social_chat", True):
            return False
        if not (self.cfg.get("bot.friend_chat", {}) or {}).get("enabled", True):
            return False
        try:
            start_h, start_m = [int(x) for x in str(settings.get("window_start", "09:00")).split(":")]
            end_h, end_m = [int(x) for x in str(settings.get("window_end", "22:00")).split(":")]
        except (TypeError, ValueError):
            start_h, start_m, end_h, end_m = 9, 0, 22, 0
        minutes = now.hour * 60 + now.minute
        if minutes < start_h * 60 + start_m or minutes > end_h * 60 + end_m:
            return False
        daily = self.store.state.setdefault("friend_daily", {})
        today = now.date().isoformat()
        if daily.get("date") != today:
            daily["date"] = today
            daily["count"] = 0
        limit = max(0, int(settings.get("daily_limit", 50)))
        if int(daily.get("count", 0)) >= limit:
            return False
        plans = self.friend_plans.all()
        due: list[int] = []
        for qq_text, plan in plans.items():
            try:
                qq = int(qq_text)
            except (TypeError, ValueError):
                continue
            if not qq or qq == self.owner_qq or qq == int(self.store.state.get("self_id") or 0):
                continue
            if not plan.get("enabled"):
                continue
            if not plan.get("chat_enabled", True):
                continue
            if self.friend_plans.due(qq, now):
                due.append(qq)
        if not due:
            return False
        due.sort(key=lambda qq: (str(self.friend_plans.get(qq).get("last_sent") or "0000-00-00"), qq))
        friends = self._friend_map()
        sent_any = False
        for qq in due:
            if int(daily.get("count", 0)) >= limit:
                break
            plan = self.friend_plans.get(qq)
            friend = friends.get(qq) or {}
            name = str(friend.get("remark") or friend.get("nickname") or plan.get("name") or qq)
            extra = (
                f"【今天主动问候】你主动给{name}发一条日常消息。"
                f"备注：{plan.get('note') or '普通朋友，随口聊两句'}。"
                "1~2 句，像朋友之间随手发 QQ，不要发'在吗/在干嘛'，不要客服腔，不提 AI。"
                "不要说'是阿明让我来的'，也不聊阿明的私事。"
                "\n" + self.attitudes.prompt_text(qq, name, self.persona, self.store.state)
            )
            text = self._compose_friend_message(
                qq, name, extra, purpose="friend_daily", now=now
            )
            if not text:
                continue
            try:
                self.onebot.send_private(qq, text)
            except OneBotError as exc:
                log.warning("好友日常消息发送失败：%s", exc)
                continue
            self.store.append_history(
                qq, "assistant", text, name=self.persona.get("name"), proactive=True
            )
            plan["name"] = name
            self.friend_plans.mark_sent(qq, now)
            daily["count"] = int(daily.get("count", 0)) + 1
            daily["last_qq"] = qq
            self._set_activity("social", f"去问候{name}", "cafe")
            self._save_state()
            sent_any = True
            log.info("好友日常消息 -> %s（%s）：%s", name, qq, text)
        return sent_any

    def friend_initiative_tick(self, now: datetime | None = None) -> bool:
        """她自己决定今天找谁聊——不是定时问候，是有由头才开口。

        跟 friend_daily 的区别：friend_daily 按时间表给登记过的好友发；
        这里先问她"现在想找谁、为什么"，想不出来就不发。
        """
        now = now or datetime.now()
        initiative = getattr(self, "friend_initiative", None)
        if initiative is None:
            return False
        settings = initiative.settings()
        if not settings.get("enabled", True):
            return False
        life = getattr(self, "life", None)
        if life is not None and not getattr(life, "permissions", {}).get("social_chat", True):
            return False
        blocked = initiative.blocked_reason(now)
        if blocked:
            return False
        friends = self._friend_map()
        attitudes: dict[int, dict[str, Any]] = {}
        try:
            drives = self.drives.snapshot()
        except Exception as exc:  # noqa: BLE001
            log.debug("读内驱力失败：%s", exc)
            drives = {}
        plan: dict[str, Any] | None = None
        # 先按"她自己的状态"筛一遍：同一次里最多试 3 个人
        cands = initiative.candidates(
            now,
            friends=friends,
            drives=drives,
            attitudes=self.attitudes,
            top=5,
        )
        if not cands:
            return False
        plan = None
        for cand in cands:
            if cand["score"] >= float(settings.get("need_score", 0.42)):
                plan = cand
                break
        if plan is None:
            return False
        qq = int(plan["qq"])
        name = str(plan["name"])
        note = ""
        try:
            note = str((self.friend_plans.get(qq) or {}).get("note") or "")[:120]
        except Exception as _e455:  # noqa: BLE001
            safe_errors.handle("ticks/social.friend_initiative_tick", _e455)
            note = ""
        reason_line = f"你为什么现在想找他：{plan['reason_label']}——{plan['detail']}"
        share_bits = initiative._share_box(now)  # noqa: SLF001 - 同一份素材，她也该看见全的
        share_line = "；".join(share_bits) if share_bits else "（这次没有特别的事，就想随便聊聊）"
        warmth = float(plan.get("warmth") or 0.55)
        how = "很熟，可以没大没小地闹" if warmth >= 0.7 else ("还算熟，随意点" if warmth >= 0.5 else "不太熟，客气但不生分")
        extra = (
            f"【你自己想找他】{reason_line}\n"
            f"你手边能拿去聊的：{share_line}\n"
            f"备注：{note or '普通朋友，随口聊两句'}（你们{how}，好感 {int(warmth * 100)}/100）\n"
            "这是你自己想找他，不是谁让你发的。1~2 句，像朋友随手发 QQ。\n"
            "怎么开口：先抛出你自己这边的东西——刷到什么、玩到什么、想到什么、想吐槽什么，"
            "让他有话可接；也可以带一个新鲜话题让他接话（比如'你说这个像不像……'）。\n"
            "不许追他上次没回的话头，不许问'在吗/在干嘛/吃了吗'，不许审问式连问，"
            "一次最多一个问句，也可以一个都不问，纯粹分享也行。"
            "不要客服腔，不提 AI，不要说'是阿明让我来的'，也不聊阿明的私事。"
            f"他是你的朋友{name}，跟你平辈，随口聊就行。"
            "\n" + self.attitudes.prompt_text(qq, name, self.persona, self.store.state)
        )
        text = self._compose_friend_message(
            qq, name, extra, purpose="friend_initiative", now=now, extra_in_user=True
        )
        if not text:
            return False
        max_chars = int(settings.get("max_chars", 200))
        if len(text) > max_chars:
            text = text[:max_chars].rstrip()
        # 一天要发 20 条，最容易犯的错是"同一句话发给好几个人"。
        # 撞车就换个说法，还撞就这次不说了（宁可少发一句，也不要让他看出是模板）。
        try:
            from .. import variety

            if variety.dup_of(text, self.store.state):
                text = variety.vary(text, list((self.persona.get("speech") or {}).get("kaomoji") or []))
            if variety.dup_of(text, self.store.state):
                log.info("这句刚跟别人说过，这次先不发了")
                return False
            variety.note(text, self.store.state, scope=f"dm:{qq}")
        except Exception as exc:  # noqa: BLE001
            log.debug("主动消息去重出错：%s", exc)
        try:
            self.onebot.send_private(qq, text)
        except OneBotNotFriend as exc:
            # 对方没加她 / 把她删了：记进"发不出去"，以后挑人时跳过
            try:
                self.friend_initiative.mark_unreachable(qq, why=str(exc))
            except Exception as mark_exc:  # noqa: BLE001
                log.debug("记发不出去的人失败：%s", mark_exc)
            log.info("这个人发不出去（%s）：%s —— 先不找他了", name, str(exc)[:60])
            return False
        except OneBotError as exc:
            # 不是"没加好友"而是偶发失败（EventChecker/风控抖动）：记一笔，
            # 连着两次就凉几个小时，别每轮都撞同一扇门、把日志刷满。
            try:
                row = self.friend_initiative.mark_send_failed(qq, why=str(exc)[:100], now=now)
                if int((row or {}).get("count") or 0) >= self.friend_initiative.SEND_FAILS_TO_SKIP:
                    log.warning(
                        "想找他发不出去（%s），已连着失败 %s 次，先凉 %s 小时：%s",
                        name, (row or {}).get("count"),
                        int(self.friend_initiative.SEND_FAIL_HOURS), str(exc)[:60],
                    )
                else:
                    log.warning("想找他发不出去（%s）：%s", name, exc)
                self._save_state()
            except Exception as note_exc:  # noqa: BLE001
                log.debug("记发送失败也出错了：%s", note_exc)
                log.warning("想找他发不出去（%s）：%s", name, exc)
            return False
        self.store.append_history(
            qq, "assistant", text, name=self.persona.get("name"), proactive=True
        )
        try:
            self.friend_initiative.note_send_ok(qq)
        except Exception as ok_exc:  # noqa: BLE001
            log.debug("清发送失败记账出错：%s", ok_exc)
        try:
            plan_row = self.friend_plans.get(qq)
            plan_row["name"] = name
            plan_row["last_chat_at"] = now.isoformat(timespec="seconds")
            plan_row["chat_total"] = int(plan_row.get("chat_total", 0)) + 1
            self.friend_plans.save()
        except Exception as exc:  # noqa: BLE001
            log.debug("记好友聊天失败：%s", exc)
        initiative.mark_sent(qq, name, plan["reason"], now, detail=plan["detail"])
        self._set_activity("social", f"去找{name}聊天", "cafe")
        try:
            self.store.state.setdefault("daily", {})
            self.store.state["daily"]["friend_initiative"] = int(
                self.store.state["daily"].get("friend_initiative", 0) or 0
            ) + 1
            self._save_state()
        except Exception as _e528:  # noqa: BLE001
            safe_errors.handle("ticks/social.friend_initiative_tick", _e528)
            pass
        try:
            self.mind.note_event("social", f"自己去找{name}聊了两句：{plan['reason_label']}")
        except Exception as exc:  # noqa: BLE001
            log.debug("记脑内事件失败：%s", exc)
        log.info("她想找 %s（%s）：%s｜由头：%s", name, qq, text, plan["detail"])
        return True

    def people_tick(self, now: datetime | None = None) -> bool:
        if not self.cfg.get("bot.people_learning", True):
            return False
        now = now or datetime.now()
        self.store.roll_day(now)
        limit = int(self.cfg.get("bot.people_learn_per_day", 12))
        if int(self.store.state["daily"].get("people_learn", 0)) >= limit:
            return False
        qq = self.store.people.due(now)
        if not qq:
            return False
        with self._people_lock:
            ok = self.store.people.learn(qq, self.llm, now)
            if ok:
                # ⑥ 名片刚更新，立刻搬进他的个人库（两层合一，单向）
                try:
                    from .. import person_unify

                    person_unify.sync_card(self.memory_hub, qq, self.store.people)
                except Exception as exc:  # noqa: BLE001
                    log.debug("名片同步失败 qq=%s：%s", qq, exc)
        if ok:
            self.store.bump("people_learn", now)
            try:
                self._friend_memory_sync(qq, now)
            except Exception as exc:  # noqa: BLE001
                log.warning("好友聊天写进记忆失败（%s）：%s", qq, exc)
        return ok

    def _friend_memory_sync(self, qq: int, now: datetime | None = None) -> bool:
        """把"这个人是谁 + 最近聊了什么"写进统一记忆的个人分区。"""
        hub = getattr(self, "memory_hub", None)
        if hub is None:
            return False
        now = now or datetime.now()
        profile = None
        try:
            profile = self.store.people.get(int(qq))
        except Exception as _e575:  # noqa: BLE001
            safe_errors.handle("ticks/social._friend_memory_sync", _e575)
            profile = None
        profile = profile or {}
        name = str(profile.get("name") or profile.get("nickname") or qq)
        bits: list[str] = []
        impression = str(profile.get("impression") or "").strip()
        relation = str(profile.get("relation") or "").strip()
        if impression:
            bits.append(f"印象：{impression}")
        if relation:
            bits.append(f"关系：{relation}")
        facts = [str(f).strip() for f in (profile.get("facts") or []) if str(f).strip()]
        if facts:
            bits.append("我知道的：" + "；".join(facts[-3:]))
        if not bits:
            return False
        try:
            scope = hub.person_scope(int(qq))
            hub.remember(
                scope,
                "fact",
                f"{name}：" + "｜".join(bits),
                importance=0.6,
                topics=[name],
                source="好友聊天",
                now=now,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("写个人记忆失败：%s", exc)
            return False

        # 再记一条"最近聊了什么"（只用已有聊天记录压一句，不再花模型）
        try:
            rows = self.store.history(int(qq), 6) or []
            texts = [str(r.get("text") or "")[:40] for r in rows if str(r.get("text") or "").strip()]
            if texts:
                hub.remember(
                    scope,
                    "episode",
                    f"和{name}最近聊到：{'、'.join(texts[-4:])}",
                    importance=0.45,
                    topics=[name],
                    source="好友聊天",
                    now=now,
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("写最近聊天失败：%s", exc)
        return True

    def _catch_up_worth(self, group: dict[str, Any]) -> bool:
        """补接前的本地预筛：这条积压值不值得花一次模型判断。

        2026-10-31 改：**好友私聊一律进模型**，只拦明显的垃圾。
        原来要求"问句/在吗/情绪词"才算值得，好友随口一句「在干嘛呢」就被丢掉，
        她醒来永远看不到——她要的是"看情况判断回不回"，判断权该在模型手里，
        不在一个关键词表里。群聊仍然克制，只有被叫到才进模型。
        """
        try:
            kind = str(group.get("kind") or "")
            texts = " ".join(
                str(m.get("text") or "") if isinstance(m, dict) else str(m)
                for m in (group.get("messages") or [])[-4:]
            )
            if kind != "group":
                if int(group.get("user_id") or 0) == int(self.owner_qq or 0):
                    return True
                if group.get("mentioned"):
                    return True
                plain = texts.strip()
                if not plain:
                    return False
                low = plain.lower()
                if any(word in low for word in getattr(type(self), "CATCH_UP_SPAM", ())):
                    return False
                # 只剩标点/表情占位（"?"、"。"、"[图片]"…）就没什么可回的
                bare = re.sub(r"\[[^\]]{0,12}\]", "", plain)
                if not re.sub(r"[\W_]+", "", bare).strip():
                    return False
                return True
            # 群聊：只有被 @/被引用，或者主人本人在场说话才值得
            if group.get("mentioned"):
                return True
            try:
                bot_msgs = {
                    str(x) for x in (self.store.state.get("group_bot_msgs") or {}).get(
                        str(group.get("group_id") or ""), []
                    )
                }
            except Exception as _e663:  # noqa: BLE001
                safe_errors.handle("ticks/social._catch_up_worth", _e663)
                bot_msgs = set()
            for row in (group.get("rows") or [])[-4:]:
                if not isinstance(row, dict):
                    continue
                if int(row.get("user_id") or 0) == int(self.owner_qq or 0):
                    return True
                if row.get("reply_id") and str(row.get("reply_id")) in bot_msgs:
                    return True
            return False
        except Exception as _e673:  # noqa: BLE001
            safe_errors.handle("ticks/social._catch_up_worth", _e673)
            return True

    def catch_up_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        settings = self.cfg.get("bot.catch_up", {}) or {}
        if not settings.get("enabled", True):
            return False
        if self._sleep_active(now):
            return False
        if not self.catch_up.due(
            now,
            delay_seconds=int(settings.get("delay_seconds", 90)),
            max_age_hours=float(settings.get("max_age_hours", 18)),
        ):
            return False
        groups = self.catch_up.groups()
        if not groups:
            return False
        # 本地预筛：绝大多数"离开"是被 away_mode 随机触发的，回来时积压的多是群聊碎话，
        # 不值得每次花一次模型调用。只有明确值得回的才进模型。
        raw_count = len(groups)
        groups = [g for g in groups if self._catch_up_worth(g)]
        if not groups:
            log.info("补接预筛：%s 组积压都不值得回，跳过模型调用", raw_count)
            self.catch_up.clear()
            return False
        summaries = []
        for group in groups[:10]:
            item = {
                "kind": group.get("kind"),
                "name": group.get("name"),
                "mentioned": bool(group.get("mentioned")),
                "messages": group.get("messages", [])[-4:],
            }
            if group.get("kind") == "private":
                item["qq"] = group.get("user_id")
                item["owner"] = int(group.get("user_id") or 0) == self.owner_qq
                item["profile"] = self.store.people.context(
                    int(group.get("user_id") or 0), 0, item["owner"]
                )[:300]
            else:
                item["group_id"] = group.get("group_id")
                item["user_id"] = group.get("user_id")
            summaries.append(item)
        system = (
            "你刚睡醒/回到线上，看到一些睡着时没回的消息。先判断哪些值得回，别按值班表一条条补作业。\n"
            "规则：\n"
            "- 主人：优先回，简短自然，不要装没看见。\n"
            "- 私聊好友：先一条条看，再决定回不回。你本来就黏人，好友随口一句也算话——\n"
            "  问句、情绪、抱怨、说起一件小事、单纯找你说话 → 都可以回一句短的，语气像刚睡醒的鱼，\n"
            "  别客套、别像客服、别写「收到」；只有广告、机器人、纯表情、明显不该理的不回。\n"
            "- 群聊：少回；只有明确 @ 你、主人、直接问你、或重要事件才考虑；最多回 1 个群；普通闲聊不回。\n"
            "- 私聊优先：先处理私聊，再考虑群；一个人最多一条，总共最多 5 条。\n"
            "- 不要逐条补，不要把未回消息全部复述；可以自然说“刚醒/刚看到”，但不要每条都解释。\n"
            '只输出 JSON：{"actions":[{"kind":"private","qq":123,"reply":true,'
            '"message":"...","reason":"..."},{"kind":"group","group_id":456,'
            '"reply":false}]}'
        )
        user = "未回消息：\n" + __import__("json").dumps(summaries, ensure_ascii=False)
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="catch_up", json_mode=True, temperature=0.6, max_tokens=600,
            )
            decision = parse_json(raw)
        except LLMError as exc:
            log.warning("睡醒补接判断失败：%s", exc)
            self.catch_up.clear()
            return False
        actions = decision.get("actions") if isinstance(decision, dict) else []
        if not isinstance(actions, list):
            actions = []
        valid = {group.get("key"): group for group in groups}
        sent = 0
        max_private = int(settings.get("max_private", 3))
        max_groups = int(settings.get("max_group", 1))
        group_count = 0
        private_count = 0
        # 先把睡着时的原话写回历史，不依赖模型是否回复。
        # 只补"预筛留下、真进过模型"的对象——群里的 200 条碎话不该整段灌进她的记忆。
        for kept_group in groups:
            for row in (kept_group.get("rows") or []):
                try:
                    if row.get("kind") == "group":
                        self.store.append_group(
                            int(row.get("group_id") or 0), "user", str(row.get("text") or ""),
                            name=str(row.get("name") or ""), user_id=int(row.get("user_id") or 0),
                            message_id=str(row.get("message_id") or ""),
                            reply_id=str(row.get("reply_id") or ""),
                        )
                    else:
                        self.store.append_history(
                            int(row.get("user_id") or 0), "user", str(row.get("text") or ""),
                            name=str(row.get("name") or ""),
                        )
                except Exception as _e769:  # noqa: BLE001
                    safe_errors.handle("ticks/social.catch_up_tick", _e769)
                    pass
        for action in actions:
            if not isinstance(action, dict) or not action.get("reply"):
                continue
            message = clean_reply(str(action.get("message") or ""), self.persona.get("name", ""))
            if not message:
                continue
            kind = str(action.get("kind") or "")
            if kind == "private":
                qq = int(action.get("qq") or 0)
                key = f"p{qq}"
                if key not in valid or private_count >= max_private:
                    continue
                try:
                    self.onebot.send_private(qq, message)
                    self.store.append_history(qq, "assistant", message, name=self.persona.get("name"))
                    private_count += 1
                    sent += 1
                except OneBotError:
                    continue
            elif kind == "group":
                gid = int(action.get("group_id") or 0)
                if gid not in {int(g.get("group_id") or 0) for g in valid.values()}:
                    continue
                if group_count >= max_groups:
                    continue
                try:
                    self.onebot.send_group(gid, message)
                    self.store.append_group(gid, "assistant", message, name=self.persona.get("name"))
                    group_count += 1
                    sent += 1
                except OneBotError:
                    continue
        self.catch_up.clear()
        if sent:
            log.info("睡醒补接：回复了 %s 个对象", sent)
        return bool(sent)

    def people_care_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """熟人群友好久没来，就在群里轻轻念他一句。

        只做"念一句"，不追问、不私聊轰炸；额度与"同一个人多久内不重复念"
        都在 `people_care.PeopleCare` 里。她睡着或安静时段（outbound 闸）就不去喊人。
        """
        now = now or datetime.now()
        conf = self.cfg.get("bot.people_care", {}) or {}
        if not bool(conf.get("enabled", True)):
            return {"ok": True, "skipped": "关心群友是关着的"}
        life = getattr(self, "life", None)
        if life is not None and not getattr(life, "permissions", {}).get("group_social", True):
            return {"ok": True, "skipped": "群主动权限未开"}
        care = getattr(self, "_people_care", None)
        if care is None:
            care = people_care.PeopleCare(
                self.store.people,
                (lambda: self.cfg.get("bot.people_care", {}) or {}),
                self.cfg.data_dir,
            )
            self._people_care = care
        ok, why = care.rooms(now)
        if not ok:
            return {"ok": True, "skipped": why}
        outbound = getattr(self, "outbound", None)
        if outbound is not None:
            try:
                allowed, reason = outbound.check(now, "people_care")
            except TypeError:
                allowed, reason = outbound.check(now), ""
            except Exception as _e835:  # noqa: BLE001
                safe_errors.handle("ticks/social.people_care_tick", _e835)
                allowed, reason = True, ""
            if not allowed:
                return {"ok": True, "skipped": reason or "现在不该主动找人"}

        def _send(group_id: int, text: str, qq: int) -> bool:
            if self._group_left(group_id):
                return False
            if not self._group_rate_allowed(group_id, now):
                return False
            try:
                # 2026-11-18 阿明：点名喊人必须 @，不然群里没人知道在说谁。
                # 话术里的名字已由 people_care.line(mention=True) 抹掉，避免重复。
                self.onebot.send_group_reply(group_id, qq, text)
            except OneBotError as exc:
                from ..onebot import failure_code
                from ..reply.helpers import _looks_kicked

                if _looks_kicked(str(exc)) or failure_code(str(exc)) == 110:
                    # 被移出的群不要再每半小时撞一次墙。
                    self._note_group_left(group_id, str(exc))
                    self._save_state()
                log.warning("念群友失败（群 %s）：%s", group_id, exc)
                return False
            self._note_group_rate(group_id, now)
            self.store.append_group(
                group_id, "assistant", text, name=self.persona.get("name"), proactive=True
            )
            return True

        result = care.run(_send, now)
        if result.get("ok"):
            self._save_state()
            turn_trace.note("people_care", result)
            log.info("喊了一下好久没来的群友：%s（%s）", result.get("name"), result.get("qq"))
        return result
