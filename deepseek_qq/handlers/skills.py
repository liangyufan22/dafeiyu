# -*- coding: utf-8 -*-
"""技能、画画、自己造能力卡（2026-11-15 从 brain_handlers.py 机械拆出，方法体没改）"""

from __future__ import annotations

from .. import safe_errors

import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from .. import draw, humanize, turn_trace, web
from ..llm import LLMError, parse_json
from ..onebot import MessageEvent, OneBotError
from ..web import WebError
from ..brain_util import (
    in_quiet_hours,
    parse_iso,
)
from ..brain_handlers import log


class SkillHandlers:
    _DRAW_START = re.compile(
        r"^(?:大肥鱼[，,、\s]*|@\S+[\s]*)?(?:请|麻烦)?(?:你)?(?:给我|帮我|帮忙|替|再)?(?:画|绘)"
        r"(?:一张|一幅|一个|个|一张画|张|幅|个画|一下|下)?[\s，,：:]*"
    )
    _DRAW_NOISE = ("画什么呢", "画的什么", "画的是什么", "画面", "画质", "画风", "画像", "画了", "画过")

    def _run_skill(self, event: MessageEvent, skill: dict, arg: str = "") -> bool:
        action = str(skill.get("action") or "")
        owner = self.owner_name
        now = datetime.now()
        try:
            if action == "template":
                text = str(skill.get("template") or "").format(
                    arg=arg, owner=owner, date=f"{now:%m月%d日}", time=f"{now:%H:%M}"
                )
            elif action == "random":
                text = random.choice(skill.get("lines") or ["嗯…"])
            elif action == "time":
                text = f"现在是 {now:%H:%M}"
            elif action == "web_search":
                query = str(skill.get("query") or "").format(arg=arg, owner=owner)
                # 别把搜索结果原样贴出去（2026-11-10 真机踩到：问"周末会不会下雨"，
                # 她回了一串黄历和"瑶海天气网"的标题摘要，答非所问）。
                # 让后台真的读一遍搜到的页面，再用她自己的话答。
                results = web.search(query, count=4)
                # 2026-11-15 第 7 批：联网查也算一件动作
                try:
                    self.act_bus().emit(
                        "search",
                        object=str(query)[:60],
                        result="ok" if results else "fail",
                        summary=f"上网查「{str(query)[:24]}」，翻到 {len(results or [])} 条",
                        source="web_search",
                    )
                except Exception as exc:  # noqa: BLE001
                    log.debug("联网查没记进总线：%s", exc)
                if not results:
                    text = "我查了，但没翻到合适的"
                else:
                    answered = ""
                    try:
                        answered = self._web_answer(query)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("小功能联网答题失败：%s", exc)
                    if answered and "没搜到" not in answered:
                        text = answered
                    else:
                        top = results[0].get("title", "")
                        text = f"我查到一条相关的：{top}" if top else "我查了，但没翻到合适的"
            else:
                text = "这个功能我还不会用"
        except WebError as exc:
            log.warning("技能搜索失败：%s", exc)
            text = "刚才没查到"
        except (KeyError, ValueError) as exc:
            log.warning("技能模板出错：%s", exc)
            text = "这个功能有点问题，我回头修"
        self.skills.record_use(skill)
        self._set_activity("skill", "在用自己的小功能", "workshop")
        self._send(event, text, record=True)
        return True
    def _draw_subject(self, text: str) -> str:
        raw = (text or "").strip()
        match = self._DRAW_START.match(raw)
        subject = raw[match.end():].strip() if match else raw
        for word in self._DRAW_NOISE:
            if subject == word or (subject.startswith(word) and len(subject) <= len(word) + 2):
                return ""
        return subject.strip(" ，,。.！!？?~～")
    def _maybe_draw(self, event: MessageEvent) -> bool:
        """他说"画一张…"就直接画。群里只有点到我时才接。"""
        text = (event.text or "").strip()
        if not text or text.startswith(("/", "／")):
            return False
        if event.is_group and not event.mentioned:
            return False
        if not event.is_group and not self._is_owner(event.user_id):
            return False
        match = self._DRAW_START.match(text)
        if not match:
            return False
        subject = self._draw_subject(text)
        if len(subject) > 60:
            return False
        if any(word in subject for word in ("表情包", "表情", "头像")):
            return False
        self._draw_and_send(event, subject)
        return True
    def _draw_and_send(self, event: MessageEvent, subject: str, mood: str = "") -> str:
        out_dir = Path(self.cfg.data_dir) / "drawings"
        subject = (subject or "").strip()
        if not subject:
            subject = random.choice(
                ("一条胖胖的蓝鱼在海里", "海边的晚霞", "下雨天的小房子", "月亮和星星", "一桌白米饭")
            )
        try:
            result = draw.draw_picture(self.llm, subject, out_dir, mood=mood)
        except Exception as exc:  # noqa: BLE001
            log.warning("画画炸了：%s", exc)
            return "画笔滑了一下，没画出来"
        if not result.get("ok"):
            return f"画不出来：{result.get('error') or '不知道为啥'}"
        path = Path(str(result.get("path") or ""))
        try:
            if event.is_group and event.group_id:
                sent = self.onebot.send_group_image(event.group_id, str(path))
                self._remember_group_bot_msg(event.group_id, sent)
            else:
                self.onebot.send_private_image(event.user_id, str(path))
        except OneBotError as exc:
            log.warning("画好了但发不出去：%s", exc)
            return f"画好了，可是发不出去：{exc}"
        try:
            image_rel = path.resolve().relative_to(Path(self.cfg.data_dir).resolve()).as_posix()
        except ValueError:
            image_rel = ""
        caption = str(result.get("caption") or "画好了")
        if event.is_group and event.group_id:
            self.store.append_group(
                event.group_id, "assistant", f"[画] {caption}", name=self.persona.get("name"), image=image_rel,
            )
        else:
            self.store.append_history(
                event.user_id, "assistant", f"[画] {caption}", name=self.persona.get("name"), image=image_rel,
            )
        try:
            turn_trace.note("draw", {"subject": subject, "path": image_rel, "source": result.get("source")})
        except Exception as _e151:  # noqa: BLE001
            safe_errors.handle("handlers/skills._draw_and_send", _e151)
            pass
        # 2026-11-17 修：以前 action_bus 的 "draw" 是 `handlers/proxy.py` 里一段
        # 错位的孤儿代码（`object=subject` 里 subject 根本没定义，必抛 NameError 被
        # except 吞掉）——真正的画图这条路从来没记过动作总线，面板/额度都看不见。
        try:
            self.act_bus().emit(
                "draw",
                object=subject[:60],
                result="ok",
                summary=f"画了「{subject[:24]}」",
                source="draw",
            )
        except Exception as _e_act:  # noqa: BLE001
            log.debug("画画没记进总线：%s", _e_act)
        self._note_media(event)
        return caption
    def _note_media(self, event: MessageEvent) -> None:
        """记一笔"刚刚真发了图"——出口闸靠它判断她说"画好了"是不是真有其事。"""
        try:
            key = f"group:{event.group_id}" if event.is_group else f"private:{event.user_id}"
            self._last_media = (time.time(), key)
        except Exception as _e160:  # noqa: BLE001
            safe_errors.handle("handlers/skills._note_media", _e160)
            pass
    def _maybe_skill(self, event: MessageEvent) -> bool:
        if not (event.is_private and self._is_owner(event.user_id)):
            return False
        if (event.text or "").startswith(("/", "／")):
            return False
        matched = self.skills.match(event.text)
        if not matched:
            return False
        skill, arg = matched
        return self._run_skill(event, skill, arg)
    def _create_skill(self, description: str) -> dict[str, Any] | None:
        description = (description or "").strip()[:300]
        if not description:
            return None
        if any(word in description for word in ("代码", "系统命令", "注册表", "删除文件", "支付", "密码")):
            self.skills.save_idea(description)
            return None
        existing = [skill.get("name", "") for skill in self.skills.list()]
        system = (
            "你正在给自己设计一个安全的小功能。只能使用声明式动作，不能写代码、不能执行命令。\n"
            f"允许的 action：{self.SKILL_ACTIONS}。\n"
            "只输出 JSON，不要解释：\n"
            "{\"name\":\"功能名\",\"triggers\":[\"触发词1\",\"触发词2\"],"
            "\"action\":\"template|random|time|web_search|note\","
            "\"template\":\"模板，可用 {arg} {owner} {date} {time}\","
            "\"lines\":[\"随机台词1\",\"随机台词2\"],"
            "\"query\":\"搜索词模板，可用 {arg}\","
            "\"note_title\":\"便签标题\","
            "\"description\":\"这个功能做什么\"}\n"
            "动作说明：template 固定模板；random 随机一句；time 报时；"
            "web_search 上网查。"
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": f"已有技能：{'、'.join(existing) or '无'}\n想加的功能：{description}"},
        ]
        try:
            raw = self.llm.chat(messages, purpose="self_extension", json_mode=True, temperature=0.7)
            spec = parse_json(raw)
        except LLMError as exc:
            log.warning("生成技能失败：%s", exc)
            return None
        if not isinstance(spec, dict):
            return None
        action = str(spec.get("action") or "")
        if action in ("template", "note"):
            try:
                str(spec.get("template") or "").format(arg="你", owner=self.owner_name, date="今天", time="现在")
            except (KeyError, ValueError):
                return None
        skill = self.skills.add(spec, source="self_generated")
        if not skill:
            return None
        self.knowledge.import_skill(skill)
        return skill
    def _announce_skill(self, skill: dict[str, Any]) -> None:
        first = (skill.get("triggers") or [""])[0]
        self._notify_owner(
            humanize.event("learned", name=str(skill.get("name") or "一点新本事"), first=str(first))
        )
    def _add_feature(self, event: MessageEvent, description: str) -> bool:
        skill = self._create_skill(description)
        if skill:
            self._announce_skill(skill)
            first = (skill.get("triggers") or [""])[0]
            self._send(event, f"行，以后你说「{first}」就行")
            return True
        # 声明式小动作用不了时，再试一次「能力卡」：她真的学会一门本事（提示词级），
        # 自检不过就当场撤掉，绝不挂一张半成品上去。
        forged = self._forge_skill(description)
        if forged.get("ok"):
            first = (forged.get("keywords") or [""])[0]
            self._send(
                event,
                f"这个我学会了：{forged.get('name') or forged.get('id')}\n"
                f"以后你提「{first}」我就知道该做什么。",
            )
            return True
        self.skills.save_idea(description)
        note = str(forged.get("error") or "")
        self._send(
            event,
            "这个我暂时弄不了，先记小本本上了。"
            + (f"\n（{note}）" if note and forged.get("failed") is not None else ""),
        )
        return True
    def _forge_skill(self, description: str) -> dict[str, Any]:
        """给自己造一张能力卡；失败只返回错误，不抛。"""
        try:
            from ..skill_forge import SkillForge
            from ..skillkit import default_kit
        except ImportError as exc:  # pragma: no cover  只有半截安装才会走到
            return {"ok": False, "error": f"没有造卡模块：{exc}"}
        try:
            forge = SkillForge(default_kit(reload=True), self.cfg)
            out = forge.forge(self.llm, description)
            if out.get("ok"):
                turn_trace.note("skill_forge", str(out.get("id") or ""))
            return out
        except Exception as exc:  # noqa: BLE001  造卡失败不能影响聊天
            log.warning("自造能力卡失败：%s", exc)
            return {"ok": False, "error": str(exc)[:160]}
    def _skill_ideas(self) -> list[str]:
        return [
            "一个能夸我、哄我开心的小功能",
            "一个能给我讲冷笑话的小功能",
            "一个每天给我一句鼓励的小功能",
            "一个能帮我决定今天吃什么的小功能",
            "一个能查天气的小功能",
            "一个能讲冷知识的小功能",
        ]
    def self_extension_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        settings = self.cfg.get("bot.self_extension", {}) or {}
        if not settings.get("enabled", True) or not self.owner_qq:
            return False
        life = getattr(self, "life", None)
        if life is not None and not getattr(life, "permissions", {}).get("self_extension", True):
            return False
        if in_quiet_hours(now, settings.get("quiet_hours")):
            return False
        self.store.roll_day(now)
        if int(self.store.state["daily"].get("self_extension", 0)) >= int(
            settings.get("max_per_day", 1)
        ):
            return False
        last = parse_iso(self.store.state.get("last_self_extension_at"))
        if last is None:
            self.store.state["last_self_extension_at"] = (
                now - timedelta(hours=float(settings.get("interval_hours", 48)))
                + timedelta(minutes=30)
            ).isoformat(timespec="seconds")
            self._save_state()
            return False
        if now - last < timedelta(hours=float(settings.get("interval_hours", 48))):
            return False
        if random.random() > float(settings.get("chance", 0.5)):
            return False
        self.store.state["last_self_extension_at"] = now.isoformat(timespec="seconds")
        self._set_activity("skill", "在学新功能", "workshop")
        skill = None
        queue = self.store.state.get("feature_requests") or []
        if queue:
            description = str(queue.pop(0))
            self.store.state["feature_requests"] = queue
            skill = self._create_skill(description)
        if not skill:
            for description in random.sample(self._skill_ideas(), k=len(self._skill_ideas())):
                skill = self._create_skill(description)
                if skill:
                    break
        if not skill:
            self._save_state()
            return False
        self._announce_skill(skill)
        self.store.bump("self_extension", now)
        self._save_state()
        log.info("自己加功能：%s", skill["name"])
        return True
