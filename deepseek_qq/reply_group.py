"""第 5 批（2026-11-15）：从 brain_reply 里搬出来的群聊判断。

只搬家、不改行为——要不要接这句、为什么接、以及给模型看的判定格式。
全部是纯函数式判断（除 _split_bubbles 要读配置），没有网络、没有模型调用。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime
from typing import Any

from .brain_util import split_bubbles
from .onebot import MessageEvent
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

class BrainGroupReplyMixin:
    """群聊判断。"""

    def _eq_read(self, event: MessageEvent) -> dict[str, Any]:
        """把这一轮的判定翻成出口闸认的格式。

        P1 的 social_read 上线后以它为准：need / closed / allow_question 都是那句
        读空气现算出来的，不再靠出口闸自己猜。
        """
        raw = dict(getattr(self, "_turn_read", None) or {})
        plan = getattr(self, "_turn_plan", None) or {}
        text = str(getattr(event, "text", "") or "")
        need = str(raw.get("need") or "")
        if not need:
            emotion = str(raw.get("emotion") or raw.get("emo") or "")
            heavy = emotion in ("sadness", "anger", "fear", "fatigue")
            try:
                from . import eq_guard

                closed = eq_guard.closed_requested(text)
            except Exception:  # noqa: BLE001
                closed = False
            if heavy or closed:
                need = "被听见"
            elif bool(raw.get("question")) or "？" in text or "?" in text:
                need = "要答案"
            else:
                need = "闲聊"
        closed = bool(raw.get("closed"))
        if not closed:
            try:
                from . import eq_guard

                closed = eq_guard.closed_requested(text)
            except Exception:  # noqa: BLE001
                closed = False
        return {
            "need": need,
            "emo": str(raw.get("emotion") or raw.get("emo") or "中性"),
            "intensity": int(raw.get("intensity") or 2),
            "closed": closed,
            "speech_act": str(raw.get("speech_act") or raw.get("intent") or ""),
            "memory_top_score": raw.get("memory_top_score"),
            "allow_question": plan.get("allow_question"),
        }

    GROUP_JUDGE_TTL = 90
    GROUP_JUDGE_CACHE_MAX = 40

    def _group_rule_verdict(self, event: MessageEvent, refs: dict[str, Any], *,
                            is_owner: bool, now: datetime) -> dict[str, Any] | None:
        """能用规则一眼判出来的，就别花一次模型（P3，2026-11-12）。

        三种情况是明摆着的：
          ① 被点名 / 引用回复她 —— 必须答；
          ② 有人让她别插话 —— 不答（主人除外，他开玩笑也常这样）；
          ③ 这句明显在回别人（@ 了别人、点了别人的名字）—— 不抢答。
        其余（没人点名、也没指向谁的一群人闲聊）才需要模型去理解语气。
        规则判出来的结论会进 `turn_trace` 的 `group_rule`，面板上能看出省了多少次。
        """
        text = str(getattr(event, "text", "") or "")[:40]
        if refs.get("stop_talking") and not is_owner:
            self._note_group_rule("让她别插话")
            return {
                "speak": False, "used_model": False, "rule": True,
                "why": "有人让她别插话", "tone": "被制止", "text": text,
            }
        # 被 @ / 被引用回复，只代表“可以让她听见”，接不接交给她的判断。
        # 别人 @ 她、主人 @ 后接着说话，都不在这里替她做决定；只有
        # 明确在回别人、且这一轮完全没点到她时，才由规则先拦下。
        if refs.get("addressed") == "someone" and not event.mentioned:
            name = str(refs.get("target_name") or "别人")
            self._note_group_rule("在回别人")
            return {
                "speak": False, "used_model": False, "rule": True,
                "why": f"这句是在回{name}", "tone": "normal",
                "addressed": "someone", "text": text,
            }
        return None

    def _note_group_rule(self, why: str) -> None:
        """记一句"这次规则层判掉了"，面板/日志能看出省了几次模型。"""
        try:
            book = self.store.state.get("group_rule_stats")
            if not isinstance(book, dict):
                book = {}
            day = f"{datetime.now():%Y-%m-%d}"
            if book.get("day") != day:
                book = {"day": day, "count": 0, "why": {}}
            book["count"] = int(book.get("count") or 0) + 1
            reasons = book.get("why") if isinstance(book.get("why"), dict) else {}
            reasons[why] = int(reasons.get(why) or 0) + 1
            book["why"] = reasons
            self.store.state["group_rule_stats"] = book
        except Exception as exc:  # noqa: BLE001
            _se.handle("reply_group.py::BrainGroupReplyMixin._note_group_rule::1", exc, level="silent")

    def _group_verdict(self, event: MessageEvent, history: list[dict[str, Any]],
                       now: datetime) -> dict[str, Any]:
        """问一次"这轮该不该接"的判断模型；同一句话 90 秒内复用上次结论。

        为什么加缓存：她一个小群里，同一句"哈哈""？"常被连着刷好几条，
        每条都打一次模型（平均 390 token）纯属浪费，而且结论必然一样。
        """
        from . import group_judge

        key = "%s|%s|%s|%s" % (
            int(event.group_id or 0),
            int(getattr(event, "user_id", 0) or 0),
            "1" if event.mentioned else "0",
            str(event.text or "")[:60],
        )
        cache = self.store.state.get("group_judge_cache")
        if not isinstance(cache, list):
            cache = []
        stamp = now.timestamp()
        fresh: list[dict[str, Any]] = []
        hit = None
        for row in cache:
            if not isinstance(row, dict):
                continue
            try:
                age = stamp - float(row.get("ts") or 0)
            except (TypeError, ValueError):
                continue
            if age <= self.GROUP_JUDGE_TTL:
                fresh.append(row)
                if row.get("key") == key:
                    hit = row
        if hit is not None:
            log.info("群判断走缓存（%s 秒内问过）：%s", self.GROUP_JUDGE_TTL, str(event.text)[:30])
            return dict(hit.get("verdict") or {})

        verdict = group_judge.judge(
            self.brain_llm or self.llm,
            event.text,
            history,
            self_name=self.persona.get("name") or "大肥鱼",
            is_mentioned=bool(event.mentioned),
            user_id=int(getattr(event, "user_id", 0) or 0),
        )
        self.store.state["last_group_judge"] = {
            "at": now.isoformat(timespec="seconds"),
            "text": str(event.text)[:60],
            "verdict": verdict,
        }
        fresh.append({"key": key, "ts": stamp, "verdict": dict(verdict or {})})
        self.store.state["group_judge_cache"] = fresh[-self.GROUP_JUDGE_CACHE_MAX:]
        return dict(verdict or {})
