# -*- coding: utf-8 -*-
"""主动开口、动作结果回写、谈资（2026-11-15 从 brain_mind.py 机械拆出，方法体没改）"""

from __future__ import annotations

from .. import safe_errors
from .. import topic_guard

import random
from datetime import datetime, timedelta
from typing import Any
import json
import logging
import threading
import time
from pathlib import Path
from .. import qzone, turn_trace, vision
from .. import proactive_race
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
from ..brain_mind import Any, LLMError, OneBotError, build_system_prompt, clean_reply, datetime, human_gap, in_quiet_hours, log, parse_iso, parse_json, random, timedelta


class MindProactive:

    def _note_act_result(self, do: str, ok: bool, detail: str = "",
                         now: datetime | None = None) -> dict[str, Any]:
        """意识闭环：她决定做的事有了结果，要"心里有数"。

        以前只有"成功时驱力被安抚"这一项，**失败就只写日志**，也不进记忆 ——
        结果是"她做的事"和"她自己的状态"是割裂的：做成事不开心、做不成不长记性。
        现在统一回写四处：
        - 心情：成功 +一点，失败 −一点、压力 +一点（上下限都夹住，不会飘）
        - 记忆：成功写一条经历（记得自己做过什么），失败写一句日记（这条没成）
        - 自我模型：记下这次经历，供下一次决策参考
        - `state["act_log"]`：面板和 `/api/diag` 能看"她最近自己做过什么、成没成"
        """
        now = now or datetime.now()
        do = str(do or "")[:20]
        detail = str(detail or "")[:120]
        effects: dict[str, Any] = {"do": do, "ok": bool(ok)}
        # ① 心情 / 压力
        try:
            mood = dict(self.store.state.get("mood") or {})
            human = dict(self.store.state.get("human") or {})
            v = float(mood.get("valence", 0) or 0)
            stress = float(human.get("stress", 0.2) or 0.2)
            if ok:
                v = min(0.75, v + 0.035)
                stress = max(0.0, stress - 0.02)
            else:
                v = max(-0.6, v - 0.03)
                stress = min(1.0, stress + 0.05)
            mood["valence"] = round(v, 3)
            human["stress"] = round(stress, 3)
            try:
                from .. import linker

                mood["label"] = linker.mood_label(v, float(mood.get("energy", 0.6) or 0.6))
            except Exception as _e84:  # noqa: BLE001
                safe_errors.handle("mind_parts/proactive._note_act_result", _e84)
                pass
            self.store.state["mood"] = mood
            self.store.state["human"] = human
            effects["mood"] = round(v, 3)
        except Exception as exc:  # noqa: BLE001
            log.debug("回写心情失败：%s", exc)
        # ② 记忆：做成 → 经历；没成 → 日记（长记性）
        try:
            bank = getattr(self.store, "bank", None)
            # 2026-11-06 修（阿明："记不住东西 / 经常说同一个话题"）：她每发一句话
            # 都往记忆里塞一条「我自己message：…」，记忆被自己的口水话灌满，
            # 真正的经历被挤掉，回想时又把自己的话当成"聊过的事"再说一遍。
            # 发消息本身不算经历（历史记录里已经有了），这里只记真做过的事。
            chit_chat = str(do or "").lower() in ("message", "reply", "chat")
            if bank is not None and detail and not chit_chat:
                if ok:
                    bank.add_episode(f"我自己{do}：{detail}",
                                     topics=[do], importance=0.45, kind="act",
                                     verification="verified")
                else:
                    bank.add_journal(f"{do} 没做成：{detail}", verification="verified")
                effects["memory"] = True
        except Exception as exc:  # noqa: BLE001
            log.debug("回写记忆失败：%s", exc)
        # ③ 自我模型 + ④ 行为日志
        try:
            self.self_model.note_action(f"act_{do}", detail, now)
        except Exception as _e111:  # noqa: BLE001
            safe_errors.handle("mind_parts/proactive._note_act_result", _e111)
            pass
        try:
            rows = list(self.store.state.get("act_log") or [])
            rows.append({"at": now.isoformat(timespec="seconds"), "do": do,
                         "ok": bool(ok), "detail": detail})
            self.store.state["act_log"] = rows[-30:]
        except Exception as exc:  # noqa: BLE001
            log.debug("回写动作日志失败：%s", exc)
        # v7：独立额度账本，只记意识循环自己的动作（act_log 还要给面板看最近 30 条）
        try:
            rows = list(self.store.state.get("autonomy_budget") or [])
            rows.append({"at": now.isoformat(timespec="seconds"), "do": do,
                         "ok": bool(ok)})
            self.store.state["autonomy_budget"] = rows[-500:]
        except Exception as exc:  # noqa: BLE001
            log.debug("回写自主动作额度失败：%s", exc)
        # ⑤ 动作总线（2026-11-14 阶段四）：聊天要靠它回答"你最近干了啥"
        try:
            bus = self.act_bus() if hasattr(self, "act_bus") else None
            if bus is not None:
                # 动作名可能还是老英文（moment/message/edit），落库前换成中文，
                # 不然聊天和面板里会冒出"我自己moment："这种机器话。
                from ..act_bus import VERB_LABEL as _VB, VERB_ALIAS as _VA

                _verb = _VA.get(str(do), str(do))
                _name = _VB.get(_verb, str(do))
                bus.emit(
                    _verb,
                    object=detail[:120],
                    result="ok" if ok else "fail",
                    summary=(f"我自己{_name}：{detail}" if ok else f"{_name}没做成：{detail}")[:200],
                    source="act_result",
                    idem=f"{do}:{now.isoformat(timespec='minutes')}:{detail[:40]}",
                    now=now,
                )
                effects["bus"] = True
        except Exception as exc:  # noqa: BLE001
            log.debug("写动作总线失败：%s", exc)
        # ⑥ 自主性内核：把“她做过什么、成没成”写回意图板/事件流/微反思。
        # 这是 v3 的结果回流口；失败不影响这轮动作本身。
        try:
            life = getattr(self, "life", None)
            if life is not None:
                life.after_outcome(do, bool(ok), detail, now)
        except Exception as exc:  # noqa: BLE001
            log.debug("生命内核 after_outcome 失败：%s", exc)
        self._save_state()
        return effects
    def proactive_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        # 意识循环接管之后，主动开口由她自己决定（有想法、有目标才说），
        # 不再走这套“按概率套模板”的老逻辑。
        if getattr(self, "mind", None) is not None and self.mind.enabled():
            return False
        if self._sleep_active(now):
            return False
        p = self.cfg.get("bot.proactive", {})
        if not p.get("enabled", True):
            return False
        if not self.owner_qq:
            return False
        if not self.store.state.get("last_user_at"):
            # 还没真正聊过，不主动打扰
            return False

        muted_until = parse_iso(self.store.state.get("muted_until"))
        if muted_until and now < muted_until:
            return False
        if in_quiet_hours(now, p.get("quiet_hours")):
            return False
        # E10: 在生气时不主动找主人（闹小别扭）
        owner_att = self.attitudes.effective(self.owner_qq, self.persona, self.store.state)
        if float(owner_att.get("anger", 0)) >= 40:
            log.info("主动消息：在生气，不找主人")
            return False
        if int(self.store.state["daily"].get("proactive", 0)) >= int(p.get("max_per_day", 6)):
            return False
        if int(self.store.state.get("unanswered_proactive", 0)) >= int(p.get("backoff_after_unanswered", 2)):
            return False

        last_proactive = parse_iso(self.store.state.get("last_proactive_at"))
        if last_proactive and (now - last_proactive) < timedelta(minutes=int(p.get("min_gap_minutes", 90))):
            return False
        last_user = parse_iso(self.store.state.get("last_user_at"))
        if last_user and (now - last_user) < timedelta(minutes=int(p.get("min_idle_minutes", 30))):
            # 刚聊过，别插嘴
            return False
        # 2026-11-23：记下开始生成时的「主人最后开口时间」。模型想 2~5 秒，
        # 这期间他如果又发了一句，这条主动消息就不该再插进去。
        race_mark = str(self.store.state.get("last_user_at") or "")
        impulse = self.agency.due(now, uid=int(self.owner_qq or 0))
        if not impulse:
            # 没有具体挂念就不打扰；不是定时问候
            return False
        self.store.state["last_proactive_check_at"] = now.isoformat(timespec="seconds")
        self._save_state()

        # 内驱力影响：社交需求高→更可能主动发消息
        drives = self.store.state.get("drives") or {}
        social_need = float(drives.get("social_need", 0))
        boredom = float(drives.get("boredom", 0))
        # 基础概率0.3，社交需求和无聊各加最多0.35
        chance = 0.3 + social_need * 0.35 + boredom * 0.3
        # 五根弦也说话（以前只有 social_need/boredom 那套旧驱力参与，新的 drives 完全没影响决策）：
        #   想有人陪 → 更想找他；"想歇会儿"绷紧 → 不想理人；想说/想靠近 → 更愿意开口
        try:
            if self.store.state.get("wants_company"):
                chance += 0.2
            chance += max(0.0, self.drives.level("expression") - 0.55) * 0.4
            chance += max(0.0, self.drives.level("affiliation") - 0.5) * 0.35
            chance -= max(0.0, self.drives.level("rest") - 0.6) * 0.9
            if float((self.store.state.get("human") or {}).get("social_battery", 1.0) or 1.0) < 0.2:
                chance -= 0.15
            # 态度也管"想不想主动找他"：很暖就敢凑上来，气头上/没耐心就先不说
            att = self.attitudes.effective(self.owner_qq, self.persona, self.store.state)
            warmth = float(att.get("warmth", 0.55) or 0.55)
            anger = float(att.get("anger", 0) or 0)
            patience = float(att.get("patience", 0.55) or 0.55)
            if warmth >= 0.8 and patience > 0.5:
                chance += 0.08
            if anger >= 40:
                chance -= 0.2
            if patience <= 0.3:
                chance -= 0.1
        except Exception as _e217:  # noqa: BLE001
            safe_errors.handle("mind_parts/proactive.proactive_tick", _e217)
            pass
        chance = max(0.02, min(0.95, chance))
        if random.random() > chance:
            return False
        # 意志力：刚说过一次他还没回，她可能"忍住了"（central_brain.suppress 以前没人调用）
        try:
            if int(self.store.state.get("unanswered_proactive") or 0) >= 1:
                if self.central.suppress("proactive", "刚说过还没回"):
                    self.store.state["last_suppressed_proactive"] = now.isoformat(timespec="seconds")
                    # 有话想说又咽回去了 → 记进"没说出口的话"（会进提示词，影响她之后的语气）
                    try:
                        self.psychology.wanted_to_say("他忙")
                    except Exception as _e230:  # noqa: BLE001
                        safe_errors.handle("mind_parts/proactive.proactive_tick", _e230)
                        pass
                    return False
        except Exception as _e233:  # noqa: BLE001
            safe_errors.handle("mind_parts/proactive.proactive_tick", _e233)
            pass
        # 这个标记是一次性的：这次主动就用掉了
        self.store.state.pop("wants_company", None)

        history = self.store.history(self.owner_qq, 14)
        history = topic_guard.drop_game_echoes(list(history or []))
        if not history and not self.store.state.get("self_narrative"):
            # 刚认识、没聊过，不主动打扰
            return False

        transcript = "\n".join(
            f"{'我' if item.get('role') == 'assistant' else self.owner_name}：{item.get('text', '')}"
            for item in history[-10:]
            if not self._proactive_template_line(str(item.get("text", "")))
        )
        # 过滤掉她自己在折腾的技术小玩意（小窗/便签/按钮），别拿来当主动开场
        _raw_thoughts = [t for t in (self.store.state.get("thoughts") or [])
                         if not any(w in str(t) for w in
                                    ("小窗", "便签", "运行键", "红字", "按钮", "这个钮", "钮"))]
        thoughts = "、".join(_raw_thoughts) or "没有特别挂着的"
        cooling_topics = [kw for kw in (self.cfg.get("bot.cool_topics") or [])
                          if self._topic_cooling(kw)]
        cool_hint = ""
        if cooling_topics:
            cool_hint = f"不要主动提{'、'.join(cooling_topics)}；"
        mat_block, mat_cards = self._material_cards(now)
        ground_block = ""
        try:
            from .. import grounding as _grounding
            ledger = getattr(self, "grounding", None)
            if ledger is not None:
                ground_block = _grounding.prompt_block(ledger, now=now)
        except Exception as exc:  # noqa: BLE001
            log.warning("主动消息拼接地层失败，先不带证据：%s", exc)
            ground_block = ""
        system = build_system_prompt(
            self.persona,
            self.store.state,
            self.store.bank,
            now,
            mode="proactive",
            query=transcript,
            extra=(
                (ground_block + "\n" if ground_block else "") +
                "不要追问对方没回答过的问题；" + cool_hint +
                "如果对方最近说过没看完、在忙、别问，就换一个轻松话题。"
                + self.agency.prompt(impulse) +
                "开场必须落在他/你今天真接触过的具体一件事上（见下），"
                "不许拿几点、天气、自己的状态当开场；说不出具体的事就选 wait。"
                "\n只输出 JSON，格式："
                '{"action":"message|wait","message":"要发的话","thought":"你脑子里冒出的念头","reason":"为什么现在说"}'
            ),
        )
        user = (
            f"现在是 {now:%m月%d日 %H:%M}（{self._weekday(now)}）。\n"
            f"上次聊天：{human_gap(parse_iso(self.store.state.get('last_user_at')), now)}。\n"
            f"你最近记挂的事：{thoughts}\n"
            f"此刻自发想起：{impulse.get('text','')}（{impulse.get('reason','')}）\n"
            f"你们最近聊的：\n{transcript or '（还没聊过）'}\n"
            + (mat_block + "\n" if mat_block else "")
            + "\n你要不要现在主动发条消息？如果没什么真想说的，就选 wait。"
        )
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="proactive",
                json_mode=True,
                temperature=1.15,
            )
        except LLMError as exc:
            log.error("主动消息决策失败：%s", exc)
            return False

        decision = parse_json(raw)
        thought = str(decision.get("thought") or "").strip()
        if thought:
            self.store.add_thought(thought)
        if decision.get("action") != "message":
            log.info("主动消息：算了（%s）", decision.get("reason", ""))
            self.agency.consume(impulse, sent=False)
            return False

        message = clean_reply(str(decision.get("message") or ""), self.persona.get("name", ""))
        if not message:
            return False
        message = self._proactive_dedupe(message, now)
        if not message:
            log.info("主动消息：跟最近说过的撞了，这次不发")
            self.agency.consume(impulse, sent=False)
            return False
        # 统一事实闸：主动消息也走同一本证据账本，不靠 persona 的一句话自觉。
        try:
            from .. import grounding as _g
            ledger = getattr(self, "grounding", None)
            if ledger is not None:
                clean, problems = _g.enforce(message, ledger, now=now)
                if problems:
                    log.info("主动消息含无证据经历，已删：%s", problems[0].reason)
                message = clean
        except Exception as exc:  # noqa: BLE001
            log.warning("主动消息事实核对失败，按原句继续：%s", exc)
            pass
        if not message:
            log.info("主动消息删完无证据经历后没剩内容，这次不发")
            self.agency.consume(impulse, sent=False)
            return False
        message = self._capability_safe(message)
        # 2026-11-23：生成期间主人又说话了 → 这条主动消息作废。
        # 参考 astrbot_plugin_proactive_chat 的 review 阶段：不让主动消息
        # 在他刚回你的那一秒插进来。
        if proactive_race.owner_spoke_since(
                race_mark, str(self.store.state.get("last_user_at") or "")):
            log.info("主动消息：生成期间主人又说话了，这条不插")
            self.agency.consume(impulse, sent=False)
            return False
        # 2026-11-17 修：这条路以前是裸 `onebot.send_private`——**完全不看外发闸**。
        # outbound 的文档写着"所有主动外发只问这一个函数"，可这条最容易半夜开口的
        # 路径（每 20 分钟一次、每天最多 10 次）根本没走：安静时段、/静音、错误话术、
        # 半截链接通通失效。这就是"凌晨还在发消息"的主要来源之一。
        if not self._send_plain(
                int(self.owner_qq), message, proactive=True, kind="proactive",
                expect_owner_mark=race_mark):
            log.info("主动消息被外发闸挡下（睡着/安静时段/静音/主人刚说话），这次不发：%s", message[:40])
            self.agency.consume(impulse, sent=False)
            return False

        self.agency.consume(impulse, sent=True)
        # 记账（append_history / last_proactive_at / unanswered_proactive / daily.proactive）
        # 由 _send_plain 统一写；这里不再 bump，避免同一条算两次。
        self._note_talk_material(message, None, now, cards=mat_cards)
        log.info("主动消息已发：%s", message[:60])
        # 2026-11-15 第 7 批：主动找人说话也算一件动作
        try:
            targets = getattr(self, "_owner_targets", None)
            who = targets() if callable(targets) else [self.owner_qq]
            self.act_bus().emit(
                "send_message",
                object=f"主人×{len(who or [self.owner_qq])}",
                result="ok",
                summary=f"主动找他说话了：{message[:40]}",
                source="proactive_tick",
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("主动消息没记进总线：%s", exc)
        return True
    def _proactive_template_line(self, text: str) -> bool:
        """历史里的旧主动模板不能再喂回提示词，否则模型照着学。"""
        try:
            from .. import voice_profile
            return voice_profile.needs_proactive_rewrite(text)
        except Exception as _e_tpl:  # noqa: BLE001
            safe_errors.handle("mind_parts/proactive._template_line", _e_tpl)
            return False

    def _material_cards(self, now: datetime) -> tuple[str, list]:
        """挑出"今天真接触过的事"，返回（提示词块，卡片列表）。出错就当没有。"""
        try:
            from .. import talk_material

            cards = talk_material.collect(
                now,
                store=self.store,
                cfg=self.cfg,
                hub=getattr(self, "memory_hub", None),
                persona=self.persona,
            )
            picked = talk_material.pick(cards, now, state=self.store.state, cfg=self.cfg)
            return talk_material.prompt_block(picked, now), picked
        except Exception as exc:  # noqa: BLE001
            log.warning("挑由头失败：%s", exc)
            return "", []
    def _rewrite_proactive(self, text: str, why: str, now: datetime) -> str:
        """撞车了让她换个说法（只调一次小模型，别为这花大钱）。"""
        try:
            raw = self.llm.chat(
                [
                    {
                        "role": "system",
                        "content": (
                            "你是大肥鱼，一条住在阿明电脑里的鲸鱼。下面这句话你本来想发给他，"
                            "但你最近已经说过类似的了，或者开场又在报天气/自己的状态。"
                            "请换一句：仍然说同一件真事，但换角度、换说法，不超过 40 字，"
                            "口语，带一点赖皮。只输出这一句话，不要解释。"
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"本来想说：{text}\n已经说过：{why}\n换一句：",
                    },
                ],
                purpose="proactive",
                temperature=0.95,
                max_tokens=200,
            )
        except LLMError as exc:
            log.warning("换个说法失败：%s", exc)
            return ""
        try:
            out = clean_reply(str(raw or ""), self.persona.get("name", ""))
        except Exception as _e382:  # noqa: BLE001
            safe_errors.handle("mind_parts/proactive._rewrite_proactive", _e382)
            out = str(raw or "").strip()
        return out.strip().strip('"“”')[:200]
    def _proactive_dedupe(self, text: str, now: datetime) -> str:
        """出口闸：撞车/复读/报天气，就重写一次；还不行这次就不发。"""
        from .. import talk_material, variety, voice_topics

        state = self.store.state
        why = variety.topic_conflict(text, state, now, hours=24.0, threshold=0.42, scope="private")
        if not why:
            why = variety.dup_of(text, state, now, hours=24.0, scope="private")
        if not why:
            why = variety.opener_conflict(text, state, now, hours=48.0, scope="private")
        if not why and voice_topics.is_state_opener(text):
            why = "开头又在报天气/自己的状态"
        if not why:
            return text
        log.info("主动开口撞了（%s）：%s", why[:24], text[:40])
        fixed = self._rewrite_proactive(text, why, now)
        if not fixed:
            return ""
        if variety.topic_conflict(fixed, state, now, hours=24.0, threshold=0.42, scope="private"):
            log.info("换个说法还是同一件事，这次不发")
            return ""
        if variety.dup_of(fixed, state, now, hours=24.0, scope="private"):
            log.info("换个说法还是太像，这次不发")
            return ""
        if variety.opener_conflict(fixed, state, now, hours=48.0, scope="private"):
            log.info("换个说法还是同一个开头，这次不发")
            return ""
        if voice_topics.is_state_opener(fixed):
            log.info("换个说法开头还是在报天气，这次不发")
            return ""
        del talk_material  # 只为 import 副作用：确保模块可导入
        return fixed
    def _note_talk_material(self, text: str, mind: Any, now: datetime, cards: list | None = None) -> None:
        """记下"这次拿哪件事开的头"，并挂着等他回没回。"""
        try:
            from .. import continuity, talk_material, variety

            if cards is None:
                cards = list(getattr(mind, "_materials", None) or []) if mind is not None else []
            talk_material.note_sent(self.store.state, text, cards, now)
            head = cards[0] if cards else None
            offer_points = [
                {
                    "anchor": str(getattr(card, "anchor", "") or ""),
                    "kind": str(getattr(card, "kind", "") or ""),
                    "text": str(getattr(card, "text", "") or ""),
                    "topics": list(getattr(card, "topics", ()) or ()),
                }
                for card in cards
                if str(getattr(card, "text", "") or "").strip()
            ]
            # 主动开口这句本身也要更新交接卡：否则下次隔久了再开口，
            # 卡片还停在更早的用户话题，又把“上次”接错。
            continuity.note_proactive(
                self.store,
                int(getattr(self, "owner_qq", 0) or 0),
                text,
                material=str(getattr(head, "text", "") or "") if head else "",
                now=now,
                name=str(getattr(self, "owner_name", "") or ""),
                mood=str((self.store.state.get("mood") or {}).get("label") or ""),
                materials=offer_points,
            )
            variety.note(
                text,
                self.store.state,
                now,
                scope="private",
                anchor=getattr(head, "anchor", "") if head else "",
                kind=getattr(head, "kind", "") if head else "",
                topics=getattr(head, "topics", None) if head else None,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("记主动开口的由头失败：%s", exc)
