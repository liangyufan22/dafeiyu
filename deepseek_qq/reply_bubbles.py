"""第 5 批（2026-11-15）：从 brain_reply 里搬出来的分气泡与人味细节。

只搬家、不改行为——一句话怎么拆成几条、颜文字准不准贴、句子里混进来的日程细节要不要抹掉。
全部是纯函数式判断（除 _split_bubbles 要读配置），没有网络、没有模型调用。
"""

from __future__ import annotations

import random
import re
from datetime import datetime
from typing import Any

from .brain_util import split_bubbles
from .onebot import MessageEvent
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
from . import style_flags  # 说话形态 v2 灰度（2026-11-18）
from . import adaptive


class BrainBubblesMixin:
    """分气泡与人味细节。"""

    def _outlet_polish_chunks(self, chunks: list[str], event: MessageEvent) -> list[str]:
        """出口整形（2026-11-16）：剥重复称呼、收敛标点、颜文字配额、精确去重。

        实测 13,785 条聊天记录：99 条连续以「爸爸，」开头（5.6%）、
        23.7% 带颜文字（真人 0.4%）、81.3% 含逗号（真人 11.8%）、
        同一句「我这个写得有点问题，在修」原样发过 15 次。

        这些必须下沉到出口：写在提示词里模型不会数数（SillyTavern 官方文档也这么说：
        模型更容易遵循"该做什么"而不是"不该做什么"）。规则本身在 outlet_polish。
        """
        items = [str(c) for c in (chunks or []) if str(c or "").strip()]
        if not items:
            return chunks
        try:
            from . import outlet_polish as op
        except Exception as exc:  # noqa: BLE001
            _se.handle("reply_bubbles._outlet_polish_chunks::import", exc, level="log")
            return chunks
        is_group = bool(getattr(event, "is_group", False))
        try:
            user_id = int(getattr(event, "user_id", 0) or 0)
            owner = int(getattr(self, "owner_qq", 0) or 0)
        except (TypeError, ValueError):
            user_id, owner = 0, 0
        is_owner = bool(owner) and user_id == owner
        guard = op.shared_guard()
        prev = ""
        out: list[str] = []
        for i, chunk in enumerate(items):
            # 第一条永远发（宁可重复也不能哑巴），后续才查重
            g = guard if i > 0 else None
            polished = op.polish(
                chunk, prev_prefix=prev, is_owner=is_owner,
                is_group=is_group, guard=g,
            )
            if not polished:
                continue
            if g is None:
                guard.note(polished)
            out.append(polished)
            # 比对基准用**原始**开头：整形后可能已移位（"我困了，爸爸"），
            # 拿它去比下一条会把"爸爸，"漏掉。
            prev = str(chunk).strip()[:3]
        return out or [items[0]]

    def _split_bubbles(self, text: str, event: MessageEvent) -> list[str]:
        if not event.is_group and self._comfort_context(event.user_id):
            settings = self.cfg.get("bot.comfort", {}) or {}
            limit = max(1, int(settings.get("max_bubbles", 4)))
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            if len(lines) > 1:
                return lines[:limit]
            parts = [part.strip() for part in re.split(r"(?<=[。！？!?~～])", text) if part.strip()]
            if len(parts) < 2 and len(text) > 70:
                parts = [part.strip() for part in re.split(r"(?<=[，,；;])", text) if part.strip()]
            if len(parts) < 2:
                return [text]
            return parts[:limit]
        settings = self.cfg.get("bot.bubbles", {}) or {}
        if not settings.get("enabled", True):
            return [text]
        if event.is_group and event.group_id and self._rage_group(event.group_id):
            parts = [part.strip() for part in re.split(r"(?<=[。！？!?])", text) if part.strip()]
            if len(parts) < 2 and len(text) > 20:
                parts = [part.strip() for part in re.split(r"(?<=[，,；;])", text) if part.strip()]
            if len(parts) < 2:
                return [text]
            limit = max(2, int((self.cfg.get("bot.rage", {}) or {}).get("max_messages", 4)))
            if len(parts) > limit:
                parts = parts[: limit - 1] + ["".join(parts[limit - 1:])]
            return parts
        if str(self.store.state.get("reply_mode") or "").lower() in ("expert", "old", "long"):
            return [text]
        profile = style_flags.bubble_profile(
            event.user_id, event.group_id or 0,
            legacy_min=int(settings.get("min_chars", 18)),
            legacy_target=int(settings.get("max_bubble_chars", 26)),
        )
        if len(text) < profile["min_chars"]:
            return [text]
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if len(lines) > 1:
            limit = max(1, int(settings.get("group_max", 1))) if event.is_group else max(2, int(settings.get("max_chunks", 4)))
            return lines[:limit] if limit > 1 else [text]
        if event.is_group:
            limit = max(1, int(settings.get("group_max", 1)))  # 群里默认只说一句，别刷屏
        else:
            limit = max(2, int(settings.get("max_chunks", 4)))
        if limit <= 1:
            return [text]
        parts = split_bubbles(
            text,
            max_parts=limit,
            target_chars=profile["target_chars"],
        )
        return parts or [text]

    def _humanize_line(self, reply: str, event: MessageEvent, att: dict[str, Any]) -> str:
        """低概率加一点犹豫/起手，不伪造错字，也不每句都加。"""
        if not reply or len(reply) < 6 or self._insult_score(event.text):
            return reply
        if reply.startswith(("嗯", "啊", "行", "等下", "不是", "靠", "哦")):
            return reply
        if random.random() > adaptive.humanize_line_probability():
            return reply
        human = att.get("human") or {}
        energy = float(human.get("energy", 0.6))
        stress = float(human.get("stress", 0.2))
        if stress >= 0.65:
            return "啊？" + reply
        if energy <= 0.32:
            return "嗯……" + reply
        return "嗯，" + reply

    def _attitude_chunks(self, event: MessageEvent, text: str, settings: dict[str, Any]) -> list[str]:
        # 群聊只发一条：以前这里会按私聊的 max_parts 拆成 3~4 条，
        # 配置里的 bubbles.group_max=1 只在后面的 `_send` 生效，
        # 于是同一条回复被预拆成 2~7 条，群里刷屏。
        if event.is_group:
            return [text]
        att = self.attitudes.effective(event.user_id, self.persona, self.store.state)
        warmth = float(att.get("warmth", 0.55))
        patience = float(att.get("patience", 0.55))
        sharpness = float(att.get("sharpness", 0.5))
        anger = float(att.get("anger", 0))
        human = att.get("human") or {}
        if float(human.get("energy", 0.6)) <= 0.25 or float(human.get("social_battery", 0.7)) <= 0.2:
            return [text]
        if anger >= 50 or patience <= 0.3 or sharpness >= 0.8:
            return [text]
        chance = adaptive.multi_bubble_probability(warmth, patience, anger, float(human.get("energy", 0.6)))
        if random.random() > max(0.0, min(1.0, chance)):
            return [text]
        max_parts = adaptive.bubble_max_parts(warmth, patience)
        profile = style_flags.bubble_profile(
            event.user_id, event.group_id or 0,
            legacy_target=int(settings.get("max_bubble_chars", 26)),
        )
        chunks = split_bubbles(
            text,
            max_parts=max_parts,
            target_chars=profile["target_chars"],
        )
        if len(chunks) > max_parts:
            chunks = chunks[: max_parts - 1] + ["".join(chunks[max_parts - 1 :])]
        return chunks or [text]

    def _maybe_kaomoji(self, text: str, *, is_group: bool = False) -> str:
        """偶尔挂个颜文字。不是每条都挂：刚挂过、句子是技术话、或者已经带了表情，都不挂。"""
        settings = self.cfg.get("bot.humanize", {}) or {}
        chance = float(settings.get("kaomoji_chance", 0.2))
        if is_group:
            # 群里少挂（2026-11-14 C-3：实测她 0.60 个/条，群里活人 0.04 个/条）
            chance *= float(settings.get("kaomoji_group_factor", 0.5))
        if random.random() > chance:
            return text
        kaomoji = ((self.persona.get("speech") or {}).get("kaomoji") or [])
        body = (text or "").strip()
        if not kaomoji or not body:
            return text
        if re.search(r"[)）]\s*$", body):
            return text
        if re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]", body):
            return text
        if len(body) > 80 or any(word in body for word in self._TECH_WORDS):
            return text
        now = datetime.now()
        log = []
        try:
            log = self.store.state.get("kaomoji_log") or []
            if not isinstance(log, list):
                log = []
        except Exception:  # noqa: BLE001
            log = []
        recent = [row for row in log[-3:] if isinstance(row, dict) and row.get("at")]
        if recent:
            try:
                last = datetime.fromisoformat(str(recent[-1]["at"]))
                if (now - last).total_seconds() < adaptive.kaomoji_cooldown_seconds():
                    return text   # 冷却时间由关系和状态现算，不是固定十分钟
            except Exception as exc:  # noqa: BLE001
                _se.handle("reply_bubbles.py::BrainBubblesMixin._maybe_kaomoji::1", exc, level="silent")
        used = {str(row.get("kao") or "") for row in recent}
        pool = [k for k in kaomoji if k not in used] or kaomoji
        pick = random.choice(pool)
        try:
            log.append({"at": now.isoformat(timespec="seconds"), "kao": pick})
            self.store.state["kaomoji_log"] = log[-10:]
        except Exception as exc:  # noqa: BLE001
            _se.handle("reply_bubbles.py::BrainBubblesMixin._maybe_kaomoji::2", exc, level="silent")
        return f"{body} {pick}"

    def _strip_unsolicited_daily_detail(self, text: str, query: str) -> str:
        """没问在干嘛/在哪时，删掉硬塞的“刚上早八/刚到教室”类生活播报。"""
        if not text:
            return text
        asked = re.search(r"在干嘛|干什么|在哪|上课|下课|教室|早八|几点|忙吗|到哪|做什么|在忙", query or "")
        if asked:
            return text
        parts = [part for part in re.split(r"(?<=[。！？!?])", text) if part.strip()]
        kept = []
        for part in parts:
            clauses = [c for c in re.split(r"(?<=[，,；;])", part) if c.strip()]
            clean = [
                c for c in clauses
                if not re.search(r"早八|刚到教室|刚到学校|刚上完课|刚下课|刚上完早八|在教室|在上课", c)
            ]
            if clean:
                kept.append("".join(clean).strip())
        result = "".join(kept).strip()
        return result or "嗯，我在。"
