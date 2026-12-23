# -*- coding: utf-8 -*-
"""状态与照顾：心情、身体、安慰、睡觉、环境

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import logging
import random
import re
import time
from datetime import date, datetime, timedelta
from typing import Any

from .. import affect_dynamics, comfort, comfort_guard, environment
from ..llm import LLMError
from ..onebot import MessageEvent, OneBotError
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
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class CareComfort:
    def _set_comfort_budget(self, active: bool) -> None:
        if hasattr(self.llm, "set_budget_bypass") and (self.cfg.get("bot.comfort", {}) or {}).get("unlimited_tokens", True):
            self.llm.set_budget_bypass(active)

    def _comfort_scores(self) -> dict[str, Any]:
        return dict(self.store.state.get("comfort_style_scores") or {})

    def _note_comfort_style(self, style_id: str, win: bool = False) -> None:
        if not style_id:
            return
        scores = self.store.state.setdefault("comfort_style_scores", {})
        item = scores.setdefault(style_id, {"uses": 0, "wins": 0})
        item["uses"] = int(item.get("uses", 0)) + 1
        if win:
            item["wins"] = int(item.get("wins", 0)) + 1
        self._save_state()

    def _comfort_context(self, qq: int) -> str:
        items = self.store.state.setdefault("comfort_targets", {})
        item = items.get(str(qq))
        if not isinstance(item, dict):
            return ""
        until = parse_iso(item.get("until"))
        if not until or datetime.now() >= until:
            items.pop(str(qq), None)
            if not items:
                self._set_comfort_budget(False)
            self._save_state()
            return ""
        material = str(item.get("material") or "")
        latest = " ".join(
            str(row.get("text") or "") for row in self.store.history(qq, 2)
            if row.get("role") == "user"
        )
        analysis = comfort.analyze(material + " " + latest)
        assessment = item.get("assessment") or comfort.assess(material + " " + latest)
        item["analysis"] = analysis
        return comfort.extra(str(item.get("name") or qq), material, analysis, followup=True, assessment=assessment)

    def _retry_comfort_material(
        self, messages: list[dict[str, str]], text: str, material: str,
        max_chars: int = 130, max_sentences: int = 2,
    ) -> str:
        if not material or len(material) < 8 or comfort.has_detail(text, material):
            return text
        retry = list(messages) + [
            {"role": "user", "content": "你刚才那句太通用了，没有结合材料。请重写：必须自然带出材料里的一个具体的人、事或原话，不要照念整段，不要再讲大道理。"}
        ]
        try:
            raw = self.llm.chat(retry, purpose="comfort", temperature=0.8, max_tokens=220)
            retried = clean_reply(raw, "", max_chars=max_chars + 15)
            return comfort.shorten(retried or text, max_chars, max_sentences)
        except LLMError:
            return text

    def _comfort_feedback(self, qq: int) -> list[dict[str, Any]]:
        return list((self.store.state.get("comfort_feedback") or {}).get(str(qq)) or [])

    def _comfort_feedback_hint(self, qq: int) -> str:
        items = self._comfort_feedback(qq)
        if not items:
            return ""
        last = items[-1]
        if not isinstance(last, dict):
            return ""
        if last.get("responded"):
            trend = str(last.get("trend") or "flat")
            if trend == "better":
                return "【上次效果】上次那句她接了，情绪有缓和；可以继续这种节奏，但别重复原话。"
            if trend == "worse":
                return "【上次效果】上次之后她更难受了；这次少提问、先接住，别往前推。"
            return "【上次效果】上次她回了，但情绪变化不大；维持陪伴，不要急着给方案。"
        return "【上次效果】上次发完她没回；这次别追问，换成更轻的一句。"

    def _record_comfort_feedback(
        self, qq: int, text: str, assessment: dict[str, Any], plan: dict[str, Any], style: dict[str, Any]
    ) -> None:
        feedback = self.store.state.setdefault("comfort_feedback", {})
        rows = list(feedback.get(str(qq)) or [])
        rows.append({
            "text": text[-300:],
            "at": datetime.now().isoformat(timespec="seconds"),
            "assessment": assessment,
            "plan_version": int(plan.get("version") or 1),
            "style": str(style.get("id") or ""),
            "responded": False,
        })
        feedback[str(qq)] = rows[-30:]

    def _observe_comfort_feedback(self, qq: int, assessment: dict[str, Any]) -> None:
        feedback = self.store.state.setdefault("comfort_feedback", {})
        rows = list(feedback.get(str(qq)) or [])
        for row in reversed(rows):
            if isinstance(row, dict) and not row.get("responded"):
                row["responded"] = True
                row["trend"] = assessment.get("trend", "flat")
                if assessment.get("trend") == "better":
                    comfort_guard.learn(str(row.get("text") or ""))
                break
        feedback[str(qq)] = rows[-30:]

    def _gate_comfort_text(
        self,
        messages: list[dict[str, str]],
        text: str,
        assessment: dict[str, Any],
        plan: dict[str, Any],
        material: str,
        max_chars: int,
        max_sentences: int,
    ) -> str:
        qq_recent = [str(m.get("content") or "") for m in messages if m.get("role") == "assistant"]
        check = comfort_guard.evaluate(text, assessment, plan, material, qq_recent)
        if not check.get("ok"):
            issues = "；".join(check.get("issues") or [])
            log.info("安慰发送前审核拦截：%s", issues)
            self.store.state.setdefault("comfort_guard_log", []).append({
                "at": datetime.now().isoformat(timespec="seconds"),
                "issues": check.get("issues") or [],
                "text": text[:200],
            })
            self.store.state["comfort_guard_log"] = self.store.state["comfort_guard_log"][-50:]
            retry = list(messages) + [{
                "role": "user",
                "content": f"刚才这句不适合现在发：{issues}。请重写，只输出重写后的安慰话。",
            }]
            try:
                raw = self.llm.chat(retry, purpose="comfort", temperature=0.75, max_tokens=180)
                retried = clean_reply(raw, "", max_chars=max_chars + 15)
                retried = comfort.shorten(retried, max_chars, max_sentences)
                check2 = comfort_guard.evaluate(retried, assessment, plan, material, qq_recent)
                if check2.get("ok") and retried:
                    return retried
            except LLMError as exc:
                _se.handle("care_parts/comfort.py::CareComfort._gate_comfort_text::1", exc, level="log")
            return comfort_guard.safe_line(assessment, plan)
        return text

    def _comfort_reply(self, event: MessageEvent) -> None:
        qq = event.user_id
        item = (self.store.state.get("comfort_targets") or {}).get(str(qq)) or {}
        name = str(item.get("name") or event.nickname or qq)
        material = str(item.get("material") or self._comfort_material())
        analysis = comfort.analyze(material + " " + (event.text or ""))
        assessment = self._record_emotion(qq, material + " " + (event.text or ""), "chat")
        self._observe_comfort_feedback(qq, assessment)
        item["assessment"] = assessment
        item["analysis"] = analysis
        assessments = (self.store.state.get("emotion_assessments") or {}).get(str(qq)) or []
        previous_assessment = assessments[-2] if len(assessments) >= 2 else None
        plan = comfort.revise_plan(item.get("plan"), assessment, previous_assessment)
        item["plan"] = plan
        history = list(item.get("plan_history") or [])
        history.append(plan)
        item["plan_history"] = history[-10:]
        limit_chars, limit_sentences = comfort.length_for(assessment)
        recent_styles = list(item.get("style_history") or [])
        if recent_styles:
            self._note_comfort_style(str(recent_styles[-1]), win=True)
        chosen_style = comfort.choose_style(
            material + " " + (event.text or ""), analysis, recent_styles, assessment,
            self._comfort_scores(),
        )
        chosen_style = comfort.align_style(chosen_style, plan)
        self._note_comfort_style(str(chosen_style.get("id") or ""))
        system = comfort.system_prompt(
            name, material, analysis, assessment, chosen_style, followup=True, plan=plan
        )
        feedback_hint = self._comfort_feedback_hint(qq)
        if feedback_hint:
            system += "\n" + feedback_hint
        messages: list[dict[str, str]] = [{"role": "system", "content": system}]
        since = parse_iso(item.get("created_at"))
        history = self.store.history(qq, 10)
        for row in history[-8:]:
            ts = parse_iso(str(row.get("ts") or ""))
            if since and ts and ts < since:
                continue
            text = str(row.get("text") or "").strip()
            if not text or self._contains_private(text):
                continue
            role = "assistant" if row.get("role") == "assistant" else "user"
            messages.append({"role": role, "content": text[:500]})
        messages.append({"role": "user", "content": event.text[:800]})
        try:
            raw = self.llm.chat(messages, purpose="comfort", temperature=0.8, max_tokens=220)
            text = clean_reply(raw, "", max_chars=limit_chars + 15)
        except LLMError as exc:
            log.warning("安慰回复生成失败：%s", exc)
            text = comfort.fallback(name, analysis)
        if not text:
            text = comfort.fallback(name, analysis)
        text = self._retry_comfort_material(messages, text, material, limit_chars, limit_sentences)
        text = comfort.soften(comfort.shorten(text, limit_chars, limit_sentences))
        text = self._gate_comfort_text(messages, text, assessment, plan, material, limit_chars, limit_sentences)
        text = comfort.add_kaomoji(
            text, assessment, float((self.cfg.get("bot.comfort", {}) or {}).get("kaomoji_chance", 0.8))
        )
        self.store.append_history(qq, "user", event.text, name=event.nickname)
        self._send(event, text, record=True)
        self._record_comfort_feedback(qq, text, assessment, plan, chosen_style)
        item["style_history"] = (recent_styles + [str(chosen_style.get("id") or "")])[-4:]
        self.store.state.setdefault("comfort_targets", {})[str(qq)] = item
        self._save_state()
        self._send_comfort_sticker(qq)

    def _generate_comfort_message(self, qq: int, name: str, material: str, analysis: dict[str, Any] | None = None, style: dict[str, Any] | None = None, assessment: dict[str, Any] | None = None, plan: dict[str, Any] | None = None) -> str:
        system = comfort.system_prompt(
            name, material, analysis, assessment, style, opening=True, plan=plan
        )
        feedback_hint = self._comfort_feedback_hint(qq)
        if feedback_hint:
            system += "\n" + feedback_hint
        limit_chars, limit_sentences = comfort.length_for(assessment or {})
        messages: list[dict[str, str]] = [{"role": "system", "content": system}]
        for row in self.store.history(qq, 6):
            if row.get("role") != "user":
                continue
            text = str(row.get("text") or "").strip()
            if text and not self._contains_private(text):
                messages.append({"role": "user", "content": text[:300]})
        messages.append({"role": "user", "content": f"（{name}现在很难受，你主动发第一条，先接住她上一句；没有就从一个具体细节开始）"})
        try:
            raw = self.llm.chat(messages, purpose="comfort", temperature=0.75, max_tokens=220)
            text = clean_reply(raw, "", max_chars=limit_chars + 15)
        except LLMError as exc:
            log.warning("安慰生成失败，使用兜底：%s", exc)
            text = comfort.fallback(name, analysis)
        text = text or comfort.fallback(name, analysis)
        text = self._retry_comfort_material(messages, text, material, limit_chars, limit_sentences)
        text = comfort.soften(comfort.shorten(text, limit_chars, limit_sentences))
        text = self._gate_comfort_text(
            messages, text, assessment or {}, plan or {}, material, limit_chars, limit_sentences
        )
        return comfort.add_kaomoji(
            text, assessment or {}, float((self.cfg.get("bot.comfort", {}) or {}).get("kaomoji_chance", 0.8))
        )

    def _drop_owner_comfort(self) -> None:
        targets = self.store.state.get("comfort_targets") or {}
        if str(self.owner_qq) not in targets:
            return
        targets.pop(str(self.owner_qq), None)
        target = self.store.state.get("action_target") or {}
        if int(target.get("qq") or 0) == self.owner_qq:
            self.store.state.pop("action_target", None)
        if not targets:
            self._set_comfort_budget(False)
        self._save_state()

    def _material_friend(self, material: str) -> tuple[int, str] | None:
        text = material or ""
        if not text:
            return None
        try:
            for qq, friend in (self._friend_map() or {}).items():
                names = [str(friend.get("remark") or ""), str(friend.get("nickname") or "")]
                for friend_name in names:
                    if len(friend_name) >= 2 and friend_name in text:
                        return int(qq), friend_name
        except Exception as exc:  # noqa: BLE001
            _se.handle("care_parts/comfort.py::CareComfort._material_friend::1", exc, level="silent")
        for qq_text, profile in (self.store.people.people or {}).items():
            for person_name in profile.get("names") or []:
                if len(str(person_name)) >= 2 and str(person_name) in text:
                    return int(qq_text), str(person_name)
        return None

    def _comfort_target(self, event: MessageEvent, target: str) -> bool:
        target = (target or "").strip()
        active = self._active_target()
        material = self._comfort_material()
        if active and int(active.get("qq") or 0) == self.owner_qq:
            owner_item = (self.store.state.get("comfort_targets") or {}).get(str(self.owner_qq)) or {}
            material = str(owner_item.get("material") or material)
        pronoun = target in ("", "她", "他", "对方", "那个人", "人家")
        if target == "我":
            qq = self.owner_qq
            name = self.owner_name
        elif pronoun and active and int(active.get("qq") or 0) != self.owner_qq:
            qq = int(active.get("qq") or 0)
            name = str(active.get("name") or qq)
        elif pronoun:
            matched = self._material_friend(material)
            if matched:
                qq, name = matched
            elif active and int(active.get("qq") or 0) == self.owner_qq:
                qq, name = 0, "不知道是谁"
            else:
                qq, name = 0, "不知道是谁"
        else:
            qq, name_or_error = self._resolve_friend(target)
            name = name_or_error or str(qq)
        if not qq:
            self._send(event, "先告诉我是谁呀，把她的名字或 QQ 发我；材料里没看到名字。")
            return True
        if qq != self.owner_qq:
            self._drop_owner_comfort()
        material = self._comfort_material(qq) or material
        latest = " ".join(
            str(row.get("text") or "") for row in self.store.history(qq, 3)
            if row.get("role") == "user"
        )
        if material:
            items = list(self.store.state.get("comfort_materials") or [])
            items.append({
                "text": material[-1400:],
                "ts": datetime.now().isoformat(timespec="seconds"),
                "target": int(qq),
            })
            self.store.state["comfort_materials"] = items[-8:]
        analysis = comfort.analyze(material + " " + latest)
        assessment = self._record_emotion(qq, material + " " + latest, "material")
        recent_styles = list((self.store.state.get("comfort_targets", {}).get(str(qq)) or {}).get("style_history") or [])
        chosen_style = comfort.choose_style(
            material + " " + latest, analysis, recent_styles, assessment, self._comfort_scores(), opening=True
        )
        self._note_comfort_style(str(chosen_style.get("id") or ""))
        plan = comfort.propose_plan(name, material, analysis, assessment, chosen_style)
        chosen_style = comfort.align_style(chosen_style, plan)
        message = self._generate_comfort_message(qq, name, material, analysis, chosen_style, assessment, plan)
        message = self._privacy_text(message)
        message = self._capability_safe(message)
        try:
            self.onebot.send_private(qq, message)
        except OneBotError as exc:
            self._send(event, f"安慰的话没发出去：{exc}")
            return True
        self.store.append_history(qq, "assistant", message, name=self.persona.get("name"))
        self._record_comfort_feedback(qq, message, assessment, plan, chosen_style)
        self._send_comfort_sticker(qq)
        self._set_comfort_budget(True)
        self._enable_proxy(qq, 30)
        self._set_active_target(qq, name, "温柔安慰模式")
        self._set_activity("comfort", "在安慰人", "cafe")
        self.store.state.setdefault("comfort_targets", {})[str(qq)] = {
            "name": name,
            "material": material[-900:],
            "analysis": analysis,
            "assessment": assessment,
            "plan": plan,
            "plan_history": [plan],
            "style_history": (recent_styles + [str(chosen_style.get("id") or "")])[-4:],
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "last_prompt_at": datetime.now().isoformat(timespec="seconds"),
            "followups": 0,
            "until": (datetime.now() + timedelta(hours=2)).isoformat(timespec="seconds"),
        }
        self._save_state()
        self._send(event, f"我去安慰{name}了，先听她说，不急着讲道理。")
        return True

    def _send_comfort_sticker(self, qq: int) -> None:
        if not self._stickers_enabled():
            return
        settings = self.cfg.get("bot.comfort", {}) or {}
        if random.random() > float(settings.get("sticker_chance", 0.8)):
            return
        path = self._pick_sticker("comfort")
        if not path:
            return
        try:
            self.onebot.send_private_image(int(qq), str(path))
        except OneBotError as exc:
            log.debug("安慰表情发送失败（忽略）：%s", exc)
            return
        self.store.append_history(
            int(qq), "assistant", "[安慰表情]", name=self.persona.get("name"), image=str(path)
        )
        self._save_state()

    def _generate_proactive_comfort(
        self, qq: int, name: str, item: dict[str, Any], decision: dict[str, str],
    ) -> str:
        material = str(item.get("material") or "")
        analysis = comfort.analyze(material)
        assessment = item.get("assessment") or comfort.assess(material)
        system = comfort.system_prompt(
            name, material, analysis, assessment, None,
            followup=True, plan=item.get("plan"),
        ) + "\n\n" + comfort.proactive_extra(decision.get("action", "share"), name)
        feedback_hint = self._comfort_feedback_hint(qq)
        if feedback_hint:
            system += "\n" + feedback_hint
        messages: list[dict[str, str]] = [{"role": "system", "content": system}]
        for row in self.store.history(qq, 5):
            text = str(row.get("text") or "").strip()
            if not text or self._contains_private(text):
                continue
            role = "assistant" if row.get("role") == "assistant" else "user"
            messages.append({"role": role, "content": text[:300]})
        messages.append({"role": "user", "content": "（主动发一句，不要等她回）"})
        try:
            raw = self.llm.chat(messages, purpose="comfort", temperature=0.85, max_tokens=140)
            line = clean_reply(raw, "", max_chars=110)
        except LLMError as exc:
            log.warning("主动安慰生成失败：%s", exc)
            line = ""
        if not line:
            line = comfort.followup(
                int(item.get("followups", 0)) + 1,
                str((item.get("analysis") or {}).get("pain") or ""),
            )
        line = comfort.soften(comfort.shorten(line, 110, 2))
        line = self._gate_comfort_text(
            messages, line, assessment, item.get("plan") or {}, material, 110, 2
        )
        return comfort.add_kaomoji(
            line, assessment, float((self.cfg.get("bot.comfort", {}) or {}).get("kaomoji_chance", 0.8))
        )

    def comfort_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        settings = self.cfg.get("bot.comfort", {}) or {}
        if not settings.get("enabled", True):
            return False
        targets = self.store.state.get("comfort_targets") or {}
        if not targets:
            self._set_comfort_budget(False)
            if (self.store.state.get("activity") or {}).get("kind") == "comfort":
                self._set_activity("idle", "在发呆", "desk")
        changed = False
        for qq_text, item in list(targets.items()):
            if not isinstance(item, dict):
                continue
            until = parse_iso(item.get("until"))
            if not until or now >= until:
                targets.pop(qq_text, None)
                changed = True
                continue
            last_prompt = parse_iso(item.get("last_prompt_at"))
            if not last_prompt:
                item["last_prompt_at"] = now.isoformat(timespec="seconds")
                continue
            if (now - last_prompt) < timedelta(minutes=float(settings.get("followup_minutes", 20))):
                continue
            try:
                qq = int(qq_text)
            except ValueError:
                continue
            # 她在睡 / 安静时段：这轮先不追，target 留着，醒来接着安慰（以前这里零闸，
            # followup_minutes=3 会在他睡着后每 3 分钟发一条，持续两小时）
            if self._sleep_active(now) or in_quiet_hours(
                    now, self.cfg.get("bot.proactive.quiet_hours")):
                continue
            # 他一直没回话就别追着哄：默认最多追 3 次，回一句就重置
            last_user = parse_iso(self.store.state.get("last_user_at"))
            if last_prompt and last_user and last_user < last_prompt:
                cap = int(settings.get("max_followups", 3) or 3)
                if int(item.get("followups", 0)) >= max(1, cap):
                    continue
            actions = list(item.get("action_history") or [])
            silent = (now - last_prompt).total_seconds() / 60 if last_prompt else 0
            decision = comfort.decide_next(
                item.get("assessment") or {}, actions, silent
            )
            line = self._generate_proactive_comfort(qq, str(item.get("name") or qq), item, decision)
            try:
                self.onebot.send_private(qq, line)
            except OneBotError:
                continue
            self.store.append_history(qq, "assistant", line, name=self.persona.get("name"))
            self._record_comfort_feedback(
                qq, line, item.get("assessment") or {}, item.get("plan") or {}, {}
            )
            item["followups"] = int(item.get("followups", 0)) + 1
            item["last_prompt_at"] = now.isoformat(timespec="seconds")
            item["last_action"] = decision.get("action", "")
            history_actions = list(item.get("action_history") or [])
            history_actions.append(decision.get("action", ""))
            item["action_history"] = history_actions[-10:]
            self._send_comfort_sticker(qq)
            changed = True
        if not targets:
            self._set_comfort_budget(False)
        if changed:
            self.store.state["comfort_targets"] = targets
            self._save_state()
        return changed

    def comfort_from_console(self, qq: int, material: str = "", name: str = "") -> dict[str, Any]:
        qq = int(qq or 0)
        if not qq:
            return {"ok": False, "error": "QQ 号不对"}
        if qq != self.owner_qq:
            self._drop_owner_comfort()
        profile = self.store.people.get(qq) or {}
        name = name or str((profile.get("names") or [qq])[-1] if profile.get("names") else qq)
        material = (material or self._comfort_material(qq)).strip()
        latest = " ".join(
            str(row.get("text") or "") for row in self.store.history(qq, 4)
            if row.get("role") == "user"
        )
        if material:
            items = list(self.store.state.get("comfort_materials") or [])
            items.append({
                "text": material[-1400:],
                "ts": datetime.now().isoformat(timespec="seconds"),
                "target": int(qq),
            })
            self.store.state["comfort_materials"] = items[-8:]
        analysis = comfort.analyze(material + " " + latest)
        assessment = self._record_emotion(qq, material + " " + latest, "material")
        recent_styles = list((self.store.state.get("comfort_targets", {}).get(str(qq)) or {}).get("style_history") or [])
        chosen_style = comfort.choose_style(
            material + " " + latest, analysis, recent_styles, assessment, self._comfort_scores(), opening=True
        )
        self._note_comfort_style(str(chosen_style.get("id") or ""))
        plan = comfort.propose_plan(name, material, analysis, assessment, chosen_style)
        chosen_style = comfort.align_style(chosen_style, plan)
        message = self._generate_comfort_message(qq, name, material, analysis, chosen_style, assessment, plan)
        message = self._privacy_text(message)
        message = self._capability_safe(message)
        try:
            self.onebot.send_private(qq, message)
        except OneBotError as exc:
            return {"ok": False, "error": f"发不出去：{exc}"}
        self.store.append_history(qq, "assistant", message, name=self.persona.get("name"))
        self._record_comfort_feedback(qq, message, assessment, plan, chosen_style)
        self._send_comfort_sticker(qq)
        self._set_comfort_budget(True)
        self._enable_proxy(qq, 30)
        self._set_active_target(qq, name, "温柔安慰模式")
        self._set_activity("comfort", "在安慰人", "cafe")
        self.store.state.setdefault("comfort_targets", {})[str(qq)] = {
            "name": name,
            "material": material[-900:],
            "analysis": analysis,
            "assessment": assessment,
            "plan": plan,
            "plan_history": [plan],
            "style_history": (recent_styles + [str(chosen_style.get("id") or "")])[-4:],
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "last_prompt_at": datetime.now().isoformat(timespec="seconds"),
            "followups": 0,
            "until": (datetime.now() + timedelta(hours=2)).isoformat(timespec="seconds"),
        }
        self._save_state()
        return {"ok": True, "name": name, "message": message, "analysis": analysis}

    def comfort_status(self) -> dict[str, Any]:
        targets = self.store.state.get("comfort_targets") or {}
        feedback = self.store.state.get("comfort_feedback") or {}
        active = []
        for qq_text, item in targets.items():
            if not isinstance(item, dict):
                continue
            active.append({
                "qq": int(qq_text),
                "name": item.get("name") or qq_text,
                "until": item.get("until"),
                "plan_version": int((item.get("plan") or {}).get("version") or 1),
                "emotion": (item.get("assessment") or {}).get("summary") or "",
            })
        resources = comfort_guard.resources()
        return {
            "enabled": bool((self.cfg.get("bot.comfort", {}) or {}).get("enabled", True)),
            "active": active,
            "active_count": len(active),
            "followup_minutes": float((self.cfg.get("bot.comfort", {}) or {}).get("followup_minutes", 5)),
            "unlimited_tokens": bool((self.cfg.get("bot.comfort", {}) or {}).get("unlimited_tokens", True)),
            "stickers": self._stickers_enabled(),
            "resource_phrases": sum(len(v) for v in resources[0].values()),
            "guard_blocked": len(self.store.state.get("comfort_guard_log") or []),
            "feedback_count": sum(len(v) for v in feedback.values() if isinstance(v, list)),
        }
