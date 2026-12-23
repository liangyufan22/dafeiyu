"""她的定时任务：life 这一域（从 brain_ticks.py 拆出来，方法体未改）。"""
from __future__ import annotations

from .. import safe_errors

from ..brain_ticks import (  # noqa: F401 —— 常量/工具都还在原文件
    Any,
    LLMError,
    OneBotError,
    _int_or,
    clean_reply,
    date,
    datetime,
    humanize,
    log,
    owner_lens,
    parse_iso,
    random,
    timedelta,
    turn_trace,
)


class TicksLife:
    """life 相关的定时任务。"""

    def signature_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        settings = self.cfg.get("bot.signature", {}) or {}
        if not settings.get("enabled", True) or self._sleep_active(now):
            return False
        last = parse_iso(self.store.state.get("last_signature_at"))
        if last and (now - last) < timedelta(hours=float(settings.get("interval_hours", 24))):
            return False
        if random.random() > float(settings.get("chance", 0.7)):
            return False
        system = (
            "你正在给自己的 QQ 写个性签名。用大肥鱼的口吻，短、自然、像真人随手写的，"
            "12~28 个字，不要引号、不要解释、不要提主人姓名或私事。只输出签名本身。"
        )
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": "写一条现在的签名"}],
                purpose="signature",
                temperature=1.05,
                max_tokens=80,
            )
        except LLMError as exc:
            log.warning("签名生成失败：%s", exc)
            return False
        signature = clean_reply(raw, self.persona.get("name", ""), max_chars=40).strip()
        if not signature or self._contains_private(signature):
            return False
        if self._capability_safe(signature) != signature:
            return False
        try:
            info = self.onebot.login_info(cache_seconds=0)
            nickname = str(info.get("nickname") or self.persona.get("name") or "大肥鱼")
            self.onebot.set_profile(nickname, signature)
        except OneBotError as exc:
            log.warning("自动签名失败：%s", exc)
            return False
        self.store.state["last_signature_at"] = now.isoformat(timespec="seconds")
        self.store.state["last_signature"] = signature
        self._save_state()
        try:
            bus = self.act_bus() if hasattr(self, "act_bus") else None
            if bus is not None:
                bus.emit(
                    "edit_profile", object="个性签名", result="ok",
                    summary=f"改了个性签名：{signature}", source="signature",
                    idem=f"signature:{now.date().isoformat()}", now=now,
                )
        except Exception as exc:  # noqa: BLE001
            log.debug("签名动作写总线失败：%s", exc)
        log.info("个性签名更新：%s", signature)
        return True

    def growth_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """成长系统：每天记一行快照 + 达成里程碑时她会"自己注意到" + 每周回顾。

        以前 `growth.py` 整个模块**没有任何调用者**（连 `/成长` 命令都没有），
        快照、里程碑、周报全是死代码。这里把它接进意识和外发：
        里程碑 → 写进念头（会进提示词）+ 过外发闸告诉他 + 心情好一点。
        """
        now = now or datetime.now()
        from .. import growth

        out: dict[str, Any] = {"ok": True, "milestones": [], "snapshot": False, "weekly": False}
        data_dir = self.cfg.data_dir
        try:
            today = now.date().isoformat()
            if str(self.store.state.get("growth_snapshot_date") or "") != today:
                row = growth.take_snapshot(self.store, data_dir, now)
                self.store.state["growth_snapshot_date"] = today
                out["snapshot"] = True
                out["counters"] = row
        except Exception as exc:  # noqa: BLE001
            log.debug("成长快照失败：%s", exc)

        try:
            fresh = growth.check_milestones(self.store, self.persona)
        except Exception as exc:  # noqa: BLE001
            fresh = []
            log.debug("检查里程碑失败：%s", exc)
        if fresh:
            out["milestones"] = fresh
            labels = "、".join(str(item.get("label")) for item in fresh)
            # ① 她自己会"想到"这件事（顶层 thoughts 会进意识循环的提示词）
            try:
                self.store.add_thought(f"刚刚那一会儿，我们达成了：{labels}")
            except Exception as _e101:  # noqa: BLE001
                safe_errors.handle("ticks/life.growth_tick", _e101)
                pass
            # ② 心情好一点 + 自我模型记一笔
            try:
                from .. import linker

                mood = dict(self.store.state.get("mood") or {})
                v = min(0.75, float(mood.get("valence", 0) or 0) + 0.05)
                mood["valence"] = round(v, 3)
                mood["label"] = linker.mood_label(v, float(mood.get("energy", 0.6) or 0.6))
                self.store.state["mood"] = mood
                self.self_model.note_action("milestone", labels, now)
            except Exception as _e113:  # noqa: BLE001
                safe_errors.handle("ticks/life.growth_tick", _e113)
                pass
            # ③ 想跟他说一句（走外发闸：他睡了她就攒着，醒来补）
            try:
                line = f"诶你看，我们刚攒到一个新的：{labels}。有点开心，过来让我抱一下。"
                outbound = getattr(self, "outbound", None)
                if outbound is not None:
                    outbound.send(line, kind="growth")
                else:
                    self._send_owner_plain(line)
                out["told"] = True
            except Exception as exc:  # noqa: BLE001
                log.debug("里程碑通知失败：%s", exc)

        # 每周回顾：距上次 ≥7 天跑一次，存下来 + 告诉他
        try:
            last = parse_iso(self.store.state.get("growth_weekly_at"))
            if last is None or (now - last) >= timedelta(days=7):
                report = growth.weekly_report(self.store, data_dir, now)
                if report:
                    # 2026-11-16：周报不再发消息。它带 `-` 列表、「记忆攒到 N 条」
                    # 这类内部统计，是面板信息不是聊天内容（实测发过 4+ 次，
                    # 一眼机器人）。存进 state，用户主动问或在面板里看。
                    self.store.state["growth_weekly"] = report[:1500]
                    self.store.state["growth_weekly_at"] = now.isoformat(timespec="seconds")
                    out["weekly"] = True
        except Exception as exc:  # noqa: BLE001
            log.debug("成长周报失败：%s", exc)
        if out["milestones"] or out["snapshot"] or out["weekly"]:
            self._save_state()
        return out

    def auto_self_edit_tick(self, now: datetime | None = None) -> bool:
        if not self.cfg.get("bot.self_edit.enabled", True):
            return False
        life = getattr(self, "life", None)
        if life is not None and not getattr(life, "permissions", {}).get("self_edit", True):
            return False
        if not self.cfg.get("bot.self_edit.auto_apply", True):
            return False
        now = now or datetime.now()
        self.store.roll_day(now)
        limit = int(self.cfg.get("bot.self_edit.max_per_day", 1))
        if int(self.store.state["daily"].get("self_edit_auto", 0)) >= limit:
            return False
        interval = timedelta(hours=float(self.cfg.get("bot.self_edit.interval_hours", 24)))
        last = parse_iso(self.store.state.get("self_edit_last_at"))
        if last and now - last < interval:
            return False
        last_user = parse_iso(self.store.state.get("last_user_at"))
        if last_user and now - last_user < timedelta(
            minutes=float(self.cfg.get("bot.self_edit.min_idle_minutes", 30))
        ):
            return False
        goals = (
            "把「便签小插件」当一整个项目做完：窗口能开、字能存、关掉再开还在、桌面能贴住，最后跑通测试",
            "把「B 站视频看画面」这条路做到能用：抽帧、看懂、聊天里自然用上，缺什么补什么",
            "把「群聊里认人」这条链路做完：认得谁是谁、谁跟谁熟、问到人的时候说得出",
            "把「控制台的调度页」整理成一个能看懂的面板：哪个任务在跑、慢在哪、失败过几次",
            "做一个小工具给自己用（比如自动整理日记成周报），从写到用全走完，最后接到一个命令上",
        )
        count = int(self.store.state["daily"].get("self_edit_auto", 0))
        goal = goals[count % len(goals)]
        # 2026-11-14：手上还有没做完的项目就先接着做——每天换一个目标等于永远半途
        try:
            from .. import project_book

            book = project_book.ProjectBook(self.cfg.data_dir, self.cfg.get("bot.self_dev", {}) or {})
            item = book.current()
            if item and item.get("status") in ("open", "paused"):
                title = str(item.get("title") or item.get("intent") or "").strip()
                plan = item.get("plan") or []
                left = [str(p.get("text") or "") for p in plan if isinstance(p, dict) and not p.get("done")]
                if title:
                    goal = (f"接着把「{title}」做完" + (f"：下一步是{left[0]}" if left else "")
                            + "（上次是存档停的，别从零重来）")
                    log.info("自动优化：接着上次的项目干——%s", title)
        except Exception as exc:  # noqa: BLE001
            log.debug("续做检查失败（按原目标跑）：%s", exc)
        with self._self_edit_lock:
            result = self.self_editor.propose(goal)
            self.store.state["self_edit_last_at"] = now.isoformat(timespec="seconds")
            self.store.bump("self_edit_auto", now)
            self._save_state()
            if not result.get("ok"):
                log.info("自动优化没生成提案：%s", result.get("error"))
                return False
            proposal = result["proposal"]
            max_edits = int(self.cfg.get("bot.self_edit.max_edits", 2))
            low_risk = str(proposal.get("risk") or "").lower() == "low"
            small = int(proposal.get("edits") or 0) <= max_edits
            if low_risk and small:
                applied = self.self_editor.apply(str(proposal["id"]))
                if applied.get("ok"):
                    self._notify_owner(
                        humanize.event("self_edit", summary=str(proposal.get("summary") or "给自己理了理"))
                    )
                    return True
                self._notify_owner(humanize.event("self_edit_failed"))
                return False
            self._notify_owner(
                humanize.event("proposal", edits=int(proposal.get("edits") or 0))
            )
            return False

    def _diary_materials(self, now: datetime, day: date) -> dict[str, Any]:
        """凑一篇日记的原料：今天聊了什么、记了什么、心情、还欠着谁的约定。"""
        materials: dict[str, Any] = {"date": f"{day:%Y-%m-%d}"}
        try:
            materials["owner"] = owner_lens.phrase(self.cfg, self.owner_qq)
        except Exception as _e220:  # noqa: BLE001
            safe_errors.handle("ticks/life._diary_materials", _e220)
            pass
        try:
            lines = [
                f"{'我' if item.get('role') == 'assistant' else '他'}：{str(item.get('text') or '')[:120]}"
                for item in self.store.history(self.owner_qq, limit=60)
                if str(item.get("ts") or "")[:10] == f"{day:%Y-%m-%d}"
            ]
            materials["today_chat"] = "\n".join(lines[-24:])
        except Exception as _e229:  # noqa: BLE001
            safe_errors.handle("ticks/life._diary_materials", _e229)
            materials["today_chat"] = ""
        try:
            bank = self.store.bank
            materials["episodes"] = [
                str(item.get("text") or "") for item in bank.episodes[-8:]
            ]
            materials["facts"] = [str(item.get("text") or "") for item in bank.facts[-6:]]
        except Exception as _e237:  # noqa: BLE001
            safe_errors.handle("ticks/life._diary_materials", _e237)
            pass
        try:
            mood = self.store.state.get("mood") or {}
            materials["mood_note"] = str(mood.get("label") or mood.get("name") or "")
        except Exception as _e242:  # noqa: BLE001
            safe_errors.handle("ticks/life._diary_materials", _e242)
            pass
        try:
            materials["promises"] = [
                str(item.get("text") or "") for item in self.ledger.items("open")[:3]
            ]
        except Exception as _e248:  # noqa: BLE001
            safe_errors.handle("ticks/life._diary_materials", _e248)
            pass
        return materials

    def diary_tick(self, now: datetime | None = None, force: bool = False) -> dict[str, Any]:
        """到点写日记：一天一篇，深夜也算前一天（她 3 点还醒着不代表今天还没过完）。

        `force=True` 是他自己点了「让她写今天的」：跳过"已经写过/间隔不够"的判断，
        否则按一下没反应，像坏了。
        """
        now = now or datetime.now()
        out: dict[str, Any] = {"ok": True, "written": False}
        diary = getattr(self, "diary", None)
        _bus = None
        try:
            _bus = self.act_bus()
        except Exception as _e264:  # noqa: BLE001
            safe_errors.handle("ticks/life.diary_tick", _e264)
            _bus = None
        if diary is None:
            return out
        settings = self.cfg.get("bot.diary", {}) or {}
        if not settings.get("enabled", True):
            return out
        hour = int(settings.get("hour", 22))
        if now.hour >= hour:
            day = now.date()
        elif now.hour < 6:
            # 凌晨还醒着：这篇算昨天的事，别让"昨天"空过去
            day = (now - timedelta(days=1)).date()
        else:
            day = now.date()
        if not force:
            try:
                if diary.has(day):
                    return out
                last = diary.last_written()
                if last:
                    gap = (now - datetime.fromisoformat(last)).total_seconds() / 3600.0
                    if gap < float(settings.get("min_gap_hours", 20)):
                        return out
            except Exception as exc:  # noqa: BLE001
                log.warning("日记前置检查失败：%s: %s", type(exc).__name__, exc)
                return out
        try:
            from .. import diary as diary_mod

            materials = self._diary_materials(now, day)
            text = diary_mod.compose(
                self.llm,
                materials,
                persona_line=str(self.persona.get("name") or "大肥鱼"),
            )
            if not text:
                return out
            note = diary.write_entry(
                text,
                date=day,
                mood=str(materials.get("mood_note") or ""),
                tags=["日记"],
                materials=materials,
            )
            out["written"] = True
            out["chars"] = len(text)
            log.info("写完今天的日记了（%s，%s 字）", day, len(text))
            if _bus is not None:
                try:
                    _bus.emit(
                        "write_diary",
                        object=str(day),
                        result="ok",
                        summary=f"写了 {day} 的日记（{len(text)} 字）",
                        source="diary_tick",
                    )
                except Exception as _exc:  # noqa: BLE001
                    log.debug("日记没记进总线：%s", _exc)
            turn_trace.note("diary", f"{day} {len(text)} 字")
            out["entry"] = {k: note.get(k) for k in ("date", "chars", "at")} if isinstance(note, dict) else {}
            return out
        except Exception as exc:  # noqa: BLE001
            log.warning("写日记失败：%s: %s", type(exc).__name__, exc)
            out["ok"] = False
            out["error"] = str(exc)
            return out

    def ledger_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """约定与纪念日：到点的提醒他一句，顺手把拖了太久的旧约清出去。

        以前这类事全靠"她记得"，一条都留不下、也算不出"还有几天"。
        """
        now = now or datetime.now()
        out: dict[str, Any] = {"ok": True, "reminded": 0}
        ledger = getattr(self, "ledger", None)
        if ledger is None:
            return out
        settings = self.cfg.get("bot.life_ledger", {}) or {}
        if not settings.get("enabled", True):
            return out
        # 逾期太久还天天念 = 复读机。逾期超过 max_late_days 就不再主动提；
        # 同一条一辈子最多催 max_reminders 次，剩下的交给他自己翻账本。
        max_late_days = _int_or(settings.get("max_late_days"), 3)
        max_reminders = _int_or(settings.get("max_reminders"), 2)
        try:
            ledger.expire_stale(now, days=int(settings.get("expire_days", 60)))
        except Exception as exc:  # noqa: BLE001
            log.warning("清理过期的约定失败：%s: %s", type(exc).__name__, exc)
        today_key = f"{now:%Y-%m-%d}"
        noted = self.store.state.get("ledger_notified") or {}
        if str(noted.get("date") or "") == today_key:
            return out
        try:
            items = list(ledger.today(now)) + list(ledger.overdue(now))
        except Exception as exc:  # noqa: BLE001
            log.warning("读约定账本失败：%s: %s", type(exc).__name__, exc)
            return out
        counts = self.store.state.get("ledger_remind_count")
        if not isinstance(counts, dict):
            counts = {}
            self.store.state["ledger_remind_count"] = counts
        kept = []
        for item in items:
            iid = str(item.get("id") or "")
            if int(counts.get(iid) or 0) >= max_reminders:
                continue  # 催过太多次，别再念
            try:
                due = str(item.get("due") or "")[:10]
                late_days = (now.date() - date.fromisoformat(due)).days if due else 0
            except Exception as _e374:  # noqa: BLE001
                safe_errors.handle("ticks/life.ledger_tick", _e374)
                late_days = 0
            if late_days > max_late_days:
                continue  # 逾期太久：她自己心里记着就行，不必拿它吵他
            kept.append(item)
        items = kept
        if not items:
            self.store.state["ledger_notified"] = {"date": today_key, "ids": []}
            self._save_state()
            return out
        lines = []
        for item in items[:3]:
            due = str(item.get("due") or "")
            late = ""
            try:
                if due:
                    delta = (now.date() - date.fromisoformat(due[:10])).days
                    late = f"（已经过了 {delta} 天）" if delta > 0 else "（就是今天）"
            except Exception as _e392:  # noqa: BLE001
                safe_errors.handle("ticks/life.ledger_tick", _e392)
                late = ""
            lines.append(f"{str(item.get('text') or '')[:60]}{late}")
        body = "；".join(lines)
        asked = self._one_liner(
            f"你跟阿明之间记着这事，到日子了：{body}。"
            "用一句话自然提一下（像突然想起来那样），1 句，别像备忘录、别提'打算/备忘'这种词。",
            "",
        ) or f"（小声）{body}…这事我还记着呢，你别嫌我唠叨"

        ok = False
        try:
            ok = bool(self._send_plain(self.owner_qq, asked, proactive=True, kind="ledger"))
        except Exception as exc:  # noqa: BLE001
            log.warning("提醒约定失败：%s: %s", type(exc).__name__, exc)
        if ok:
            out["reminded"] = 1
            turn_trace.note("ledger", body[:80])
        for item in items[:3]:
            iid = str(item.get("id") or "")
            if iid:
                counts[iid] = int(counts.get(iid) or 0) + 1
        if ok and items:
            first = items[0]
            # 他说"已经给了/收到了"之类就把这条结掉（下一步 _ledger_ack 用）
            self.store.state["ledger_await"] = {
                "id": str(first.get("id") or ""),
                "text": str(first.get("text") or "")[:60],
                "at": now.isoformat(timespec="seconds"),
            }
        self.store.state["ledger_notified"] = {
            "date": today_key,
            "ids": [str(item.get("id") or "") for item in items[:3]],
            "sent": ok,
        }
        self._save_state()
        return out

    def play_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """自动玩游戏已按主人要求删除，不再保留任何实际执行路径。"""
        return {"ok": True, "skipped": "自动玩游戏已删除"}

    def body_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """身体自动动作：只在主人真的离开、非敏感、非全屏时偶尔动一下。"""
        body = getattr(self, "pet_body", None)
        if body is None:
            return {"ok": True, "skipped": "没有身体层"}
        try:
            result = body.tick(now)
            if not result.get("ok") and result.get("error"):
                log.debug("身体自动动作没做成：%s", result.get("error"))
            return result
        except Exception as exc:  # noqa: BLE001
            log.debug("身体 tick 失败：%s", exc)
            return {"ok": False, "error": str(exc)}

