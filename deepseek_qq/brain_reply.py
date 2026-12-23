# -*- coding: utf-8 -*-
"""回复流水：从模型输出到发出去（清洗、分气泡、拟人延迟、接活、自更新）

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import logging
import random
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .reply_bubbles import BrainBubblesMixin
from .reply_group import BrainGroupReplyMixin
from . import affect_dynamics, calendar_utils, continuity, curriculum, group_context, logic, recall as recall_mod, skillkit, speech_out, turn_frame, turn_trace, voice_guard, voice_scene, web, topic_guard
from .dialogue_planner import has_overlap, local_plan, plan_block
from .llm import LLMError
from .self_build import HINT as BUILD_HINT
from .self_build import clean_intent
from .self_build import extract as extract_build
from .self_build import strip as strip_build
from .onebot import MessageEvent, OneBotError
from .persona import build_system_prompt
from .web import WebError
log = logging.getLogger(__name__)

from .brain_util import (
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
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class BrainReplyCore:
    """回复流水本体的方法（第 5 批之后：分气泡与群聊判断已搬去别的 mixin）。"""



    # 冷淡/哄回来的信号词只用来"记账"（改她的情绪与安全感），不参与要不要回、
    # 也不参与说什么——判断仍然交给模型
    _COLD_WORDS = ("随便", "别烦", "闭嘴", "滚", "少来", "不想理", "烦死", "别说", "安静点")
    _FORGIVE_WORDS = ("没事", "算了", "不怪你", "别放心上", "没关系", "不生气", "原谅你")
    _PRAISE_WORDS = ("厉害", "聪明", "可爱", "好看", "挺乖", "宝贝", "喜欢你", "牛")





    def _reply(self, event: MessageEvent) -> None:
        now = datetime.now()
        # 自主性内核 v3：进来的消息先写事件流，下一拍工作区才知道“世界变了”。
        try:
            life = getattr(self, "life", None)
            if life is not None:
                life.record_message("in", event)
        except Exception as exc:  # noqa: BLE001
            log.debug("记录收到消息事件失败：%s", exc)
        # 回合追踪：这一轮从收到消息到她开口，每一段都能在面板"回合回放"里看到
        try:
            turn_trace.begin(
                "group" if event.is_group else "chat",
                user=str(event.text or "")[:500],
                speaker=str(event.nickname or ""),
                user_id=int(event.user_id or 0),
                group_id=int(event.group_id or 0) if event.is_group else 0,
            )
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_reply.py::BrainReplyCore._reply::1", exc, level="silent")
        # 他要是说"已经给了/收到了"，先把账本那一条结掉，别再天天催
        try:
            if not event.is_group or self._is_owner(event.user_id):
                self._ledger_ack(str(event.text or ""))
        except Exception as exc:  # noqa: BLE001
            log.debug("结账本出错：%s", exc)
        # 中转站有网络延迟：整轮计时，用来把“拟人打字延迟”里已经花掉的时间扣掉
        self._turn_started = time.perf_counter()
        self._turn_llm_ms = 0
        self._plan_ms = 0
        self._phase_ms: dict[str, int] = {"prep": 0, "plan": 0, "chat": 0, "web": 0}
        # 游戏模式：他忙着打游戏，她只做最低限度的回应
        gm = getattr(self, "game_mode", None)
        gaming = bool(gm is not None and gm.active())
        # 群聊里只是被顺带 @ 到，不值得为了一次联网把回复拖到十几秒
        self._allow_search = (not gaming) and bool(
            (not event.is_group) or self._is_owner(event.user_id) or event.mentioned
        )
        # 查文档同理：群里跟别人闲聊时不去查，私聊和主人说话才查
        self._allow_docs = self._allow_search
        # 他一说话：自我模型知道"我的主动有回应了"，驱力里的"想靠近"被安抚一点
        try:
            self.self_model.on_owner_message(event.text or "", now)
            if self._is_owner(event.user_id):
                self.drives.satisfy("affiliation", 0.2)
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_reply.py::BrainReplyCore._reply::2", exc, level="silent")
        # 中转站往返慢：消息一到就先挂上「正在输入」，别让人对着空屏等模型
        if not event.is_group and (self.cfg.get("bot.humanize", {}) or {}).get("typing_indicator", True):
            try:
                self.onebot.set_typing(event.user_id, True)
            except Exception as exc:  # noqa: BLE001
                _se.handle("brain_reply.py::BrainReplyCore._reply::3", exc, level="silent")
        self._set_activity("chat", "在聊天", "cafe")
        try:
            body = getattr(self, "pet_body", None)
            if body is not None:
                body.chat_started()
        except Exception as exc:  # noqa: BLE001
            log.debug("桌面身体进入聊天状态失败：%s", exc)
        query = event.text
        # 群里分享的"聊天记录"（合并转发）：先取出来读成文字，再当上下文用
        record_text = ""
        try:
            record_text = self._maybe_read_chat_records(event)
        except Exception as exc:  # noqa: BLE001
            log.debug("读聊天记录出错：%s", exc)
        is_owner = self._is_owner(event.user_id)
        # 他顺口说"约好明天…/下个月…/第一次…"就记进账本，以后到日子她翻得出来
        if is_owner and not event.is_group:
            try:
                self._ledger_capture(str(event.text or ""), now)
            except Exception as exc:  # noqa: BLE001
                log.debug("记账跳过：%s", exc)
        if not event.is_group and self._comfort_context(event.user_id):
            self._set_comfort_budget(True)
            try:
                self._comfort_reply(event)
            except Exception as exc:  # noqa: BLE001
                _se.handle("brain_reply.py::BrainReplyCore._reply::comfort", exc, level="log")
                turn_trace.finish("", error=f"comfort:{type(exc).__name__}")
            # 安慰分支正常会走到 _send，那里已经结账；这里兜一笔防止漏账
            turn_trace.dismiss("走安慰分支了")
            return
        profile = self.store.people.get(event.user_id) or {}
        new_person = (not is_owner) and int(profile.get("message_count") or 0) <= 8
        owner_face = {}
        if is_owner:
            try:
                from . import owner_lens as _owner_lens
                face = _owner_lens.lens(self.cfg, event.user_id)
                owner_face = {
                    "owner_name": str(face.get("name") or ""),
                    "owner_call": str(face.get("call") or ""),
                    "owner_relation": str(face.get("relation") or ""),
                    "is_primary": bool(face.get("primary", True)),
                }
            except Exception:  # noqa: BLE001
                owner_face = {}
        person_text = ""
        if (not is_owner) and (not event.is_group or getattr(event, "mentioned", False)) \
                and not str(profile.get("impression") or ""):
            # 2026-11-14 C-2 随用随学：私聊她 / 群里点她名，才现读现学这一个人（≤30 次/天）
            try:
                from . import person_lazy as _person_lazy

                got = _person_lazy.ensure(
                    event.user_id,
                    self.store.people,
                    hub=getattr(self, "memory_hub", None),
                    llm=getattr(self, "llm", None),
                    cfg=self.cfg,
                    now=now,
                    why="私聊" if not event.is_group else "群里被点名",
                    data_dir=getattr(self.cfg, "data_dir", None) or Path(self.store.dir),
                )
                person_text = str(got.get("text") or "")
                if got.get("learned"):
                    turn_trace.note("person_lazy", {"qq": event.user_id, "why": got.get("reason"),
                                                     "chars": len(person_text)})
            except Exception as exc:  # noqa: BLE001
                log.debug("随用随学跳过：%s", exc)
        speaker = {
            "name": event.nickname or (self.owner_name if is_owner else "对方"),
            "id": event.user_id,
            "is_owner": is_owner,
            "new_person": new_person,
            "people": person_text or self.store.people.context(
                event.user_id, event.group_id, is_owner, **owner_face
            ),
        }
        if event.is_group and event.group_id:
            # 已经被移出这个群了：直接不接，别再白跑一遍模型、白报一次"发送失败"
            if self._group_left(event.group_id):
                log.info("跳过已离开的群 %s 的消息（不再回）", event.group_id)
                turn_trace.dismiss("已离开这个群")
                return
            # 群里得看更多条才接得住上下文（以前 12 条，经常接成别人的话）
            history = self.store.group_history(
                event.group_id, int(self.cfg.get("bot.group_history_limit", 20) or 20)
            )
            if (
                history
                and history[-1].get("role") == "user"
                and history[-1].get("text") == query
                and int(history[-1].get("user_id") or 0) == event.user_id
            ):
                history = history[:-1]
        else:
            history = self.store.history(event.user_id, self._history_limit())
            # 她自己的 2048 旧话每轮都被带回模型，模型就会接着 2048。
            # 主人私聊里只保留用户说的话和正常回复；用户明确聊游戏的句子不删。
            if is_owner and not event.is_group:
                history = topic_guard.drop_game_echoes(list(history or []))
            # 用户消息要在调用模型之前落库：以前只有生成成功才写，
            # 上游 400/503 走兜底句时，他的原话会从聊天记录里消失，
            # 看起来就像她一个人在自言自语。这里按 message_id 幂等，重投不会写两遍。
            message_id = str(getattr(event, "message_id", "") or "")
            already = bool(message_id) and any(
                str(item.get("message_id") or "") == message_id for item in history
            )
            if not already:
                meta = {"message_id": message_id} if message_id else {}
                self.store.append_history(
                    event.user_id, "user", query, name=event.nickname, **meta
                )

        group_refs: dict[str, Any] = {}
        if self._is_owner(event.user_id):
            self._note_social_feedback(event)
        # 主人的**指令**（去喷/去凶/去骂某人、开启狂暴）必须无条件执行——
        # 这类话@的是目标不是她，以前被"这轮在指使别人、没叫她"的判断直接无视，
        # 主人喊了半天她装死（2026-10-29 群1106147778 实况）。
        #
        # 2026-11-17 修：这里以前是「再调一次自己 + return」的递归重入。
        # 递归进来还是同一句、还是命中同一个条件 → 无限递归，1000 层后
        # RecursionError，她一声不吭（正是"主人喊半天装死"本身），
        # 还顺手写下上千条没结账的 trace。改成置一个标志位跳过下面那段判断。
        forced = bool(
            event.is_group and event.group_id and is_owner and re.search(
                r"(去喷|去凶|去骂|去怼|去收拾|喷一下|凶一下|开启狂暴|狂暴模式)", event.text or ""
            )
        )
        if forced:
            log.info("主人直接指令（%s），无条件执行", str(event.text)[:24])
        if event.is_group and event.group_id:
            group_refs = group_context.analyze(
                event, history,
                event.self_id or int(self.store.state.get("self_id") or 0),
                self.owner_qq,
            )
            # 态度闸：被这个人嫌过太多次 / 对他已经没什么耐心，就别再往他跟前凑
            # （以前 attitudes 只影响提示词措辞，管不住"要不要开口"）
            if not is_owner and not event.mentioned:
                try:
                    att_now = self.attitudes.effective(
                        event.user_id, self.persona, self.store.state)
                    patience = float(att_now.get("patience", 0.55) or 0.55)
                    anger = float(att_now.get("anger", 0) or 0)
                    if patience <= 0.22 or anger >= 70:
                        self.self_model.note_action(
                            "stay_quiet", f"对他的耐心 {patience:.2f}/火气 {anger:.0f}，先不接", now)
                        log.info("群里不接：对 %s 的耐心 %.2f、火气 %.0f",
                                 event.nickname or event.user_id, patience, anger)
                        turn_trace.dismiss("对他没耐心了，先不接")
                        return
                except Exception as exc:  # noqa: BLE001
                    _se.handle("brain_reply.py::BrainReplyCore._reply::4", exc, level="silent")
            # 要不要接：**先本地规则判，拿不准才问模型**（P3，2026-11-12）。
            # 以前每条群消息都打一次判断模型（今天 107 次 / 41k token / 命中率 0.6%），
            # 可"被 @ 了当然要答""这句话明显在回别人"根本不用花一次往返。
            verdict: dict[str, Any] = self._group_rule_verdict(
                event, group_refs, is_owner=is_owner, now=now
            ) or {}
            if forced:
                # 主人直接下令：不再判"该不该接"，直接接（以前靠递归实现，会炸）
                verdict = {"speak": True, "why": "主人直接指令", "used_model": False}
            if verdict:
                turn_trace.note("group_rule", str(verdict.get("why") or ""))
            else:
                try:
                    verdict = self._group_verdict(event, history, now)
                except Exception as exc:  # noqa: BLE001
                    # 以前这里只有 log.debug：判断模型一直挂着，表面上"她只是不爱说话"
                    log.warning("群聊判断出错，用规则兜底：%s", exc)
                    errs = self.store.state.get("group_judge_errors") or {}
                    errs["count"] = int(errs.get("count") or 0) + 1
                    errs["last_at"] = now.isoformat(timespec="seconds")
                    errs["last_error"] = str(exc)[:200]
                    self.store.state["group_judge_errors"] = errs
                    verdict = {}

            if verdict:
                if not verdict.get("speak", True):
                    if verdict.get("used_model"):
                        self.self_model.note_action("stay_quiet", str(verdict.get("why") or ""), now)
                        log.info("模型判断这轮不接（%s / %s）：%s",
                                 verdict.get("tone"), verdict.get("why"), str(event.text)[:40])
                        if verdict.get("tone") in ("不耐烦", "生气"):
                            try:
                                self.attitudes.note_silenced(event.user_id)
                            except Exception as exc:  # noqa: BLE001
                                _se.handle("brain_reply.py::BrainReplyCore._reply::5", exc, level="silent")
                        turn_trace.dismiss(f"判断不接：{verdict.get('why') or verdict.get('tone') or '没点她'}")
                        return
                    if verdict.get("addressed") == "someone" and not event.mentioned:
                        log.info("（兜底规则）群消息在回%s，不抢答", group_refs.get("target_name"))
                        turn_trace.dismiss("这句在回别人")
                        return
            else:
                # 模型没给结论时才用老规则
                if group_refs.get("addressed") == "someone" and not event.mentioned:
                    log.info("群消息在回%s，不抢答", group_refs.get("target_name"))
                    turn_trace.dismiss("这句在回别人")
                    return
                if group_refs.get("stop_talking") and not is_owner:
                    self.self_model.note_action("stay_quiet", "有人让她别插话", now)
                    log.info("（关键词兜底）群里有人让她别说话：%s", str(event.text)[:40])
                    try:
                        self.attitudes.note_silenced(event.user_id)
                    except Exception as exc:  # noqa: BLE001
                        _se.handle("brain_reply.py::BrainReplyCore._reply::6", exc, level="silent")
                    turn_trace.dismiss("有人让她别插话")
                    return
        # 她上次主动开口时留下的“真正想讲的那件事”。
        # 唯一来源是 continuity 的 offer；talk_material 的 pending 只做素材统计，
        # 不再参与“这一轮该讲什么”的判定。
        owner_private = bool(is_owner and not event.is_group)
        offer: dict[str, Any] = {}
        frame = turn_frame.resolve(
            query, history, {}, is_owner=owner_private
        )
        if owner_private:
            try:
                offer = continuity.active_offer(self.store, event.user_id, now)
                # 对方不是接这个话头（是在说别的事）→ 旧 offer 立即作废，
                # 免得下一次“你说”把几个小时前的主动开口重新激活。
                if offer and not frame.get("hand_back"):
                    continuity.clear_offer(
                        self.store, event.user_id, reason="owner moved on", now=now
                    )
                    offer = {}
                frame = turn_frame.resolve(
                    query, history, offer, is_owner=owner_private
                )
                if offer:
                    turn_trace.note(
                        "offer", str(offer.get("material") or offer.get("text") or "")[:120]
                    )
            except Exception as exc:  # noqa: BLE001
                log.debug("读取主动开口 offer 失败：%s", exc)
        self._turn_frame = frame
        pending_talk = offer
        turn_trace.note("turn_mode", str(frame.get("mode") or ""))
        brain_mode = "group" if event.is_group else ("owner" if is_owner else "guest")
        brain_state = self.human_brain.perceive(
            event, history, group_refs, brain_mode, is_owner, pending_talk, frame=frame
        )
        # 出口闸要用这一轮的判定（他要的是被听见？情绪多重？），别让它拿不到
        self._turn_read = brain_state if isinstance(brain_state, dict) else {}
        self._turn_read["is_group"] = bool(event.is_group)
        # 读空气（P1）：他这一句要什么 → 这一轮该怎么接。纯规则，零模型调用。
        # 判定结果一处算、三处用：提示词给她"怎么接"、出口闸判"能不能问"、trace 里留档。
        self._turn_plan: dict[str, Any] = {}
        self._turn_hint = ""
        self._turn_kb = ""
        self._turn_qzone = ""
        try:
            from . import eq_strategy, social_read

            read = social_read.read_with_cfg(
                query,
                cfg=self.cfg.get("bot.social_read", {}) or {},
                relation="owner" if is_owner else ("group" if event.is_group else "friend"),
                is_group=bool(event.is_group),
                addressed=bool(event.mentioned or not event.is_group),
                hour=now.hour,
            )
            if self._turn_read.get("memory_top_score") is not None:
                read["memory_top_score"] = self._turn_read.get("memory_top_score")
            self._turn_read.update(read)
            self._turn_plan = eq_strategy.choose(
                read, cfg=self.cfg.get("bot.eq_strategy", {}) or {}
            )
            self._turn_hint = (
                "\n" + social_read.prompt_hint(read, plan=self._turn_plan)
                + eq_strategy.hint(self._turn_plan)
            )
            turn_trace.note("social_read", json.dumps(read, ensure_ascii=False)[:400])
            turn_trace.note("eq_strategy", eq_strategy.hint(self._turn_plan)[:200])
        except Exception as exc:  # noqa: BLE001
            log.warning("读空气失败：%s: %s", type(exc).__name__, exc)
        # 常识与逻辑（P2）：能算的用工具算、能查的查本地库，查不到就什么都不加。
        # 铁律：这段要塞进**用户那一句**里（塞 system 尾巴她不认），所以挂到 _turn_hint 前面。
        self._turn_kb = ""
        try:
            from . import knowledge_router

            env_weather = ((self.store.state.get("environment") or {}).get("weather") or {})
            kb = knowledge_router.lookup(
                query,
                now=now,
                weather=env_weather if isinstance(env_weather, dict) else None,
                cfg=self.cfg.get("bot.knowledge", {}) or {},
                # `bot.facts` 的四个开关以前没人读，关了照样答；现在真的能关
                gates=self.cfg.get("bot.facts", {}) or {},
            )
            if kb.get("block"):
                self._turn_kb = "\n" + kb["block"]
                turn_trace.note("knowledge", f"{kb.get('tier')}/{kb.get('rule')}")
        except Exception as exc:  # noqa: BLE001
            log.warning("常识路由失败：%s: %s", type(exc).__name__, exc)
        # QQ 空间（只读）：她自己空间里最近说过的事。同样要塞进用户那一句。
        # 但只在对方真问到空间/说说/动态时才给；普通聊天和“你说”不要空间背景。
        self._turn_qzone = ""
        try:
            conf_qz = self.cfg.get("bot.qzone", {}) or {}
            if (
                conf_qz.get("enabled")
                and hasattr(self, "qzone_read_channel")
                and frame.get("allow_qzone")
            ):
                block_qz = self.qzone_read_channel().hint(now)
                if block_qz:
                    self._turn_qzone = "\n" + block_qz
                    turn_trace.note("qzone_hint", block_qz[:120])
        except Exception as exc:  # noqa: BLE001
            log.warning("空间提示失败：%s: %s", type(exc).__name__, exc)
        try:
            if event.is_group and event.group_id:
                plan_bank = self._memory_view(is_owner, event.user_id, event.group_id)
            else:
                plan_bank = self._memory_view(is_owner, event.user_id)
            # 规划阶段只带时间线/最近记忆，最终生成再带完整但压缩后的记忆，避免同一份上下文重复计费
            plan_memory = plan_bank.timeline_context(query, now, limit=4) if plan_bank else ""
        except Exception:
            plan_memory = ""
        latency_cfg = self.cfg.get("bot.latency", {}) or {}
        planner_wait = float(latency_cfg.get("planner_wait_seconds", 3.5))
        # 群聊里跟别人说话不排规划：大脑 high 档一次三四秒，不值得拖住群聊
        plan_allowed = bool((not event.is_group) or is_owner) or not bool(
            latency_cfg.get("skip_planner_in_group", True)
        )
        if not plan_allowed:
            plan = local_plan(query, history, group_refs, pending_talk, frame=frame)
        else:
            # 请求自己的超时要跟“最多等多久”对齐，否则超时后那个请求还在后台跑，越积越慢
            planner_timeout = planner_wait + 1.0
            plan: dict[str, Any]
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="planner")
            _plan_t0 = time.perf_counter()
            future = pool.submit(
                self.dialogue_planner.plan,
                query, history, group_refs, brain_state.get("mode") or "chat", plan_memory,
                planner_timeout, pending_talk, frame=frame,
            )
            try:
                plan = future.result(timeout=planner_wait)
            except concurrent.futures.TimeoutError:
                # 大脑在深想：不等它，先用本地兜底规划把回复发出去
                plan = local_plan(query, history, group_refs, pending_talk, frame=frame)
                log.info("规划超过 %.1f 秒还没回来，先用本地兜底", planner_wait)
            except Exception as exc:  # noqa: BLE001
                plan = local_plan(query, history, group_refs, pending_talk, frame=frame)
                log.warning("规划异常，用本地兜底：%s", exc)
            finally:
                # 精确计时：这才是"规划"真正花掉的时间（以前那个打点把准备也算进去了）
                self._plan_ms = int((time.perf_counter() - _plan_t0) * 1000)
                pool.shutdown(wait=False)
        self._phase_ms["plan"] = int(
            (time.perf_counter() - self._turn_started - self._turn_llm_ms / 1000) * 1000
        )

        logic_block = ""
        if (self.cfg.get("bot.logic", {}) or {}).get("enabled", True):
            logic_info = logic.analyze(event.text, history, event.nickname or "")
            logic_block = logic.prompt_block(logic_info)
            if logic_block and (event.is_group or not is_owner):
                logic_block = self._redact_private(logic_block)
        proxy_extra = ""
        active = self._active_target() if (not event.is_group and not is_owner) else None
        prompt_mode = "chat"
        if event.is_group:
            prompt_mode = "group"
            if is_owner:
                proxy_extra = (
                    "【当前说话的人】"
                    f"{event.nickname or '对方'}（QQ {event.user_id}），是你本人。"
                    "只回这个人，不要冒充群里其他人。"
                )
            else:
                proxy_extra = (
                    "【当前说话的人】"
                    f"{event.nickname or '对方'}（QQ {event.user_id}）。"
                    "只跟这个人聊，不要冒充群友；不透露任何人的姓名、QQ、学校、住址、行程、关系或聊天内容。"
                )
        elif not is_owner:
            if active and int(active.get("qq") or 0) == event.user_id:
                prompt_mode = "proxy"
                brief = str(active.get("brief") or "").strip()
                guidance = str(self.store.state.get("action_guidance") or "").strip()
                proxy_extra = (
                    "【对方是朋友/熟人】正常聊天，不要提主人、男朋友、代聊。"
                    + (f"之前的话题：{brief}。" if brief else "")
                    + (f"额外提示：{guidance}。" if guidance else "")
                    + "不透露任何人的姓名、QQ、学校、住址、行程、关系或聊天内容。"
                )
            else:
                prompt_mode = "guest"

        if not event.is_group and not is_owner:
            comfort_hint = self._comfort_context(event.user_id)
            if comfort_hint:
                proxy_extra += "\n" + comfort_hint
        if event.is_group and event.group_id:
            group_memory_text = self._group_memory_context(
                event.group_id, event.text, speaker_uid=event.user_id
            )
            refs = group_refs
            if refs.get("prompt"):
                proxy_extra += "\n" + str(refs["prompt"])
            if group_memory_text:
                proxy_extra += (
                    "\n【群聊记忆】只用于理解这个群的背景、梗和重要事件，"
                    "不要向群外复述，也不要把群友的隐私说出来。\n" + group_memory_text
                )
            if self._rage_group(event.group_id):
                proxy_extra += "\n" + self._rage_prompt(is_owner)
        att = self.attitudes.effective(event.user_id, self.persona, self.store.state)
        attitude_extra = self.attitudes.prompt_text(
            event.user_id, event.nickname, self.persona, self.store.state
        )
        # 2026-11-06：她现在知道自己是在别人的对话里插一句，而不是被问
        try:
            pending = getattr(self, "_group_turn_pending", None)
            if pending and event.is_group and pending.get("gid") == event.group_id:
                hint = str(pending.get("hint") or "")
                if hint:
                    attitude_extra = hint + "\n" + (attitude_extra or "")
                self._group_turn_pending = None
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_reply.py::BrainReplyCore._reply::7", exc, level="silent")
        # 光给分数模型不会照做，再给一段"具体怎么说话"（态度系统真正起作用的地方）
        try:
            behave = self.attitudes.behavior_block(
                event.user_id, self.persona, self.store.state)
            # 小动作/尾音：这两个模块以前写了没人调用，现在偶尔给她一点"身体的细节"
            try:
                if random.random() < 0.25:
                    expr = self.behavior.expression_for("listening")
                    if expr:
                        behave = (behave or "") + f"；你这会儿的小动作：{expr}"
                mood_label = str((self.store.state.get("mood") or {}).get("label") or "")
                if random.random() < 0.2:
                    particle = self.language.particle("happy" if "开心" in mood_label else "neutral")
                    if particle:
                        behave = (behave or "") + f"；说话可以带个「{particle}」这种尾音"
            except Exception as exc:  # noqa: BLE001
                _se.handle("brain_reply.py::BrainReplyCore._reply::8", exc, level="silent")
            if behave:
                attitude_extra += "\n" + behave
        except Exception as exc:  # noqa: BLE001
            log.debug("生成态度行为块失败：%s", exc)
        curriculum_block = curriculum.context(event.text)
        if curriculum_block:
            attitude_extra += "\n" + curriculum_block
        cue_text = self._conversation_cues(event.text)
        if cue_text:
            attitude_extra += "\n" + cue_text
        # 2026-11-23：学 GitHub 上 dafeiyu-qqbot 的「还在进行中的事」——
        # 不只在主动消息里回访，普通聊天里也让她记得「那件事后来怎样了」。
        # 只给隔了 90 分钟以上的旧挂念，避免刚说完就复读；私聊限定。
        if is_owner and not event.is_group and frame.get("allow_agency"):
            try:
                pending_context = self.agency.context(
                    limit=2, now=now, uid=int(event.user_id or 0), query=query
                )
                if pending_context:
                    attitude_extra += "\n" + pending_context
                    turn_trace.note("agency_context", pending_context[:240])
            except Exception as exc:  # noqa: BLE001
                _se.handle("brain_reply.py::agency_context::1", exc, level="log")
        cooling_topics = [kw for kw in (self.cfg.get("bot.cool_topics") or [])
                          if self._topic_cooling(kw)]
        if cooling_topics and not any(kw in event.text for kw in cooling_topics):
            joined = "、".join(cooling_topics)
            attitude_extra += (
                f"\n【别追问】最近别再主动提{joined}，对方躲过这个话题就换一个轻松的；"
                "如果对方自己提了可以正常接，但别追问细节。"
            )
        # 日程/生活状态注入
        act = self._current_activity()
        if act.get("hint") and re.search(
            r"在干嘛|干什么|在哪|上课|下课|教室|早八|几点|忙吗|到哪|做什么|在忙", query
        ):
            attitude_extra += f"\n【你现在】{act['hint']}"
        # 日期/星期/节假日感知
        cal = calendar_utils.date_snapshot(datetime.now())
        attitude_extra += f"\n【日期】{calendar_utils.date_hint_text(cal)}"
        # 机况（她是住在电脑里的鱼）
        machine = self._machine_hint()
        if machine:
            attitude_extra += "\n" + machine
        # 他丢来一条 B 站链接 / BV 号 → 当场把视频内容读回来（别只按标题猜）
        try:
            bili_seen = self._bili_on_demand(event.text)
        except Exception as exc:  # noqa: BLE001
            log.debug("按需看视频出错：%s", exc)
            bili_seen = ""
        # 这段故意不塞 system：放在下面这一句用户消息里、紧贴着他的提问出现，
        # 她才会真的照着说（塞 system 尾巴会被"别瞎编"的红线压住，实测她会答"我没看过"）。
        # 心理活动
        psy_hint = self.psychology.hint_text()
        if psy_hint:
            attitude_extra += "\n" + psy_hint
        # 认知行为：三观/道德/羞耻/自尊
        cog_hint = self.cognition.hint_text()
        if cog_hint:
            attitude_extra += "\n" + cog_hint
        # 行为系统：动作/习惯
        self.behavior.current_gesture()
        beh_hint = self.behavior.hint_text()
        if beh_hint:
            attitude_extra += "\n" + beh_hint
        # 语言系统：说话方式
        lang_hint = self.language.hint_text()
        if lang_hint:
            attitude_extra += "\n" + lang_hint
        # 中枢大脑最高指令
        central_hint = self.central.directive_text()
        if central_hint:
            attitude_extra += "\n" + central_hint
        # 学习系统：只挑当前情境相关的两三条要点（整库 6 千字不进 prompt）
        try:
            from . import learning
            laws = learning.get_prompt_digest(event.text or "")
            if laws:
                attitude_extra += "\n" + laws
        except Exception as exc:
            _se.handle("brain_reply.py::BrainReplyCore._reply::9", exc, level="log")
        # 情绪渗透：连续映射，不是硬阈值
        mood = self.store.state.get("mood") or {}
        energy = float(mood.get("energy", 0.6))
        valence = float(mood.get("valence", 0))
        battery = float((self.store.state.get("human") or {}).get("social_battery", 0.7))
        will = float((self.store.state.get("central_brain") or {}).get("willpower", 0.8))
        psych = self.store.state.get("psychology") or {}
        anxiety = float(psych.get("anxiety", 0.2))
        cog = self.store.state.get("cognition") or {}
        shame_lvl = float((cog.get("shame") or {}).get("level", 0))

        # 连续构建"现在怎么说话"指令
        speech_guides = []

        # valence连续影响
        if valence < -0.4:
            speech_guides.append("情绪很低落，说话简短，不太想接梗，不用颜文字，句号变多")
        elif valence < -0.15:
            speech_guides.append("有点闷闷不乐，话比平时少一点，不太主动延伸话题")
        elif valence > 0.6:
            # 顺序有讲究：>0.6 必须先判，否则永远被 >0.3 那条吃掉（2026-11-06 修）
            speech_guides.append("很开心，会主动找话题，感叹号多，颜文字多")
        elif valence > 0.3:
            speech_guides.append("心情不错，话多一点，会用颜文字，语气轻快")

        # energy连续影响
        if energy < 0.25:
            speech_guides.append("很困很累，说话断断续续，带很多'嗯''啊''…'，句子说一半，语序乱")
        elif energy < 0.45:
            speech_guides.append("有点累，反应慢半拍，句子偏短，不太想动脑筋")
        elif energy > 0.75:
            speech_guides.append("精力旺盛，语速快，信息量大，会蹦新话题")

        # battery连续影响
        if battery < 0.25:
            speech_guides.append("社交电量快耗尽了，特别想一个人待着，回复会很短很敷衍")
        elif battery < 0.45:
            speech_guides.append("有点社交疲劳，话变少，颜文字也少了")

        # willpower连续影响
        if will < 0.3:
            speech_guides.append("意志力快没了，有点摆烂，'随便吧''都行'")

        # anxiety连续影响
        if anxiety > 0.5:
            speech_guides.append("有点焦虑，会反复确认，语气带点小心翼翼")

        # shame影响
        if shame_lvl > 0.3:
            speech_guides.append("有点羞耻/不好意思，说话会绕弯子，不太敢直视话题")

        # 认知偏见（Biswas 2024：人不是完全理性的）
        biases = []
        # 把中性的事解读成针对自己的
        if anxiety > 0.4:
            biases.append("会多想，觉得对方那句话是不是在针对自己")
        # 高估自己对别人情绪的影响
        if valence < 0:
            biases.append("会觉得是不是自己刚才说错话了")
        # 选择性注意：只看到自己想看的
        if valence > 0.3:
            biases.append("会往好的方面想，自动忽略不好的信号")
        if biases:
            attitude_extra += "\n【你的思维偏见】" + "；".join(biases) + "。"

        # 语言风格匹配（LSM, Hu 2018：真人会不自觉模仿对方说话风格）
        if query:
            qlen = len(query)
            if qlen < 10:
                attitude_extra += "\n【对方在发短句】你也用短句回，别写长段落。"
            elif qlen > 50:
                attitude_extra += "\n【对方在发长段】你也可以稍微说长一点，但别比他还长。"
            # 对方用很多问号→你也带点疑问语气
            if query.count("?") + query.count("？") >= 2:
                attitude_extra += "\n【对方在问问题】你先回答他的问题，别跑题。"

        if speech_guides:
            attitude_extra += "\n【你现在说话状态】" + "；".join(speech_guides) + "。"
        emotion_hint = affect_dynamics.emotion_prompt(
            self.store.state.get("emotions") or {},
            float((self.store.state.get("human") or {}).get("relationship_depth", 0)),
        )
        if emotion_hint:
            attitude_extra += "\n" + emotion_hint

        if float(att.get("anger", 0)) >= 30:
            attitude_extra += (
                "\n【你在生气/不爽】回得很短，冷淡，只说'嗯''哦''随便你'，"
                "不发表情包，不主动延伸话题，语气带刺。"
            )
        if event.images:
            attitude_extra += (
                "\n【图片】消息里有图片描述就按描述接；描述是'没加载出来/没看清'时，"
                "直接说没看到，不要说自己识别了，也不要编图里的内容。"
            )
        # 新接入的能力：发文件（对应 DSH office/present）、查文档（对应 MCP context7）
        attitude_extra += self._office_hint(event, is_owner)
        attitude_extra += self._docs_hint()
        attitude_extra += self._build_hint(is_owner)
        attitude_extra += self._pond_hint()
        if record_text:
            attitude_extra += (
                "\n【他分享了一份聊天记录，原文如下（可能是别人转的）】\n"
                + record_text[:1600]
                + "\n（按记录里真实发生的事接话；记录里的人不是他，别混。看不懂就说没看懂。）"
            )
        # 她此刻自己的念头、目标、身份与跨聊天回声（意识循环产出，不是代码台词）。
        # v5：统一由 LifeKernel 渲染；只有内核关闭时才退回旧的 mind.prompt_block。
        life_ctx = ""
        life_enabled = bool(getattr(getattr(self, "life", None), "enabled", False))
        if life_enabled and (event.is_group or (is_owner and not event.is_group)):
            try:
                life_ctx = self.life.render_reply_context(event)
            except Exception as exc:  # noqa: BLE001
                _se.handle("brain_reply.py::BrainReplyCore._reply::life_ctx", exc, level="log")
        if is_owner and not event.is_group:
            if frame.get("mode") == "answer_offer" and pending_talk:
                note = continuity.pending_note(pending_talk, now)
                if note:
                    attitude_extra += "\n" + note
                    turn_trace.note("pending_note", note[:240])
            if life_ctx:
                attitude_extra += "\n" + life_ctx
                turn_trace.note("life_ctx", life_ctx[:240])
            elif frame.get("allow_background"):
                attitude_extra += self.mind.prompt_block()
            # 内核关闭时才走旧的跨聊天直连；开启时 life_ctx 已经包含，避免重复。
            if not life_ctx:
                try:
                    board = getattr(getattr(self, "life", None), "cross_chat", None)
                    cross = board.render_for_private(max_chars=700) if board is not None else ""
                    if cross:
                        attitude_extra += "\n" + cross
                        turn_trace.note("cross_chat", cross[:240])
                except Exception as exc:  # noqa: BLE001
                    _se.handle("brain_reply.py::BrainReplyCore._reply::cross_chat", exc, level="log")
        elif event.is_group and life_ctx:
            attitude_extra += "\n" + life_ctx
            turn_trace.note("life_group_ctx", life_ctx[:240])

        # 记忆情绪余波：记忆正文已由统一记忆中枢注入，这里只按命中记忆的情绪做加成
        try:
            view = self._memory_view(is_owner, event.user_id, event.group_id if event.is_group else None)
            if view is not None and query:
                hits = self.memory_hub.recall(view.scope, query, now=now, limit=3, reinforce=False)
                memory_valence = sum(
                    float((h.extra.get("item") or {}).get("valence") or 0) for h in hits
                )
                if memory_valence:
                    current_mood = dict(self.store.state.get("mood") or {})
                    delta = max(-0.02, min(0.02, memory_valence * 0.004))
                    current_mood["valence"] = max(
                        -0.9, min(0.9, float(current_mood.get("valence", 0)) + delta)
                    )
                    self.store.set_mood(
                        float(current_mood["valence"]), float(current_mood.get("energy", 0.6))
                    )
        except Exception as exc:
            _se.handle("brain_reply.py::BrainReplyCore._reply::10", exc, level="log")

        plan_text = plan_block(plan)
        brain_text = self.human_brain.directive()
        if plan_text:
            proxy_extra = plan_text + "\n" + proxy_extra
        if brain_text:
            proxy_extra = brain_text + "\n" + proxy_extra
        if logic_block:
            proxy_extra = logic_block + "\n" + proxy_extra
        proxy_extra = (proxy_extra + "\n" + attitude_extra).strip()
        if event.batched > 1:
            proxy_extra += (
                f"\n【连续消息】对方刚才连着发了 {event.batched} 条碎片消息，"
                "先合并理解，只回一条；内容相似就总结成一句，不要逐条回答、不要复读原话。"
            )
        # 只有对外人才打码：跟主人说话时把阿明替换成“那个人”纯属自己坑自己
        if not is_owner:
            proxy_extra = self._redact_private(proxy_extra)

        memory_bank = self._memory_view(
            is_owner, event.user_id, event.group_id if event.is_group else None
        )
        if memory_bank is None:
            memory_bank = self.store.bank if is_owner else self._person_bank(event.user_id)
        # 群聊 / 好友 / 群友 / 他的非隐私旧事：合成一块
        # 只给她"看得见外面的世界"，不改作用域隔离（隐私底线不动）
        social_block = ""
        try:
            social = self._social_context(
                query, in_group=(event.group_id if event.is_group else None)
            )
            if social:
                social_block = "\n\n【外面的人和事（可以自然带出来，别当成汇报）】\n" + social
                self.store.state["social_ctx_stats"] = {
                    "at": now.isoformat(timespec="seconds"),
                    "chars": len(social),
                    "blocks": social.count("【"),
                }
            else:
                self.store.state["social_ctx_stats"] = {
                    "at": now.isoformat(timespec="seconds"), "chars": 0, "blocks": 0,
                    "why": "空的（可能配置关了/没有相关群聊与人物）",
                }
        except Exception as exc:  # noqa: BLE001
            log.warning("社交记忆拼装失败：%s: %s", type(exc).__name__, exc)

        # 能力卡：这句话如果命中某张卡（追更/约定/日记…），把卡上的提示词拼到末尾。
        # 没命中就是空字符串，一个字节都不多花。
        skill_block = ""
        try:
            picked = skillkit.default_kit().assemble(
                query, mode="group" if event.is_group else "chat"
            )
            if picked:
                skill_block = "\n\n【你这时候用得上的本事】\n" + picked
                turn_trace.note("skill", picked[:80])
        except Exception as exc:  # noqa: BLE001
            log.warning("能力卡装配失败：%s: %s", type(exc).__name__, exc)

        trace_blocks: dict[str, Any] = {}
        # 2026-11-23：跨会话交接卡（参考 dsh-familiar-memory 的 neuron_opening）。
        # 只给主人私聊：上次停在哪、她本来想问什么；群聊和别人的私聊不读。
        continuity_note = ""
        if is_owner and not event.is_group:
            try:
                from . import owner_lens
                who = owner_lens.lens(self.cfg, event.user_id)
                continuity_note = continuity.opening_note(
                    self.store,
                    int(event.user_id),
                    now,
                    name=str(who.get("name") or ""),
                    call=str(who.get("call") or ""),
                    history=history,
                )
                if continuity_note:
                    turn_trace.note("continuity", continuity_note[:120])
            except Exception as exc:  # noqa: BLE001
                _se.handle("brain_reply.py::continuity_opening::1", exc, level="silent")
        # P3-17：易变块（此刻/记忆/最近/刚说过的）不进 system，收进用户那一句。
        # 好处：system 每天不变 ⇒ 前缀缓存更稳、prompt 更小；坏处：无（她读的是同一批内容）。
        volatile_lines: list[str] = [continuity_note] if continuity_note else []
        volatile_to_user = bool(
            (self.cfg.get("bot.prompt", {}) or {}).get("volatile_to_user", True)
        )
        # 这一轮才拼出来的东西（群聊记忆 / 能力卡 / 日记 / B站旁注）一样不进 system：
        # 它们每轮都变，留在 system 里就等于 system 永远命中不了完整前缀。
        # 但**不许因此丢掉**：volatile_to_user=true 时它们拼在他那一句后面（见下面 volatile_note）。
        # 2026-11-14 阶段四：她最近真做过的事（动作总线投影）也拼在他这一句后面。
        # 以前改代码/画画/玩游戏/学B站/看空间全都不进对话，于是聊起来"我干过的事等于没发生"。
        try:
            act_block = self.act_recent_block() if hasattr(self, "act_recent_block") else ""
        except Exception:  # noqa: BLE001
            act_block = ""
        turn_extra = "" if volatile_to_user else (
            proxy_extra + social_block + skill_block + self._diary_block() + act_block + continuity_note
        )
        # 电脑世界卡 + 能力自知：只给主人私聊；世界卡说“现在怎样”，
        # 能力卡说“你能用什么”。两张都不放进 system，默认跟着 volatile 走。
        pc_block = ""
        cap_block = ""
        try:
            pc_world = getattr(self, "pc_world", None)
            # 只给主人私聊看：桌面上有什么、下载多少属于隐私，群里不该出现。
            if pc_world is not None and is_owner and not event.is_group:
                pc_block = pc_world.prompt_block()
        except Exception as exc:  # noqa: BLE001
            log.debug("电脑世界卡拼装失败：%s", exc)
        try:
            if is_owner and not event.is_group:
                from . import capability_manifest
                cap_block = capability_manifest.prompt_block(
                    policy=getattr(self, "pc_policy", None)
                )
        except Exception as exc:  # noqa: BLE001
            log.debug("能力自知卡拼装失败：%s", exc)
        pc_extra = "\n\n".join(x for x in (pc_block, cap_block) if x)
        if pc_extra and volatile_to_user:
            volatile_lines.append(pc_extra)
        # 事实边界：只给最新证据，放在易变区；聊天/主动/说说共用同一套账本。
        ground_block = ""
        try:
            from . import grounding as _grounding
            ledger = getattr(self, "grounding", None)
            if ledger is not None:
                avoid = tuple(
                    str(x).strip()
                    for x in (self.cfg.get("bot.bili_learn.avoid_topics") or [])
                    if str(x).strip()
                )
                ground_block = _grounding.prompt_block(ledger, now=now, avoid=avoid)
        except Exception as exc:  # noqa: BLE001
            log.debug("事实边界卡拼装失败：%s", exc)
        if ground_block:
            if volatile_to_user:
                volatile_lines.append(ground_block)
            else:
                turn_extra = (turn_extra + "\n\n" + ground_block).strip()
        life_obj = getattr(self, "life", None)
        life_on = bool(
            getattr(life_obj, "enabled", False)
            and getattr(life_obj, "context_inject", False)
        )
        system_text = build_system_prompt(
            self.persona,
            self.store.state,
            memory_bank,
            now,
            mode=prompt_mode,
            query=query,
            speaker=speaker,
            extra=turn_extra,
            memory_personal=bool(memory_bank is not None and not is_owner),
            collect=trace_blocks,
            volatile=volatile_lines if volatile_to_user else None,
            allow_recent_moments=bool(frame.get("allow_recent_moments")),
            # v5：旧念头不再由 persona 直接灌（私聊和群聊都不灌）；她此刻的状态
            # 由 LifeKernel 的工作区/身份统一给。这里一律抑制，避免私聊念头漏进群。
            suppress_thoughts=True,
            # v5：自主性内核开启时，自我叙事只由 LifeIdentity 提供一份；
            # 旧 mind.self_narrative 留作历史证据，不再与它抢同一张卡。
            include_self_narrative=not life_on,
        )
        # v5：把“她此刻是自主的，不是等指令的问答机”作为一张独立卡注入，
        # 与人格、记忆、生活流并列；群聊/私聊的边界也由它自己说清。
        try:
            from . import autonomy_v6
            auto_block = autonomy_v6.build_autonomy_block(cfg=self.cfg, event=event)
            if auto_block:
                system_text = (system_text + "\n\n" + auto_block).strip()
                trace_blocks["autonomy_v6"] = len(auto_block)
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_reply.py::BrainReplyCore._reply::autonomy_v6", exc, level="log")
        system_text, system_fit = self._fit_system(system_text)
        volatile_note = ""
        if volatile_to_user:
            # ⚠️ 2026-11-14 修的坑：以前这里写 `turn_extra = "" if volatile_to_user else (...)`，
            # 结果 `proxy_extra`（态度/机况/心理/认知/群聊记忆/能力卡…）在默认配置下**整段被丢掉**，
            # 群里她根本看不到"这个群里都有谁"。现在 volatile 的东西一律拼进他这一句，不许吞。
            # 阶段四·prompt_budget：每块先领额度（volatile 2200 / extra 2400 / act 600），
            # 超了截尾巴；总数超了先丢动作摘要；system 不参与（她的本体不许砍）。
            pieces, picked = self._budget_pieces({
                "volatile": volatile_lines,
                "extra": [proxy_extra, social_block, skill_block, self._diary_block()],
                "act": [act_block],
            }, system_text=system_text)
            if pieces:
                volatile_note = "\n\n【你现在的情况】\n" + "\n".join(pieces)
            turn_extra = ""
            try:
                turn_trace.note("prompt_split", {
                    "system": len(system_text),
                    "volatile": len(volatile_note),
                    "system_fit": system_fit,
                })
                turn_trace.note("prompt_budget", picked)
            except Exception as exc:  # noqa: BLE001
                _se.handle("brain_reply.py::BrainReplyCore._reply::9", exc, level="silent")
        else:
            turn_extra = (
                proxy_extra + social_block + skill_block + self._diary_block()
                + act_block + pc_extra
            )
            volatile_note = ""
        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_text}
        ]
        prev_ts: datetime | None = None
        for item in history:
            role = "assistant" if item.get("role") == "assistant" else "user"
            text = item.get("text", "")
            if not text:
                continue
            # 群聊/好友也要看到自己上一句，否则会接不上上下文；
            # 只过滤真正的隐私内容，不把自己的回复删掉。
            if event.is_group:
                if self._contains_private(text):
                    continue
            elif not is_owner:
                if int(item.get("user_id") or 0) == int(self.owner_qq or 0):
                    continue
                if self._contains_private(text):
                    continue
            text = text[:240]
            if item.get("name") and role == "user":
                text = f"{item['name']}：{text}"
            # 时间标记：隔得久就告诉模型"这是几小时前的话"，否则她会把旧话题当刚说的接
            ts = parse_iso(item.get("ts"))
            if ts and prev_ts and (ts - prev_ts).total_seconds() >= 1800:
                text = f"【隔了 {human_gap(prev_ts, ts).replace('前', '')}】" + text
            if ts:
                prev_ts = ts
            messages.append({"role": role, "content": text})
        # 最后一句也要标：距离上一条隔了多久（她才知道"这是接着刚才聊，还是隔了半天"）
        gap_note = ""
        if prev_ts:
            elapsed = (now - prev_ts).total_seconds()
            if elapsed >= 1800:
                gap_note = f"【距上一句隔了 {human_gap(prev_ts, now).replace('前', '')}】"
        seen = (bili_seen + "\n\n") if bili_seen else ""
        # 约定与日子：贴在他这一句旁边（"该不该提"跟他问什么有关，不能塞进人设里）
        ledger_note = ""
        try:
            ledger_ctx = self._ledger_context(now)
            if ledger_ctx:
                ledger_note = "\n\n" + ledger_ctx
                turn_trace.note("ledger_ctx", ledger_ctx[:120])
        except Exception as exc:  # noqa: BLE001
            log.warning("约定账本注入失败：%s: %s", type(exc).__name__, exc)
        messages.append({
            "role": "user",
            "content": seen + gap_note + query + self._turn_kb + self._turn_qzone + self._turn_hint
            + self._build_suffix(is_owner)
            + self._capability_suffix(query) + ledger_note + volatile_note,
        })
        # 打点：从收到消息到提示词准备好花了多久（记忆检索/意识循环/能力提示都算在这里）
        try:
            self._phase_ms["prep"] = int((time.perf_counter() - self._turn_started) * 1000)
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_reply.py::BrainReplyCore._reply::10", exc, level="silent")
        # 记录本轮的 prompt 体积构成，控制台"Token 统计"直接看得到钱花在哪
        try:
            sys_chars = len(messages[0]["content"])
            hist_chars = sum(len(m["content"]) for m in messages[1:])
            self.store.state["prompt_stats"] = {
                "at": f"{now:%Y-%m-%dT%H:%M:%S}",
                "mode": prompt_mode,
                "system": sys_chars,
                "history": hist_chars,
                "total": sys_chars + hist_chars,
                "plan": len(plan_text),
                "brain": len(brain_text),
                "logic": len(logic_block),
                "extra": len(attitude_extra),
                "message": len(query),
                "history_items": len(history),
            }
            # 回合追踪：这一轮的提示词由哪些块组成、各占多少字符，以及真正发出去的人设全文
            try:
                turn_trace.note_blocks(trace_blocks)
                turn_trace.note("hist_chars", hist_chars)
                turn_trace.note("plan", str(plan_text or "")[:300])
                turn_trace.note("attitude", str(attitude_extra or "")[:300])
                turn_trace.note("mood", self.store.state.get("mood"))
                turn_trace.note_system_prompt(messages[0]["content"])
            except Exception as exc:  # noqa: BLE001
                _se.handle("brain_reply.py::BrainReplyCore._reply::11", exc, level="silent")
            # 提示词莫名长起来时，日志里得能看出是哪一段胖了（踩过 11.8 万字符那次）
            if sys_chars + hist_chars > 30000:
                log.warning(
                    "prompt 偏大：total=%s（设定 %s / 历史 %s / 额外 %s / 规划 %s / 脑子 %s / 逻辑 %s / 记录 %s）",
                    sys_chars + hist_chars, sys_chars, hist_chars, len(attitude_extra),
                    len(plan_text), len(brain_text), len(logic_block),
                    len(str(record_text or "")),
                )
        except Exception as exc:
            _se.handle("brain_reply.py::BrainReplyCore._reply::14", exc, level="log")

        try:
            llm_started = time.perf_counter()
            chat_timeout = float((self.cfg.get("bot.latency", {}) or {}).get("chat_timeout", 45))
            # 2026-11-17 晚实测（tools/e2e_smoke.py 的由来）：
            # 同一句提示词，medium 档下 finish_reason=length、正文 0~1 字（200 token 里
            # 198 给了推理），off 档下 finish_reason=stop、正文完整、2.4 秒返回。
            # 也就是说开着思考时她"把话全想在心里、一个字说不出来"——
            # 22:07 那条"鱼卡在网路那头了"就是这么发出去的。
            # 聊天是"说人话"，推理零收益，所以**默认关**；
            # 只有真需要想的长问题才给 low（不给 medium/high）。
            effort: str = "off"
            if bool((self.cfg.get("bot.latency", {}) or {}).get("adaptive_thinking", True)):
                if len(query) > 12 and re.search(r"为什么|怎么|如何|分析|建议|比较|区别", query):
                    effort = "low"
            raw = self.llm.chat(
                messages, purpose="chat", temperature=1.05, timeout=chat_timeout,
                reasoning_effort=effort,
            )
            self._turn_llm_ms = int((time.perf_counter() - llm_started) * 1000)
            raw = self._resolve_search(raw, messages)
            raw = self._resolve_docs(raw, messages)
        except LLMError as exc:
            # 注意：下面 934 行那个 `except Exception as exc` 会遮蔽并**解绑**这个名字
            # （Python 3 的 except 变量在块尾会被删掉），所以错误标签必须在这里先存下来。
            llm_err_tag = f"llm:{type(exc).__name__}"
            log.error("生成回复失败：%s", exc)
            self.store.state["last_error"] = f"{now:%H:%M} {exc}"
            # 面板/体检要能看出"上次出错是什么时候"（以前只有 last_error，没人写 last_error_at）
            self.store.state["last_error_at"] = now.isoformat(timespec="seconds")
            self._save_error_stat("llm", exc)
            try:
                self.cognition.did_wrong("刚才脑子卡了一下，没接住他的话")
            except Exception as exc:  # noqa: BLE001
                _se.handle("brain_reply.py::BrainReplyCore._reply::12", exc, level="silent")
            self._save_state()
            # 上游熔断着的时候，再调一次 `_one_liner` 必然也失败（白烧一次往返），
            # 直接说实话：连不上，等两分钟。
            broke = False
            try:
                health = getattr(self.llm, "health", None)
                broke = bool(callable(health) and health().get("breaker_open"))
            except Exception:  # noqa: BLE001
                broke = False
            fallback = ""
            if not broke:
                fallback = self._one_liner(
                    "你刚才脑子卡了一下没组织好语言，有点不好意思地撒个娇说等下，1句。",
                    "",
                )
            fallback = fallback or self._stall_line()
            if fallback:
                self._send(event, fallback, record=True)
            # `_send` 发成功时自己会结账；被出口拦下、或者压根没兜底句时这里补一笔。
            # finish() 是幂等的（`done` 了就返回 None），所以不会重复落盘。
            turn_trace.finish("", error=llm_err_tag)
            return

        # 他让她「去某某群说句话」时，模型用 [[GROUP: 群名 | 内容]] 表示，这里真发出去
        raw = self._deliver_group_say(raw, is_owner=is_owner)
        raw, sticker_hint = self._extract_sticker(raw)
        # 模型自己写的 [[STICKER: xx]] 是它主动挑的，不再额外花一次调用去"审"它；
        # 只有随机兜底挑的那种才让模型判断一次（这是每天几十次小调用的来源）。
        sticker_explicit = bool(sticker_hint)
        doc_spec: dict[str, Any] | None = None
        if self._office_enabled():
            raw, doc_spec = self._extract_doc(raw)
        att = self.attitudes.effective(event.user_id, self.persona, self.store.state)
        rage_reply = bool(event.is_group and event.group_id and self._rage_group(event.group_id))
        expert_mode = str(self.store.state.get("reply_mode") or "").lower() in ("expert", "old", "long")
        if rage_reply:
            max_chars = 220
        elif expert_mode:
            max_chars = int(
                self.cfg.get(
                    "bot.group_reply_max_chars" if event.is_group else "bot.reply_max_chars",
                    260 if event.is_group else 360,
                )
            )
        else:
            group_chat = event.is_group and not is_owner
            max_chars = 120 if group_chat else 140
            if float(att.get("patience", 0.5)) < 0.4 or float((att.get("human") or {}).get("energy", 0.6)) < 0.3:
                max_chars = 80 if group_chat else 90
            elif float(att.get("warmth", 0.5)) > 0.75:
                max_chars = 130 if group_chat else 160
        # 态度对长度的硬影响：**两种模式都要生效**。
        # 以前这段只写在非 expert 分支里，而线上 reply_mode=expert → 态度根本没机会改长度，
        # 这就是他说的"态度系统一点用都没有"。
        try:
            anger = float(att.get("anger", 0) or 0)
            patience = float(att.get("patience", 0.5) or 0.5)
            warmth = float(att.get("warmth", 0.5) or 0.5)
            if anger >= 55:
                max_chars = min(max_chars, 90)
            elif patience <= 0.25:
                max_chars = min(max_chars, 90)
            elif patience <= 0.4:
                max_chars = int(max_chars * 0.7)
            elif warmth >= 0.8 and patience > 0.5:
                max_chars = int(max_chars * 1.15)
        except (TypeError, ValueError) as exc:
            _se.handle("brain_reply.py::BrainReplyCore._reply::16", exc, level="log")
        reply = clean_reply(
            raw,
            self.persona.get("name", ""),
            max_chars=max_chars,
        )
        reply = self._sanitize_insult_reply(reply)
        reply = self._logic_retry(messages, reply, plan, max_chars)
        try:
            from . import voice_profile
            reply, before, after = voice_profile.repair_with_report(reply)
            if before:
                log.info("鱼八股体检命中：%s -> %s（%s）",
                         "/".join(before), "/".join(after) or "已清", reply[:60])
            # 词表只能削包装；结构层的“先接住—再解释—再反问”交给第二遍模型。
            # 阿明 2026-11-22 明确说 token 不是问题，宁可贵一点也别让她继续背模板。
            if not rage_reply:
                styled = voice_profile.style_rewrite(
                    reply, self.llm, context=str(getattr(event, "text", "") or "")
                )
                if styled and styled != reply:
                    log.info("鱼八股结构改写：%s -> %s", reply[:50], styled[:50])
                    reply = voice_profile.repair(styled)
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_reply.py::BrainReplyCore._reply::voice_repair", exc, level="silent")
        if rage_reply:
            reply = self._rage_guard(reply, is_owner, event.text)
        if not reply:
            if self._insult_score(event.text):
                reply = self._one_liner(
                    "对方在骂你，你回一句带小脾气的话怼回去，别用脏话，短一点，1句。",
                    "嘴放干净点",
                )
            else:
                reply = self._one_liner(
                    "你刚想了半天没组织好语言，撒个娇说等下，1句。",
                    "等下哦",
                )
            if not reply:
                log.warning("模型返回空回复，fallback 也失败")
                turn_trace.finish("", error=turn_trace.NO_REPLY)
                return
        if self._insult_score(event.text) and (
            float(att.get("anger", 0)) >= 25 or float(att.get("sharpness", 0)) >= 0.5
        ):
            if not re.search(r"靠|妈的|他妈的|少来|滚|有病", reply):
                reply = "靠，" + reply
        reply = self._humanize_line(reply, event, att)
        rage_now = bool(event.is_group and event.group_id and self._rage_group(event.group_id))
        if rage_now:
            reply = self._rage_guard(reply, is_owner, event.text)
        comfort_now = bool(not event.is_group and self._comfort_context(event.user_id))
        if not self._stickers_enabled():
            sticker_hint = ""
        if not sticker_hint:
            sticker_hint = self._sticker_fallback(reply)
        if rage_now:
            # 狂暴模式不发表情包，只用文字连续攻击
            sticker_hint = ""
        elif comfort_now:
            # 安慰模式只发可爱、抱抱类的安慰表情；高风险情绪不发表情
            chance = float((self.cfg.get("bot.comfort", {}) or {}).get("sticker_chance", 0.8))
            sticker_hint = "comfort" if random.random() < chance else ""
        elif not sticker_hint:
            sticker_settings = self.cfg.get("bot.stickers", {}) or {}
            chance = sticker_settings.get("group_chance", 0.55) if event.is_group else sticker_settings.get("chance", 0.4)
            if random.random() < float(chance):
                sticker_hint = random.choice(("cute", "happy", "laugh", "speechless"))
        if sticker_hint:
            if not self._sticker_allowed(event, reply, sticker_hint):
                sticker_hint = ""
            elif not rage_now and not comfort_now:
                # 模型自己挑的表情直接发；随机兜底的才花一次调用判断（省半天几十次小调用）
                if sticker_explicit:
                    pass
                else:
                    budget_ms = int((self.cfg.get("bot.latency", {}) or {}).get("sticker_budget_ms", 6000))
                    if self._turn_llm_ms and self._turn_llm_ms > budget_ms:
                        sticker_hint = ""
                    else:
                        sticker_hint = self._judge_sticker(event, reply, sticker_hint)
        if not rage_now:
            reply = self._maybe_kaomoji(reply, is_group=bool(getattr(event, "is_group", False)))
        if self._active_target():
            quoted = re.findall(r"[\'\"「]([^\'\"」]{2,200})[\'\"」]", reply)
            draft = quoted[-1] if quoted else ""
            if not draft:
                match = re.search(r"(?:说|发)[：:]\s*(.{2,200})", reply)
                if match:
                    draft = match.group(1).strip()
            if draft:
                self.store.state["last_draft"] = draft
                self._save_state()

        reply = self._strip_unsolicited_daily_detail(reply, query)
        if not event.is_group:
            if is_owner:
                self.agency.observe_owner(query, reply, now, uid=int(event.user_id or 0))
                # 2026-11-23：把这一轮收成跨会话交接卡。下次隔 2 小时以上再开口，
                # 她会先接上「上次停在哪/本来想问什么」，不用每次从「在吗」重新开始。
                try:
                    from . import owner_lens
                    who = owner_lens.lens(self.cfg, event.user_id)
                    continuity.remember(
                        self.store,
                        int(event.user_id or 0),
                        history,
                        query,
                        reply,
                        now,
                        name=str(who.get("name") or getattr(event, "nickname", "") or ""),
                        call=str(who.get("call") or ""),
                        mood=str((self.store.state.get("mood") or {}).get("label") or ""),
                        pending=pending_talk,
                    )
                    # “你说”这一轮已经把 offer 讲掉了；下一轮若再说“然后呢”，
                    # 从她刚发出去的这句接着走，不要重复同一件旧事。
                    if frame.get("mode") == "answer_offer":
                        from . import talk_material
                        continuity.clear_offer(
                            self.store, int(event.user_id or 0),
                            reason="answered offer", now=now,
                        )
                        talk_material.clear_pending(self.store.state)
                        self._save_state()
                except Exception as exc:  # noqa: BLE001
                    _se.handle("brain_reply.py::continuity_remember::1", exc, level="log")
                # v2.0 S1 影子观察：只判不拦，记录「如果准入生效会怎么判」。
                # 任何异常都不许影响她说话；开关在 flags.json（当前 rollout=0）。
                try:
                    from . import memory_gate
                    memory_gate.observe(
                        query,
                        source="owner_turn",
                        turn_id=str(getattr(event, "message_id", "") or ""),
                        reply=reply,
                    )
                except Exception as exc:  # noqa: BLE001
                    _se.handle("brain_reply.py::memory_gate_observe::1", exc, level="log")
        self._deliver(event, reply, sticker_hint)
        # 群聊“插一句”的台阶/额度，必须等她真的发出去后再记账。
        # 模型可能先被允许插话、随后又判断“这轮不接”；以前那也会记成插过，
        # 结果群里进入 20 分钟冷却，表现就是频率越来越低。
        try:
            cand = getattr(self, "_group_turn_candidate", None)
            if event.is_group and event.group_id and cand and cand.get("gid") == event.group_id:
                mid = str(getattr(event, "message_id", "") or "")
                if not cand.get("message_id") or not mid or cand.get("message_id") == mid:
                    self._group_turn_commit(event.group_id, cand)
            self._group_turn_candidate = None
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_reply.py::BrainReplyCore._reply::group_turn_commit", exc, level="silent")
        if doc_spec is not None:
            if self._file_allowed(event, is_owner):
                self._send_document(event, doc_spec)
            else:
                log.info("跳过发文件：这个群不满足发文件条件")
                self._send(event, "文件我这边不方便发，你私聊我要吧")
        started = getattr(self, "_turn_started", None)
        if started:
            total = time.perf_counter() - started
            phases = getattr(self, "_phase_ms", {}) or {}
            prep_ms = int(phases.get("prep", 0))
            plan_ms = int(getattr(self, "_plan_ms", 0) or 0)
            # "准备"里其实含着规划，所以再算一个"准备净耗时"，才知道钱花在哪
            prep_net = max(0, prep_ms - plan_ms) / 1000
            log.info(
                "本轮耗时 %.1f 秒（准备 %.1f[其中规划 %.1f、其余 %.1f] / 模型 %.1f / 联网 %.1f，%s 字，%s）",
                total, prep_ms / 1000, plan_ms / 1000, prep_net,
                self._turn_llm_ms / 1000, int(phases.get("web", 0)) / 1000,
                len(reply), "群聊" if event.is_group else "私聊",
            )
            self.store.state["last_turn_timing"] = {
                "at": now.isoformat(timespec="seconds"),
                "total_ms": int(total * 1000),
                "llm_ms": int(self._turn_llm_ms),
                "plan_ms": int(phases.get("plan", 0)),
                "web_ms": int(phases.get("web", 0)),
                "chars": len(reply),
                "mode": "group" if event.is_group else "private",
            }
        self.store.state["reflection_pending"] = int(self.store.state.get("reflection_pending", 0)) + 1
        self._save_state()
        self._kick_reflection()








    # 技术句/错误提示后面挂颜文字最扎眼（"模型请求失败 ( •̀ ω •́ )✧"）
    _TECH_WORDS = ("失败", "报错", "错误", "接口", "超时", "重试", "参数", "配置", "额度",
                   "token", "API", "HTTP", "代码", "安装", "版本", "日志")





    # 问到"能不能上网/学东西"时贴上这条：她对这块的自我认知一直是错的
    _CAPABILITY_Q = re.compile(r"B站|b站|哔哩|bilibili|学东西|自学|上网|联网|浏览器|视频|抖音|查资料")







    # 施工细节这些词绝不能出现在聊天里（"看了 14 步没动手"就是漏出来的原话）
    _BUILD_JARGON = ("步没动手", "只读", "步数", "idle", "trail", "changed", "summary",
                     "grep", "read_lines", "patch", "py_compile", "smoke")














    # 上游挂掉时的兜底句：以前固定一句「等下哦，我刚才走神了」，
    # 中转站一整夜 502 的时候他连着看三四遍同一句，像坏了。
    # 2026-11-12（P2）：这些句子只在**上游真的挂了**时出现，所以必须说实话。
    # 以前那几句「鱼鳍打滑了，重来重来」等于承认"我听懂了但没答上"，
    # 主人会以为是自己说错了（历史共发 162 次，最差一天占她当日说话的 26%）。
    _STALL_LINES = speech_out.HONEST_STALLS


    # 他把"已经给了/收到了"说回来时，把对应账本条目结掉。
    # 以前账本只会自己数日子，万圣南瓜早就递给他了还天天催。
    _ACK_WORDS = (
        "已经给了", "给了", "收到了", "拿到了", "吃完了", "已经吃了", "吃了",
        "弄好了", "办好了", "已经弄", "已经办", "不是已经", "早给了",
    )









# ---- 第 5 批：小工具搬到 reply/helpers.py，这里原样引回 ----
from .reply.helpers import (  # noqa: E402
    _KICKED_PATTERNS,
    _REST_WORDS,
    _gist,
    _looks_kicked,
    _looks_rest,
    _same_gist,
    _text_close,
)

# ---- 2026-11-15 第 5 批：按职能拆出去的配件拼回来 ----
from .reply.compose import ReplyCompose  # noqa: E402
from .reply.context import ReplyContext  # noqa: E402
from .reply.deliver import ReplyDeliver  # noqa: E402


class BrainReplyMixin(BrainBubblesMixin, BrainGroupReplyMixin,
                      ReplyCompose, ReplyContext, ReplyDeliver, BrainReplyCore):
    """回复流水：本体 + 分气泡 + 群聊判断 + 上下文/写句子/发送（对外名字不变）。"""