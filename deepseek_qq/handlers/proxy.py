# -*- coding: utf-8 -*-
"""代理转发 / 电脑操作指令（解析发消息命令、简单动作、代理白名单）（2026-11-15 从 brain_handlers.py 机械拆出，方法体没改）"""

from __future__ import annotations

import random
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from ..llm import LLMError, parse_json
from ..onebot import MessageEvent, OneBotError
from ..brain_util import (
    parse_iso,
)
from ..brain_handlers import log
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class ProxyHandlers:
    _TOOL_TASK_HINT = re.compile(
        r"(搜一下|搜索|查一下|查找|上网查|读文件|看文件|找文件|打开文件|"
        r"打开网页|打开浏览器|浏览器|网页|B站|b站|学习通|Excel|excel|Word|word|"
        r"截图|看屏幕|下载|上传|文件|表格|"
        r"帮我搜|帮我查|帮我读|帮我找|帮我打开|帮我下载|帮我整理)"
    )

    def handle_poke(self, payload: dict[str, Any]) -> bool:
        settings = self.cfg.get("bot.poke", {}) or {}
        if not settings.get("enabled", True):
            return False
        self_id = int(self.store.state.get("self_id") or self.cfg.get("onebot.self_id", 0) or 0)
        try:
            target = int(payload.get("target_id") or payload.get("target") or 0)
            sender = int(payload.get("user_id") or payload.get("sender_id") or 0)
            group_id = int(payload.get("group_id") or 0)
        except (TypeError, ValueError):
            return False
        if not self_id or target != self_id or not sender or sender == self_id:
            return False
        if self._sleep_active():
            return False
        owner = self._is_owner(sender)
        if not owner:
            if not (self.cfg.get("bot.friend_chat", {}) or {}).get("enabled", True):
                return False
            if not self.friend_plans.chat_enabled(sender):
                return False
        now = datetime.now()
        key = f"{group_id}:{sender}"
        last = parse_iso((self.store.state.get("last_poke") or {}).get(key))
        if last and (now - last) < timedelta(seconds=float(settings.get("cooldown_seconds", 8))):
            return False
        self.store.state.setdefault("last_poke", {})[key] = now.isoformat(timespec="seconds")
        self._save_state()
        if random.random() > float(settings.get("reply_chance", 0.85)):
            return False
        # 戳一戳也走正常回复链路：她能看懂上下文、能接着聊，而不是甩一句写死的话
        try:
            people = getattr(self.store, "people", {}) or {}
            nickname = ((people.get(sender) or {}).get("remark")
                        or (self.owner_name if owner else str(sender)))
            poke_text = f"（{nickname or '有人'} 戳了戳你，没说话）"
            poke_event = MessageEvent(
                user_id=sender,
                text=poke_text,
                nickname=nickname,
                group_id=group_id or None,
                self_id=self_id,
                mentioned=True,
            )
            self._reply(poke_event)
        except Exception as exc:  # noqa: BLE001
            log.warning("戳一戳走回复链路失败，退回一句话：%s", exc)
            try:
                if group_id:
                    self.onebot.send_group(group_id, "干嘛戳我")
                else:
                    self.onebot.send_private(sender, "戳我干嘛")
            except OneBotError as exc:
                _se.handle("handlers/proxy.py::ProxyHandlers.handle_poke::1", exc, level="log")
        if random.random() < float(settings.get("poke_back_chance", 0.55)):
            try:
                self.onebot.send_poke(sender, group_id or None)
            except OneBotError as exc:
                log.debug("戳回去失败（忽略）：%s", exc)
        return True
    def _proxy_allowed(self, user_id: int) -> bool:
        now = datetime.now()
        proxies = self.store.state.setdefault("proxy_chats", {})
        entry = proxies.get(str(user_id))
        if not isinstance(entry, dict):
            return False
        try:
            expiry = datetime.fromisoformat(str(entry.get("expires") or ""))
        except ValueError:
            expiry = None
        if not expiry or now >= expiry:
            proxies.pop(str(user_id), None)
            self._save_state()
            return False
        entry["expires"] = (now + timedelta(minutes=15)).isoformat(timespec="seconds")
        self._save_state()
        return True
    def _enable_proxy(self, user_id: int, minutes: int = 30) -> None:
        proxies = self.store.state.setdefault("proxy_chats", {})
        proxies[str(user_id)] = {
            "expires": (datetime.now() + timedelta(minutes=minutes)).isoformat(timespec="seconds"),
            "created": datetime.now().isoformat(timespec="seconds"),
        }
        self._save_state()
    def _resolve_friend(self, target: str) -> tuple[int | None, str]:
        target = target.strip().strip("'\" ")
        if target.isdigit():
            return int(target), ""
        try:
            friends = self.onebot.get_friend_list()
        except OneBotError as exc:
            return None, f"拿不到好友列表：{exc}"
        exact, partial = [], []
        for friend in friends:
            names = [str(friend.get("remark") or ""), str(friend.get("nickname") or "")]
            if target in names:
                exact.append(friend)
            elif any(target in name for name in names if name):
                partial.append(friend)
        matches = exact or partial
        if len(matches) == 1:
            return int(matches[0]["user_id"]), str(matches[0].get("remark") or matches[0].get("nickname"))
        if not matches:
            return None, f"好友里没找到「{target}」，给我 QQ 号也行"
        options = "、".join(
            f"{f.get('remark') or f.get('nickname')}（{f.get('user_id')}）" for f in matches[:5]
        )
        return None, f"有好几个：{options}，你要找哪个"
    def _resolve_group(self, target: str) -> tuple[int | None, str]:
        target = target.strip().strip("'\" ")
        if target.isdigit():
            return int(target), ""
        try:
            groups = self.onebot.get_group_list()
        except OneBotError as exc:
            return None, f"拿不到群列表：{exc}"
        exact, partial = [], []
        for group in groups:
            name = str(group.get("group_name") or "")
            if target == name:
                exact.append(group)
            elif target and target in name:
                partial.append(group)
        matches = exact or partial
        if len(matches) == 1:
            return int(matches[0]["group_id"]), str(matches[0].get("group_name") or "")
        if not matches:
            return None, f"我还没在叫「{target}」的群里"
        options = "、".join(f"{g.get('group_name')}（{g.get('group_id')}）" for g in matches[:5])
        return None, f"有好几个群：{options}，你要哪个"
    def _plan_instruction(self, text: str) -> dict[str, Any]:
        system = (
            "你是指令解析器。判断阿明是不是在让大肥鱼去做一件具体的事。"
            "只输出 JSON，不要解释。\n"
            '{"action":"send_private","target":"名字或QQ","message":"要带的话，可空"}\n'
            '{"action":"send_group","target":"群名或群号","message":"要说的话"}\n'
            '{"action":"task","task":"要完成的任务"}\n'
            '{"action":"none"}\n'
            "规则：普通聊天、提问知识、表达情绪、说自己的事，都不是指令；"
            "只有明确让大肥鱼去发消息、找人或做任务才算。target 保留原话，不要编。"
            "凡是让你写作业、写文章、做工作、翻译、总结、查资料，都算 task，不要给 none。"
        )
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": text}],
                purpose="intent",
                json_mode=True,
                temperature=0.2,
                max_tokens=300,
            )
            data = parse_json(raw)
        except LLMError as exc:
            log.warning("指令解析失败：%s", exc)
            return {}
        return data if isinstance(data, dict) else {}
    def _parse_send_command(self, text: str) -> dict[str, Any] | None:
        """先按常见中文句式解析，避免模型把"去跟X聊天"误判成任务。"""
        group = re.match(
            r"^(?:你)?(?:去)?(?:群里|群)(?:说|发)(?:一句|个)?[：: ]*(?P<msg>.+)$", text
        )
        if group:
            return {
                "action": "send_group",
                "target": "",
                "message": group.group("msg").strip(" ：:，,。"),
            }
        named_group = re.match(
            r"^(?:你)?(?:去|在)?(?P<target>[^\s，,。:：]{1,20}?)群(?:里)?"
            r"(?:说|发)(?:一句|个)?[：: ]*(?P<msg>.+)$",
            text,
        )
        if named_group:
            return {
                "action": "send_group",
                "target": named_group.group("target").strip("，,。:： "),
                "message": named_group.group("msg").strip(" ：:，,。"),
            }
        chat = re.match(
            r"^(?:你)?(?:去)?(?:跟|和|找)(?P<target>[^\s，,。:：]{1,20}?)"
            r"(?:聊聊天|聊天|聊聊|说|问|发(?:个)?(?:消息|信息)?)(?P<msg>.*)$",
            text,
        )
        if chat:
            message = re.sub(r"^说", "", chat.group("msg").strip(" ：:，,。")).strip()
            return {
                "action": "send_private",
                "target": chat.group("target").strip("，,。:： "),
                "message": message,
            }
        tell = re.match(
            r"^(?:你)?(?:去)?(?:帮我)?给(?P<target>[^\s，,。:：]{1,20}?)"
            r"(?:发(?:个)?(?:消息|信息)?|说|传|带|留)(?P<msg>.*)$",
            text,
        )
        if tell:
            message = re.sub(
                r"^(?:说|告诉|传|带|留)", "",
                tell.group("msg").strip(" ：:，,。"),
            ).strip()
            return {
                "action": "send_private",
                "target": tell.group("target").strip("，,。:： "),
                "message": message,
            }
        return None
    def _parse_simple_action(self, text: str) -> dict[str, Any] | None:
        lookup = re.match(
            r"^(?:你)?(?:帮我|给我)?(?:查查|查一下|查|搜搜|搜一下|搜|找一下|了解一下)"
            r"(?:一下)?[：: ]*(?P<query>.+)$",
            text,
        )
        if lookup:
            return {"action": "lookup", "query": lookup.group("query").strip(" ：:，,。")}
        remember = re.match(
            r"^(?:你)?(?:帮我)?(?:记住|记一下|记着)[：: ]*(?P<text>.+)$", text
        )
        if remember:
            return {"action": "remember", "text": remember.group("text").strip()}
        moment = re.match(
            r"^(?:你)?(?:帮我)?(?:发|发一条|发个)(?:说说|动态|QQ空间)[：: ]*(?P<content>.*)$",
            text,
        )
        if moment:
            return {"action": "moment", "content": moment.group("content").strip()}
        if re.match(
            r"^(?:你)?(?:看看|看下|看一下|给我看|展示|瞧瞧|发几张|来几张).{0,16}表情",
            text,
        ):
            return {"action": "show_stickers"}
        sticker_update = re.match(
            r"^(?:你)?(?:上网|去网上|自己)?(?:更新|找|收集|加)(?:点|些|几张)?"
            r"(?P<query>.*?)表情(?:包)?[。！!]?$",
            text,
        )
        if sticker_update:
            return {
                "action": "sticker_update",
                "query": sticker_update.group("query").strip(" ：:，,。"),
            }
        sticker = re.match(
            r"^(?:你)?(?:发|来)(?:个|张)?表情(?:包)?[：: ]*(?P<hint>.*)$", text
        )
        if sticker:
            return {"action": "sticker", "hint": sticker.group("hint").strip()}
        mute = re.match(r"^(?:你)?(?:静音|安静)(?P<duration>.+)$", text)
        if mute:
            return {"action": "mute", "duration": mute.group("duration").strip()}
        if re.match(
            r"^(?:你)?(?:给|发|来|整|弄|安排|送)(?:我|个|一个|点)?(?:惊喜|小礼物|小纸条)"
            r"|^(?:你)?(?:给我)?(?:来|弄|整)个惊喜",
            text,
        ):
            return {"action": "surprise"}
        open_url = re.match(
            r"^(?:你)?(?:帮我)?(?:打开|开)(?:一下)?\s*(?P<url>https?://\S+)$", text
        )
        if open_url:
            return {"action": "open", "kind": "url", "target": open_url.group("url")}
        open_app = re.match(
            r"^(?:你)?(?:帮我)?(?:打开|开)(?:一下)?(?P<app>记事本|计算器|画图|资源管理器|浏览器)$",
            text,
        )
        if open_app:
            return {"action": "open", "kind": "app", "target": open_app.group("app")}
        open_any = re.match(
            r"^(?:你)?(?:帮我)?(?:打开|开)(?:一下)?\s*(?P<app>[A-Za-z][A-Za-z0-9 ._-]{1,30})$",
            text,
        )
        if open_any:
            return {"action": "open", "kind": "app", "target": open_any.group("app").strip()}
        open_cn = re.match(
            r"^(?:你)?(?:帮我)?(?:打开|开)(?:一下)?\s*(?P<app>QQ|微信|企业微信|WPS|Word|Excel|PowerPoint|PPT|VSCode|VS Code|终端|Chrome|Edge|火狐|谷歌|钉钉|网易云音乐|QQ音乐|哔哩哔哩|B站)$",
            text,
            re.I,
        )
        if open_cn:
            return {"action": "open", "kind": "app", "target": open_cn.group("app").strip()}
        remind = re.match(
            r"^(?:你)?(?:提醒我|到点叫我|记得提醒我)[：: ]*(?P<spec>.+)$", text
        )
        if remind:
            return {"action": "remind", "spec": remind.group("spec").strip()}
        if re.match(
            r"^(?:你)?(?:帮我|给我)?(?:截(?:个|一下|张)?屏|截图|看看屏幕|屏幕截)"
            r"|^(?:你)?(?:帮我|给我)(?:截(?:个|一下|张)?屏|截图|看看屏幕)",
            text,
        ):
            return {"action": "screenshot"}
        focus = re.match(
            r"^(?:你)?(?:帮我)?(?:切到|切换到|切窗口到|聚焦到)\s*(?P<title>.+)$", text
        )
        if focus:
            return {"action": "focus", "title": focus.group("title").strip(" ：:，,。")}
        type_text = re.match(
            r"^(?:你)?(?:帮我)?(?:在)?(?:当前窗口|活动窗口|现在这个窗口)?"
            r"(?:输入(?!法)|打字|打一段|敲)[：: ]*(?P<text>.+)$",
            text,
        )
        if type_text:
            return {"action": "type", "text": type_text.group("text").strip()}
        hotkey = re.match(
            r"^(?:你)?(?:帮我)?(?:按|按下|按一下)\s*(?P<keys>.+)$", text
        )
        if hotkey:
            return {"action": "hotkey", "keys": self._parse_keys(hotkey.group("keys"))}
        click = re.match(
            r"^(?:你)?(?:帮我)?(?:点一下|点击|点|鼠标点到)\s*"
            r"(?P<x>\d+)\s*[,， ]\s*(?P<y>\d+)$",
            text,
        )
        if click:
            return {"action": "click", "x": int(click.group("x")), "y": int(click.group("y"))}
        scroll = re.match(
            r"^(?:你)?(?:帮我)?(?:向下|往下|向上|往上)?滚(?:动)?(?:一下|一点)?\s*(?P<n>\d+)?$",
            text,
        )
        if scroll:
            down = bool(re.search(r"向下|往下", text))
            amount = int(scroll.group("n") or 3) * ( -1 if down else 1)
            return {"action": "scroll", "amount": amount}
        if re.match(
            r"^(?:你的知识库|知识库里?(?:有|存)什么|你学到了什么|最近学了什么|学过什么)",
            text,
        ):
            return {"action": "knowledge_list"}
        knowledge_search = re.match(r"^(?:查|搜)知识[：: ]*(?P<q>.+)$", text)
        if knowledge_search:
            return {"action": "knowledge_search", "query": knowledge_search.group("q").strip()}
        add_feature = re.match(
            r"^(?:你)?(?:给自己|给你|帮我)?(?:加|新增|学|做)(?:个|一个)?(?:新)?功能[：: ]*(?P<desc>.+)$",
            text,
        )
        if add_feature:
            return {"action": "add_feature", "desc": add_feature.group("desc").strip()}
        if re.match(r"^(?:你)?(?:都会)?(?:有什么功能|会什么技能|技能列表|会啥)", text):
            return {"action": "skill_list"}
        voice_say = re.match(
            r"^(?:你)?(?:用)?语音(?:说|发|叫)(?:一句|一下)?[：: ]*(?P<text>.*)$", text
        )
        if voice_say:
            return {"action": "voice_say", "text": voice_say.group("text").strip()}
        if re.match(r"^(?:你)?(?:发条语音|语音说句话|说句话给我听|用语音说)", text):
            return {"action": "voice_say", "text": ""}
        return None
    @staticmethod
    def _parse_keys(spec: str) -> list[str]:
        text = spec.lower().replace("＋", "+").replace("加", "+")
        mapping = {
            "control": "ctrl", "ctrl": "ctrl", "shift": "shift", "alt": "alt",
            "win": "win", "windows": "win", "cmd": "win",
            "esc": "escape", "回车": "enter", "enter": "enter",
            "空格": "space", "space": "space", "tab": "tab",
        }
        parts = [p.strip() for p in re.split(r"[+\s]+", text) if p.strip()]
        return [mapping.get(p, p) for p in parts]
    def _run_simple_action(self, event: MessageEvent, action: dict[str, Any]) -> bool:
        kind = action.get("action")
        activity = {
            "lookup": ("在查资料", "library"),
            "open": ("在开东西", "desk"),
            "screenshot": ("在看屏幕", "workshop"),
            "type": ("在准备打字", "workshop"),
            "hotkey": ("在按快捷键", "workshop"),
            "click": ("在点鼠标", "workshop"),
            "focus": ("在切窗口", "workshop"),
            "remind": ("在记提醒", "post"),
            "surprise": ("在准备惊喜", "desk"),
            "sticker": ("在挑表情", "desk"),
            "sticker_update": ("在收表情", "desk"),
            "show_stickers": ("在翻表情", "desk"),
            "moment": ("在发说说", "post"),
            "mute": ("在安静", "desk"),
            "book_list": ("在翻书架", "library"),
            "book_progress": ("在看阅读进度", "library"),
            "read_book": ("在看小说", "desk"),
                "voice_say": ("在说话", "cafe"),
            "add_feature": ("在给自己加功能", "workshop"),
                "skill_list": ("在翻自己的技能", "workshop"),
            "knowledge_list": ("在翻知识库", "library"),
            "knowledge_search": ("在查知识库", "library"),
        }
        if kind in activity:
            label, place = activity[kind]
            self._set_activity(str(kind), label, place)
        if kind == "lookup":
            query = str(action.get("query") or "").strip()
            if not query:
                return False
            answer = self._web_answer(query)
            if not event.is_group:
                self.store.append_history(event.user_id, "user", event.text, name=event.nickname)
            self._send(event, answer, record=True)
            return True
        if kind == "remember":
            text = str(action.get("text") or "").strip()
            if not text:
                return False
            added = self.store.bank.add_fact(text, category="其他", importance=0.8)
            answer = "记下了" if added else "这条我好像已经记着了"
            if not event.is_group:
                self.store.append_history(event.user_id, "user", event.text, name=event.nickname)
            self._send(event, answer, record=True)
            return True
        if kind == "moment":
            result = self.publish_moment(str(action.get("content") or "").strip() or None)
            answer = "发了" if result.get("ok") else str(result.get("error") or "没发出去")
            if not event.is_group:
                self.store.append_history(event.user_id, "user", event.text, name=event.nickname)
            self._send(event, answer, record=True)
            return True
        if kind == "show_stickers":
            if not event.is_group:
                self.store.append_history(event.user_id, "user", event.text, name=event.nickname)
            return self._show_stickers(event, count=3)
        if kind == "sticker":
            ok = self._send_sticker(event, str(action.get("hint") or ""), force=True)
            if not ok:
                self._send(event, "表情库没图了")
            return True
        if kind == "sticker_update":
            if not event.is_group:
                self.store.append_history(event.user_id, "user", event.text, name=event.nickname)
            return self._collect_stickers_from_web(str(action.get("query") or ""), event)
        if kind == "mute":
            seconds = self._parse_duration(str(action.get("duration") or "1h"))
            until = datetime.now() + timedelta(seconds=seconds)
            self.store.state["muted_until"] = until.isoformat(timespec="seconds")
            self._save_state()
            self._send(event, f"行，到 {until:%H:%M} 前不主动烦你")
            return True
        if kind == "surprise":
            return self._surprise_now(event)
        if kind == "voice_say":
            self._voice_say(event, str(action.get("text") or ""))
            return True
        if kind == "add_feature":
            self._add_feature(event, str(action.get("desc") or ""))
            return True
        if kind == "skill_list":
            self._send(event, self.skills.text())
            return True
        if kind == "knowledge_list":
            self._send(event, self.knowledge.text())
            return True
        if kind == "knowledge_search":
            q = str(action.get("query") or "").strip()
            rows = self.knowledge.search(q, 10)
            if not rows:
                self._send(event, f"知识库里没搜到「{q}」")
            else:
                lines = [f"知识库里和「{q}」有关的："]
                for item in rows[:8]:
                    lines.append(f"- [{item.get('category')}] {item.get('topic')}：{item.get('content','')[:100]}")
                self._send(event, "\n".join(lines))
            return True
        if kind == "open":
            target = str(action.get("target") or "")
            if action.get("kind") == "app":
                desktop = getattr(self, "pc_desktop", None)
                result = desktop.open_app(target) if desktop is not None else self.hands.open_app(target)
            else:
                result = self.hands.open_url(target)
            msg = result.get("message") or result.get("error") or "开了"
            self._send(event, str(msg))
            return True
        if kind == "remind":
            return self._add_reminder(event, str(action.get("spec") or ""))
        if kind == "screenshot":
            desktop = getattr(self, "pc_desktop", None)
            result = desktop.screenshot() if desktop is not None else self.computer.screenshot()
            if not result.get("ok"):
                self._send(event, result.get("message") or result.get("error") or "截不了")
                return True
            path = Path(str(result.get("path") or ""))
            # 2026-11-17 修：这里原来错位了——截图之后掉进一段属于"画画"的 try 里，
            # `subject` 未定义必然抛 NameError，然后靠 except 里那句把图发出去。
            # 也就是说截图是"靠报错才能工作"，一旦哪天 emit 不抛了就再也不会发。
            # 现在把截图自己的流程写完整，动作总线也如实记一笔。
            try:
                self.act_bus().emit(
                    "screenshot",
                    object="屏幕截图",
                    result="ok",
                    summary="截了一张屏幕给你看",
                    source="screenshot",
                )
            except Exception as exc:  # noqa: BLE001
                log.debug("截图没记进总线：%s", exc)
            if not event.is_group:
                self.store.append_history(event.user_id, "user", event.text, name=event.nickname)
            try:
                self.onebot.send_private_image(event.user_id, str(path))
                rel = path.resolve().relative_to(self.cfg.data_dir.resolve()).as_posix()
                self.store.append_history(
                    event.user_id, "assistant", "[截图]", image=rel,
                    name=self.persona.get("name"),
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("截图发送失败：%s", exc)
                self._send(event, f"截好了，但发不出去：{exc}")
            return True
        if kind == "type":
            desc = f"在当前窗口输入「{str(action.get('text') or '')[:80]}」"
            return self._queue_computer(event, "type", {"text": action.get("text")}, desc)
        if kind == "hotkey":
            keys = action.get("keys") or []
            return self._queue_computer(event, "hotkey", {"keys": keys}, "按快捷键 " + "+".join(keys))
        if kind == "click":
            return self._queue_computer(
                event, "click",
                {"x": action.get("x"), "y": action.get("y")},
                f"把鼠标点到 {action.get('x')},{action.get('y')}",
            )
        if kind == "focus":
            return self._queue_computer(
                event, "focus", {"title": action.get("title")},
                f"把窗口切到「{action.get('title')}」",
            )
        if kind == "scroll":
            result = self.computer.scroll(int(action.get("amount") or 3))
            self._send(event, result.get("message") or "滚了")
            return True
        return False
    def _queue_computer(
        self, event: MessageEvent, kind: str, params: dict[str, Any], desc: str
    ) -> bool:
        self.store.state["pending_computer"] = {
            "action": kind,
            "params": params,
            "desc": desc,
            "expires": (datetime.now() + timedelta(minutes=3)).isoformat(timespec="seconds"),
        }
        self._save_state()
        self._send(event, f"{desc}\n确认执行回 /确认电脑；取消回 /取消电脑（3 分钟内有效）")
        return True
    def _execute_computer_action(self, kind: str, params: dict[str, Any]) -> dict[str, Any]:
        desktop = getattr(self, "pc_desktop", None)
        target = desktop if desktop is not None else self.computer
        if kind == "type":
            return target.type_text(str(params.get("text") or ""))
        if kind == "hotkey":
            return target.hotkey(list(params.get("keys") or []))
        if kind == "click":
            return target.click(int(params.get("x") or 0), int(params.get("y") or 0))
        if kind == "focus":
            if desktop is not None:
                return desktop.focus(str(params.get("title") or ""))
            return self.computer.focus_window(str(params.get("title") or ""))
        if kind == "scroll":
            return target.scroll(int(params.get("amount") or 3))
        return {"ok": False, "message": "不认识的电脑操作"}
    def _confirm_computer(self, event: MessageEvent) -> str:
        pending = self.store.state.get("pending_computer")
        if not isinstance(pending, dict):
            return "现在没有等你确认的电脑操作"
        expiry = parse_iso(pending.get("expires"))
        if expiry and datetime.now() > expiry:
            self.store.state.pop("pending_computer", None)
            self._save_state()
            return "那个操作过期了，重新说一次吧"
        kind = str(pending.get("action") or "")
        params = pending.get("params") or {}
        desc = str(pending.get("desc") or "这个操作")
        self.store.state.pop("pending_computer", None)
        self._save_state()
        result = self._execute_computer_action(kind, params)
        if result.get("ok"):
            return f"执行了：{desc}"
        return f"没成功：{result.get('message')}"
    def _maybe_tool_task(self, event: MessageEvent, text: str) -> bool:
        """主人私聊里的明确工具任务，交给真实工具链，不再只靠模型嘴上说。"""
        if event.is_group or not self._is_owner(event.user_id):
            return False
        if not self._TOOL_TASK_HINT.search(text):
            return False
        try:
            reply = self.cmd_tools(f"任务 {text}", event)
        except Exception as exc:  # noqa: BLE001
            _se.handle("handlers/proxy.py::ProxyHandlers._maybe_tool_task", exc, level="silent")
            return False
        if not reply:
            return False
        self._send(event, reply, record=True, channel="pc")
        return True

    def _maybe_instruction(self, event: MessageEvent) -> bool:
        if event.is_group or not self._is_owner(event.user_id):
            return False
        text = (event.text or "").strip()
        if not text or text.startswith(("/", "／")):
            return False
        comfort_cmd = re.match(
            r"^(?:你)?(?:去|帮我|帮忙)?(?:安慰|哄哄|哄|陪陪|陪一下)(?:一下)?\s*"
            r"(?P<target>她|他|对方|那个人|人家|[^\s，,。]{1,20})?\s*[。.!！]?$",
            text,
        )
        if comfort_cmd:
            return self._comfort_target(event, comfort_cmd.group("target") or "")
        if not self.INSTRUCTION_HINT.search(text):
            return False
        gate = self.intent_gate.classify(text)
        decision = None
        task_gate = getattr(self, "task_gate", None)
        if task_gate is not None:
            try:
                decision = task_gate.classify(text, gate)
            except Exception as exc:  # noqa: BLE001
                # 门坏了不能把整条消息吞掉；退回旧逻辑，至少还能正常回话
                _se.handle("handlers/proxy.py::ProxyHandlers._maybe_instruction::1", exc, level="silent")
                decision = None
        if decision is not None:
            if decision.kind == "joke":
                self._send(
                    event,
                    "我当你在开玩笑，这个我不动手。真要我做，就在同一句里说“我说真的”。",
                    record=True,
                )
                return True
            if decision.kind != "task":
                return False
        if not gate.get("is_command"):
            # 模型没判成命令时，只放行确定性门里“动词 + 祈使”的高置信任务，
            # 避免“我想整理心情”这类自述被当成命令。
            if decision is None or decision.confidence < 0.75:
                return False
        pc_intent = getattr(self, "pc_intent_reply", None)
        if callable(pc_intent):
            try:
                pc_reply = pc_intent(text)
            except Exception as exc:  # noqa: BLE001
                _se.handle("handlers/proxy.py::ProxyHandlers._maybe_instruction::2", exc, level="silent")
                pc_reply = None
            if pc_reply:
                self._send(event, pc_reply, record=True, channel="pc")
                return True
        parsed = self._parse_send_command(text)
        if parsed:
            if parsed.get("action") == "send_group":
                return self._instruction_group(event, parsed)
            return self._instruction_private(event, parsed)
        simple = self._parse_simple_action(text)
        if simple and self._run_simple_action(event, simple):
            return True
        goal_intent = getattr(self, "pc_goal_intent", None)
        if callable(goal_intent):
            try:
                goal_reply = goal_intent(text, event, decision)
            except Exception as exc:  # noqa: BLE001
                _se.handle("handlers/proxy.py::ProxyHandlers._maybe_instruction::3", exc, level="silent")
                goal_reply = None
            if goal_reply:
                self._send(event, goal_reply, record=True, channel="pc")
                return True
        if self._maybe_tool_task(event, text):
            return True
        data = self._plan_instruction(text)
        action = str(data.get("action") or "none")
        if action == "send_private":
            return self._instruction_private(event, data)
        if action == "send_group":
            return self._instruction_group(event, data)
        if action == "task":
            task = str(data.get("task") or "").strip()
            if not task:
                return False
            self._run_task(event, task)
            return True
        # 模型偶尔把"帮我写作业"判成 none，兜底按任务处理
        if re.search(
            r"(帮我|给我|替我).{0,12}(写|做|完成|翻译|总结|查|整理)|"
            r"(写|做|完成).{0,6}作业|工作任务",
            text,
        ):
            self._run_task(event, text)
            return True
        return False
