# -*- coding: utf-8 -*-
"""记忆中枢接线：读写视图、路由、整合归档

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

from . import safe_errors

import logging
import re
from datetime import datetime, timedelta
from typing import Any

from .bili_voice import make_pond_line, pick_from_report
from . import comfort
from .llm import LLMError, parse_json
from .memory_bank import MemoryBank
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


class BrainMemoryMixin:
    def _social_context(self, query: str, in_group: int | None = None) -> str:
        """群聊 + 好友 + 群友 + 他的非隐私记忆，合成一块，让彼此能关联起来。

        作用域隔离不破（群里不该看到私人记忆），但**她跟你聊的时候应该知道**
        外面发生过什么、谁是谁。这块就是那个"汇总视图"。
        """
        conf = self.cfg.get("bot.memory.social_context", {}) or {}
        if not bool(conf.get("enabled", True)):
            return ""
        budget = int(conf.get("budget_chars", 1300))
        max_people = int(conf.get("max_people", 6))
        max_group_lines = int(conf.get("max_group_lines", 4))
        q = str(query or "")
        blocks: list[str] = []
        used = 0

        def room() -> int:
            return budget - used

        def push(title: str, rows: list[str], cap: int) -> None:
            nonlocal used
            rows = [r for r in rows if r][:cap]
            if not rows or room() < 80:
                return
            block = f"{title}\n" + "\n".join(rows)
            if len(block) > room():
                block = block[: room()].rstrip()
            blocks.append(block)
            used += len(block)

        def safe(text: str) -> str:
            """群里说话才打码；私聊里保留原话。打完还含敏感词就丢掉。"""
            body = str(text or "").strip()
            if not body:
                return ""
            if in_group:
                try:
                    body = str(self._redact_private(body)).strip()
                except Exception as _e74:  # noqa: BLE001
                    safe_errors.handle("brain_memory.safe", _e74, level="log")
                    return ""
                if self._contains_private(body):
                    return ""
            return body

        # ① 最近群聊
        # 2026-11-06：群聊摘要不再只躺在主人记忆里——它现在同时写进群作用域和
        # 公共记忆（`data/memory_shared`）。所以这里两边都读：老数据留在主人库的
        # `kind=group_chat` 经历里，新的在公共库里（写成 fact，topic 带「群聊」）。
        try:
            banks = []
            bank = getattr(self.store, "bank", None)
            if bank is not None:
                banks.append(bank)
            hub = getattr(self, "memory_hub", None)
            if hub is not None:
                try:
                    shared_bank = hub.shared_scope().bank
                    if shared_bank is not None and shared_bank is not bank:
                        banks.append(shared_bank)
                except Exception as _e95:  # noqa: BLE001
                    safe_errors.handle("brain_memory._social_context", _e95, level="log")
                    pass
            chats: list[tuple[str, str]] = []
            seen_text: set[str] = set()
            for one in banks:
                for ep in getattr(one, "episodes", []):
                    if str(ep.get("kind") or "") != "group_chat":
                        continue
                    text = safe(str(ep.get("summary") or ""))
                    if text and text not in seen_text:
                        seen_text.add(text)
                        chats.append((str(ep.get("ts") or ""), text))
                for fact in getattr(one, "facts", []):
                    topics = fact.get("topics") or []
                    if not any("群聊" in str(t) for t in topics):
                        continue
                    text = safe(str(fact.get("text") or ""))
                    if text and text not in seen_text:
                        seen_text.add(text)
                        chats.append((str(fact.get("ts") or ""), text))
            if chats:
                toks = set(self._keywords(q, limit=14))

                def _score(text: str) -> tuple[int, int]:
                    # 只比聊的内容，别比前缀「群 X 里刚才在聊」——不然任何问句都命中。
                    # 返回（撞上的问句词数、这条群聊自己的词数），比例要用后者。
                    body = str(text).split(chr(65306), 1)[-1]
                    body_toks = set(self._keywords(body, limit=14))
                    hit = sum(1 for t in toks if t and t in body)
                    return hit, len(body_toks)

                scored = [(*_score(text), ts, text) for ts, text in chats]
                scored.sort(key=lambda r: (-r[0], r[2]))
                # 命中 1~2 个词不算相关：`_keywords` 切出来的是**重叠二元组**，
                # 一句无关的话（"我刚才跑完一千米腿酸"）跟任何群聊正文都能撞上两三个词
                # （"我刚"/"刚才"），以前用 >0 当门，结果无关问句也塞满 3 行
                # （tests/test_social_context.py「无关问句群聊只给最少量」抓住的）。
                # 现在两头都要够：撞上的词 ≥ 问句词的 1/4（至少 2 个），
                # 且 ≥ 这条群聊自己词的 1/5（至少 2 个）——群聊正文越长，
                # 靠"我刚/刚才"这种泛词蒙进来的机会越小。
                need = max(2, int(round(len(toks) * 0.25)))
                picked = [
                    (ts, text)
                    for hit, blen, ts, text in scored
                    if hit >= need and hit >= max(2, int(round(blen * 0.2)))
                ]
                # 一条都不相关时给最新的一条当背景（chats 已按时间倒序）
                chosen = picked[:max_group_lines] or chats[:1]
                # 近况是最不"关联"的一块，压紧一点：每行 100 字、最多 3 行，
                # 把预算留给"他的旧事"和"认识的人"（那两块才是"把几个世界连起来"的核心）
                rows = [f"- {text[:100]}" for _, text in chosen[:3]]
                push("【群里的近况】", rows, 3)
        except Exception as _e147:  # noqa: BLE001
            safe_errors.handle("brain_memory._social_context", _e147, level="log")
            pass

        # ② 当前群里在聊什么（如果她正在这个群）
        if in_group:
            try:
                hub = getattr(self, "memory_hub", None)
                if hub is not None:
                    ctx = hub.build_context(hub.group_scope(int(in_group)), q,
                                            now=datetime.now(), budget=380)
                    ctx = safe(ctx)
                    if ctx:
                        push("【这个群里的事】", [ctx[:360]], 1)
            except Exception as _e160:  # noqa: BLE001
                safe_errors.handle("brain_memory._social_context", _e160, level="log")
                pass

        # ④ 他的"不那么私密"的记忆：直接用 bank.search（IDF 打分比我自己切词准）
        # 注意放在 ③（人物清单）之前：人物清单会吃很多预算，把他的旧事挤到没地方放，
        # 而"跟他有关的事"恰恰是"把几个世界关联起来"的核心，不能饿着。
        try:
            bank = getattr(self.store, "bank", None)
            if bank is not None and q:
                rows = []
                for hit in bank.search(q, datetime.now(), limit=12):
                    if str(hit.get("kind") or "") not in ("fact", "episode"):
                        continue
                    # 群聊摘要已经由 ①【群里的近况】报过一遍，别再当"他的旧事"重复塞，
                    # 否则同一段群聊会同时出现在两块里（tests/test_social_context 抓住的）。
                    tops = [str(t) for t in (hit.get("topics") or [])]
                    raw = str(hit.get("text") or "")
                    if any(t.startswith("群聊") for t in tops) or (
                        raw.startswith("群 ") and "里刚才在聊" in raw[:40]
                    ):
                        continue
                    text = safe(str(hit.get("text") or ""))
                    if not text:
                        continue
                    rows.append(f"- {text[:110]}")
                    if len(rows) >= 5:
                        break
                push("【跟他有关的旧事】", rows, 5)
        except Exception as exc:  # noqa: BLE001
            log.debug("旧事召回失败：%s", exc)

        # ③ 好友 / 群友：谁是谁
        # 只有"这句话在聊人"或"她正在这个群里"时才给 —— 否则每轮塞同一批人是噪声
        about_people = bool(in_group) or bool(
            re.search(r"谁|那个人|这个人|群里|群友|好友|朋友|认识|他|她", q)
        )
        try:
            people = dict(getattr(self.store.people, "people", {}) or {})
            scored: list[tuple[float, dict]] = []
            for key, prof in people.items():
                if not isinstance(prof, dict) or prof.get("is_owner"):
                    continue
                names = [str(n) for n in (prof.get("names") or [])][:3]
                if not names:
                    continue
                score = 0.0
                if q and any(n and n in q for n in names):
                    score += 10.0                     # 这句话点到他了
                score += min(3.0, float(prof.get("message_count") or 0) / 30.0)
                groups = prof.get("groups") or {}
                if in_group and str(in_group) in groups:
                    score += 4.0                      # 就是这个群里的
                if str(prof.get("relation") or "").strip():
                    score += 0.5
                scored.append((score, prof))
            scored.sort(key=lambda kv: -kv[0])
            rows = []
            for _, prof in scored[:max_people]:
                name = "、".join(str(n) for n in (prof.get("names") or [])[:2]) or str(prof.get("qq"))
                bits = [name]
                rel = str(prof.get("relation") or "").strip()
                if rel:
                    bits.append(f"（{rel[:12]}）")
                imp = str(prof.get("impression") or "").strip()
                if imp:
                    bits.append("：" + imp[:60])
                facts = [str(f) for f in (prof.get("facts") or [])][-2:]
                if facts:
                    bits.append("；" + "；".join(f[:40] for f in facts))
                line = safe("".join(bits))
                if line:
                    rows.append("- " + line)
            if about_people:
                push("【你认识的人】", rows, max_people)
                # ③b 把他的记忆跟这些人连起来：谁跟你之间发生过什么
                bank = getattr(self.store, "bank", None)
                if bank is not None:
                    links: list[str] = []
                    for _, prof in scored[:6]:
                        names = [str(n) for n in (prof.get("names") or [])][:2]
                        if not names:
                            continue
                        found = ""
                        for name in names:
                            if len(name) < 2:
                                continue
                            for item in getattr(bank, "facts", []):
                                text = str(item.get("text") or "")
                                if name in text:
                                    found = safe(text[:100])
                                    break
                            if found:
                                break
                        if found:
                            links.append(f"- {names[0]}：{found}")
                        if len(links) >= 3:
                            break
                    push("【谁跟他之间有过什么】", links, 3)
        except Exception as _e258:  # noqa: BLE001
            safe_errors.handle("brain_memory._social_context", _e258, level="log")
            pass

        return "\n\n".join(blocks)

    @staticmethod
    def _keywords(text: str, limit: int = 10) -> list[str]:
        """粗关键词：取长度 ≥2 的片段，够用来做相关性初筛。"""
        raw = re.sub(r"[^\w\u4e00-\u9fff]+", " ", str(text or ""))
        parts = [p for p in raw.split() if len(p) >= 2]
        out: list[str] = []
        for part in parts:
            for i in range(0, max(1, len(part) - 1)):
                piece = part[i: i + 2]
                if len(piece) == 2 and piece not in out:
                    out.append(piece)
                if len(out) >= limit:
                    return out
        return out

    def _memory_view(
        self,
        is_owner: bool,
        user_id: int = 0,
        group_id: int | None = None,
    ):
        """按场景拿记忆门面。

        - 主号（私聊或群里）：主号记忆，他对她来说是同一个人
        - **第二个主人**：同样给主人级记忆，但**各自一份**（她跟 小夏 的私人记忆互不可见）
        - 群里的其他人：群记忆走 `_group_memory_context`，这里不给私人记忆
        - 私聊的重要的人：这个人的独立档案
        """
        hub = getattr(self, "memory_hub", None)
        if hub is None:
            return None
        if is_owner:
            uid = int(user_id or 0)
            if uid and uid != int(self.owner_qq or 0):
                # 第二主人：主人级等级、独立一份
                return hub.view(hub.owner_scope(uid))
            return hub.view(hub.owner_scope())
        if group_id:
            return None
        if self._is_important_person(int(user_id or 0)):
            return hub.view(hub.person_scope(int(user_id)))
        return None

    def _pond_run_left(self, now: datetime) -> int:
        conf = self.cfg.get("bot.bili_pond", {}) or {}
        per_day = int(conf.get("run_per_day", 3))
        if per_day <= 0:
            return 10**6      # 0 = 不限
        daily = self.store.state.setdefault("daily", {})
        return max(0, per_day - int(daily.get("pond_run", 0)))

    def pond_run(self, reason: str = "", force: bool = False, wait: bool = True) -> dict[str, Any]:
        """让鱼塘立刻刷一轮（她自己想刷就刷，但受每天轮数和间隔约束）。"""
        pond = getattr(self, "bili_pond", None)
        conf = self.cfg.get("bot.bili_pond", {}) or {}
        if pond is None or not bool(conf.get("enabled", True)) or not pond.available():
            return {"ok": False, "reason": "鱼塘没接上"}
        now = datetime.now()
        if not force:
            if self._pond_run_left(now) <= 0:
                return {"ok": False, "reason": "今天刷够了（想再刷让他开口）"}
            last = parse_iso(self.store.state.get("pond_run_at"))
            gap = float(conf.get("run_min_gap_minutes", 60))
            if gap > 0 and last and (now - last).total_seconds() < gap * 60:
                left = int(gap - (now - last).total_seconds() / 60)
                return {"ok": False, "reason": f"刚刷过，还有 {left} 分钟"}
        self.store.state["pond_run_at"] = now.isoformat(timespec="seconds")
        self.store.bump("pond_run", now)
        self._save_state()
        timeout = float(conf.get("run_timeout_seconds", 900))
        if not wait:
            import threading as _th
            _th.Thread(target=lambda: self._pond_run_and_report(reason, timeout),
                       name="pond-run", daemon=True).start()
            return {"ok": True, "started": True}
        return self._pond_run_and_report(reason, timeout)

    def _pond_run_and_report(self, reason: str, timeout: float) -> dict[str, Any]:
        pond = getattr(self, "bili_pond", None)
        try:
            out = pond.run_round(reason, timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            log.warning("让鱼塘刷一轮失败：%s", exc)
            return {"ok": False, "error": str(exc)}
        if not out.get("ok"):
            log.info("这轮没刷起来：%s", out.get("error"))
            return out
        # 刷完把新东西并进她的记忆
        try:
            bank = getattr(self.store, "bank", None)
            synced = pond.sync_into_memory(bank)
            out["synced"] = synced
        except Exception as exc:  # noqa: BLE001
            log.warning("鱼塘记忆同步失败：%s", exc)
        log.info("鱼塘刷完：%s 秒，阶段=%s", out.get("elapsed"), out.get("stage"))
        if self.owner_qq:
            try:
                line = self._pond_voice_line()
                if line:
                    # 主动推送：走外发闸，发给所有主人
                    outbound = getattr(self, "outbound", None)
                    if outbound is not None:
                        outbound.send(line, kind="bili_pond")
                    else:
                        self._send_owner_plain(line)
            except Exception as exc:  # noqa: BLE001
                log.warning("鱼塘刷完报一句失败：%s", exc)
        return out

    def _pond_voice_line(self, report: str = "") -> str:
        """鱼塘刷完，用她自己的话提一嘴最想给他看的那条（别念报告）。"""
        conf = self.cfg.get("bot.bili_voice", {}) or {}
        limit = int(conf.get("pond_max_chars", 70))
        pond = getattr(self, "bili_pond", None)
        text = report
        if not text and pond is not None:
            try:
                text = pond.latest_report(6000)
            except Exception as _e381:  # noqa: BLE001
                safe_errors.handle("brain_memory._pond_voice_line", _e381, level="log")
                text = ""
        items = pick_from_report(text, limit=3)
        if not items:
            return "刚刷完一轮，没什么特别想给你看的，记了几条"
        ctx: dict[str, Any] = {}
        try:
            ctx = self._bili_voice_ctx(str(items[0].get("title") or "")[:30])
        except Exception as _e389:  # noqa: BLE001
            safe_errors.handle("brain_memory._pond_voice_line", _e389, level="log")
            ctx = {}
        out = make_pond_line(self._learn_llm(), ctx, items[0], limit=limit)
        said = str(out.get("text") or "").strip()
        if not said:
            return ""
        try:
            self.store.state["bili_voice_last"] = {
                "at": datetime.now().isoformat(timespec="seconds"),
                "kind": "pond",
                "text": said,
                "ok": bool(out.get("ok")),
                "problems": out.get("problems") or [],
            }
            self._save_state()
        except Exception as _e404:  # noqa: BLE001
            safe_errors.handle("brain_memory._pond_voice_line", _e404, level="log")
            pass
        if items[0].get("link") and bool(conf.get("with_link", True)):
            return f"{said}\n{items[0]['link']}"
        return said

    def bili_pond_tick(self, now: datetime | None = None) -> bool:
        """把 B站鱼塘的新记忆/日记灌进她的记忆，并把人格导回去给它用。"""
        pond = getattr(self, "bili_pond", None)
        conf = self.cfg.get("bot.bili_pond", {}) or {}
        if pond is None or not bool(conf.get("enabled", True)) or not pond.available():
            return False
        now = now or datetime.now()
        did = False
        last_sync = parse_iso(self.store.state.get("bili_pond_synced_at"))
        gap = float(conf.get("sync_minutes", 30))
        if not last_sync or (now - last_sync).total_seconds() >= gap * 60:
            try:
                bank = getattr(self.store, "bank", None)
                out = pond.sync_into_memory(bank)
                if out.get("knowledge") or out.get("journal"):
                    did = True
                    log.info("鱼塘记忆同步：新增知识 %s 条、日记 %s 篇（跳过 %s）",
                             out.get("knowledge"), out.get("journal"), out.get("skipped"))
                self.store.state["bili_pond_synced_at"] = now.isoformat(timespec="seconds")
                self._save_state()
            except Exception as exc:  # noqa: BLE001
                log.warning("鱼塘记忆同步失败：%s", exc)
        last_export = parse_iso(self.store.state.get("bili_pond_exported_at"))
        gap2 = float(conf.get("export_minutes", 120))
        if not last_export or (now - last_export).total_seconds() >= gap2 * 60:
            try:
                bank = getattr(self.store, "bank", None)
                out = pond.export_persona(
                    self.persona,
                    bank=bank,
                    self_model=self.self_model.snapshot() if hasattr(self.self_model, "snapshot") else {},
                )
                if out.get("ok"):
                    self.store.state["bili_pond_exported_at"] = now.isoformat(timespec="seconds")
                    self._save_state()
                    log.info("人格已导给鱼塘：%s 字节，duty.md 挂载=%s",
                             out.get("bytes"), out.get("duty_mounted", out.get("duty_injected")))
            except Exception as exc:  # noqa: BLE001
                log.warning("人格导出到鱼塘失败：%s", exc)
        return did

    def memory_hub_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """后台整理分层记忆：衰减、归档、合并重复、重建链接图（不花 token）。

        凌晨那几轮顺手做一次**夜间提炼**（`consolidate_nightly`）：把当天的经历
        按主题压成事实，旧的说法标 superseded 而不是删掉。同类整理一天只做一次，
        由 `hub.nightly_due(now)` 把闸。
        """
        hub = getattr(self, "memory_hub", None)
        if hub is None:
            return {}
        now = now or datetime.now()
        result = hub.consolidate_all(now=now)
        total = result.get("total") or {}
        if total.get("decayed") or total.get("archived") or total.get("merged"):
            log.info(
                "记忆分层整理：衰减 %s 条、归档 %s 条、合并 %s 条、链接 %s 条",
                total.get("decayed"), total.get("archived"),
                total.get("merged"), total.get("links"),
            )
        nightly: dict[str, Any] = {}
        try:
            if hasattr(hub, "nightly_due") and hub.nightly_due(now):
                nightly = hub.consolidate_nightly(now=now)
                log.info(
                    "夜间记忆提炼：新增事实 %s 条、标记被替代 %s 条、挂上经历 %s 条",
                    nightly.get("facts_added"), nightly.get("superseded"),
                    nightly.get("episodes_linked"),
                )
        except Exception as exc:  # noqa: BLE001
            log.warning("夜间记忆提炼失败：%s", exc)
        self.store.state["memory_hub"] = {
            "at": total.get("at"),
            "scopes": total.get("scopes"),
            "decayed": total.get("decayed"),
            "archived": total.get("archived"),
            "merged": total.get("merged"),
            "nightly": nightly,
        }
        if nightly:
            total["nightly"] = nightly
        return total

    def _private_memory_messages(self, qq: int, after: str) -> list[dict[str, str]]:
        rows: list[dict[str, str]] = []
        for item in self.store.history(qq, 300):
            ts = str(item.get("ts") or "")
            text = str(item.get("text") or "").strip()
            if not ts or not text or ts <= after:
                continue
            if qq != self.owner_qq and self._contains_private(text):
                continue
            rows.append(
                {
                    "ts": ts,
                    "who": "我" if item.get("role") == "assistant" else str(item.get("name") or qq),
                    "text": text,
                    "source": "私聊",
                }
            )
        return rows

    def _reflect_memory_rows(
        self,
        bank: MemoryBank,
        label: str,
        rows: list[dict[str, str]],
        now: datetime,
        allow_private: bool = False,
    ) -> bool:
        if len(rows) < 4:
            return False
        transcript = "\n".join(
            f"[{row.get('source', '')}] {row.get('who', '')}：{row.get('text', '')}"
            for row in rows[-80:]
        )
        system = (
            f"你在整理「{label}」相关的记忆。只根据下面这段对话，不要编。\n"
            "输出 JSON："
            '{"episode":"2~3 句这轮聊了什么","facts":[{"text":"可复用的具体事实","category":"偏好|事件|计划|关系|习惯|边界|其他","importance":0.6}],'
            '"profile":{"字段":"值"}}。\n'
            "只记录对以后聊天有用、能确认的信息；不要把每句话都记成事实，不要记录无意义的寒暄。"
        )
        try:
            raw = self.llm.chat(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": transcript},
                ],
                purpose="people_memory",
                json_mode=True,
                temperature=0.35,
                max_tokens=700,
            )
        except LLMError as exc:
            log.warning("独立记忆整理失败（%s）：%s", label, exc)
            return False
        data = parse_json(raw)
        episode = str(data.get("episode") or "").strip()
        if episode and not allow_private and self._contains_private(episode):
            episode = ""
        if episode:
            bank.add_episode(episode, topics=[label], importance=0.6, kind="people")
        for fact in data.get("facts") or []:
            if not isinstance(fact, dict):
                continue
            text = str(fact.get("text") or "").strip()
            if not text or (not allow_private and self._contains_private(text)):
                continue
            try:
                importance = max(0.0, min(1.0, float(fact.get("importance", 0.6))))
            except (TypeError, ValueError):
                importance = 0.6
            bank.add_fact(
                text,
                category=str(fact.get("category") or "其他"),
                importance=importance,
                source="people_memory",
            )
        profile = data.get("profile")
        if isinstance(profile, dict) and profile:
            bank.update_profile(profile)
        return bool(episode or data.get("facts"))

    def memory_router_tick(self, now: datetime | None = None) -> bool:
        """主人群聊写入主人记忆；重要的人写入各自独立记忆；大群其他人忽略。"""
        now = now or datetime.now()
        settings = self.cfg.get("bot.memory", {}) or {}
        if not settings.get("enabled", True):
            return False
        last = parse_iso(self.store.state.get("memory_router_last_at"))
        if last and (now - last) < timedelta(minutes=float(settings.get("interval_minutes", 10))):
            return False
        self.store.state["memory_router_last_at"] = now.isoformat(timespec="seconds")
        self._save_state()

        changed = False
        owner_after = str(self.store.state.get("memory_owner_group_cursor") or "")
        if not owner_after:
            owner_after = (now - timedelta(days=1)).isoformat(timespec="seconds")
        owner_rows = self._group_memory_messages(self.owner_qq or 0, owner_after)
        if owner_rows and self._reflect_memory_rows(
            self.store.bank, f"主人{self.owner_name}在群里的聊天", owner_rows, now, allow_private=True
        ):
            self.store.state["memory_owner_group_cursor"] = max(r["ts"] for r in owner_rows)
            changed = True

        cursors = self.store.state.setdefault("memory_person_cursors", {})
        for qq_text, profile in list((self.store.people.people or {}).items()):
            try:
                qq = int(qq_text)
            except (TypeError, ValueError):
                continue
            if not self._is_important_person(qq) or qq == self.owner_qq:
                continue
            after = str(cursors.get(qq_text) or "")
            if not after:
                after = (now - timedelta(days=1)).isoformat(timespec="seconds")
            rows = self._private_memory_messages(qq, after)
            rows += self._group_memory_messages(qq, after)
            rows.sort(key=lambda row: row.get("ts") or "")
            if not rows:
                continue
            label = str(profile.get("names", [qq])[-1] if profile.get("names") else qq)
            bank = self._person_bank(qq)
            if bank and self._reflect_memory_rows(bank, label, rows, now):
                cursors[qq_text] = max(row["ts"] for row in rows)
                changed = True
        if changed:
            self._save_state()
        return changed

    def _remember_comfort_material(self, event: MessageEvent) -> None:
        if not (event.is_private and self._is_owner(event.user_id)):
            return
        text = (event.text or "").strip()
        if not text or (not event.images and not comfort.is_distress(text)):
            return
        items = list(self.store.state.get("comfort_materials") or [])
        items.append(
            {
                "text": text[-1400:],
                "ts": datetime.now().isoformat(timespec="seconds"),
                "target": int((self._active_target() or {}).get("qq") or 0)
                if int((self._active_target() or {}).get("qq") or 0) != self.owner_qq
                else 0,
            }
        )
        self.store.state["comfort_materials"] = items[-8:]
        self._save_state()

    def _comfort_material(self, qq: int = 0) -> str:
        items = list(self.store.state.get("comfort_materials") or [])
        for item in reversed(items):
            ts = parse_iso(item.get("ts"))
            if not ts or (datetime.now() - ts) > timedelta(hours=6):
                continue
            target = int(item.get("target") or 0)
            if qq and target not in (0, int(qq)):
                continue
            return str(item.get("text") or "")[:1400]
        if qq:
            return self._comfort_material(0)
        return ""

    def _memory_digest(self, limit: int = 14) -> str:
        known = self.store.bank.known_texts(limit)
        return "\n".join(f"- {t}" for t in known) or "（还没有已记住的事）"

    def consolidate_if_needed(self, now: datetime | None = None) -> bool:
        """经历太多时，把最老的一批压缩成一段长期记忆，原文仍保留。"""
        if not self.owner_qq:
            return False
        now = now or datetime.now()
        threshold = max(60, int(self.cfg.get("bot.memory_consolidate_after", 240)))
        if len(self.store.bank.active_episodes()) <= threshold:
            return False
        last = parse_iso(self.store.state.get("last_consolidate_at"))
        if last and (now - last) < timedelta(days=7):
            return False
        candidates = self.store.bank.consolidation_candidates(60)
        if len(candidates) < 20:
            return False

        with self._reflect_lock:
            summaries = "\n".join(f"- {c.get('ts', '')[:10]}：{c.get('summary', '')}" for c in candidates)
            system = (
                "你在整理自己的长期记忆。把下面这些旧片段合并成一段 200~350 字的记忆，"
                "保留人名、事件、情绪和关系变化，丢掉寒暄和重复。用第一人称。\n"
                '只输出 JSON：{"summary":"……","topics":["……"]}'
            )
            try:
                raw = self.llm.chat(
                    [{"role": "system", "content": system}, {"role": "user", "content": summaries}],
                    purpose="consolidate",
                    json_mode=True,
                    temperature=0.4,
                    max_tokens=800,
                )
            except LLMError as exc:
                log.warning("长期记忆压缩失败：%s", exc)
                return False
            data = parse_json(raw)
            summary = str(data.get("summary") or "").strip()
            if not summary:
                return False
            self.store.bank.add_episode(
                summary,
                topics=data.get("topics") or [],
                importance=0.95,
                kind="consolidated",
            )
            self.store.bank.archive_episodes([c["id"] for c in candidates if c.get("id")])
            self.store.state["last_consolidate_at"] = now.isoformat(timespec="seconds")
            self._save_state()
            log.info("已把 %s 段旧经历压缩成一段长期记忆", len(candidates))
            return True

    # ---------- 共享人物图（2026-11-14 阶段一） ----------
    def social_graph(self):
        """共享人物图的单例。

        以前好友信息散在 `people.json` 和 `memory_people/<qq>` 两套柜子里，
        柜子之间没有线；这张图把"谁认识谁、谁在哪个群、关于谁的事"连起来。
        刻意做成惰性单例：没人的时候（比如只跑测试）不会去建库。
        """
        graph = getattr(self, "_social_graph_obj", None)
        if graph is not None:
            return graph
        try:
            from . import social_graph as sg

            data_dir = getattr(self.store, "dir", None)
            if data_dir is None:
                return None
            graph = sg.shared(data_dir)
        except Exception as exc:  # noqa: BLE001
            log.warning("人物图起不来：%s", exc)
            return None
        self._social_graph_obj = graph
        return graph

    # ---------- 动作总线（2026-11-14 阶段四） ----------
    def act_bus(self):
        """"她到底做过什么"的唯一账本（`data/act_bus.jsonl`）。

        以前动作散在 `state["act_log"]` / `state["self"]["actions"]` / `life_ledger.json`
        三处、字段还各不相同，且只有 brain_mind 那 11 个调用点在记。做成单例，
        `_note_act_result()` 一调就进总线，于是改代码、画画、玩游戏、学 B 站、
        看空间全部统一了。
        """
        bus = getattr(self, "_act_bus_obj", None)
        if bus is not None:
            return bus
        try:
            from . import act_bus as ab

            data_dir = getattr(self.store, "dir", None)
            if data_dir is None:
                return None
            conf = self.cfg.get("bot.act_bus", {}) or {}
            bus = ab.shared(
                data_dir,
                keep_days=int(conf.get("keep_days", 30) or 30),
                cfg=self.cfg.get("bot.act_allowance", {}) or {},
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("动作总线起不来：%s", exc)
            return None
        self._act_bus_obj = bus
        return bus

    def act_recent_block(self, *, limit: int = 4, chars: int = 600) -> str:
        """聊天里那一段【最近你自己做过的事】（她说得出自己干过啥）。"""
        conf = self.cfg.get("bot.act_bus", {}) or {}
        if not conf.get("to_prompt", True):
            return ""
        bus = self.act_bus()
        if bus is None:
            return ""
        try:
            from . import act_bus as ab

            block = ab.prompt_block(bus, limit=int(conf.get("prompt_recent", limit) or limit))
        except Exception as exc:  # noqa: BLE001
            log.debug("动作摘要拼不出来：%s", exc)
            return ""
        if not block:
            return ""
        if chars and len(block) > int(chars):
            block = block[: int(chars)].rstrip() + "…"
        return block

    def _social_conf(self) -> dict:
        conf = self.cfg.get("bot.social", {}) or {}
        return conf if isinstance(conf, dict) else {}

    def social_observe(self, event: MessageEvent, *, is_owner: bool = False) -> None:
        """每条消息都跑一次的零成本观察：建点、连边、记共现。

        这里**不许调模型**——`social_graph.observe` 全是 SQL，一次几毫秒。
        """
        conf = self._social_conf()
        if not bool(conf.get("observe", True)):
            return
        try:
            graph = self.social_graph()
            if graph is None:
                return
            graph.observe(
                event.user_id,
                getattr(event, "nickname", "") or "",
                getattr(event, "group_id", None),
                getattr(event, "text", "") or "",
                is_owner=bool(is_owner),
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("人物图观察失败：%s", exc)

    def social_lens(self) -> dict:
        """主人的称呼表。阿明拍板：群里也照喊爸爸，身份是公开的。

        2026-11-14 起改走 `owner_lens`：`bot.owner_profiles` 里每人一条，
        姐姐那条是「小夏 / 姐姐」，主号是「阿明 / 爸爸」。以前的写法只认一个称呼，
        姐姐进群也会被叫成主人本人。
        """
        try:
            from . import owner_lens as _owner_lens
            view = _owner_lens.view(self.cfg)
            if view.get("owners"):
                return view
        except Exception as _e821:  # noqa: BLE001
            safe_errors.handle("brain_memory.social_lens", _e821, level="log")
            pass
        conf = self._social_conf()
        return {
            "name": str(self.cfg.get("bot.owner_name") or "阿明"),
            "call": str(conf.get("call_owner") or "爸爸"),
            "owners": list(self.cfg.get("bot.owners") or []),
        }

    def social_block(self, query: str, *, group_id=None, speaker_uid=None,
                     audience: str = "group") -> str:
        """群聊里"她现在看见的人"那几块。取不到就返回空串，绝不干扰主流程。"""
        conf = self._social_conf()
        if not bool(conf.get("enabled", True)):
            return ""
        try:
            from . import social_context as sc

            graph = self.social_graph()
            if graph is None:
                return ""
            out = sc.build(
                graph,
                datetime.now(),
                query=str(query or ""),
                speaker_uid=speaker_uid,
                group_id=group_id,
                audience=audience,
                budget=int(conf.get("budget", 800) or 800),
                lens=self.social_lens(),
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("人物图上下文失败：%s", exc)
            return ""
        text = str(out.get("text") or "")
        if text:
            try:
                from . import turn_trace

                turn_trace.note("social", {"blocks": out.get("blocks"), "chars": out.get("chars")})
            except Exception as _e861:  # noqa: BLE001
                safe_errors.handle("brain_memory.social_block", _e861, level="log")
                pass
        return text
