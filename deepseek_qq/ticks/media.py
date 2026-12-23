"""她的定时任务：media 这一域（从 brain_ticks.py 拆出来，方法体未改）。"""
from __future__ import annotations

from .. import safe_errors

from ..brain_ticks import (  # noqa: F401 —— 常量/工具都还在原文件
    Any,
    _parse_three_lines,
    datetime,
    log,
    make_share,
    parse_iso,
    random,
    turn_trace,
)


class TicksMedia:
    """media 相关的定时任务。"""

    def _bili_learn_quota_left(self, now: datetime) -> int:
        conf = self.cfg.get("bot.bili_learn", {}) or {}
        per_day = int(conf.get("per_day", 3))
        if per_day <= 0:
            return 10**6   # 0 = 不限
        daily = self.store.state.setdefault("daily", {})
        return max(0, per_day - int(daily.get("bili_learn", 0)))

    def _bili_learn_by_query(self, topic: str) -> dict[str, Any]:
        """指定话题学一轮（命令 /去学 <话题> 用），不走心情和间隔闸。"""
        learn = getattr(self, "bili_learn", None)
        if learn is None or not learn.available():
            return {"ok": False, "reason": "B站通道不可用"}
        topic = str(topic or "").strip()[:60]
        if not topic:
            return {"ok": False, "reason": "学什么？给个话题"}
        learned = learn.learn(topic)
        if not learned.get("ok"):
            return {"ok": False, "reason": learned.get("error"), "topic": topic}
        digest = self._bili_learn_digest(topic, learned)
        video = learned.get("video") or {}
        bank = getattr(self.store, "bank", None)
        try:
            if bank is not None and digest.get("summary"):
                bank.add_knowledge(topic=topic, summary=digest["summary"], source="b站学习", importance=0.62)
            if bank is not None and digest.get("insight"):
                bank.add_journal(digest["insight"])
        except Exception as exc:  # noqa: BLE001
            log.warning("命令学习写记忆失败：%s", exc)
            digest["memory_error"] = str(exc)[:200]
        if digest.get("idea"):
            try:
                self.mind._merge_goals([{"text": f"想给自己加：{digest['idea']}", "drive": "competence"}],
                                       datetime.now())
            except Exception as exc:  # noqa: BLE001
                log.warning("把学习到的想法挂成愿望失败：%s", exc)
        # 2026-11-15 第 7 批：学东西也记账（以前只在记忆里留下痕迹）
        try:
            self.act_bus().emit(
                "learn",
                object=str(video.get("title") or topic)[:60],
                result="ok" if not digest.get("memory_error") else "fail",
                summary=f"学了「{topic[:24]}」，记住要点 {len(str(digest.get('summary') or ''))} 字",
                source="bili_learn",
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("学习没记进总线：%s", exc)
        return {
            "ok": not digest.get("memory_error"),
            "topic": topic,
            "video": video,
            "digest": digest,
            "memory_error": digest.get("memory_error") or "",
        }

    def _bili_learn_digest(self, topic: str, learned: dict) -> dict:
        """让她用自己的话总结：要点 + 自己的感想 + 有没有冒出新想法（可能用来改自己）。"""
        material = str(learned.get("material") or "")[: int((self.cfg.get("bot.bili_learn", {}) or {}).get("max_material_chars", 5000))]
        video = learned.get("video") or {}
        guide = (
            "你把下面这条 B 站视频**看完了**（下面是读到的完整内容，可能还带弹幕和评论区），"
            "用你自己的话回三行，每行按固定词开头，只回这三行，不要解释、不要 JSON、不要引号：\n"
            "要点：（三句话以内说清它讲了什么）\n"
            "想法：（看完最戳你的是什么 + 你的判断，第一人称，一两句，别复述要点）\n"
            "改进：（如果让你想到可以给自己加什么能力/改进自己，写一句；没有就写「无」）\n\n"
            f"视频：《{video.get('title', '')}》 UP：{video.get('author', '')}\n"
            f"你当时在意的点：{topic}\n"
            f"读到的内容：\n{material}"
        )
        data: dict[str, Any] = {}
        llm = self._learn_llm() or getattr(self, "brain_llm", None) or getattr(self, "llm", None)
        log.info("学习总结开始：材料 %s 字，llm=%s", len(material), type(llm).__name__ if llm else "None")
        # 这类 JSON 任务不需要"想"，开着思考反而会把 max_tokens 吃空，所以直接关掉
        attempts = [
            {"reasoning_effort": "off", "max_tokens": 900},
            {"reasoning_effort": "off", "max_tokens": 1400, "slim": True},
        ]
        for attempt in attempts:
            if llm is None:
                log.warning("学习总结：没有可用的模型对象")
                break
            log.info("学习总结第 %s 次调用（max_tokens=%s）", attempts.index(attempt) + 1, attempt["max_tokens"])
            prompt = guide if not attempt.get("slim") else guide[:1200]
            try:
                raw = llm.chat(
                    [{"role": "user", "content": prompt}],
                    purpose="bili_learn_digest",
                    json_mode=False,
                    temperature=0.6,
                    max_tokens=int(attempt["max_tokens"]),
                    reasoning_effort=str(attempt["reasoning_effort"]),
                )
                parsed = _parse_three_lines(raw)
                if parsed.get("summary"):
                    data = parsed
                    break
                log.info("学习总结没拿到要点（第 %s 次）：%s", attempts.index(attempt) + 1, str(raw)[:80])
                self.store.state["bili_learn_diag"] = {
                    "at": datetime.now().isoformat(timespec="seconds"),
                    "attempt": attempts.index(attempt) + 1,
                    "problem": "parse-empty",
                    "raw": str(raw)[:400],
                }
            except Exception as exc:  # noqa: BLE001
                log.warning("整理 B站学习内容失败（第 %s 次）：%s",
                            attempts.index(attempt) + 1, exc)
                self.store.state["bili_learn_diag"] = {
                    "at": datetime.now().isoformat(timespec="seconds"),
                    "attempt": attempts.index(attempt) + 1,
                    "problem": f"{type(exc).__name__}: {exc}"[:300],
                }
        summary = str(data.get("summary") or "").strip()
        digested = True
        if not summary:
            # 兜底：至少把读到的东西压成一句，别让她"学了个空"
            # 但要标出来这不是真知识（下面写知识库时会跳过，"模型没总结出来"别当知识存）
            compressed = " ".join(material.split())[:180]
            summary = f"（模型没总结出来，先把读到的记下）{compressed}" if compressed else ""
            digested = False
        return {
            "summary": summary[:400],
            "digested": digested,
            "insight": str(data.get("insight") or "").strip()[:300],
            "idea": str(data.get("idea") or "").strip()[:200],
        }

    def _bili_watch_step(self, now: datetime, want: int = 4) -> dict[str, Any]:
        """看视频的一步（像人，不是一眼看完）：

        - 没在看 → 从推荐流挑一条开看（一次性抓好字幕/弹幕/评论，之后分段推进）；
        - 在看 → 按"真实过去的时间"往前看一段；
        - 没看完 → `pending=True`：只记进度、写一句"正在看"的念头，**不总结、不分享**；
        - 看完（≥95%）→ 交出完整材料（全文 + 弹幕 + 评论区）给上层写观后感。
        """
        watch = getattr(self, "bili_watch", None)
        feed = getattr(self, "bili_feed", None)
        if watch is None or feed is None:
            return {"ok": False, "error": "看视频的通道没准备好"}
        # 她说过要睡/关屏/别刷了 → 这条正在看的可以看完，但**别开新的**（这是"她的话约束她做的事"）
        rest_until = parse_iso(self.store.state.get("bili_rest_until"))
        if rest_until and now < rest_until and watch.current() is None:
            return {"ok": False, "error": "她说过要休息，先不刷新的了"}
        started_new = False
        cur = watch.current()
        if cur is None:
            interests = self._feed_interests()
            try:
                session = feed.browse(interests, want=max(2, int(want)))
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("ticks/media._bili_watch_step", exc)
                return {"ok": False, "error": f"拉流失败：{exc}"}
            videos = list(session.get("videos") or [])
            if not videos:
                return {"ok": False, "error": "这轮没刷到合适的（可能都看过了）"}
            video = videos[0]
            detail: dict[str, Any] = {}
            try:
                detail = feed.watch(video)      # 字幕 + 评论 + 弹幕，一次抓齐
            except Exception as exc:  # noqa: BLE001
                log.info("取视频材料失败（%s）：%s", video.get("bvid"), exc)
            subs = str(detail.get("material") or "")
            minutes = 0.0
            try:
                minutes = float(feed.learn.minutes_of(str(video.get("duration") or "")))
            except Exception as _e182:  # noqa: BLE001
                safe_errors.handle("ticks/media._bili_watch_step", _e182)
                minutes = 0.0
            if minutes <= 0:
                # 排行榜/热门返回里常常没有时长 → 直接问一次视频详情，别拿 8 分钟糊弄
                try:
                    info = feed.learn.info(str(video.get("bvid") or ""))
                    for key in ("duration", "length"):
                        minutes = float(feed.learn.minutes_of(str(info.get(key) or "")))
                        if minutes:
                            break
                    if not video.get("author") and info.get("author"):
                        video["author"] = str(info.get("author"))
                except Exception as exc:  # noqa: BLE001
                    log.debug("取时长失败：%s", exc)
            watch.start(
                video,
                subtitles=subs if detail.get("from_subtitle") else "",
                danmaku=detail.get("danmaku") or [],
                comments=detail.get("comments") or [],
                total_minutes=minutes, now=now,
            )
            started_new = True
            self._note_feed_row(now, video, ",".join(session.get("sources") or []),
                                watched=False, pct=0,
                                comments=len(detail.get("comments") or []),
                                danmaku=len(detail.get("danmaku") or []),
                                skim=videos[1:4])

        try:
            step = watch.advance(now)
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("ticks/media._bili_watch_step", exc)
            return {"ok": False, "error": f"推进观看进度失败：{exc}"}
        cur = watch.current() or {}
        pct = int(step.get("pct") or 0)
        video = {k: cur.get(k) for k in ("bvid", "title", "author", "source")}
        topic = (str(cur.get("title") or "").strip() or "B站上刷到的")[:40]

        if not step.get("done"):
            # 还没看完：只留个"正在看"的状态（面板看得到，mind 的提示词也会读到）
            self.store.state["bili_watching"] = {
                "bvid": video.get("bvid"), "title": video.get("title"),
                "pct": pct, "seen_minutes": step.get("seen_minutes"),
                "total_minutes": step.get("total_minutes"),
                # 这一轮**真的看到的那段字幕**：以前算出来就扔了，
                # 于是"她在看视频"这件事对她自己来说也是空的。
                "last_read": str(step.get("read") or "")[:600],
                "at": now.isoformat(timespec="seconds"),
            }
            try:
                self.store.add_thought(f"正在看《{video.get('title')}》，看到 {pct}%")
            except Exception as _e232:  # noqa: BLE001
                safe_errors.handle("ticks/media._bili_watch_step", _e232)
                pass
            log.info("还在看《%s》：%s%%（%s/%s 分钟）", str(video.get("title"))[:20], pct,
                     step.get("seen_minutes"), step.get("total_minutes"))
            return {"ok": True, "pending": True, "pct": pct, "video": video,
                    "topic": topic, "started": started_new}

        fin = watch.finish()
        material = str(fin.get("material") or "")
        danmaku = list(fin.get("danmaku") or [])
        comments = list(fin.get("comments") or [])
        if danmaku:
            material += "\n\n弹幕里在说：" + "、".join(danmaku[:15])
        if comments:
            material += "\n\n评论区（别人怎么看）：\n" + "\n".join(f"· {c}" for c in comments[:8])
        video = fin.get("video") or video
        topic = (str(video.get("title") or "").strip() or topic)[:40]
        # 画面：看完这条也真看一眼，别只把字读完了事。
        frames = ""
        vconf = {}
        try:
            vconf = (self.cfg.get("bot.bili_feed", {}) or {}).get("vision", {}) or {}
        except Exception as _e254:  # noqa: BLE001
            safe_errors.handle("ticks/media._bili_watch_step", _e254)
            vconf = {}
        if vconf.get("on_watch_finish", True):
            try:
                frames = str(self._bili_frame_summary(str(video.get("bvid") or "")) or "")
            except Exception as exc:  # noqa: BLE001
                log.debug("看画面失败（%s）：%s", video.get("bvid"), exc)
        if frames:
            material += "\n\n画面（你真看到的）：\n" + frames
        # 看完 → 把**内容**存成笔记（字幕全文 + 弹幕 + 评论）。
        # 记忆里只留一句要点，撑不住"他过两天问细节"。
        try:
            learn = getattr(self, "bili_learn", None)
            if learn is not None:
                learn.save_note(
                    str(video.get("bvid") or ""),
                    title=str(video.get("title") or ""),
                    author=str(video.get("author") or ""),
                    minutes=float(fin.get("total_minutes") or 0),
                    subtitle=str(fin.get("material") or ""),
                    frames=frames,
                    danmaku=danmaku[:20],
                    comments=comments[:8],
                )
        except Exception as exc:  # noqa: BLE001
            log.debug("存视频笔记失败（%s）：%s", video.get("bvid"), exc)
        self.store.state["bili_watching"] = {}
        self._note_feed_row(now, video, str(video.get("source") or ""), watched=True,
                            pct=100, comments=len(comments), danmaku=len(danmaku))
        viewings = int(fin.get("viewings") or 1)
        label = "看完了" if viewings <= 1 else f"第{viewings}遍也看完了"
        try:
            # 同一条视频的"正在看/看完了"只留最新一条；旧念头会让她把"看过"
            # 说成"还在看"，也可能把 rounds 当成重看次数。这里在写入源头清掉。
            self.store.add_thought(
                f"{label}《{video.get('title')}》",
                replace_prefixes=(f"正在看《{video.get('title')}》",
                                  f"看完了《{video.get('title')}》",
                                  f"第1遍也看完了《{video.get('title')}》"),
            )
        except Exception as _e285:  # noqa: BLE001
            safe_errors.handle("ticks/media._bili_watch_step", _e285)
            pass
        log.info("看完了《%s》：%.1f 分钟，%s 轮（第%s遍）", str(video.get("title"))[:20],
                 float(fin.get("total_minutes") or 0), fin.get("rounds"), viewings)
        return {
            "ok": True,
            "pending": False,
            "pct": 100,
            "topic": topic,
            "video": video,
            "source": str(video.get("source") or "watch"),
            "learned": {
                "ok": True, "topic": topic, "video": video,
                "material": material[:12000],
                "from_subtitle": True,
                "comments": comments,
                "danmaku": danmaku,
                "complete": True,
                "watch_rounds": fin.get("rounds"),
                "viewings": int(fin.get("viewings") or 1),
                "total_minutes": fin.get("total_minutes"),
                "skim": [],
            },
        }

    def bili_learn_tick(self, now: datetime | None = None, force: bool = False,
                        topic: str = "") -> dict[str, Any]:
        """她去 B 站"刷"一轮（默认）；给了 topic 才是"搜一轮"。force=True 时不看间隔和心情闸。

        2026-10-29 改：默认不再是"想个关键词去搜"，而是 `bili_feed.browse()` 拉推荐流
        （排行榜/热门/每周必看/热搜/收藏夹/追UP），像人一样划过几条、挑一条真看。
        """
        conf = self.cfg.get("bot.bili_learn", {}) or {}
        learn = getattr(self, "bili_learn", None)
        if not bool(conf.get("enabled", True)) or learn is None or not learn.available():
            return {"ok": False, "reason": "学习通道没开或不可用"}
        now = now or datetime.now()
        # 她自己定时刷的时候，睡着就不刷；但**他明确让她去刷**（/去学、面板按一下）就照刷，
        # 反正分享会走外发闸，睡着了只会攒着（browsing ≠ 打扰他）。
        if self._sleep_active(now) and not force:
            return {"ok": False, "reason": "她在睡"}
        if not force:
            if self._bili_learn_quota_left(now) <= 0:
                return {"ok": False, "reason": "今天学够了"}
            last = parse_iso(self.store.state.get("bili_learn_at"))
            gap = float(conf.get("min_gap_minutes", 90))
            if gap > 0 and last and (now - last).total_seconds() < gap * 60:
                return {"ok": False, "reason": "刚学过，等一下"}
            mood = self.store.state.get("mood") or {}
            energy = float(mood.get("energy", 0.6) or 0.6)
            if energy < float(conf.get("min_energy", 0.35)):
                return {"ok": False, "reason": "没精力"}
            curiosity = 0.0
            try:
                curiosity = float((self.store.state.get("drives") or {}).get("levels", {}).get("好奇", 0) or 0)
            except Exception as _e339:  # noqa: BLE001
                safe_errors.handle("ticks/media.bili_learn_tick", _e339)
                curiosity = 0.0
            if curiosity and curiosity < float(conf.get("curiosity_drive_min", 0.45)):
                return {"ok": False, "reason": "这会儿不好奇"}

        topic = str(topic or "").strip()
        if topic:
            # 他明确让她搜某个东西（/去学 <话题>）
            log.info("她要去 B 站搜：%s", topic)
            learned = learn.learn(topic)
            source = "search"
        else:
            # 默认：自己刷——拉推荐流、**分段看完**一条（不是一眼扫完）
            got = self._bili_watch_step(now)
            if not got.get("ok"):
                log.info("这轮没刷成：%s", got.get("error"))
                return {"ok": False, "reason": got.get("error")}
            if got.get("pending"):
                # 还在看：这一轮只推进进度，不总结、不分享（人也是看完了才说感受）
                self._save_state()
                return {"ok": True, "watching": True, "pct": got.get("pct"),
                        "topic": got.get("topic"), "video": got.get("video"),
                        "digest": {}, "recorded": {}, "shared": False}
            learned = got.get("learned") or {}
            topic = str(got.get("topic") or "")
            source = str(got.get("source") or "watch")
        if not learned.get("ok"):
            log.info("这轮没学成：%s", learned.get("error"))
            return {"ok": False, "reason": learned.get("error"), "topic": topic}

        digest = self._bili_learn_digest(topic, learned)
        try:
            digest["viewings"] = max(1, int(learned.get("viewings") or 1))
        except (TypeError, ValueError):
            digest["viewings"] = 1
        video = learned.get("video") or {}
        bank = getattr(self.store, "bank", None)
        recorded = {"knowledge": False, "episode": False, "journal": False}
        try:
            # 只有"真总结出来了"才进知识库；模型没总结出来的原始文本别当知识（会污染检索）
            if bank is not None and digest.get("summary") and digest.get("digested", True):
                recorded["knowledge"] = bool(bank.add_knowledge(
                    topic=topic, summary=digest["summary"], source="b站学习", importance=0.62))
            if bank is not None and digest.get("insight"):
                how = "看完了" if learned.get("complete") else "看了"
                recorded["episode"] = bool(bank.add_episode(
                    f"在B站{how}《{video.get('title', '')}》，学到：{digest['summary'][:120]}",
                    topics=[topic], importance=0.55, kind="learning",
                    origin="bili"))
                recorded["journal"] = bool(bank.add_journal(digest["insight"]))
        except Exception as exc:  # noqa: BLE001
            log.warning("学习内容写进记忆失败：%s", exc)

        # —— 跨系统联动：知识涨了、兴趣浓了、心情好了、驱力被安抚、自己也记了一笔
        try:
            from .. import linker

            via = linker.learn(self, topic, digest, video, now)
            log.info("学习联动：%s", ", ".join(f"{k}={v}" for k, v in via.items())[:160])
        except Exception as exc:  # noqa: BLE001
            log.warning("学习联动失败：%s", exc)

        idea = digest.get("idea") or ""
        if idea and len(idea) >= 6:
            try:
                self.mind._merge_goals([{"text": f"想给自己加：{idea}", "drive": "competence"}], now)
                log.info("学习冒出一个想法，已放进她的目标：%s", idea[:60])
            except Exception as exc:  # noqa: BLE001
                log.warning("想法写进目标失败：%s", exc)
            # —— 真去改：过安全闸（次数/间隔/正在施工），通过就交给施工队
            try:
                from .. import linker

                out = linker.propose(self, idea, topic, now)
                if out.get("ok"):
                    log.info("照学到的改了：%s", str(out.get("intent"))[:80])
                elif out.get("reason"):
                    log.info("这次先不改自己：%s", out["reason"])
            except Exception as exc:  # noqa: BLE001
                log.warning("按学到的改自己出错：%s", exc)

        self.store.state["bili_learn_at"] = now.isoformat(timespec="seconds")
        self.store.bump("bili_learn", now)
        history = list(self.store.state.get("bili_learn_log") or [])
        history.append({"at": now.isoformat(timespec="seconds"), "topic": topic, "via": source,
                        "bvid": video.get("bvid"), "title": video.get("title"),
                        "author": video.get("author"), "from_feed": source != "search",
                        "viewings": int(digest.get("viewings") or 1),
                        "summary": digest.get("summary", "")[:160], "idea": idea})
        self.store.state["bili_learn_log"] = history[-30:]
        self._save_state()

        shared = False
        if self.owner_qq:
            share_conf = float(conf.get("share_chance", 0.6))
            share_cap = int(conf.get("share_per_day", 2))
            share_used = int((self.store.state.get("daily") or {}).get("bili_share", 0))
            # 0 = 不限；别用 0 直接去减，那会算成负数导致永远不分享
            share_left = 10 ** 6 if share_cap <= 0 else max(0, share_cap - share_used)
            if force or (random.random() < share_conf and share_left > 0):
                text = self._bili_learn_share(topic, video, digest)
                if text:
                    # ⚠️ 走外发闸：她在睡/安静时段就排队，醒来再补一句（以前直发，
                    # 结果他睡着了还收到 B 站链接——2026-10-29 修）
                    outbound = getattr(self, "outbound", None)
                    sent = True
                    try:
                        if outbound is not None:
                            sent = outbound.send(text, kind="bili_share",
                                                meta={"bvid": video.get("bvid"), "from": source})
                        else:
                            self._send_owner_plain(text)
                        self.store.bump("bili_share", now)
                        shared = bool(sent)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("分享学习成果失败：%s", exc)
        # —— B 站侧的分享：她真的刷到好东西时，在 B 站里也"告诉"阿明 ——
        # 私信一条（偶发），或在视频评论区 @ 他。都走各自的每日配额。
        try:
            if shared and video.get("bvid") and random.random() < 0.5:
                share_txt = self._bili_learn_share(topic, video, digest) or ""
                bvid = str(video.get("bvid") or "")
                mode = random.choice(("dm", "at"))
                if mode == "dm":
                    out = self._bili_dm_owner(share_txt, reason=f"看了《{topic[:20]}》")
                    if out.get("ok"):
                        log.info("B站侧也私信分享了给他")
                else:
                    at_text = f"@梁-宇-凡 {share_txt}"
                    out = self._bili_at_owner(bvid, at_text)
                    if out.get("ok"):
                        log.info("B站侧也在评论区@了他（%s）", bvid)
        except Exception as exc:  # noqa: BLE001
            log.debug("B站侧分享失败（不影响QQ侧）：%s", exc)
        return {"ok": True, "topic": topic, "video": video, "digest": digest,
                "recorded": recorded, "shared": shared, "via": source}

    def _bili_voice_ctx(self, topic: str = "") -> dict[str, Any]:
        """她现在是什么状态。分享要带感情，靠的就是这几项。"""
        state = self.store.state
        mood = state.get("mood") or {}
        label = str(mood.get("label") or "")
        drive_note = ""
        levels = (state.get("drives") or {}).get("levels") or {}
        try:
            if levels:
                name, level = max(levels.items(), key=lambda kv: float(kv[1] or 0))
                if float(level or 0) >= 0.4:
                    drive_note = f"{name}的劲儿上来了（{float(level):.2f}）"
        except Exception as _e483:  # noqa: BLE001
            safe_errors.handle("ticks/media._bili_voice_ctx", _e483)
            drive_note = ""
        thought = ""
        thoughts = state.get("thoughts") or []
        if thoughts:
            last = thoughts[-1]
            thought = str(last.get("text") if isinstance(last, dict) else last)[:60]
        human = state.get("human") or {}
        recent = ""
        log_rows = state.get("bili_learn_log") or []
        if log_rows and isinstance(log_rows[-1], dict):
            recent = str(log_rows[-1].get("topic") or "")
        # 态度：分享是要"发给他的"，她此刻对他什么态度，文案就不该是同一个调子
        att_note = ""
        try:
            att = self.attitudes.effective(self.owner_qq, self.persona, state)
            warmth = float(att.get("warmth", 0.55) or 0.55)
            patience = float(att.get("patience", 0.55) or 0.55)
            if warmth >= 0.8 and patience > 0.5:
                att_note = f"你现在跟{self.owner_name or '他'}很黏，语气可以亲近点"
            elif patience <= 0.3:
                att_note = "你现在有点懒得理人，句子短一点，别撒娇"
            elif float(att.get("anger", 0) or 0) >= 40:
                att_note = "你心里还有点不痛快，冲一点也别硬装"
        except Exception as _e507:  # noqa: BLE001
            safe_errors.handle("ticks/media._bili_voice_ctx", _e507)
            att_note = ""
        return {
            "topic": topic,
            "mood": label,
            "drive": drive_note,
            "thought": thought,
            "owner_name": self.owner_name or "他",
            "call_owner": self._owner_call(),
            "closeness": human.get("relationship_depth"),
            "recent_topic": recent,
            "attitude": att_note,
        }

    def _bili_learn_share(self, topic: str, video: dict, digest: dict) -> str:
        """她自己的话分享一条片子：短、有情绪；链接另起一行。"""
        conf = self.cfg.get("bot.bili_voice", {}) or {}
        if not bool(conf.get("enabled", True)):
            return ""
        limit = int(conf.get("share_max_chars", 60))
        out = make_share(self._learn_llm(), self._bili_voice_ctx(topic), video, digest, limit=limit)
        text = str(out.get("text") or "").strip()
        if not text:
            return ""
        try:
            self.store.state["bili_voice_last"] = {
                "at": datetime.now().isoformat(timespec="seconds"),
                "kind": "share",
                "text": text,
                "ok": bool(out.get("ok")),
                "problems": out.get("problems") or [],
                "topic": topic,
                "viewings": int(digest.get("viewings") or 1),
            }
            self._save_state()
        except Exception as _e541:  # noqa: BLE001
            safe_errors.handle("ticks/media._bili_learn_share", _e541)
            pass
        if out.get("link") and bool(conf.get("with_link", True)):
            return f"{text}\n{out['link']}"
        return text

    def bili_follow_tick(self, now: datetime | None = None) -> dict:
        """她记着的 UP 主更新了 —— 自己去看看，再顺口跟他说一句。

        第一次查某个 UP 只记基线不播报（不然一加就"他更新了"，很假）；
        一天最多吵他 `max_per_day` 次。
        """
        now = now or datetime.now()
        out: dict = {"ok": True}
        conf = self.cfg.get("bot.bili_follow", {}) or {}
        if not conf.get("enabled", True):
            out["skipped"] = "关着"
            return out
        follow = getattr(self, "bili_follow", None)
        if follow is None:
            out["skipped"] = "没接上"
            return out
        try:
            result = follow.tick(max_ups=int(conf.get("max_ups_per_tick", 2) or 2), now=now)
        except Exception as exc:  # noqa: BLE001
            log.warning("追更失败：%s: %s", type(exc).__name__, exc)
            out["error"] = str(exc)
            return out
        out["checked"] = result.get("checked")
        found = result.get("found") or []
        if not found:
            return out
        state = self.store.state
        mark = state.get("bili_follow_notify")
        if not isinstance(mark, dict):
            mark = {}
            state["bili_follow_notify"] = mark
        today_key = now.date().isoformat()
        if mark.get("date") != today_key:
            mark.clear()
            mark.update({"date": today_key, "count": 0})
        limit = int(conf.get("max_per_day", 2) or 2)
        sent = 0
        for item in found:
            if int(mark.get("count", 0) or 0) >= limit:
                break
            name = str(item.get("name") or "那个 UP 主").strip()
            title = str(item.get("title") or "").strip()[:50]
            line = self._one_liner(
                f"{name} 更新了《{title}》，你有点高兴，随口跟他说一句让他也知道，"
                "1 句，别提链接、别像转发通知。",
                f"喂，{name} 更新了，我先替你看。",
            )
            ok = False
            try:
                ok = bool(self._send_plain(self.owner_qq, line, proactive=True, kind="bili_follow"))
            except Exception as exc:  # noqa: BLE001
                log.warning("追更播报失败：%s: %s", type(exc).__name__, exc)
            if ok:
                sent += 1
                mark["count"] = int(mark.get("count", 0) or 0) + 1
                turn_trace.note("bili_follow", str(item.get("bvid") or ""))
        if sent:
            out["sent"] = sent
            self._save_state()
        return out

    def qzone_read_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """去 QQ 空间看看有什么新东西，记进记忆（只读，2026-11-12 写接口全不通）。"""
        now = now or datetime.now()
        conf = self.cfg.get("bot.qzone", {}) or {}
        if not bool(conf.get("enabled", False)):
            return {"ok": True, "skipped": "空间通道是关着的"}
        try:
            channel = self.qzone_read_channel()
            result = channel.run(now)
            turn_trace.note("qzone", {k: result.get(k) for k in ("ok", "saved", "errors")})
            if result.get("saved"):
                log.info("空间看见 %d 条新的，记进记忆了", result["saved"])
            # 2026-11-15 第 7 批：上空间也是一件"她做的事"，进总线才在面板上看得见。
            # v5.1：如果这一趟既没看见新东西也没记下东西，就不写“看了 0 条”的空动作，
            # 避免调度器每 20 分钟往生活流里灌一条无意义记录。
            if int(result.get("saved") or 0) or int(result.get("seen") or 0):
                try:
                    self.act_bus().emit(
                        "touch_qzone",
                        object=f"看了 {result.get('seen') or 0} 条",
                        result="ok" if result.get("ok") else "fail",
                        summary=f"上空间看了看，新记下 {int(result.get('saved') or 0)} 条",
                        source="qzone_read_tick",
                    )
                except Exception as exc:  # noqa: BLE001
                    log.debug("上空间没记进总线：%s", exc)
            return result
        except Exception as exc:  # noqa: BLE001 - 定时任务不能把主循环带下去
            log.warning("上空间看看失败：%s", exc)
            return {"ok": False, "error": str(exc)}

    def qzone_read_channel(self):
        """空间通道（单例）。她自己的 QQ 从 config 里取，取不到就不动。"""
        channel = getattr(self, "_qzone_read_channel", None)
        if channel is not None:
            return channel
        from .. import qzone_channel as module

        uin = str((self.cfg.get("bot.qzone", {}) or {}).get("uin", "") or "")
        channel = module.QzoneChannel(
            lambda: self.cfg.get("bot.qzone", {}) or {},
            self.cfg.data_dir,
            self.onebot,
            memory_hub=getattr(self, "memory_hub", None),
            people=getattr(self.store, "people", None),
            uin=uin,
        )
        self._qzone_read_channel = channel
        return channel
