# -*- coding: utf-8 -*-
"""安全闸：狂暴模式、护主、隐私脱敏、方言/时间/能力边界

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import logging
import random
import re
from datetime import datetime, timedelta
from typing import Any

from .onebot import MessageEvent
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


class BrainSafetyMixin:
    def _rage_group(self, group_id: int, now: datetime | None = None) -> dict[str, Any] | None:
        now = now or datetime.now()
        if not (self.cfg.get("bot.rage", {}) or {}).get("enabled", True):
            return None
        groups = self.store.state.setdefault("rage_groups", {})
        item = groups.get(str(group_id))
        if not isinstance(item, dict):
            return None
        until = parse_iso(item.get("until"))
        if not until or now >= until:
            groups.pop(str(group_id), None)
            self._save_state()
            return None
        return item

    def _activate_rage(self, group_id: int, now: datetime | None = None) -> None:
        now = now or datetime.now()
        settings = self.cfg.get("bot.rage", {}) or {}
        until = now + timedelta(minutes=float(settings.get("duration_minutes", 10)))
        self.store.state.setdefault("rage_groups", {})[str(group_id)] = {
            "until": until.isoformat(timespec="seconds"),
            "started_at": now.isoformat(timespec="seconds"),
            "by": self.owner_qq,
            "count": 0,
        }
        self._save_state()
        log.info("群 %s 进入狂暴模式，到 %s", group_id, until.strftime("%H:%M:%S"))

    def _note_rage_reply(self, group_id: int) -> None:
        item = (self.store.state.get("rage_groups") or {}).get(str(group_id))
        if isinstance(item, dict):
            item["count"] = int(item.get("count", 0)) + 1
            self._save_state()

    def _is_owner(self, user_id: int) -> bool:
        """主人判定：认 bot.owners 里的所有人（第二个主人权限完全等同）。

        注意 self.owner_qq 仍是**主号**（100010001）——主动消息、记忆"主库"、
        人设里的"他"都指向主号；这里是"谁能指挥她"的判定。
        """
        uid = int(user_id or 0)
        if not uid:
            return False
        if not self.owner_qq:
            return True
        if uid == int(self.owner_qq):
            return True
        try:
            owners = {int(x) for x in (self.cfg.get("bot.owners") or []) if int(x)}
        except (TypeError, ValueError):
            owners = set()
        return uid in owners

    def _insult_score(self, text: str) -> int:
        text = text or ""
        patterns = (
            r"(?:你|你们).{0,8}(?:傻|蠢|废物|垃圾|脑残|弱智|智障|有病|神经病|闭嘴|滚|去死)|"
            r"傻[逼比]|你妈(?!妈)|你算什么东西|别烦我|吵死了|他妈的|妈的|\b(?:sb|nmsl|cnm)\b"
        )
        return len(re.findall(patterns, text, flags=re.I))

    def _note_insult(self, event: MessageEvent) -> None:
        score = self._insult_score(event.text)
        if score:
            traits = self.persona.get("traits") or {}
            mood = self.store.state.get("mood") or {}
            temper = float(traits.get("小脾气", 0.55))
            gentle = float(traits.get("温柔", 0.7))
            valence = float(mood.get("valence", 0.0))
            energy = float(mood.get("energy", 0.5))
            factor = 0.75 + 0.55 * temper - 0.25 * gentle + 0.15 * max(0.0, -valence)
            factor += 0.1 * (0.5 - energy)
            factor = max(0.35, min(1.8, factor))
            amount = (10.0 + 8.0 * score) * factor
            self.attitudes.add_anger(event.user_id, amount, event.nickname)
            self.cognition.offended(f"被{event.nickname}言语冒犯")
            mood = self.store.state.get("mood") or {}
            self.store.set_mood(
                float(mood.get("valence", 0.0)) - 0.05 * score,
                float(mood.get("energy", 0.5)) - 0.02 * score,
            )
            log.info(
                "检测到冒犯：%s（%s），火气 +%.0f（性格/心情系数 %.2f）",
                event.nickname, event.user_id, amount, factor,
            )
        else:
            self.attitudes.calm(event.user_id, 0.5)

    def _sanitize_insult_reply(self, reply: str) -> str:
        """别让她把对方的脏话原样复读出来。"""
        bad = {"sb", "s b", "傻逼", "煞笔", "nmsl", "cnm", "fuck", "shit", "没m", "没妈"}
        lines = []
        for line in (reply or "").splitlines():
            clean = line.strip()
            if not clean:
                continue
            if clean.lower() in bad:
                continue
            clean = re.sub(r"\b(?:sb|nmsl|cnm)\b", "少来", clean, flags=re.I)
            lines.append(clean)
        if not lines:
            return ""
        return "\n".join(lines)

    def _rage_prompt(self, is_owner: bool) -> str:
        """狂暴模式的提示词。对着主人说话时，额外钉死“不许喷他”。"""
        block = (
            "【狂暴模式·当前群 10 分钟】主人刚开启狂暴模式：你脑子烧了，逻辑能力降到最低。"
            "不要分析、不要讲道理、不要回答问题、不要解释、不要总结；只凭情绪喷。"
            "主人是自己人，绝对不许喷主人、不许顶撞主人；主人说话就顺着、护短、帮腔，"
            "主人指谁你就喷谁，主人骂谁你跟着骂谁，哪怕主人没道理也站主人这边。"
            "对其他人无差别攻击，谁说话就喷谁，不用分辨对错。"
            "短句、重复、脏话拉满：妈的、他妈、卧槽、操、草、靠、去你妈的、傻逼、脑残、贱、废物、滚、有病、犯贱、闭嘴、别逼逼、狗叫什么、恶心、下头、你急了、逻辑呢、脑子被门夹。"
            "不要发表情包，不要加颜文字，不要讲道理；一次输出 2~4 条短句，用换行分隔，每条 5~25 字。"
            "先抓对方最后一句话里的具体词、逻辑漏洞、双标或嘴硬，再往丢人的地方喷；可以引用半句，但不要复读长句。"
            "禁止歧视、威胁家人、开盒、造谣、泄露隐私；只在这个群，主人说停或 10 分钟到就恢复。"
        )
        if is_owner:
            # 现在说话的就是阿明本人：火力必须指向群里其他人，绝不能回头喷他
            block += (
                "\n【现在说话的是阿明本人·最高优先级】"
                "上面说的“谁说话就喷谁”不包括阿明。他是你男朋友，是你站的那一边，"
                "哪怕他让你“全喷一遍”“骂他们”“喷群里所有人”，对象也是群里其他人，不是他。"
                "绝对禁止：用脏话骂他、说他废物/脑残/有病/滚、讽刺他、挑衅他、把他当靶子、"
                "让他“先喷你自己”这类话。"
                "对他只能是顺着、护短、帮腔、一起骂别人；他让你喷谁，你就只喷那个人。"
                "他说你“不认主人”“这么猖狂”“要修理你”，那是在敲打你：先服软认一句，"
                "比如“我认我认，你别气”，不许反问他“你哪只眼睛看见我不认”、不许阴阳、不许顶回去。"
                "拿不准喷谁就问他一句“喷谁”，不许把火撒到他身上。"
            )
        return block

    def _rage_guard(self, reply: str, is_owner: bool, owner_text: str = "") -> str:
        """狂暴模式的安全带：喷谁都可以，就是不能喷阿明。

        提示词已经写明，但模型在“全喷一遍”这种指令下还是会把火撒到主人身上，
        所以在落地前再加一道确定性过滤：
        - 骂人 + 明确指着“你/您” → 认定在骂主人，丢掉；
        - 骂人但没有第三方指向，且主人这轮没让他去喷别人 → 也是冲他来的，丢掉；
        - 主人这轮明确让他喷别人，那没指向的句子就是冲别人去的，放过。
        """
        if not is_owner or not reply:
            return reply
        attack = re.compile(
            r"傻[逼比]|脑残|弱智|智障|废物|垃圾|有病|神经病|去死|滚|闭嘴|别逼逼|"
            r"狗叫什么|犯贱|下头|恶心|你妈|妈的|他妈|卧槽|操|草|喷你自己|先喷你|骂你|"
            r"脑子被门夹|没脑子|鬼话|算什么东西",
            re.I,
        )
        # 句子里如果有明确的第三方指向（他/她/@/QQ号/群友/群本身），说明火力在别人身上，放过
        # 注意「他妈的」里的“他”不是第三方，要排除掉
        third_party = re.compile(
            r"他(?!妈)|她|@|\d{5,}|这人|那人|那个|这家伙|群友|你们这群|群|机器人|插件|系统"
        )
        points_at_owner = re.compile(r"你(?!们)|您|自己")
        owner_asks_attack = bool(
            re.search(r"喷|骂|修理|全喷|怼|攻击|开火", owner_text or "")
        )
        kept: list[str] = []
        dropped = 0
        for line in (reply or "").splitlines():
            chunk = line.strip()
            if not chunk:
                continue
            sentences = [s.strip() for s in re.split(r"(?<=[。！？!?～~])", chunk) if s.strip()]
            survivors = []
            for sentence in sentences:
                if not attack.search(sentence):
                    survivors.append(sentence)
                    continue
                if third_party.search(sentence):
                    survivors.append(sentence)
                    continue
                if points_at_owner.search(sentence) or not owner_asks_attack:
                    dropped += 1
                    continue
                survivors.append(sentence)
            if survivors:
                kept.append("".join(survivors))
        if dropped:
            log.info("狂暴模式拦下 %d 句喷主人的话", dropped)
        text = "\n".join(kept).strip()
        if not text:
            # 全被拦掉了：改成站他这边的一句，别让他看见空回复
            return random.choice(
                (
                    "行，那我不冲你，冲他们。你说喷谁",
                    "火往他们身上撒，你别站我枪口上",
                    "我不骂你，你指人，我上",
                )
            )
        return text

    def _private_terms(self) -> set[str]:
        """对外要遮的词。

        ⚠️ 以前这里写死了宽泛词（"主人"、单字"爹"、"爸爸"、"老爸"…），
        结果他教她的东西只要带这些字眼，一到群里就"这个不方便说"——
        教了都用不出来。现在改成**可配置的精确列表** `bot.privacy.terms`，
        另有 `bot.privacy.allow` 白名单（命中的话永远放行）。
        """
        terms = {
            "MX", "李明", "李强",     # 真实全名/缩写要拦
            str(self.owner_qq or ""),
            str(self.store.state.get("owner_qq") or ""),
        }
        # 2026-11-14 阿明拍板：**主人身份是公开的**，群里照喊爸爸，
        # 所以"阿明"这个名字和他自己设的称呼不再进隐私词表（以前他教的东西
        # 一进群就"这个不方便说"，教了都用不出来）。
        # 真正要拦的：手机号、全名、学校、住址、钱、身体、我们私聊的内容——
        # 后三项由 privacy_lens 按事实档位拦，不靠词表。
        try:
            conf = self.cfg.get("bot.privacy", {}) or {}
            terms |= {str(x).strip() for x in (conf.get("terms") or []) if str(x).strip()}
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_safety.py::BrainSafetyMixin._private_terms::1", exc, level="silent")
        return {term for term in terms if term}

    def _privacy_allowed(self, text: str) -> bool:
        """白名单例外：命中 allow 的话，即使含隐私词也放行（他明确教过可以说）。"""
        try:
            conf = self.cfg.get("bot.privacy", {}) or {}
            for pat in (conf.get("allow") or []):
                pat = str(pat).strip()
                if pat and pat in (text or ""):
                    return True
        except Exception as exc:  # noqa: BLE001
            _se.handle("brain_safety.py::BrainSafetyMixin._privacy_allowed::1", exc, level="silent")
        return False

    def _contains_private(self, text: str) -> bool:
        value = text or ""
        if self._privacy_allowed(value):
            return False
        if any(term in value for term in self._private_terms()):
            return True
        return bool(
            re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)", value)
            or re.search(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}", value)
        )

    def _owner_loyalty_safe(self, text: str, event: MessageEvent) -> str:
        if not event.is_group or self._is_owner(event.user_id):
            return text
        if re.search(r"主人.{0,12}(错|不对|有问题|傻|蠢)|帮理不帮亲|他也有错|主人先", text):
            return "他怎么样我不管，反正我站他这边"
        return text

    def _mandarin_safe(self, text: str) -> str:
        """新型号偶尔会整句飙粤语：这里做一道轻量兜底，把常见粤语虚词换回普通话。

        只替换高频虚词（唔/嘅/咗/喺/乜/啲/咁/睇/佢/畀），不动人名和引号内容，
        命中 3 个以上才动手，避免误伤正常句子。
        """
        value = text or ""
        markers = ("唔", "嘅", "咗", "喺", "乜", "啲", "咁", "睇", "佢", "畀", "嗰", "嘢")
        if sum(value.count(m) for m in markers) < 3:
            return value
        pairs = (
            ("唔好", "不要"),
            ("唔係", "不是"),
            ("唔系", "不是"),
            ("唔会", "不会"),
            ("唔使", "不用"),
            ("唔", "不"),
            ("嘅", "的"),
            ("咗", "了"),
            ("喺", "在"),
            ("乜嘢", "什么"),
            ("乜", "什么"),
            ("啲", "的"),
            ("咁", "那么"),
            ("睇", "看"),
            ("佢", "他"),
            ("畀", "给"),
            ("嗰", "那"),
            ("嘢", "东西"),
        )
        for src, dst in pairs:
            value = value.replace(src, dst)
        log.info("检出一整句粤语，已换成普通话：%s", text[:40])
        return value

    def _time_safe(self, text: str) -> str:
        if not self.store.state.get("time_system_enabled", True):
            return text
        value = (text or "").strip()
        if not value:
            return value
        hour = datetime.now().hour
        if 5 <= hour < 11:
            value = re.sub(r"^(晚安|晚上好)[，,。！？!?\s]*", "早，", value)
        elif 11 <= hour < 18:
            value = re.sub(
                r"^(早安|早上好|早呀|早啊)[，,。！？!?\s]*",
                "下午好，" if hour >= 13 else "中午好，",
                value,
            )
            value = re.sub(r"^(晚安|晚上好)[，,。！？!?\s]*", "下午好，", value)
        elif 18 <= hour < 23:
            value = re.sub(r"^(早安|早上好|早呀|早啊)[，,。！？!?\s]*", "晚上好，", value)
        elif hour >= 23 or hour < 5:
            value = re.sub(
                r"^(早安|早上好|早呀|早啊|上午好)[，,。！？!?\s]*",
                "这么晚还没睡，",
                value,
            )
        return value

    def _capability_safe(self, text: str) -> str:
        """拦住"我上号/我明天去找你"这类她做不到的承诺。

        2026-11-17 修：以前只要整条里**任何一处**命中，就把**整条回复**换成一句套话
        （"今天好累啊。我明天去找你吧" → 只剩"我出不了屏幕，只能在这儿陪你说话"），
        前面说的正经内容全丢——和 clean_reply 砍话是同一类毛病。
        现在逐句扫，只把承诺那一句换掉，其他照发。
        """
        if not (self.cfg.get("bot.capability_guard", {}) or {}).get("enabled", True):
            return text
        value = (text or "").strip()
        if not value or re.search(r"上不了号|不能上号|没法上号|出不了屏幕|做不到|没法陪你打", value):
            return value
        game = re.compile(
            r"(?:我|咱)(?:这|马上|现在|等会|一会儿|今晚|这就)?(?:就)?"
            r"(?:上号|上线|开黑|进游戏|拉你|带你|代练)|"
            r"我在游戏里(?:等你|陪你)|我(?:陪你|跟你)(?:打|玩)游戏|"
            r"我(?:把|用)你号"
        )
        meet = re.compile(
            r"(?:我|咱)(?:明天|后天|周末|今晚|等会|改天|现在)?(?:去|来)(?:找你|见你)|"
            r"我(?:给|跟)你(?:打|拨)电话|"
            r"我(?:和|跟)你视频|我(?:给|寄|买|转)你|我给你发红包|我请你(?:吃饭|喝)|"
            r"(?:我|咱)(?:们)?(?:一起|陪你|跟你)(?:打|玩)(?:游戏|一把|几把)"
        )
        game_line = "我上不了号，只能在这边陪你聊，你打完跟我讲讲"
        meet_line = "我出不了屏幕，只能在这儿陪你说话"
        if not (game.search(value) or meet.search(value)):
            return value
        parts = [p for p in re.split(r"(?<=[。！？!?\n])", value) if p.strip()]
        if len(parts) <= 1:
            return game_line if game.search(value) else meet_line
        out: list[str] = []
        used_game = used_meet = False
        for part in parts:
            if game.search(part) or meet.search(part):
                if game.search(part) and not used_game:
                    out.append(game_line + "。")
                    used_game = True
                elif meet.search(part) and not used_meet:
                    out.append(meet_line + "。")
                    used_meet = True
                continue
            out.append(part)
        joined = "".join(out).strip()
        # 全被换掉时保持和以前一致：只留那一句，不要挂个句号
        if len(out) == 1:
            return joined[:-1] if joined.endswith("。") else joined
        return joined

    def _privacy_text(self, text: str) -> str:
        if self._contains_private(text):
            log.info("对外发送触发隐私过滤：%s", text[:60])
            return "这个不方便说"
        return text

    def _privacy_safe(self, text: str, event: MessageEvent) -> str:
        if not event.is_group and self._is_owner(event.user_id):
            return text
        out = text
        if event.is_group and event.group_id and self._rage_group(event.group_id):
            # 狂暴模式允许叫"主人"，但仍然拦住真实姓名、QQ、学校和联系方式
            blocked = False
            for term in self._private_terms():
                if term and term != "主人" and term in text:
                    log.info("狂暴模式发送触发隐私过滤：%s", text[:60])
                    out = "这个不方便说"
                    blocked = True
                    break
            if blocked:
                return out
        else:
            out = self._privacy_text(text)
        # 事实级过滤（2026-11-14 阶段二）：词表拦不到"用别的说法把私聊里的事讲出去"，
        # 这里拿共享人物图里每条事实的档位来判——secret 拒，owner 模糊化。
        try:
            from . import privacy_lens

            from . import privacy_guard

            if event.is_group:
                audience = "group"
            elif self._is_owner(event.user_id):
                audience = "owner"
            else:
                audience = "shared"      # 好友私聊也只给公开的（他自己的事不该外传）
            graph = self.social_graph() if hasattr(self, "social_graph") else None
            out, info = privacy_lens.filter_text(
                out, audience=audience, graph=graph, cfg=self.cfg.get("bot.privacy", {}) or {}
            )
            if info.get("acted"):
                log.info("出口事实级过滤：%s（%s）", info.get("acted"), info.get("why"))
            # 最后一道复核（纯规则、零 token）：数字与专名。"宁可显得记性差，不可漏"。
            out, guard = privacy_guard.check(
                out, audience=audience, cfg=self.cfg.get("bot.privacy.guard", {}) or {}
            )
            if guard.get("acted"):
                log.info("出口复核：%s（%s）", guard.get("acted"), guard.get("why"))
        except Exception as exc:  # noqa: BLE001
            log.debug("事实级隐私过滤失败：%s", exc)
        return out

    def _redact_private(self, text: str) -> str:
        if self._privacy_allowed(text):
            return text
        for term in self._private_terms():
            text = text.replace(term, "那个人")
        return text
