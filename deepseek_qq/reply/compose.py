"""回复流水：compose 这一块（从 brain_reply.py 整块搬出，方法体未改）。"""
from __future__ import annotations

from .. import safe_errors

import logging

from ..brain_reply import (  # noqa: F401 —— 模块级常量/工具还在原文件
    MessageEvent,
    _same_gist,
    clean_reply,
    log,
    random,
)


class ReplyCompose:
    """compose。"""

    def _one_liner(self, guide: str, fallback: str, max_chars: int = 60) -> str:
        """让 LLM 生成一句大肥鱼口吻的短回复，失败时回退到 fallback。"""
        system = (
            "你是大肥鱼，一只蓝色鲸鱼娘，住在阿明的电脑里。阿明是你爸。"
            "用她的口语：短句、不完整句、句尾不加句号、偶尔颜文字，不要书面腔。"
            "不要提你是 AI，不要解释。只输出回复本身，不要引号。"
        )
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": guide}],
                purpose="casual_reply",
                temperature=1.1,
                max_tokens=max_chars + 20,
            )
            text = clean_reply(raw, self.persona.get("name", ""), max_chars=max_chars).strip()
            if text and not self._contains_private(text):
                return text
        except Exception as exc:  # noqa: BLE001
            log.warning("短回复生成失败：%s", exc)
        return fallback

    def _rephrase(self, raw: str, why: str, event: MessageEvent) -> str:
        """出口把话删空了 / 群里撞了复读 —— 请模型换一句，别直接不说。

        以前这里没有：`eq_guard` 删空、`variety` 撞车都是静默丢弃，
        主人那边看到的就是"她不理我"。这条只改"怎么说"，不改"说什么"。
        """
        conf = self.cfg.get("bot.speech_out", {}) or {}
        if not conf.get("rewrite", True):
            return ""
        try:
            health = getattr(self.llm, "health", None)
            if callable(health) and health().get("breaker_open"):
                return ""
        except Exception as _e52:  # noqa: BLE001
            safe_errors.handle("reply/compose._rephrase", _e52)
            pass
        last = str(getattr(event, "text", "") or "")[:120]
        messages = [
            {"role": "system", "content": (
                "你叫大肥鱼，住在阿明的电脑里。把下面这句话换一种说法：意思不变，"
                "一到两句，像平时发微信那样，不要解释为什么改，不要用问句收尾，"
                "不要重复原句的措辞。")},
            {"role": "user", "content": (
                f"他对我说：{last}\n我本来想说：{raw}\n（{why}）换个说法：")},
        ]
        try:
            out = self.llm.chat(
                messages, purpose="rephrase", temperature=1.0, max_tokens=160,
            )
        except Exception as exc:  # noqa: BLE001
            log.info("换一句没成功，这句就不发了：%s", exc)
            return ""
        return str(out or "").strip()

    def _stall_line(self) -> str:
        """挑一句不跟最近两次重复的兜底话。"""
        rows = self.store.state.get("stall_lines")
        if not isinstance(rows, list):
            rows = []
        recent = [str(x) for x in rows[-2:]]
        pool = [x for x in self._STALL_LINES if x not in recent] or list(self._STALL_LINES)
        line = random.choice(pool)
        rows.append(line)
        self.store.state["stall_lines"] = rows[-6:]
        return line

    def _compose_for_owner(self, uid, kind: str = "notice", *,
                           base_text: str = "", avoid: str = "") -> str:
        """给**某一个**主人单独写一句主动消息。

        2026-11-14：以前两个主人收到的是同一句（"爸爸你吃没吃饭"抄送两份，谁看都别扭）。
        现在按人写：称呼取自 `owner_lens`，素材是**这个人自己的**记忆 + 最近三句对话，
        由头也分人——主号是"分享 + 黏人"，姐姐是"报平安 + 好奇她在干嘛"。
        """
        face = self._owner_face(uid)
        call = str(face.get("call") or "")
        name = str(face.get("name") or "")
        primary = bool(face.get("primary", True))
        style = (
            "你现在想找爸爸说句话：撒个娇、说说你刚在忙什么，一两句，像发微信。"
            if primary else
            f"你现在想找{call or name}说句话：她是你的第二个主人，权限和主号一样，"
            "别喊爸爸、别把她当群友，也别把她当阿明。这次有具体的事就写具体的事；没有就短一句。"
            "别每条都问她‘在干嘛’，别每条都撒娇或加‘蹭蹭’，也别背同一套开场。"
            "一两句，像发微信。"
        )
        memory = self._owner_memory_hint(uid)
        recent = self._owner_recent(uid)
        # 旧模板不能喂回模型，不管主号还是第二主人；否则提示词写得再干净，
        # 模型也会照着历史里的「姐姐～忙啥蹭蹭」复读。
        try:
            from .. import voice_profile as _vp_recent
            recent = "\n".join(
                line for line in recent.splitlines()
                if not _vp_recent.needs_proactive_rewrite(line)
            )
        except Exception as _e_recent:  # noqa: BLE001
            safe_errors.handle("reply/compose._owner_recent_filter", _e_recent)
        seed = str(base_text or "").strip()
        try:
            from .. import voice_profile as _vp_seed
            seed = _vp_seed.strip_proactive_template(seed)
        except Exception as _e_seed:  # noqa: BLE001
            safe_errors.handle("reply/compose._owner_seed", _e_seed)
        avoid = str(avoid or "").strip()
        if not avoid:
            # 没传上一句时，从真实历史里取最后一条她的发言当“别重复”的锚。
            try:
                rows = self.store.history(uid, limit=6) or []
                for row in reversed(rows):
                    if str((row or {}).get("role") or "") == "assistant":
                        avoid = str(row.get("text") or "").strip()
                        if avoid:
                            break
            except Exception as _e_last:  # noqa: BLE001
                safe_errors.handle("reply/compose._owner_last_line", _e_last)
        if avoid and any(x in avoid for x in ("蹭蹭", "你最近", "在忙啥")):
            # 别把旧模板当“上一句”塞回提示词，否则模型会照着它复读。
            avoid = ""
        parts = [style]
        if seed:
            parts.append(f"这次由头：{seed[:160]}")
        if recent:
            parts.append(f"你们最近说过的：\n{recent}")
        if memory:
            parts.append(f"你记得的关于{'他' if primary else '她'}的事：\n{memory[:700]}")
        if avoid:
            parts.append(f"上一次你已经说过「{avoid[:120]}」，换一句不一样的，别重复。")
        parts.append("只回这一句话本身，不要解释、不要加引号。")
        prompt = "\n\n".join(parts)
        try:
            out = self.llm.chat(
                [{"role": "system", "content": "你叫大肥鱼，是住在阿明电脑里的一条蓝鲸。"
                                               "你说话很短、口语、像发微信，偶尔撒个娇。"},
                 {"role": "user", "content": prompt}],
                purpose="proactive_owner", temperature=0.9, max_tokens=120,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("给 %s 写主动消息失败：%s", uid, exc)
            return ""
        text = " ".join(str(out or "").split()).strip().strip('"“”')
        if not text:
            return ""
        if avoid and _same_gist(text, avoid, ignore=seed):
            try:
                out = self.llm.chat(
                    [{"role": "user", "content": prompt + "\n\n刚才那句跟上一轮太像了，换一个由头重写一句。"}],
                    purpose="proactive_owner", temperature=1.0, max_tokens=120,
                )
                text = " ".join(str(out or "").split()).strip().strip('"“”') or text
            except Exception as _e137:  # noqa: BLE001
                safe_errors.handle("reply/compose._compose_for_owner", _e137)
                pass
        return text
