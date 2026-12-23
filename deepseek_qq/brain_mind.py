# -*- coding: utf-8 -*-
"""意识与自我：意识循环、主动、说说、反思、自更新、状态与模型配置

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import json
import logging
import random
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import qzone, safe_errors, turn_trace, vision, draw
from . import continuity
from . import turn_frame
from . import proactive_race
from .dialogue_planner import DialoguePlanner
from .intent_gate import IntentGate
from . import health_watch, llm
from .llm import LLMError, parse_json
from . import llm as _llm_module
from .moment_quality import (
    day_material,
    learning_material,
    too_similar,
    window_due,
)
from .self_build import clean_intent
from .self_build import extract as extract_build
from .onebot import MessageEvent, OneBotError
from .persona import build_system_prompt, effective_interests, effective_traits, load_persona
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


# 记忆整理失败后的节奏：先歇 30 分钟，再失败就翻倍，最多歇 6 小时；
# 连撞 3 次就不硬撑了，把这批对话原样存成一段经历（宁可粗，不能丢）。
REFLECT_BACKOFF_SECONDS = 1800
REFLECT_BACKOFF_MAX = 6 * 3600
REFLECT_FALLBACK_AFTER = 3


class BrainMindCore:
    """她自己的时间表本体：`mind_tick` 与 `preview_reply` 暂留这里。"""

    def _autonomy_budget(self, now: datetime, do: str = "") -> dict[str, Any]:
        """v7：把 `bot.autonomy_v5.max_actions_per_hour/day` 变成真闸门。

        以前这两个数只写在配置和提示卡里，Mind 想干多少干多少；
        现在按她自己的动作结果账本 `state["autonomy_budget"]` 硬计数。
        只数意识循环自己决定并真的尝试过的动作，不把被动回话/定时任务算进来。
        """
        cfg = self.cfg.get("bot.autonomy_v5", {}) or {}
        try:
            per_hour = int(cfg.get("max_actions_per_hour", 0) or 0)
            per_day = int(cfg.get("max_actions_per_day", 0) or 0)
        except (TypeError, ValueError):
            per_hour, per_day = 0, 0
        rows = list(self.store.state.get("autonomy_budget") or [])
        cutoff = now - timedelta(hours=48)
        hour_ago = now - timedelta(hours=1)
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        kept: list[dict[str, Any]] = []
        hour = day = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            at = parse_iso(row.get("at"))
            if at is None or at < cutoff:
                continue
            kept.append(row)
            if at >= day_start:
                day += 1
                if at >= hour_ago:
                    hour += 1
        self.store.state["autonomy_budget"] = kept[-500:]
        over = []
        if per_hour > 0 and hour >= per_hour:
            over.append("hour")
        if per_day > 0 and day >= per_day:
            over.append("day")
        return {
            "do": str(do or ""),
            "hour": hour,
            "day": day,
            "per_hour": per_hour,
            "per_day": per_day,
            "over": ",".join(over),
        }

    def _autonomy_project_step(self, project: dict[str, Any]) -> dict[str, Any]:
        """v8：只跑纯文件工程的单个宏步骤。

        键鼠/浏览器/Office/系统步骤一律不自动跑；这不是能力不够，是
        阿明 2026-12-09 明确要求删除的硬边界。
        """
        steps = [
            step
            for task in (project.get("tasks") or [])
            if str(task.get("status") or "") not in ("done", "cancelled", "failed")
            for step in (task.get("steps") or [])
            if str(step.get("status") or "") not in ("ok",)
        ]
        caps = {str(step.get("cap") or "") for step in steps}
        if not caps:
            return {"mode": "blocked", "ok": False, "reason": "没有待执行的文件步骤"}
        if any(not cap.startswith("file.") for cap in caps):
            return {"mode": "blocked", "ok": False,
                    "reason": "有非文件步骤，按硬边界不自动跑", "caps": sorted(caps)[:8]}
        out_text = self._cmd_pc_project_run(
            str(project.get("project_id") or ""), confirmed=True, max_steps=1)
        ok = not any(mark in str(out_text) for mark in (
            "failed", "失败", "not_found", "busy", "没找到"))
        return {"mode": "run", "ok": ok, "text": str(out_text)[:800]}

    def mind_tick(self, now: datetime | None = None, force: bool = False) -> dict[str, Any]:
        """意识循环的心跳：她想什么、要不要主动做点什么。全部由模型决定。"""
        mind = getattr(self, "mind", None)
        if mind is None or not mind.enabled():
            return {"ok": False, "reason": "未启用"}
        now = now or datetime.now()
        # 2026-11-23：主动开口生成前记下「他最后一句是什么时候」。
        # 意识循环想 2~5 秒、还要给第二主人另写一版；这几秒里他如果又开口了，
        # 生成出来的消息就不该再插进去（参考 astrbot_plugin_proactive_chat 的 review）。
        race_mark = str(self.store.state.get("last_user_at") or "")
        result = mind.tick(now, force=force)
        if not result.get("ok"):
            return result
        decision = result.get("decision") or {}
        do = decision.get("do")
        if decision.get("skipped"):
            log.info("她想做点什么，但先压住：%s", decision["skipped"])
            return result

        # v7：自主动作硬额度。不是提示词，不是面板，是执行前直接拦。
        try:
            gate = self._autonomy_budget(now, str(do or ""))
            if gate.get("over"):
                result["skipped"] = (
                    f"自主动作额度用完（{gate['over']}：{gate['hour']}/{gate['per_hour']} 每小时，"
                    f"{gate['day']}/{gate['per_day']} 每天）"
                )
                result["budget"] = gate
                log.info("她想做 %s，但自主动作额度已满（%s）", do, gate["over"])
                return result
        except Exception as exc:  # noqa: BLE001
            log.warning("自主动作额度检查失败，放行本次：%s", exc)

        # 生成期间主人又说话了：这条主动消息作废，别在他正说着时插进来。
        try:
            if proactive_race.owner_spoke_since(
                    race_mark, str(self.store.state.get("last_user_at") or "")):
                log.info("主动消息生成期间主人又开口了，这次不插话")
                return result
        except Exception as _e_race:
            safe_errors.handle("brain_mind.mind_tick::race", _e_race)

        if do == "message" and self.owner_qq:
            text = str(decision.get("message") or "").strip()
            if text:
                text = self._proactive_dedupe(text, now)
                if not text:
                    log.info("她想说，但这句话撞了最近说过的，这次先不说")
                    return result
                # 跟正常回复走同一套安全过滤：隐私、能力边界、时间、方言、护主
                event = MessageEvent(
                    user_id=self.owner_qq, text=text, nickname=self.owner_name, self_id=0
                )
                safe = self._capability_safe(text)
                safe = self._mandarin_safe(safe)
                safe = self._time_safe(safe)
                safe = self._owner_loyalty_safe(safe, event)
                try:
                    targets = self._owner_targets()
                    # v5：意图板指定了 target_uid 就只发那个人，不把同一句话抄给所有主人。
                    _target = int(decision.get("target_uid") or 0)
                    if _target and _target in [int(x) for x in targets]:
                        targets = [_target]
                    # 2026-11-17：意识循环的主动开口以前把同一句抄送给所有主人，
                    # 结果「爸爸——你锁屏九小时了」原样发进了 小夏 的窗口（她截图实锤）。
                    # 修法和 deliver 对齐：多主人且 per_owner 开着时，各人各写各的
                    # ——_compose_for_owner 明确禁止对第二主人喊爸爸。
                    per_owner = bool(self.cfg.get("bot.proactive.per_owner", True)) and len(targets) > 1
                    sent_any = False
                    for _uid in targets:
                        outgoing = safe
                        if per_owner and int(_uid) != int(self.owner_qq):
                            try:
                                made = self._compose_for_owner(_uid, "proactive", base_text=text)
                                if made:
                                    outgoing = made
                            except Exception as _e_cf:
                                # 单独写失败就跳过这个人，绝不把「爸爸」抄过去
                                log.warning("给第二主人写主动消息失败，本次跳过：%s", _e_cf)
                                continue
                        # 2026-11-17 修：这条路以前是裸 `onebot.send_private`，**完全绕过外发闸**——
                        # 没有安静时段、不管她在不在睡、不过错误话术和半截链接兜底。
                        # 改成和别的主动消息同一条出口 `_send_plain(proactive=True)`。
                        if self._send_plain(int(_uid), outgoing, proactive=True, kind="proactive",
                                            expect_owner_mark=race_mark):
                            sent_any = True
                            if int(_uid) == int(self.owner_qq):
                                result["sent"] = outgoing
                    if sent_any:
                        try:
                            from . import variety
                            variety.note(safe, self.store.state, now, scope="private", kind="proactive")
                        except Exception:
                            pass
                        # 主动次数由 `_send_plain()` 真发出时统一 bump；
                        # 这里再 bump 会一条消息记两次，3 条就撞到每日 6 次上限。
                        self._save_state()
                        # 自我模型记下"我说过什么"，并挂着等他的回应；驱力被安抚
                        self.self_model.note_action("message", safe, now, expect_reply=True)
                        self.mind.satisfy_drive(decision.get("drive") or "affiliation", 0.45)
                        self._note_act_result("message", True, safe[:60], now)
                        self._note_talk_material(safe, mind, now)
                        log.info("她自己决定开口：%s（理由：%s）", safe[:40], decision.get("reason"))
                    else:
                        log.info("她想开口，但这会儿外发闸不让（睡着/安静时段/太晚），先攒着")
                        try:
                            self._note_act_result("message", False, "外发闸挡下/未送达", now)
                        except Exception as exc:  # noqa: BLE001
                            log.debug("主动消息未送达回写失败：%s", exc)
                except Exception as exc:  # noqa: BLE001
                    log.warning("她主动开口发送失败：%s", exc)

        elif do == "speak":
            # 她想直接在他电脑上出声（不经过 QQ）
            text = str(decision.get("speak") or "").strip()
            if text and self.speak_out(text):
                result["spoke"] = text
                try:
                    from . import variety
                    variety.note(text, self.store.state, now, scope="speak", kind="speak")
                except Exception:
                    pass
                self.self_model.note_action("speak", text, now)
                self.mind.satisfy_drive(decision.get("drive") or "expression", 0.4)
                self._note_act_result("speak", True, text[:60], now)

        elif do == "moment":
            # 说说也由她自己决定发不发、发什么（不再有 21:30 的固定任务）
            text = str(decision.get("moment") or "").strip()
            if text:
                try:
                    out = self.publish_moment(manual=text, now=now)
                    result["moment"] = out
                    ok = bool(isinstance(out, dict) and out.get("ok"))
                    if ok:
                        self.self_model.note_action("moment", text, now)
                        self.mind.satisfy_drive(decision.get("drive") or "expression", 0.4)
                        self._note_act_result("moment", True, text[:60], now)
                        log.info("她自己发了条说说：%s", text[:40])
                    else:
                        err = str((out or {}).get("error") if isinstance(out, dict) else out)[:120]
                        self._note_act_result("moment", False, err or "说说没发出去", now)
                        log.warning("她自己发说说没成：%s", err)
                except Exception as exc:  # noqa: BLE001
                    self._note_act_result("moment", False, str(exc)[:120], now)
                    log.warning("她自己发说说失败：%s", exc)

        elif do == "edit":
            # 她要改自己：开工（读代码 → 写 → 编译 → 跑测试 → 不过就回滚）
            intent = str(decision.get("edit_intent") or "").strip()
            if intent:
                try:
                    log.info("她决定改自己的程序：%s", intent[:80])
                    out = self.self_coder.run(
                        intent,
                        context=f"最近的对话：\n" + "\n".join(
                            f"{'我' if h.get('role') == 'assistant' else '他'}：{str(h.get('text') or '')[:40]}"
                            for h in self.store.history(self.owner_qq, 6)
                        ),
                    )
                    result["self_edit"] = out
                    self.self_model.note_action("self_edit", intent, now)
                    self.mind.satisfy_drive(decision.get("drive") or "competence", 0.5)
                    self._note_act_result("edit", bool(out.get("ok")), intent[:60], now)
                    after = self._after_self_edit(out, intent)
                    result["after"] = after
                    if self.owner_qq and out.get("changed") and not out.get("paused"):
                        # 2026-11-16：内务不外泄。以前把施工摘要原样发出去
                        # （「我自己改了程序：看了 N 步没动手…」重复了 34 次），
                        # 等于把内部日志当聊天。现在只在她**真的改完并改了文件**时说一句
                        # 查表话术；失败/卡住/没动文件一律不发（act_bus 和日志里有记录）。
                        from . import state_lines
                        self._send_plain(self.owner_qq, state_lines.pick("fixed"))
                except Exception as exc:  # noqa: BLE001
                    log.warning("自修改失败：%s", exc)
                    self._note_act_result("edit", False, str(exc)[:60], now)

        elif do == "persona":
            # 她要改自己的性格/情绪：同样走备份 + 边界
            patch = decision.get("persona_patch") or {}
            mood = decision.get("mood_set") or {}
            notes: list[str] = []
            if isinstance(patch, dict) and patch:
                try:
                    out = self.self_dev.update_persona(patch, reason=str(decision.get("reason") or "")[:60])
                    result["persona"] = out
                    if out.get("ok"):
                        notes.append("改了" + "、".join(out.get("changed") or []))
                        self.persona = load_persona(self.cfg.persona_path)  # 热加载，立刻生效
                except Exception as exc:  # noqa: BLE001
                    log.warning("改人格失败：%s", exc)
            if isinstance(mood, dict) and mood:
                try:
                    out = self.self_dev.set_mood(
                        float(mood.get("valence", 0) or 0),
                        float(mood.get("energy", 0.6) or 0.6),
                        str(mood.get("label") or "")[:12],
                    )
                    result["mood"] = out
                    if out.get("ok"):
                        notes.append("调了情绪")
                except Exception as exc:  # noqa: BLE001
                    log.warning("调情绪失败：%s", exc)
            if notes:
                self._note_act_result("persona", True, "，".join(notes)[:60], now)
            if notes and self.owner_qq:
                self._send_plain(self.owner_qq, "我跟你说一声：" + "，".join(notes))

        elif do == "pond":
            # 她好奇心上头，想自己去 B 站刷一圈（受每天轮数约束，让她自己克制）
            out = self.pond_run("她自己去刷B站", wait=False)
            result["pond"] = out
            if out.get("ok"):
                self.mind.satisfy_drive(decision.get("drive") or "curiosity", 0.5)
                self._note_act_result("pond", True, "自己刷了轮B站", now)
            else:
                log.info("她想刷一轮但先按住：%s", out.get("reason"))
                self._note_act_result("pond", False, str(out.get("reason") or "")[:60], now)
        elif do == "learn":
            # 旧版是"搜网页再总结"（假接入），现在统一走鱼塘那条真 B 站通道
            topic = str(decision.get("learn_topic") or "").strip()
            if topic:
                out = self._bili_learn_by_query(topic)
                result["learn"] = out
                if out.get("ok"):
                    self.mind.satisfy_drive(decision.get("drive") or "curiosity", 0.4)
                    self._note_act_result("learn", True, topic[:60], now)
                else:
                    self._note_act_result("learn", False, str(out.get("reason") or "")[:60], now)

        elif do == "draw":
            subject = str(decision.get("draw") or "").strip()
            if subject:
                try:
                    out_dir = Path(self.cfg.data_dir) / "drawings"
                    out = draw.draw_picture(self.llm, subject, out_dir, mood=str(self.store.state.get("mood") or ""))
                    result["draw"] = out
                    if out.get("ok"):
                        path = Path(str(out.get("path") or ""))
                        self.onebot.send_private_image(self.owner_qq, str(path))
                        image_rel = ""
                        try:
                            image_rel = path.resolve().relative_to(Path(self.cfg.data_dir).resolve()).as_posix()
                        except ValueError:
                            pass
                        self.store.append_history(
                            self.owner_qq, "assistant",
                            f"[画] {out.get('caption') or '画好了'}",
                            name=self.persona.get("name"), image=image_rel,
                        )
                        self.self_model.note_action("draw", subject, now)
                        try:
                            from . import variety
                            variety.note(subject, self.store.state, now, scope="draw", kind="draw")
                        except Exception:
                            pass
                        self.mind.satisfy_drive(decision.get("drive") or "expression", 0.45)
                        self._note_act_result("draw", True, subject[:60], now)
                        try:
                            self.act_bus().emit(
                                "draw", object=subject[:60], result="ok",
                                summary=f"画了「{subject[:24]}」", source="mind",
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    else:
                        self._note_act_result("draw", False, str(out.get("error") or "")[:60], now)
                except Exception as exc:  # noqa: BLE001
                    log.warning("她自己画画失败：%s", exc)
                    self._note_act_result("draw", False, str(exc)[:60], now)

        elif do == "sing":
            lyrics = str(decision.get("sing") or "").strip()
            if lyrics:
                try:
                    singer = getattr(self, "singer", None)
                    out = singer.sing(lyrics, title="大肥鱼自己哼的") if singer is not None else {
                        "ok": False, "error": "唱歌模块没起来"}
                    result["sing"] = out
                    sent = False
                    mode = "song"
                    if out.get("ok"):
                        self.onebot.send_private_voice(self.owner_qq, str(out.get("path") or ""))
                        sent = True
                    else:
                        # 没有 MiniMax key：用她自己的 TTS 清唱，不假装是成品歌
                        tts = getattr(self, "tts", None)
                        if tts is not None:
                            path = tts.synthesize("我唱给你听：" + lyrics[:80])
                            if path:
                                self.onebot.send_private_voice(self.owner_qq, str(path))
                                sent = True
                                mode = "hum"
                    if sent:
                        label = "唱" if mode == "song" else "清唱"
                        self.store.append_history(
                            self.owner_qq, "assistant",
                            f"[{label}] {lyrics[:50]}",
                            name=self.persona.get("name"),
                        )
                        self.self_model.note_action("sing", lyrics, now)
                        try:
                            from . import variety
                            variety.note(lyrics, self.store.state, now, scope="sing", kind="sing")
                        except Exception:
                            pass
                        self.mind.satisfy_drive(decision.get("drive") or "expression", 0.35)
                        self._note_act_result("sing", True, f"{mode}:{lyrics[:50]}", now)
                        try:
                            self.act_bus().emit(
                                "sing", object=lyrics[:60], result="ok",
                                summary=f"{label}了「{lyrics[:24]}」", source="mind",
                            )
                        except Exception:  # noqa: BLE001
                            pass
                    else:
                        err = str(out.get("error") or "音频没生成出来")[:80]
                        self._note_act_result("sing", False, err, now)
                        log.warning("她自己唱歌没成：%s", err)
                except Exception as exc:  # noqa: BLE001
                    log.warning("她自己唱歌失败：%s", exc)
                    self._note_act_result("sing", False, str(exc)[:60], now)

        elif do == "project":
            idea = str(decision.get("project") or "").strip()
            try:
                from .project_stack import ProjectStack
                from pathlib import Path as _Path
                data_dir = getattr(self.cfg, "data_dir", None) or self.cfg.get("bot.data_dir", "data")
                stack = ProjectStack(_Path(data_dir))
                plan_text = ""
                plan_ok = False
                if idea:
                    plan_text = self.cmd_pc_project("计划 " + idea)
                    plan_ok = "【工程预览】" in str(plan_text)
                    if plan_ok:
                        try:
                            from . import variety
                            variety.note(idea, self.store.state, now, scope="project", kind="project")
                        except Exception:
                            pass
                project = stack.current()
                if not project:
                    if idea and plan_ok:
                        result["project"] = {"mode": "plan", "ok": True, "text": str(plan_text)[:800]}
                        self._note_act_result("project", True, f"plan:{idea[:50]}", now)
                    else:
                        reason = str(plan_text)[:80] if idea else "没有在推进的小工程"
                        result["project"] = {"mode": "blocked", "ok": False, "reason": reason}
                        self._note_act_result("project", False, reason, now)
                else:
                    step = self._autonomy_project_step(project)
                    if step.get("mode") == "run":
                        ok = bool(step.get("ok")) and (plan_ok or not idea)
                        result["project"] = {
                            "mode": "plan+run" if idea else "run",
                            "ok": ok, "text": step.get("text") or "", "plan": str(plan_text)[:300],
                        }
                        self._note_act_result(
                            "project", ok,
                            f"{'plan+run' if idea else 'run'}:{project['project_id']}:{str(step.get('text') or '')[:50]}",
                            now)
                    elif idea and plan_ok:
                        # 计划排成了，但当前工程有非文件步骤：计划算成功，执行如实不跑。
                        result["project"] = {
                            "mode": "plan", "ok": True, "text": str(plan_text)[:800],
                            "step": step,
                        }
                        self._note_act_result("project", True, f"plan:{idea[:50]}", now)
                    else:
                        reason = str(step.get("reason") or "工程没有可自动跑的文件步骤")
                        result["project"] = {"mode": "blocked", "ok": False, "reason": reason,
                                             "text": str(plan_text)[:300]}
                        self._note_act_result("project", False, reason, now)
            except Exception as exc:  # noqa: BLE001
                log.warning("她自己推进工程失败：%s", exc)
                self._note_act_result("project", False, str(exc)[:60], now)

        elif do == "extend":
            idea = str(decision.get("extend") or "").strip()
            if idea:
                try:
                    out = self.self_extension_tick(now)
                    result["self_extension"] = out
                    if out:
                        try:
                            from . import variety
                            variety.note(idea, self.store.state, now, scope="extend", kind="extend")
                        except Exception:
                            pass
                    self._note_act_result("extend", bool(out), idea[:60], now)
                except Exception as exc:  # noqa: BLE001
                    log.warning("她自己加小功能失败：%s", exc)
                    self._note_act_result("extend", False, str(exc)[:60], now)

        elif do == "reach":
            note = str(decision.get("reach") or "").strip()
            try:
                out = self.friend_initiative_tick(now)
                result["reach"] = out
                self._note_act_result("reach", bool(out), note[:60] or "主动找朋友", now)
            except Exception as exc:  # noqa: BLE001
                log.warning("她自己找朋友失败：%s", exc)
                self._note_act_result("reach", False, str(exc)[:60], now)

        elif do == "rest":
            text = str(decision.get("rest") or decision.get("reason") or "歇一会儿").strip()[:120]
            life = getattr(self, "life", None)
            if life is not None and hasattr(life, "record_note"):
                ev = life.record_note(f"歇了一会儿：{text}", now=now)
                result["rest"] = ev
            self._note_act_result("rest", True, text[:60], now)
            try:
                self.act_bus().emit(
                    "rest", object=text[:60], result="ok",
                    summary=f"歇了一会儿：{text[:24]}", source="mind",
                )
            except Exception:  # noqa: BLE001
                pass

        elif do == "note":
            text = str(decision.get("note") or decision.get("reason") or "").strip()
            life = getattr(self, "life", None)
            if text and life is not None and hasattr(life, "record_note"):
                ev = life.record_note(text, now=now)
                result["note"] = ev
                self._note_act_result("note", bool(ev), text[:60], now)
                if ev:
                    self.mind.satisfy_drive(decision.get("drive") or "expression", 0.2)

        elif do == "search":
            query = str(decision.get("search") or "").strip()
            if query:
                try:
                    context, sources = self._web_context(query, max_pages=2)
                except Exception as exc:  # noqa: BLE001
                    log.warning("她自己去查东西失败：%s", exc)
                    context, sources = "", []
                if context:
                    try:
                        # ⚠️ 别把网页原文当"知识"存（以前就是这里把"搜索结果：-国的拼音…"写进知识库，
                        # 146 条里 31 条是这种垃圾）。查资料只记一条低重要度经历，够她"记得查过"。
                        self.memory_hub.remember(
                            self.memory_hub.owner_scope(),
                            "episode",
                            f"我自己查了「{query[:30]}」：{context[:160]}",
                            topics=["查资料"],
                            source=", ".join(sources[:2])[:200],
                            importance=0.35,
                            verification="verified",
                        )
                    except Exception as exc:  # noqa: BLE001
                        _se.handle("brain_mind.py::BrainMindCore.mind_tick::1", exc, level="silent")
                    result["searched"] = query
                    self.self_model.note_action("search", query, now)
                    self.mind.satisfy_drive(decision.get("drive") or "curiosity", 0.45)
                    self._note_act_result("search", True, query[:60], now)
                    log.info("她自己查了：%s", query)

        # 从"他回没回、多久回"里提炼经验（Reflexion，纯本地不花 token）
        try:
            self.self_model.evaluate(now)
        except Exception as exc:  # noqa: BLE001
            log.warning("自我评估失败：%s", exc)

        # 每天做一次自我反思。v5：内核开启时只走结构化复盘（LifeIdentity 唯一自我），
        # 不再让旧 mind.reflect 另写一份 self_narrative，避免两份“我是谁”打架。
        life = getattr(self, "life", None)
        life_on = bool(life is not None and getattr(life, "enabled", False)
                       and getattr(life, "reflection_structured", False))
        if not life_on:
            try:
                last_reflect = parse_iso((self.store.state.get("mind") or {}).get("last_reflect_at"))
                if not last_reflect or (now - last_reflect).total_seconds() > 8 * 3600:
                    if mind.reflect(now):
                        self.store.state.setdefault("mind", {})["last_reflect_at"] = now.isoformat(
                            timespec="seconds"
                        )
                        self._save_state()
            except Exception as exc:  # noqa: BLE001
                log.warning("自我反思调度失败：%s", exc)

        # 结构化复盘：belief/lesson/open question + 身份章节，8 小时最多一次。
        if life_on:
            try:
                life.daily_reflect(now)
            except Exception as exc:  # noqa: BLE001
                log.warning("结构化复盘调度失败：%s", exc)
        return result
    def preview_reply(self, text: str, *, temperature: float | None = None) -> dict[str, Any]:
        """只生成、不发送，用于控制台调试人格 / 回合回放里"换个温度重跑"。"""
        now = datetime.now()
        # 预览也是一轮，照样记账：面板里能对比"真聊天"和"重跑"的差别
        try:
            turn_trace.begin("preview", user=str(text or "")[:500], speaker="阿明（试聊）")
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_mind.py::BrainMindCore.preview_reply::1", exc, level="silent")
        trace_blocks: dict[str, Any] = {}
        view = self._memory_view(True) or self.store.bank
        preview_event = MessageEvent(
            user_id=self.owner_qq, text=text, nickname=self.owner_name, self_id=0
        )
        self._allow_docs = True
        extra = self._office_hint(preview_event, True) + self._docs_hint() + self._build_hint(True)
        # 试聊也走真聊天的“待讲事项 + 规划”那条路，否则控制台里试“你说”
        # 看到的仍是旧人格，和 QQ 里的实际回复对不上。
        preview_history = self.store.history(self.owner_qq, 10) if self.owner_qq else []
        preview_offer: dict[str, Any] = {}
        try:
            if self.owner_qq:
                preview_offer = continuity.active_offer(self.store, self.owner_qq, now)
        except Exception as exc:  # noqa: BLE001
            log.debug("试聊读取主动开口 offer 失败：%s", exc)
        preview_frame = turn_frame.resolve(
            text, preview_history, preview_offer, is_owner=bool(self.owner_qq)
        )
        try:
            from .dialogue_planner import local_plan, plan_block
            preview_plan = local_plan(
                text, preview_history, pending=preview_offer, frame=preview_frame
            )
            plan_text = plan_block(preview_plan)
        except Exception as exc:  # noqa: BLE001
            log.debug("试聊规划失败：%s", exc)
            plan_text = ""
        pending_note = ""
        if preview_frame.get("mode") == "answer_offer" and preview_offer:
            pending_note = continuity.pending_note(preview_offer, now)
        if plan_text:
            turn_trace.note("plan", plan_text[:300])
        if pending_note:
            turn_trace.note("pending_note", pending_note[:240])
        turn_trace.note("turn_mode", str(preview_frame.get("mode") or ""))
        if preview_frame.get("allow_background"):
            # 真聊天里主人私聊的“脑子里挂着的事”走 mind.prompt_block；
            # 预览这里补上，同时压掉 persona 里重复的那份 thoughts。
            try:
                extra += self.mind.prompt_block()
            except Exception as exc:  # noqa: BLE001
                log.debug("试聊读取心念失败：%s", exc)
        # 他丢来 B 站链接/BV 号 → 预览里也要真的把视频内容读回来（和真回话一致，
        # 否则面板/qq_bridge ask 试出来的"她只会说标题"是假象）
        try:
            bili_seen = self._bili_on_demand(text)
        except Exception:  # noqa: BLE001
            bili_seen = ""
        # （块放进下面这一句用户消息里，不放 extra）
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": build_system_prompt(
                    self.persona, self.store.state, view, now, query=text, extra=extra,
                    collect=trace_blocks,
                    suppress_thoughts=True,
                    allow_recent_moments=bool(preview_frame.get("allow_recent_moments")),
                ),
            }
        ]
        if self.owner_qq:
            for item in preview_history:
                messages.append(
                    {
                        "role": "assistant" if item.get("role") == "assistant" else "user",
                        "content": item.get("text", ""),
                    }
                )
        seen = (bili_seen + "\n\n") if bili_seen else ""
        # 试聊也过一遍读空气：面板「她怎么想的」才看得见判定，且试聊与真聊天同一条路
        turn_hint = ""
        try:
            from . import eq_strategy as _eqs
            from . import social_read as _sr

            _read = _sr.read_with_cfg(str(text or ""), cfg=self.cfg.get("bot.social_read", {}),
                                      relation="owner", is_group=False, hour=now.hour)
            _plan = _eqs.choose(_read, cfg=self.cfg.get("bot.eq_strategy", {}))
            turn_trace.note("social_read", json.dumps(_read, ensure_ascii=False))
            turn_trace.note("eq_strategy", _eqs.hint(_plan))
            turn_hint = _sr.prompt_hint(_read, _plan)
        except Exception as exc:  # noqa: BLE001
            log.debug("试聊的读空气失败（不影响回复）：%s", exc)
        # 能力边界那块（字幕能读、画面能抽帧看、只有声音听不见）真回话里有，
        # 预览这里也得有：否则面板 / qq_bridge ask 试出来的"她说自己看不了画面"是假象。
        # 试聊也要看见空间（2026-11-12）：真回话里有【你最近在 QQ 空间看见的】，
        # 预览这条路上没有的话，qq_bridge ask 试出来"她说不知道发了啥"就是假象。
        qzone_block = ""
        try:
            if (
                (self.cfg.get("bot.qzone", {}) or {}).get("enabled")
                and hasattr(self, "qzone_read_channel")
                and preview_frame.get("allow_qzone")
            ):
                qzone_block = self.qzone_read_channel().hint(now) or ""
                if qzone_block:
                    turn_trace.note("qzone_hint", qzone_block[:300])
        except Exception as exc:  # noqa: BLE001
            log.debug("试聊的空间提示失败（不影响回复）：%s", exc)
        messages.append(
            {
                "role": "user",
                "content": (
                    seen
                    + text
                    + (("\n" + qzone_block) if qzone_block else "")
                    + (("\n" + plan_text) if plan_text else "")
                    + (("\n" + pending_note) if pending_note else "")
                    + (("\n" + turn_hint) if turn_hint else "")
                    + self._build_suffix(True)
                    + self._capability_suffix(text)
                ),
            }
        )
        prompt_chars = sum(len(str(item.get("content") or "")) for item in messages)
        try:
            turn_trace.note_blocks(trace_blocks)
            turn_trace.note("hist_chars", prompt_chars - len(str(messages[0].get("content") or "")))
            turn_trace.note("mood", self.store.state.get("mood"))
            turn_trace.note_system_prompt(messages[0]["content"])
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_mind.py::BrainMindCore.preview_reply::2", exc, level="silent")
        # 试聊也过一遍注册表审计：真聊天走 `_budget_pieces`（那里会记账），预览这条路
        # 没走预算器，面板「这一轮她看到了什么」重启试聊后会一直空着。
        try:
            from . import prompt_registry as _pr

            _seen = _pr.audit(messages[0]["content"])
            _pr.note_last({
                "ok": True, "source": "preview", "audience": "all",
                "blocks": _seen["count"], "unknown": _seen["unknown"],
                "unknown_count": _seen["unknown_count"],
            })
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_mind.py::BrainMindCore.preview_reply::3", exc, level="silent")
        try:
            raw = self.llm.chat(
                messages,
                purpose="chat",
                temperature=float(temperature if temperature is not None else 1.0),
                # 试聊必须和真实聊天同一条路：开思考会让正文空回，
                # 面板上就会显示"她没回"，而这其实只是推理把 token 吃光了。
                reasoning_effort="off",
            )
        except LLMError as exc:
            turn_trace.finish("", error=str(exc))
            return {"ok": False, "error": str(exc)}
        clean, intent = extract_build(raw)
        reply = clean_reply(clean, self.persona.get("name", ""), max_chars=120)
        trace_entry = turn_trace.finish(reply) or {}
        return {
            "ok": True,
            "reply": reply,
            # 只报告她"想不想动手"，预览绝不真的派活
            "build": clean_intent(intent),
            "raw": str(raw or "")[:800],
            "mood": self.store.state.get("mood"),
            "prompt_chars": prompt_chars,
            "tid": trace_entry.get("tid", ""),
            "blocks": trace_blocks,
        }

# 2026-11-15：27 个方法按域拆进 mind/ 包，这里只留本体与组装。
from .mind_parts.qzone import MindQzone
from .mind_parts.self import MindSelf
from .mind_parts.moments import MindMoments
from .mind_parts.proactive import MindProactive
from .mind_parts.reflect import MindReflect


class BrainMindMixin(
    MindQzone,
    MindSelf,
    MindMoments,
    MindProactive,
    MindReflect,
    BrainMindCore,
):
    """她自己的念头与时间表：mind/ 五个包 + 本体（纯组装）。"""
