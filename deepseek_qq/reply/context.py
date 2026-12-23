"""回复流水：context 这一块（从 brain_reply.py 整块搬出，方法体未改）。"""
from __future__ import annotations

from .. import safe_errors

import logging

from ..brain_reply import (  # noqa: F401 —— 模块级常量/工具还在原文件
    Any,
    LLMError,
    MessageEvent,
    Path,
    _looks_rest,
    _text_close,
    clean_reply,
    datetime,
    has_overlap,
    hashlib,
    log,
    parse_iso,
    random,
    re,
    recall_mod,
    time,
    timedelta,
    turn_trace,
)


class ReplyContext:
    """context。"""

    def _note_social_feedback(self, event: MessageEvent) -> None:
        """把"他这句话是冷的还是暖的"变成她心里的变化。

        这些钩子（`psychology.owner_cold_words`、`cognition.feel_embarrassed/
        relieve_guilt/esteem_recovered/saw_immoral`）以前写在模块里**没有任何调用者**，
        等于她的安全感/内疚/羞耻/自尊全是死的。这里把它们接进真实对话。
        """
        text = str(getattr(event, "text", "") or "")
        if not text:
            return
        try:
            if any(w in text for w in self._COLD_WORDS):
                self.psychology.owner_cold_words()
            # 他让我去睡/休息/别刷了 → B 站系统收敛
            self._note_rest_intent(text)
            if any(w in text for w in self._FORGIVE_WORDS):
                self.cognition.relieve_guilt(True)
                self.cognition.esteem_recovered()
            if any(w in text for w in self._PRAISE_WORDS) and len(text) <= 40:
                line = self.cognition.feel_embarrassed()
                if line:
                    self.store.state["recent_embarrass"] = {
                        "at": datetime.now().isoformat(timespec="seconds"), "line": line[:60]}
            hit = self.cognition.violates_values(text)
            if hit:
                self.cognition.saw_immoral(text)
                self.store.state["value_conflict"] = {
                    "at": datetime.now().isoformat(timespec="seconds"), "what": str(hit)[:80]}
        except Exception as exc:  # noqa: BLE001
            log.debug("记账情绪反馈失败：%s", exc)

    def _fit_system(self, system_text: str) -> tuple[str, dict]:
        """system 也领额度（`bot.prompt.budget.system`，默认 6500）。

        以前这里只记账不截：人设哪天胖回 8 千字，预算器只会说"超了"却照发。
        现在超了就按体面断点截尾巴，并记进 trace；没超原样返回（前缀缓存不受影响）。
        """
        try:
            from .. import prompt_budget

            conf = self.cfg.get("bot.prompt", {}) or {}
            budget = int(prompt_budget.settings(conf)["system"])
            before = len(system_text)
            if budget <= 0 or before <= budget:
                return system_text, {"kept": before, "budget": budget, "trimmed": 0}
            out = prompt_budget.trim(system_text, budget)
            log.warning("system 提示词 %d 字，超过预算 %d，截到 %d", before, budget, len(out))
            return out, {"kept": len(out), "budget": budget, "trimmed": before - len(out)}
        except Exception as exc:  # noqa: BLE001
            log.debug("system 预算检查失败：%s", exc)
            return system_text, {"kept": len(system_text), "budget": 0, "trimmed": 0}

    def _registry_fit(self, lines, *, audience="all"):
        """第 3 批：把拼好的块过一遍提示词注册表（按块配额裁、记账、抓野块）。

        注册表只管"这一轮临时塞进去的块"；没登记的标题照样放行（不许静默吞她的内容），
        但会记进 `unknown` —— 面板「这一轮她看到了什么」和测试都能看到。
        """
        try:
            from .. import prompt_registry
        except Exception as exc:  # noqa: BLE001
            log.debug("提示词注册表没载入（照旧拼）：%s", exc)
            return list(lines), {"ok": False}
        table = prompt_registry.settings(self.cfg.get("bot.prompt", {}) or {})
        strict = bool((self.cfg.get("bot.prompt", {}) or {}).get("registry_strict", False))
        by_title = {v["title"]: v for v in table.values()}
        out, used, unknown, trimmed = [], {}, [], []
        for line in lines or []:
            text = str(line or "")
            if not text.strip():
                continue
            m = re.match(r"^\s*【([^】\n]{1,30})】", text)
            if not m:
                out.append(text)
                continue
            title = m.group(1)
            item = by_title.get(title)
            if item is None:
                if strict:
                    raise KeyError(f"提示词里有没登记的块：{title}（先去 prompt_registry.BLOCKS 登记）")
                unknown.append(title)
                out.append(text)
                continue
            already = used.get(item["key"], 0)
            left = max(0, int(item["budget"]) - already)
            body = prompt_registry._cut(text, left) if left else ""
            if not body:
                trimmed.append(item["key"])
                continue
            if len(body) < len(text.strip()):
                trimmed.append(item["key"])
            used[item["key"]] = already + len(body)
            out.append(body)
        stats = {"ok": True, "audience": audience, "blocks": len(used),
                 "chars": sum(len(x) for x in out), "used": used,
                 "unknown": unknown, "trimmed": sorted(set(trimmed))}
        # 记账失败不该影响她说话（纯观测字段，丢了只是面板少一行）
        self._prompt_registry_last = stats  # silent-ok: brain_reply.py 面板记账
        try:
            prompt_registry.note_last(stats)   # 面板读的是模块级这份（brain 对象拿不到）
        except Exception as exc:  # noqa: BLE001
            log.debug("注册表记账没落下来：%s", exc)
        return out, stats

    def _budget_pieces(self, parts: dict, *, system_text: str = ""):
        """按提示词预算把这一轮的各块截到位，返回 (拼好的行, 记账)。

        只截尾巴、只丢最不重要的末尾块，不改任何一句话。配置 `bot.prompt.budget`：
        system 6500 / volatile 2200 / extra 2400 / act 600 / 总 12000。
        """
        try:
            from .. import prompt_budget

            conf = self.cfg.get("bot.prompt", {}) or {}
            got = prompt_budget.assemble(parts, cfg=conf, system_chars=len(system_text or ""))
            report = dict(got.get("report") or {})
            if system_text:
                report["system"] = {
                    "kept": len(system_text),
                    "budget": prompt_budget.settings(conf)["system"],
                    "trimmed": False,
                }
            fitted, stats = self._registry_fit(got.get("lines") or [], audience="all")
            return fitted, {
                "registry": stats,
                "total": got.get("total"),
                "limit": got.get("limit"),
                "over": got.get("over"),
                "shed": got.get("shed"),
                "slots": {
                    k: {"raw": v.get("raw"), "kept": v.get("kept"), "trimmed": v.get("trimmed")}
                    for k, v in report.items()
                },
            }
        except Exception as exc:  # noqa: BLE001
            log.debug("提示词预算器没跑起来（照旧拼）：%s", exc)
            flat: list[str] = []
            for value in parts.values():
                for chunk in ([value] if isinstance(value, str) else (value or [])):
                    if str(chunk or "").strip():
                        flat.append(str(chunk).strip())
            return flat, {"fallback": True}

    def _maybe_recall(self, event: MessageEvent) -> bool:
        """他说「你编的吧/说错了/撤回」—— 把刚才那句真撤回来，然后重新说。

        返回 True 表示这条到此为止，返回 False 让正常回复继续（只是把提示
        塞进她这一轮的输入里，让她用原来那句话的语气改口）。
        """
        book = getattr(self, "recall_book", None)
        if book is None or not book.enabled():
            return False
        text = str(event.text or "")
        if not recall_mod.wants_recall(text):
            return False
        key = recall_mod.key_for(
            group_id=int(event.group_id or 0) if event.is_group else 0,
            user_id=int(event.user_id or 0),
        )
        entry = book.last(key)
        if not entry:
            return False
        to = int(entry.get("to") or 0)
        if int(event.user_id or 0) != to and not self._is_owner(event.user_id):
            return False
        if not book.spend(key):
            log.info("撤回额度用完了，这次不回：%s", key)
            return False
        gone = []
        for mid in list(entry.get("ids") or []):
            try:
                self.onebot.delete_msg(int(str(mid)))
                gone.append(str(mid))
            except Exception as exc:  # noqa: BLE001
                log.info("撤回 %s 失败：%s", mid, exc)
        book.drop(key)
        book.log(key, entry, why=text[:60])
        try:
            turn_trace.note(
                "recall",
                {"key": key, "ids": gone, "said": str(entry.get("text") or "")[:80]},
            )
        except Exception as _e206:  # noqa: BLE001
            safe_errors.handle("reply/context._maybe_recall", _e206)
            pass
        if not gone:
            return False
        # 别装没说过：把「我上一条撤回了」塞进这一轮的输入，让她接着改口
        event.text = recall_mod.recall_note() + text
        return False

    def _logic_retry(
        self,
        messages: list[dict[str, str]],
        reply: str,
        plan: dict[str, Any],
        max_chars: int,
    ) -> str:
        expected = str((plan or {}).get("direct_answer") or "").strip()
        bad_assumption = bool(re.search(r"你不是.{0,8}(吗|嘛)|你不是看到了|你不是知道", reply or ""))
        needs_answer = bool(plan and plan.get("is_question") and expected and not has_overlap(reply, expected))
        if not bad_assumption and not needs_answer:
            return reply
        # 中转站已经很慢了：这一轮要是等了太久，就不再追加一次整段重写，宁可先发出去
        budget_ms = int((self.cfg.get("bot.latency", {}) or {}).get("retry_budget_ms", 8000))
        spent_ms = int(getattr(self, "_turn_llm_ms", 0) or 0)
        if spent_ms and spent_ms > budget_ms:
            log.info("本轮已经花了 %.1f 秒，跳过重写直接发", spent_ms / 1000)
            return reply
        issue = "不要预设对方已经知道或看到，也不要用“你不是…吗”反问。" if bad_assumption else (
            "你刚才没有先回答对方真正问的问题。请重写：第一句直接回答，"
            f"核心是“{expected[:80]}”；然后再补一句态度，不要跑题、不要讲日常。"
        )
        retry = list(messages) + [{"role": "user", "content": issue}]
        try:
            # 重写同样是"说人话"，走 off：开思考会把 max_tokens 喂给推理、正文空回，
            # 这轮就白重写了（2026-11-17 实测，见 brain_reply 里同段注释）。
            raw = self.brain_llm.chat(
                retry, purpose="chat", temperature=0.7, reasoning_effort="off",
            )
            retried = clean_reply(raw, self.persona.get("name", ""), max_chars=max_chars)
            return retried or reply
        except LLMError:
            return reply

    def _capability_suffix(self, query: str) -> str:
        if not query or not self._CAPABILITY_Q.search(query):
            return ""
        keep = []
        if getattr(getattr(self, "bili_pond", None), "available", lambda: False)():
            keep.append("鱼塘（B站）")
        if getattr(getattr(self, "bili_learn", None), "available", lambda: False)():
            keep.append("自己抓B站页面")
        if not keep:
            return ""
        return (
            "\n\n（贴身提醒，不用复述：你确实能上 B 站学东西——"
            + "、".join(keep)
            + "；字幕能读，画面你自己抽 9 帧拼成一张看，只有声音听不见。"
            "所以别回答\"我学不了/我打不开B站/我看不到画面\"，要照实说你能读也能看。）"
        )

    def _ledger_context(self, now: datetime) -> str:
        """约定、纪念日、打算：到跟前了才提醒。空账本返回空字符串。"""
        ledger = getattr(self, "ledger", None)
        if ledger is None:
            return ""
        cfg_node = self.cfg.get("bot.life_ledger", {}) or {}
        if not cfg_node.get("enabled", True):
            return ""
        try:
            return ledger.context(
                now,
                max_items=int(cfg_node.get("context_items", 4)),
                days=int(cfg_node.get("context_days", 7)),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("约定账本拼装失败：%s: %s", type(exc).__name__, exc)
            return ""

    def _ledger_capture(self, text: str, now: datetime | None = None) -> list[dict[str, Any]]:
        """他说的话里带"约好/答应/纪念日/打算"就记一笔（重复的自动去重）。"""
        ledger = getattr(self, "ledger", None)
        if ledger is None or not text:
            return []
        cfg_node = self.cfg.get("bot.life_ledger", {}) or {}
        if not cfg_node.get("enabled", True):
            return []
        now = now or datetime.now()
        added: list[dict[str, Any]] = []
        try:
            existing = [str(i.get("text") or "") for i in ledger.items("open")]
            for cand in ledger.from_text(text, now):
                if cand.get("duplicate"):
                    continue
                # 他隔了几天换个说法再说一次同一件事：别记成两条
                if any(_text_close(str(cand.get("text") or ""), old) for old in existing):
                    continue
                item = ledger.add(
                    str(cand.get("kind") or "promise"),
                    str(cand.get("text") or ""),
                    due=cand.get("due"),
                    who=str(cand.get("who") or self.owner_name),
                    notes="从聊天里记的",
                    source=f"chat {now:%Y-%m-%d %H:%M}",
                )
                if item and not item.get("duplicate"):
                    added.append(item)
        except Exception as exc:  # noqa: BLE001
            log.warning("记账失败（不拦聊天）：%s: %s", type(exc).__name__, exc)
        if added:
            try:
                turn_trace.note("ledger_add", "；".join(str(i.get("text") or "")[:40] for i in added))
            except Exception as _e312:  # noqa: BLE001
                safe_errors.handle("reply/context._ledger_capture", _e312)
                pass
        return added

    def _build_suffix(self, is_owner: bool) -> str:
        """贴在最后一句话后面的提醒。系统提示里的规矩容易被长上下文淹掉，贴身提醒最管用。"""
        if not is_owner or not bool(self.cfg.get("bot.self_build.enabled", True)):
            return ""
        return (
            "\n\n（私聊提醒，不用回答这句：如果上面这句是在让我改自己的程序/加功能，"
            "那我除了正常回话，还要另起一行写 <build>一句说清要做什么</build>；"
            "如果只是普通聊天，就不要写。）"
        )

    def run_self_build(self, intent: str) -> dict[str, Any]:
        """后台开工：读代码 → 写 → 测试 → 导入自检 → 自己重启。聊天不受影响。

        中途只在他会想知道的时候说一两句人话（不是每步都播报），进度条在面板上实时走。
        聊天触发时丢线程里跑，面板触发时同步等它跑完。
        """
        self.build_progress.begin(intent)
        try:
            out = self.self_coder.run(
                intent,
                context="（这条是他在聊天里亲口让我改的）",
                on_step=self._on_build_step,
            )
            # 存档暂停必须说人话收尾：以前只读了 ok/summary，paused 被当成“改完了”，
            # 她停在第 14 步后永久静音，用户只记得前面那句“在修”。
            if out.get("paused"):
                trail = list(out.get("trail") or [])
                step = int((trail[-1] or {}).get("step") or len(trail) or 0) if trail else 0
                note = f"我先停这儿了，等会儿接着弄。停在第{step}步。"
                self.build_progress.end(
                    False, f"暂停在第 {step} 步",
                    files=list(out.get("changed") or []),
                )
                if self.owner_qq:
                    self._send_plain(self.owner_qq, note)
                out["after"] = {}
                return out
            after = self._after_self_edit(out, intent)
            summary = str(out.get("summary") or "改完了")
            files = "、".join(out.get("changed") or []) or "（没动文件）"
            log.info("自己接活完成：%s（%s）", summary[:60], files)
            restarted = bool((after.get("restart") or {}).get("ok"))
            self.build_progress.end(True, summary, files=list(out.get("changed") or []))
            try:
                self.self_model.note_action("self_edit", intent[:60])
            except Exception as _e347:  # noqa: BLE001
                safe_errors.handle("reply/context.run_self_build", _e347)
                pass
            if self.owner_qq:
                changed = list(out.get("changed") or [])
                # 没动文件 = 这趟其实没干成，别报"弄好了"
                fallback_line = ("我动手了但没改成，先放一放，等下再说" if not changed
                                 else "弄好了，改动已经生效" + ("，下次说话就是新版的我" if restarted else ""))
                line = self._one_liner(
                    f"你刚给自己改程序，改的是「{intent[:40]}」，改了这些文件：{files}。"
                    f"跟阿明说一句，你自己想说的那种话，1 句，别像汇报工作"
                    + ("，可以顺嘴提一句要重启一下才生效" if restarted else ""),
                    fallback_line,
                )
                line = self._human_build_line(line, fallback_line)
                self._send_plain(self.owner_qq, line)
            out["after"] = after
            return out
        except Exception as exc:  # noqa: BLE001
            log.warning("自己接活失败：%s", exc)
            self.build_progress.end(False, str(exc)[:120])
            if self.owner_qq:
                fallback_err = "我自己改的时候栽了，先放一放"
                line = self._one_liner(
                    f"你给自己改程序，中途栽了：{str(exc)[:60]}。跟阿明说一句，别像机器报错",
                    fallback_err,
                )
                self._send_plain(self.owner_qq, self._human_build_line(line, fallback_err))
            return {"ok": False, "error": str(exc)}

    def _on_build_step(self, info: dict[str, Any]) -> None:
        """每一步都更新面板进度；只有两件事值得打断他：写完了、卡住了。"""
        state = self.build_progress.update(
            action=str(info.get("action") or ""),
            step=int(info.get("step") or 0),
            thought=str(info.get("thought") or ""),
            changed=list(info.get("changed") or []),
        )
        if not self.owner_qq or not state.get("active"):
            return
        percent = int(state.get("percent") or 0)
        error = str(info.get("error") or "")
        files = list(state.get("files") or [])

        # ① 刚写完第一版：报一次进度（带小进度条，但话说得随意些）
        if percent >= 45 and not state.get("told_mid"):
            state["told_mid"] = True
            names = "、".join(Path(f).name for f in files[:2]) or "新模块"
            line = self._one_liner(
                f"你在给自己改程序，进度 {percent}%，刚把 {names} 写出来，"
                f"接下来要跑测试。跟阿明随口说一句进度，1 句，特别随意，像边干活边发微信，"
                f"别像系统播报，可以在末尾轻轻带一下「{self.build_progress.bar(percent)}」",
                f"写到一半了 顺手给你看一眼 {self.build_progress.bar(percent)}",
            )
            self._send_plain(self.owner_qq, line)
            return

        # ② 写坏了/测试没过：先分清是“动作格式没写对”还是“真在修”。
        # 格式错不该说“在修”——那会让她停了以后，用户还以为她在后台忙。
        if error and not state.get("told_trouble"):
            state["told_trouble"] = True
            is_format = (
                str(info.get("action") or "") == "format_error"
                or "格式错误" in error
                or "没有给出 action" in error
                or "没写对" in error
            )
            if is_format:
                line = self._one_liner(
                    f"你改自己程序时这一步的动作格式没写对：{error[:50]}。跟阿明说一句，1 句，"
                    f"别卖惨也别装作没事，直接说这步没写对、要重来",
                    "这步我没写对，重来",
                )
            else:
                line = self._one_liner(
                    f"你改自己程序时碰到问题：{error[:50]}。跟阿明说一句，1 句，"
                    f"别卖惨也别装作没事，说清你正在改",
                    "我这个写得有点问题，正在改",
                )
            self._send_plain(self.owner_qq, line)
            return

        # ③ 拖得久了才补一句"快好了"，快的活儿不啰嗦
        snap = self.build_progress.snapshot()
        if percent >= 90 and int(snap.get("elapsed") or 0) >= 90 and not state.get("told_near"):
            state["told_near"] = True
            line = self._one_liner(
                f"你改自己程序快收尾了（{percent}%），还差最后检查一下，已经弄了 "
                f"{int(snap.get('elapsed') or 0) // 60 or 1} 分钟。跟阿明说一句，1 句，随意点，别催他等",
                f"快好了 就差最后一下 {self.build_progress.bar(percent)}",
            )
            self._send_plain(self.owner_qq, line)

    def _maybe_interject_memory(self, event: MessageEvent) -> None:
        """聊完突然想起一件事，自然地补一句。**有额度、有间隔、同一件不重复说**。"""
        bank = self.store.bank
        if not bank:
            return
        now = datetime.now()
        budget = self._replay_budget(now)
        book = budget["book"]
        if int(book.get("count") or 0) >= budget["per_day"]:
            return
        last = parse_iso(book.get("last_at"))
        if last and (now - last) < timedelta(hours=budget["gap_hours"]):
            return
        # 是否允许“补一句”已经由 TurnFrame 在发主回复前定死；
        # 这里只做记忆筛选，不再另判 is_ack——否则又多一套话轮判断。
        query = str(getattr(event, "text", "") or "").strip()[:80]
        if not query:
            return
        picked: list[dict[str, Any]] = []
        try:
            for hit in bank.search(query, now, limit=8):
                text = str(hit.get("text") if isinstance(hit, dict) else getattr(hit, "text", "")).strip()
                if not self._replay_worth(text):
                    continue
                print_key = hashlib.sha1(text[:40].encode("utf-8")).hexdigest()[:16]
                if print_key in (book.get("prints") or {}):
                    continue        # 7 天内说过的不再翻
                picked.append({"text": text, "print": print_key})
        except Exception as exc:  # noqa: BLE001
            log.debug("回忆相关记忆失败：%s", exc)
        if not picked:
            return                      # 没有相关的就别硬凑
        fact = picked[0]["text"][:120]
        stamp_key = picked[0]["print"]

        try:
            # 明确要求第一人称转述，且**没有兜底原文**：模型说不出人话就这次不说话
            followup = self._one_liner(
                f"你刚跟他聊完，脑子里冒出一件相关的事（这是你记忆里的笔记，第三人称写的）：{fact}\n"
                "用你自己的话、第一人称随口补一句，像'对了，我想起来…'。"
                "不许照念原文，不许提笔记/记录/日期，别说「大肥鱼」当第三者指自己，1 句。",
                "",
            )
            followup = self._memory_to_first_person(str(followup or "").strip())
            if not followup:
                log.debug("突然想起：没生成出人话，这次不说")
                return
            time.sleep(random.uniform(2, 6))
            self.onebot.set_typing(event.user_id, True)
            time.sleep(random.uniform(1.5, 3.0))
            self.onebot.send_private(event.user_id, followup)
            self.onebot.set_typing(event.user_id, False)
            self.store.append_history(event.user_id, "assistant", followup,
                                      name=self.persona.get("name"))
            book["count"] = int(book.get("count") or 0) + 1
            book["last_at"] = now.isoformat(timespec="seconds")
            book.setdefault("prints", {})[stamp_key] = now.isoformat(timespec="seconds")
            self._save_state()
            log.info("突然想起：%s", followup[:40])
        except Exception as exc:  # noqa: BLE001
            log.debug("interject_memory 失败：%s", exc)

    def _note_group_left(self, group_id: int, reason: str = "") -> None:
        """记下"我被这个群踢了/移出了"，以后别再往那发（否则每次都白报"发送失败"）。"""
        try:
            left = dict(self.store.state.get("left_groups") or {})
            left[str(group_id)] = {
                "at": datetime.now().isoformat(timespec="seconds"),
                "reason": str(reason)[:80],
            }
            self.store.state["left_groups"] = left
            log.warning("已标记离开的群：%s（不再往那发消息）", group_id)
        except Exception as _e494:  # noqa: BLE001
            safe_errors.handle("reply/context._note_group_left", _e494)
            pass

    def _note_rest_intent(self, text: str) -> None:
        """她说要睡/关屏/别刷了 → 记一个"休息到几点"，让 B 站系统这段时间别开新视频。

        之前她嘴上说"看完这条就睡"，B 站系统却接着开下一条 —— 这就是没把
        "她说过要休息"这个信号接到 B 站那边。现在接上了。
        """
        try:
            if not _looks_rest(text):
                return
            minutes = float(self.cfg.get("bot.bili_watch.rest_after_say", 90) or 90)
            until = datetime.now() + timedelta(minutes=minutes)
            self.store.state["bili_rest_until"] = until.isoformat(timespec="seconds")
            log.info("她说要休息，B站先歇到 %s", until.strftime("%H:%M"))
        except Exception as _e510:  # noqa: BLE001
            safe_errors.handle("reply/context._note_rest_intent", _e510)
            pass

    def _ledger_ack(self, text: str) -> bool:
        """他说这条已经办完了 → 把条目标 done。返回"是否结了账"。"""
        ledger = getattr(self, "ledger", None)
        if ledger is None:
            return False
        raw = str(text or "").strip()
        if not raw or len(raw) > 60:
            return False
        if not any(w in raw for w in self._ACK_WORDS):
            return False
        row = self.store.state.get("ledger_await")
        if not isinstance(row, dict):
            return False
        try:
            at = datetime.fromisoformat(str(row.get("at") or ""))
            if (datetime.now() - at).total_seconds() > 6 * 3600:
                self.store.state.pop("ledger_await", None)
                return False
        except ValueError:
            return False
        item_id = str(row.get("id") or "")
        if not item_id:
            return False
        try:
            done = ledger.mark(item_id, "done")
        except Exception as exc:  # noqa: BLE001
            log.warning("结账本失败了：%s", exc)
            return False
        self.store.state.pop("ledger_await", None)
        if done:
            log.info("账本结掉了一条：%s", str(row.get("text") or "")[:40])
            return True
        return False

    def _owner_targets(self) -> list[int]:
        """主动分享类内容（B站、报平安、醒来补发）发给谁。

        2026-11-06 修（阿明："我跟第二个主人的聊天是共同发送的没有单独分开"）：
        以前这里返回**每一个主人**，同一句「爸爸你吃没吃饭」会一模一样的抄送两份，
        两个私聊窗口看不出区别。现在默认只发**主号**；
        真要让两个主人都收到，得在 config 里显式开 `bot.proactive_all_owners`。
        """
        targets: list[int] = []
        primary = int(getattr(self, "owner_qq", 0) or 0)
        if not primary:
            try:
                primary = int((self.cfg.get("bot.owners") or [0])[0] or 0)
            except (TypeError, ValueError):
                primary = 0
        if primary:
            if _owner_proactive_ready_for(self, primary, primary=True):
                targets.append(primary)
        # 2026-11-14：加 `bot.proactive.to`（"primary" / "all"），老的
        # `bot.proactive_all_owners` 只有当新键没写时才兜底，免得两份配置打架。
        to = str(self.cfg.get("bot.proactive.to", "") or "").strip().lower()
        if not to:
            to = "all" if self.cfg.get("bot.proactive_all_owners", False) else "primary"
        if to == "all":
            try:
                from .. import owner_lens as _owner_lens
                everyone = _owner_lens.owners(self.cfg)
            except Exception as _e573:  # noqa: BLE001
                safe_errors.handle("reply/context._owner_targets", _e573)
                everyone = []
                try:
                    for x in (self.cfg.get("bot.owners") or []):
                        everyone.append(int(x))
                except (TypeError, ValueError):
                    everyone = []
            for uid in everyone:
                if uid > 0 and uid not in targets:
                    # 第二个主人也会被主动消息刷烦：连续几条没回就先停，
                    # 等她真的开口再恢复。主号不受“没回”退避，但受显式静默。
                    if not _owner_proactive_ready_for(self, uid, primary=(uid == primary)):
                        continue
                    targets.append(uid)
        return targets

    def _owner_face(self, uid) -> dict:
        """这个 uid 的称呼/关系（owner_lens；不是主人就返回客人脸）。"""
        try:
            from .. import owner_lens as _owner_lens
            return _owner_lens.lens(self.cfg, uid)
        except Exception as _e590:  # noqa: BLE001
            safe_errors.handle("reply/context._owner_face", _e590)
            return {"uid": str(uid), "name": "", "call": "", "relation": "群友",
                    "primary": True, "weight": 0.3, "protect": True}

    def _owner_memory_hint(self, uid, *, budget: int = 700) -> str:
        """这个人自己的那份记忆（只读，取不到就空）。"""
        hub = getattr(self, "memory_hub", None)
        if hub is None:
            return ""
        try:
            scope = hub.owner_scope(uid)
            return str(hub.build_context(scope, "最近怎么样", budget=budget) or "")
        except Exception:  # noqa: BLE001
            log.debug("拼 %s 的主人记忆失败", uid, exc_info=True)
            return ""

    def _owner_recent(self, uid, limit: int = 3) -> str:
        """跟这个人最近说过的话（短）。"""
        try:
            rows = self.store.history(uid, limit=limit * 2) or []
        except Exception as _e610:  # noqa: BLE001
            safe_errors.handle("reply/context._owner_recent", _e610)
            rows = []
        lines: list[str] = []
        for row in rows[-limit * 2:]:
            text = str(row.get("text") or "").strip().replace("\n", " ")
            if not text:
                continue
            who = "他" if str(row.get("role")) == "user" else "我"
            lines.append(f"{who}：{text[:60]}")
        return "\n".join(lines[-limit * 2:])


def _owner_proactive_ready_for(obj, uid: int, *, primary: bool = False) -> bool:
    """非主号的主动消息降温：最近连续两条以上没回，就别继续追发。

    2026-11-22：小夏 是第二主人，历史里连续收到多条
    「姐姐～……你最近在忙啥呀，蹭蹭」，一条没回，截图里直接说「鱼话好多」。
    这不是群友嫌她，是主人的真实反馈。她回一句后自动恢复；profile 里
    写 `proactive: false` 也可以永久关掉这个人。

    2026-11-23：显式静默（`/主动 关` / 主人说“鱼话好多”）对两个主人都生效；
    “连续没回”退避只对第二主人，不限制主号。
    2026-11-29：只统计 `proactive: true` 的消息；普通回复不算“没回”。
    """
    try:
        face_fn = getattr(obj, "_owner_face", None)
        if callable(face_fn):
            face = face_fn(uid)
        else:
            from .. import owner_lens as _owner_lens
            face = _owner_lens.lens(getattr(obj, "cfg", {}), uid)
        if face.get("proactive") is False:
            return False
        try:
            muted = (getattr(obj, "store", None).state.get("owner_proactive_mute") or {})
            muted_until = parse_iso((muted or {}).get(str(int(uid))))
            if muted_until and datetime.now() < muted_until:
                return False
        except Exception as _e_mute:  # noqa: BLE001
            safe_errors.handle("reply/context._owner_proactive_ready_for::mute", _e_mute)
        if primary:
            return True
        store = getattr(obj, "store", None)
        if store is None or not hasattr(store, "history"):
            return True
        rows = store.history(int(uid), 30) or []
        unanswered = 0
        for row in reversed(rows):
            item = row or {}
            role = str(item.get("role") or "")
            if role == "user":
                break
            # 只数真正主动开口的消息。普通回复不是“追发”，不能算成她没回；
            # 否则她只要回一句、机器人正常回一句，下一轮就会被误判成 1 条未回，
            # 在 max_unanswered=1 时永久停掉第二主人的主动消息。
            if role == "assistant" and bool(item.get("proactive")):
                unanswered += 1
        limit = max(1, int(face.get("proactive_max_unanswered", 2) or 2))
        return unanswered < limit
    except Exception as _e_pro:  # noqa: BLE001
        safe_errors.handle("reply/context._owner_proactive_ready", _e_pro)
        return True
