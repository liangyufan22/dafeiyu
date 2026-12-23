"""控制台 core 接口（2026-11-15 第 6 批：从 console_panels.py 按域再切一刀）。

由 `console_panels.ConsolePanelsMixin` 组合，`Handler` 只认那一个名字。
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import mimetypes
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import curriculum, vision, web_routes
from ..web_io import DOCS_DIR, WEB_DIR, _maybe_gzip, _read_static, _usage_stats, deepseek_qq_video_panel
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
# 2026-11-17 修：这个文件里有 39 处写的是 `safe_errors.handle(...)`、还有
# `safe_errors.panel()/settings()` 两个面板接口，但**从来没导入过 safe_errors**。
# 于是每一处异常兜底自己抛 NameError：小毛病变成 500，异常面板整个打不开。
from .. import safe_errors

import os

log = logging.getLogger(__name__)


class PanelCore:
    def _skills_panel(self, _query=None) -> None:
        """她能做什么（老链里是内联 json，2026-11-15 收进表里）。"""
        self._json({"ok": True, "items": self.app.brain.skills.list()})

    def _persona_panel(self, _query=None) -> None:
        """老链的 else 兜底：返回人设。"""
        self._json({"ok": True, "persona": self.app.brain.persona})

    def _self_dev_progress_panel(self, _query=None) -> None:
        """她自学/改自己时的进度条（轻量轮询用）。"""
        self._json({"ok": True, **self.app.brain.build_progress.snapshot()})

    def _history(self, query: dict[str, list[str]]) -> None:
        try:
            limit = min(200, max(1, int((query.get("limit") or ["50"])[0])))
        except ValueError:
            limit = 50
        user_id = self.app.brain.owner_qq or 0
        try:
            user_id = int((query.get("user_id") or [user_id])[0]) or user_id
        except ValueError as exc:
            _se.handle("panels/core.py::PanelCore._history::1", exc, level="log")
        items = self.app.store.history(user_id, limit) if user_id else []
        self._json({"ok": True, "items": items, "user_id": user_id})

    def _groups(self) -> None:
        try:
            groups = self.app.brain.onebot.get_group_list()
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._groups", exc)
            self._json({"ok": False, "error": str(exc)}, 500)
            return
        blocked = {int(g) for g in (self.app.cfg.get("bot.group_blocklist") or [])}
        self._json(
            {
                "ok": True,
                "items": [
                    {
                        "group_id": g.get("group_id"),
                        "group_name": g.get("group_name") or "未命名",
                        "member_count": g.get("member_count"),
                        "blocked": int(g.get("group_id") or 0) in blocked,
                    }
                    for g in groups
                ],
            }
        )

    def _usage(self) -> None:
        path = self.app.cfg.data_dir / "usage.jsonl"
        today = datetime.now().date().isoformat()
        rows: list[dict[str, Any]] = []
        if path.exists():
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                lines = []
            for line in lines:
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if str(item.get("at") or "").startswith(today):
                    rows.append(item)
        labels = {
            "chat": "主聊天", "comfort": "温柔安慰", "vision": "识图", "group_memory": "群记忆",
            "people_memory": "人物记忆", "reflect": "长期记忆整理", "consolidate": "记忆压缩",
            "person_learn": "人物档案学习", "social_learning": "社交学习",
            "friend_daily": "好友问候", "proactive": "主动消息", "group_social": "群主动",
            "curiosity": "好奇探索",
            "moment": "说说", "signature": "签名", "sticker_judge": "表情判断",
            "voice": "语音", "casual_reply": "短回复", "intent": "指令解析",
            "task": "任务", "web": "网页搜索", "chat_web": "聊天搜索",
            "followup": "跟进聊天", "proxy_open": "代聊开场", "proxy_summary": "代聊总结",
            "logic_plan": "对话逻辑规划", "catch_up": "睡醒补接",
            "learn": "学习", "self_extension": "自我扩展", "self_edit": "自我修改",
            "people_learn": "人物学习", "tts": "语音合成", "asr": "语音识别",
        }
        by_purpose: dict[str, dict[str, int]] = {}
        by_model: dict[str, dict[str, int]] = {}
        by_hour: dict[str, dict[str, int]] = {}
        for item in rows:
            name = str(item.get("purpose") or "chat")
            total = int(item.get("total") or 0)
            bucket = by_purpose.setdefault(name, {"calls": 0, "prompt": 0, "completion": 0, "total": 0})
            bucket["calls"] += 1
            bucket["prompt"] += int(item.get("prompt") or 0)
            bucket["completion"] += int(item.get("completion") or 0)
            bucket["total"] += total
            model = str(item.get("model") or "unknown")
            mb = by_model.setdefault(model, {"calls": 0, "total": 0})
            mb["calls"] += 1
            mb["total"] += total
            hour = str(item.get("at") or "")[11:13] or "--"
            hb = by_hour.setdefault(hour, {"calls": 0, "total": 0})
            hb["calls"] += 1
            hb["total"] += total
        purposes = sorted(
            ({"purpose": name, "label": labels.get(name, name), **bucket} for name, bucket in by_purpose.items()),
            key=lambda item: item["total"], reverse=True,
        )
        total = sum(item["total"] for item in by_purpose.values())
        cache_hit = sum(int(item.get("cache_hit") or 0) for item in rows)
        cache_miss = sum(int(item.get("cache_miss") or 0) for item in rows)
        cache_rate = round(cache_hit / (cache_hit + cache_miss) * 100, 1) if (cache_hit + cache_miss) else 0.0
        budget = int((self.app.cfg.get("bot.token_budget", {}) or {}).get("daily_total", 0) or 0)
        bypass = bool(getattr(self.app.brain.llm, "budget_bypass", False))
        self._json({
            "ok": True, "date": today, "calls": len(rows),
            "prompt": sum(item["prompt"] for item in by_purpose.values()),
            "completion": sum(item["completion"] for item in by_purpose.values()),
            "total": total,
            "budget": budget,
            "remaining": max(0, budget - total) if budget else 0,
            "over_budget": bool(budget and total > budget),
            "budget_bypass": bypass,
            "purposes": purposes, "systems": purposes,
            "models": [{"model": k, **v} for k, v in sorted(by_model.items(), key=lambda kv: kv[1]["total"], reverse=True)],
            "hours": [{"hour": k, **v} for k, v in sorted(by_hour.items())],
            "last": rows[-1] if rows else None,
            "prompt_stats": self.app.brain.store.state.get("prompt_stats") or {},
            "cache": {"hit": cache_hit, "miss": cache_miss, "rate": cache_rate},
            "token_guard": self.app.brain.token_monitor.status(),
        })

    def _learn_digest_probe(self, data: dict) -> None:
        """诊断用：直接拿她学习总结那一次调用，把原始返回或异常吐出来。"""
        brain = self.app.brain
        llm = getattr(brain, "brain_llm", None)
        if llm is None:
            self._json({"ok": False, "error": "没有 brain_llm"}, 500)
            return
        prompt = str(data.get("prompt") or "只输出 JSON：{\"summary\": \"一句话\", \"insight\": \"一句想法\", \"idea\": \"\"}")
        try:
            raw = llm.chat(
                [{"role": "user", "content": prompt}],
                purpose="bili_learn_digest",
                json_mode=True,
                temperature=0.6,
                max_tokens=int(data.get("max_tokens") or 900),
                reasoning_effort=str(data.get("effort") or "off"),
            )
            self._json({"ok": True, "raw": str(raw)[:800], "chars": len(str(raw))})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._learn_digest_probe", exc)
            self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 200)

    def _game_mode(self) -> None:
        gm = getattr(self.app.brain, "game_mode", None)
        self._json({"ok": gm is not None, **(gm.status() if gm else {})})

    def _pet_presence(self) -> None:
        """桌宠身体和当前活动的统一快照，给控制台和外部脚本看。"""
        body = getattr(self.app.brain, "pet_body", None)
        if body is None:
            self._json({"ok": False, "error": "身体层没接上"})
            return
        try:
            self._json(body.presence())
        except Exception as exc:  # noqa: BLE001
            log.warning("桌宠身体快照失败：%s", exc)
            self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 500)

    def _linker(self) -> None:
        """跨系统联动现状：最近谁影响了谁、兴趣热度、学习触发了几次自我更新。"""
        from .. import linker

        try:
            self._json(linker.status(self.app.brain))
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._linker", exc)
            self._json({"ok": False, "error": str(exc)}, 500)

    def _growth(self) -> None:
        """成长：认识多少天、聊了多少、里程碑、周报（以前 growth.py 整个模块没人调用）。"""
        brain = self.app.brain
        from .. import growth

        try:
            values = growth.counters(brain.store)
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._growth", exc)
            self._json({"ok": False, "error": str(exc)}, 500)
            return
        state = brain.store.state
        growth_state = state.get("growth") or {}
        try:
            nxt = growth.next_target(brain.store)
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._growth", exc)
            nxt = None
        self._json({
            "ok": True,
            "counters": values,
            "next": nxt,
            "milestones": growth_state.get("milestones") or [],
            "last_unlock_at": growth_state.get("last_unlock_at") or "",
            "weekly": state.get("growth_weekly") or "",
            "weekly_at": state.get("growth_weekly_at") or "",
            "history": growth.history(self.app.cfg.data_dir, 14),
        })

    def _wiring(self) -> None:
        """系统连接总览：各子系统此刻的数值 + "谁影响谁"的连接清单（活数据，不是画饼）。

        设计目的：他（外行）打开面板就能看到"她现在心情怎样→驱力怎样→要不要说话"，
        以及哪条连线最近真的触发过（`linker_log` / 各模块落的状态）。
        """
        brain = self.app.brain
        state = brain.store.state
        conf = self.app.cfg

        def num(value: Any, default: float = 0.0) -> float:
            try:
                return float(value)
            except (TypeError, ValueError) as exc:
                safe_errors.handle("core.num", exc)
                return default

        nodes: list[dict[str, Any]] = []

        def node(nid: str, label: str, value: str, alive: bool = True, note: str = "") -> None:
            nodes.append({"id": nid, "label": label, "value": value,
                          "alive": bool(alive), "note": note})

        # —— 情绪/身体
        mood = state.get("mood") or {}
        human = state.get("human") or {}
        node("mood", "心情",
             f"{mood.get('label') or '平静'}（valence {num(mood.get('valence')):+.2f} · "
             f"energy {num(mood.get('energy'), 0.6):.2f}）",
             alive=True, note="话题材、语气、分享情绪都受它影响")
        node("human", "身体",
             f"能量 {num(human.get('energy'), 0.6):.2f} · 社交电量 {num(human.get('social_battery'), 0.7):.2f}"
             f" · 压力 {num(human.get('stress'), 0.2):.2f}",
             alive=True, note="决定回复长度、想不想说话")

        # —— 驱力
        try:
            dsnap = brain.drives.snapshot()
            levels = dsnap.get("levels") or {}
            top = sorted(levels.items(), key=lambda kv: -num(kv[1]))[:3]
            node("drives", "驱力（五根弦）",
                 " · ".join(f"{k} {num(v):.2f}" for k, v in top),
                 alive=bool(dsnap.get("enabled", True)),
                 note="哪根绷得紧，就更容易做对应的事")
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._wiring", exc)
            node("drives", "驱力", "读不到", alive=False)

        # —— 态度
        try:
            att = brain.attitudes.effective(brain.owner_qq, brain.persona, state)
            node("attitudes", "态度（对你）",
                 f"温度 {num(att.get('warmth')):.2f} · 耐心 {num(att.get('patience')):.2f}"
                 f" · 火气 {num(att.get('anger')):.0f}",
                 alive=True, note="管回复长度、群聊要不要开口、表情包、主动频次")
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._wiring", exc)
            node("attitudes", "态度", "读不到", alive=False)

        # —— 心理 / 认知 / 意志
        try:
            ps = brain.psychology._data()
            node("psychology", "心理（安全感/焦虑）",
                 f"安全感 {num(ps.get('security'), 0.6):.2f} · 焦虑 {num(ps.get('anxiety'), 0.3):.2f}",
                 alive=True, note="被冷落→安全感降；会进提示词改语气")
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._wiring", exc)
            node("psychology", "心理", "读不到", alive=False)
        try:
            cog = brain.cognition._data()
            node("cognition", "认知（内疚/羞耻/自尊）",
                 f"内疚 {num((cog.get('moral') or {}).get('guilt')):.2f}"
                 f" · 自尊 {num((cog.get('self_esteem') or {}).get('level'), 0.6):.2f}",
                 alive=True, note="说错话会内疚、被夸会害羞")
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._wiring", exc)
            node("cognition", "认知", "读不到", alive=False)
        try:
            cen = brain.central._data()
            node("central", "意志力",
                 f"{num(cen.get('willpower'), 1.0):.2f}",
                 alive=True, note="刚说过他没回时，她可能忍住不说")
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._wiring", exc)
            node("central", "意志力", "读不到", alive=False)

        # —— 记忆
        try:
            stats = brain.store.bank.stats()
            node("memory", "记忆",
                 f"核心 {stats.get('core', 0)} · 事实 {stats.get('facts', 0)}"
                 f" · 经历 {stats.get('episodes', 0)} · 知识 {stats.get('knowledge', 0)}",
                 alive=True, note="每轮按相关度注入提示词")
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._wiring", exc)
            node("memory", "记忆", "读不到", alive=False)

        # —— 意识
        try:
            mind_state = state.get("mind") or {}
            goals = mind_state.get("goals") or []
            node("mind", "意识",
                 (str(goals[0].get("text"))[:40] if goals else "没有明确目标")
                 + f"（今天主动 {int((state.get('daily') or {}).get('proactive', 0) or 0)} 次）",
                 alive=True, note="自己决定去学/发说说/找你说话")
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._wiring", exc)
            node("mind", "意识", "读不到", alive=False)

        # —— B站
        try:
            watch = brain.bili_watch.status() if getattr(brain, "bili_watch", None) else {}
            if watch.get("watching"):
                cur = watch.get("current") or {}
                bili_val = f"正在看《{str(cur.get('title') or '')[:18]}》{watch.get('progress')}%"
            else:
                bili_val = f"今天学了 {int((state.get('daily') or {}).get('bili_learn', 0) or 0)} 轮"
            node("bili", "B站（自己刷/看完）", bili_val, alive=True,
                 note="学完→涨兴趣/心情，看完才总结分享")
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._wiring", exc)
            node("bili", "B站", "读不到", alive=False)

        # —— 外发闸
        try:
            ob = brain.outbound.status()
            node("outbound", "外发闸",
                 f"憋着 {ob.get('pending', 0)} 条 · 现在{'能' if ob.get('can_ping_now') else '不能'}主动找他",
                 alive=True, note="睡觉/安静时段只排队，醒来补一句")
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._wiring", exc)
            node("outbound", "外发闸", "读不到", alive=False)

        # —— 成长
        try:
            from .. import growth

            c = growth.counters(brain.store)
            node("growth", "成长",
                 f"认识 {int(c.get('days', 0))} 天 · 聊了 {int(c.get('messages', 0))} 条"
                 f" · 关系深度 {num(c.get('depth')):.2f}",
                 alive=True, note="里程碑会写进念头/告诉他")
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._wiring", exc)
            node("growth", "成长", "读不到", alive=False)

        # —— 连线（谁影响谁）；alive 依据：最近 linker_log 有没有这条真的动过
        recent = list(state.get("linker_log") or [])[-40:]
        kinds_fired = {str(r.get("kind") or "") for r in recent}

        def edge(a: str, b: str, why: str, key: str = "", gated: str = "") -> dict[str, Any]:
            alive = True
            if gated:
                alive = bool(conf.get(gated, True))
            fired = (key in kinds_fired) if key else bool(kinds_fired)
            return {"from": a, "to": b, "why": why, "alive": alive, "fired": fired}

        edges = [
            edge("mood", "drives", "心情好+电量够 → 更想说话；闷/累 → 想歇会儿", "synapse", "bot.drives.enabled"),
            edge("drives", "mind", "哪根弦绷得紧 → 更可能主动找你、或去学点东西"),
            edge("drives", "深想", "某根明显比别的高 → 这一轮多想几步"),
            edge("attitudes", "回复", "火气高/没耐心 → 回得短、话冷；很暖 → 多说两句、会撒娇"),
            edge("attitudes", "群聊", "对某人耐心太低或火气太高 → 非@就不接"),
            edge("attitudes", "表情包", "气头上只发生气/无语那挂，不发可爱"),
            edge("attitudes", "主动", "很暖→更愿意凑上来；火气高→先不说"),
            edge("你回她", "attitudes", "你回了 → 她温度/耐心+", "attitude"),
            edge("你不理她", "attitudes", "你说的话她连发 3 次没被回 → 温度/耐心−、火气+", "attitude"),
            edge("你不理她", "psychology", "连发 2 次没回 → 安全感−、焦虑+（被晾着）", "psychology"),
            edge("聊完", "记忆", "群聊摘要回流她的记忆（私聊问群里的事她答得上）"),
            edge("B站学完", "mood", "学到东西 → 心情+/兴趣变浓", "learn"),
            edge("B站学完", "drives", "好奇心被满足一点", "learn"),
            edge("B站看完", "记忆", "看完才写观后感 → 知识/经历/日记"),
            edge("成长", "mind", "里程碑 → 写进念头（她会想起这件事）", "milestone"),
            edge("成长", "outbound", "里程碑/周报 → 过外发闸告诉他", "growth"),
            edge("记忆", "回复", "按相关度注入提示词（含群聊/好友/他的旧事）"),
            edge("心理", "回复", "安全感/焦虑/内疚 → 直接影响她怎么说"),
            edge("意志力", "主动", "刚说过他没回 → 她可能忍住"),
            edge("外发闸", "所有主动消息", "睡觉/安静时段一律排队，醒来补一句"),
            edge("意识", "做事", "自己决定：去学 / 发说说 / 找你说话 / 整理记忆"),
        ]

        self._json({
            "ok": True,
            "at": datetime.now().isoformat(timespec="seconds"),
            "nodes": nodes,
            "edges": edges,
            "linker_recent": recent[-8:],
            "fired_kinds": sorted(kinds_fired),
            # 她最近"自己决定做的事"和成没成（意识闭环的落地证据）
            "act_recent": list(state.get("act_log") or [])[-8:],
        })

    def _diag(self) -> None:
        """诊断：她最近为什么这么说话/为什么不说话（以前这些只写不读）。"""
        brain = self.app.brain
        state = brain.store.state
        out = {
            "ok": True,
            "last_group_judge": state.get("last_group_judge") or {},
            "social_ctx_stats": state.get("social_ctx_stats") or {},
            "outbox": (brain.outbound.status() if getattr(brain, "outbound", None) else {}),
            "last_error_at": state.get("last_error_at") or "",
            "error_log": list(state.get("error_log") or [])[-5:],
            "linker_log": list(state.get("linker_log") or [])[-5:],
            "proactive_unanswered": int(state.get("unanswered_proactive") or 0),
            "drives": (brain.drives.snapshot() if getattr(brain, "drives", None) else {}),
            "relationship": state.get("relationship") or "",
            "act_recent": list(state.get("act_log") or [])[-5:],
        }
        try:
            out["attitudes_history"] = brain.attitudes.history(limit=8)
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._diag", exc)
            out["attitudes_history"] = []
        self._json(out)

    def _outbox(self, data: dict | None = None) -> None:
        """外发闸：现在能不能主动找他、憋着几句；POST {"action":"flush"} 立刻补发。"""
        brain = self.app.brain
        outbound = getattr(brain, "outbound", None)
        if outbound is None:
            self._json({"ok": False, "error": "外发闸没起来"})
            return
        if data is not None:
            action = str(data.get("action") or "").strip()
            if action == "flush":
                sent = False
                try:
                    sent = bool(outbound.flush())
                except Exception as exc:  # noqa: BLE001
                    safe_errors.handle("core._outbox", exc)
                    self._json({"ok": False, "error": str(exc)}, 500)
                    return
                self._json({"ok": True, "flushed": sent, **outbound.status()})
                return
            if action == "clear":
                brain.store.state["outbox"] = []
                self._json({"ok": True, **outbound.status()})
                return
        try:
            self._json({"ok": True, **outbound.status()})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._outbox", exc)
            self._json({"ok": False, "error": str(exc)}, 500)

    def _qq_status(self, data: dict) -> None:
        """面板上直接改她的 QQ 状态 / 自定义状态 / 昵称 / 签名。"""
        from .. import qq_status

        mode = str(data.get("mode") or "预设").strip()
        value = str(data.get("value") or "").strip()
        onebot = getattr(self.app.brain, "onebot", None)
        if onebot is None:
            self._json({"ok": False, "error": "OneBot 还没连上"}, 500)
            return
        try:
            if mode in ("预设", "status", "online"):
                reply = qq_status.handle_command(onebot, value or "在线")
            elif mode in ("自定义", "diy"):
                reply = qq_status.handle_command(onebot, f"自定义 {value}")
            elif mode in ("昵称", "nickname"):
                reply = qq_status.handle_command(onebot, f"名片 {value}")
            elif mode in ("签名", "signature"):
                reply = qq_status.handle_command(onebot, f"签名 {value}")
            elif mode in ("直接", "raw"):
                reply = qq_status.handle_command(onebot, value)
            else:
                self._json({"ok": False, "error": "mode 只能是 预设/自定义/昵称/签名/直接"}, 400)
                return
            ok = not str(reply).startswith("没改成")
            self._json({"ok": ok, "reply": reply, "mode": mode, "value": value})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._qq_status", exc)
            self._json({"ok": False, "error": str(exc)}, 500)

    def _mind(self) -> None:
        """她自己此刻在想什么、定了什么目标、最近做了什么决定。"""
        mind = getattr(self.app.brain, "mind", None)
        if mind is None:
            self._json({"ok": False, "error": "意识循环未初始化"}, 500)
            return
        try:
            data = mind.snapshot()
            logs: list[dict] = []
            path = Path(self.app.cfg.data_dir) / "mind.jsonl"
            if path.exists():
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
                for line in lines:
                    try:
                        logs.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            data["log"] = logs[-12:]
            self._json({"ok": True, **data})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._mind", exc)
            self._json({"ok": False, "error": str(exc)}, 500)

    def _life(self) -> None:
        """自主性内核 v3 的只读面板：事件流、工作区、意图板、反思、身份。"""
        brain = getattr(self.app, "brain", None)
        life = getattr(brain, "life", None) if brain is not None else None
        if life is None:
            self._json({"ok": False, "error": "生命内核未初始化"}, 500)
            return
        try:
            self._json({"ok": True, **life.status()})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._life", exc)
            self._json({"ok": False, "error": str(exc)}, 500)

    def _cross_chat(self) -> None:
        """跨聊天串联的只读面板：同一话题在私聊/群聊里的回声。"""
        brain = getattr(self.app, "brain", None)
        life = getattr(brain, "life", None) if brain is not None else None
        board = getattr(life, "cross_chat", None) if life is not None else None
        if board is None:
            self._json({"ok": False, "error": "跨聊天串联未初始化"}, 500)
            return
        try:
            board.refresh()
            self._json({"ok": True, **board.snapshot()})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._cross_chat", exc)
            self._json({"ok": False, "error": str(exc)}, 500)

    def _friend_plans(self) -> None:
        brain = self.app.brain
        friends = brain._friend_map()
        plans = brain.friend_plans.all()
        items = []
        seen = set()
        for qq, info in friends.items():
            if qq in (brain.owner_qq, int(brain.store.state.get("self_id") or 0)):
                continue
            qq_text = str(qq)
            seen.add(qq_text)
            plan = plans.get(qq_text) or brain.friend_plans.get(qq)
            items.append({
                "qq": qq,
                "name": str(info.get("remark") or info.get("nickname") or plan.get("name") or qq),
                "plan": plan,
            })
        for qq_text, plan in plans.items():
            if qq_text in seen:
                continue
            try:
                qq = int(qq_text)
            except ValueError:
                continue
            if qq in (brain.owner_qq, int(brain.store.state.get("self_id") or 0)):
                continue
            items.append({"qq": qq, "name": plan.get("name") or str(qq), "plan": plan})
        items.sort(key=lambda item: item["name"])
        daily = brain.store.state.get("friend_daily") or {}
        self._json({
            "ok": True,
            "global": self.app.cfg.get("bot.friend_daily", {}) or {},
            "chat_global": self.app.cfg.get("bot.friend_chat", {}) or {},
            "items": items,
            "stats": {
                "date": daily.get("date"),
                "count": daily.get("count", 0),
                "last_qq": daily.get("last_qq"),
            },
        })

    def _update_friend_plans(self, data: dict) -> None:
        brain = self.app.brain
        cfg = self.app.cfg
        current = dict(cfg.get("bot.friend_daily") or {})
        if isinstance(data.get("global"), dict):
            g = data["global"]
            if "enabled" in g:
                current["enabled"] = bool(g["enabled"])
            if "daily_limit" in g:
                current["daily_limit"] = max(0, min(1000, int(g["daily_limit"])))
            for key in ("window_start", "window_end"):
                value = str(g.get(key) or "").strip()
                if len(value) == 5 and value[2] == ":":
                    current[key] = value
        cfg.set("bot.friend_daily", current)
        if isinstance(data.get("chat_global"), dict):
            chat = dict(cfg.get("bot.friend_chat") or {})
            if "enabled" in data["chat_global"]:
                chat["enabled"] = bool(data["chat_global"]["enabled"])
            cfg.set("bot.friend_chat", chat)
        cfg.save()
        plans = data.get("plans") if isinstance(data.get("plans"), dict) else {}
        for qq_text, patch in plans.items():
            try:
                qq = int(qq_text)
            except (TypeError, ValueError) as exc:
                safe_errors.handle("core._update_friend_plans", exc)
                continue
            if not qq or qq in (brain.owner_qq, int(brain.store.state.get("self_id") or 0)) or not isinstance(patch, dict):
                continue
            brain.friend_plans.update(qq, patch)
        self._friend_plans()

    def _other_chat(self) -> None:
        brain = self.app.brain
        state = brain._other_chat_state()
        people = state.get("people") or {}
        self._json(
            {
                "ok": True,
                "settings": self.app.cfg.get("bot.other_chat", {}) or {},
                "stats": {
                    "date": state.get("date"),
                    "global": state.get("global", 0),
                    "global_followups": state.get("global_followups", 0),
                    "people": len(people),
                },
            }
        )

    def _update_other_chat(self, data: dict) -> None:
        cfg = self.app.cfg
        current = dict(cfg.get("bot.other_chat") or {})
        for key in ("enabled", "followup_enabled"):
            if key in data:
                current[key] = bool(data[key])
        ranges = {
            "reply_chance": (0.0, 1.0, float),
            "per_person_daily": (0, 200, int),
            "global_daily": (0, 1000, int),
            "min_gap_minutes": (0, 1440, float),
            "followup_after_minutes": (5, 2880, float),
            "followup_chance": (0.0, 1.0, float),
            "followup_per_person_daily": (0, 20, int),
            "followup_global_daily": (0, 100, int),
        }
        for key, (low, high, cast) in ranges.items():
            if key not in data:
                continue
            try:
                value = cast(data[key])
            except (TypeError, ValueError) as exc:
                safe_errors.handle("core._update_other_chat", exc)
                continue
            current[key] = max(low, min(high, value))
        cfg.set("bot.other_chat", current)
        cfg.save()
        self._other_chat()

    def _conversations(self) -> None:
        brain = self.app.brain
        items: list[dict] = []
        for qq, info in brain._friend_map().items():
            if qq == int(brain.store.state.get("self_id") or 0):
                continue
            last = (self.app.store.history(qq, 1) or [{}])[-1]
            items.append({
                "type": "private",
                "id": qq,
                "name": str(info.get("remark") or info.get("nickname") or qq),
                "subtitle": "好友",
                "last_ts": last.get("ts", ""),
                "last_text": str(last.get("text") or "")[:80],
            })
        for group in brain._cached_groups():
            try:
                gid = int(group.get("group_id") or 0)
            except (TypeError, ValueError) as exc:
                safe_errors.handle("core._conversations", exc)
                continue
            if not gid:
                continue
            last = (self.app.store.group_history(gid, 1) or [{}])[-1]
            items.append({
                "type": "group",
                "id": gid,
                "name": str(group.get("group_name") or group.get("name") or gid),
                "subtitle": f"群 · {group.get('member_count') or 0} 人",
                "last_ts": last.get("ts", ""),
                "last_text": str(last.get("text") or "")[:80],
            })
        items.sort(key=lambda item: str(item.get("last_ts") or ""), reverse=True)
        self._json({"ok": True, "items": items})

    def _conversation(self, query: dict[str, list[str]]) -> None:
        kind = (query.get("type") or ["private"])[0]
        try:
            target = int((query.get("id") or ["0"])[0])
        except ValueError:
            target = 0
        if not target:
            self._json({"ok": False, "error": "bad id"}, 400)
            return
        if kind == "group":
            items = self.app.store.group_history(target, 80)
        else:
            items = self.app.store.history(target, 80)
        self._json({"ok": True, "type": kind, "id": target, "items": items})

    def _send_conversation(self, data: dict) -> None:
        kind = str(data.get("type") or "private")
        try:
            target = int(data.get("id") or 0)
        except (TypeError, ValueError) as exc:
            safe_errors.handle("core._send_conversation", exc)
            target = 0
        text = str(data.get("text") or "").strip()
        if not target or not text:
            self._json({"ok": False, "error": "缺少目标或内容"}, 400)
            return
        try:
            if kind == "group":
                self.app.brain.onebot.send_group(target, text)
                self.app.store.append_group(
                    target, "assistant", text, name=self.app.brain.persona.get("name")
                )
            else:
                self.app.brain.onebot.send_private(target, text)
                self.app.store.append_history(
                    target, "assistant", text, name=self.app.brain.persona.get("name")
                )
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._send_conversation", exc)
            self._json({"ok": False, "error": str(exc)}, 500)
            return
        self._json({"ok": True})

    def _attitudes(self) -> None:
        brain = self.app.brain
        friends = brain._friend_map()
        people = (self.app.store.people.export() or {}).get("items") or []
        items: dict[int, dict] = {}
        for qq, info in friends.items():
            items[qq] = {
                "name": brain.owner_name if qq == brain.owner_qq else str(info.get("remark") or info.get("nickname") or qq),
                "is_friend": True,
                "is_owner": qq == brain.owner_qq,
            }
        for person in people:
            try:
                qq = int(person.get("qq") or 0)
            except (TypeError, ValueError) as exc:
                safe_errors.handle("core._attitudes", exc)
                continue
            if not qq:
                continue
            names = person.get("names") or []
            current = items.get(qq) or {}
            items[qq] = {
                "name": current.get("name") or str(names[0] if names else qq),
                "is_friend": bool(current.get("is_friend")),
                "is_owner": qq == brain.owner_qq,
            }
        if brain.owner_qq and brain.owner_qq not in items:
            items[brain.owner_qq] = {
                "name": brain.owner_name,
                "is_friend": True,
                "is_owner": True,
            }
        rows = []
        for qq, info in items.items():
            if qq == int(brain.store.state.get("self_id") or 0):
                continue
            entry = brain.attitudes.get(qq, info["name"])
            effective = brain.attitudes.effective(qq, brain.persona, brain.store.state)
            rows.append({
                "qq": qq,
                **info,
                "attitude": entry,
                "base": effective["base"],
                "effective": effective,
                # 她把"这个态度"翻译成的可执行说法（模型真的会照它改语气）
                "behavior": brain.attitudes.behavior_block(
                    qq, brain.persona, brain.store.state),
            })
        rows.sort(key=lambda item: (not item["is_owner"], not item["is_friend"], item["name"]))
        self._json({
            "ok": True,
            "items": rows,
            "history": brain.attitudes.history(limit=20),
            "mood": brain.store.state.get("mood") or {},
            "human": brain._human_state(),
            "traits": brain.persona.get("traits") or {},
        })

    def _update_attitude(self, data: dict) -> None:
        try:
            qq = int(data.get("qq") or 0)
        except (TypeError, ValueError) as exc:
            safe_errors.handle("core._update_attitude", exc)
            qq = 0
        if not qq:
            self._json({"ok": False, "error": "bad qq"}, 400)
            return
        name = str(data.get("name") or "")
        self.app.brain.attitudes.update(qq, data, name)
        self._attitudes()

    def _blocked_bots(self) -> None:
        brain = self.app.brain
        blocked = brain.store.state.get("blocked_bots") or {}
        items = [
            {"qq": int(uid), **item}
            for uid, item in blocked.items()
            if str(uid).isdigit()
        ]
        items.sort(key=lambda item: item.get("at", ""), reverse=True)
        self._json({
            "ok": True,
            "settings": self.app.cfg.get("bot.bot_detection", {}) or {},
            "items": items,
        })

    def _update_blocked_bots(self, data: dict) -> None:
        cfg = self.app.cfg
        current = dict(cfg.get("bot.bot_detection") or {})
        for key in ("enabled", "notify_owner"):
            if key in data:
                current[key] = bool(data[key])
        cfg.set("bot.bot_detection", current)
        cfg.save()
        if "unblock" in data:
            try:
                self.app.brain._unblock_bot(int(data["unblock"]))
            except (TypeError, ValueError) as exc:
                safe_errors.handle("core._update_blocked_bots", exc)
                pass
        if "block" in data:
            try:
                uid = int(data["block"])
            except (TypeError, ValueError) as exc:
                safe_errors.handle("core._update_blocked_bots", exc)
                uid = 0
            if uid:
                blocked = self.app.brain.store.state.setdefault("blocked_bots", {})
                blocked[str(uid)] = {
                    "name": str(data.get("name") or uid),
                    "reason": "控制台手动屏蔽",
                    "group_id": None,
                    "at": datetime.now().isoformat(timespec="seconds"),
                }
                self.app.brain._save_state()
        self._blocked_bots()

    def _doc_file(self, path: str) -> None:
        """docs/ 下的说明文档：思维导图、总图，直接从这里开。"""
        table = {
            "/mindmap": ("mindmap.html", "text/html; charset=utf-8"),
            "/mindmap.html": ("mindmap.html", "text/html; charset=utf-8"),
            "/mindmap.png": ("mindmap.png", "image/png"),
            "/mindmap-full.png": ("mindmap-full.png", "image/png"),
            "/mindmap.md": ("mindmap.md", "text/markdown; charset=utf-8"),
        }
        name, ctype = table[path]
        target = DOCS_DIR / name
        if not target.exists():
            self._text(f"缺少文件：docs/{name}", 404)
            return
        body = _read_static(target)
        if not body:
            self._text(f"读不到文件：docs/{name}", 500)
            return
        body, gz = _maybe_gzip(body, self.headers.get("Accept-Encoding", ""))
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError) as exc:
            safe_errors.handle("core._doc_file", exc)
            pass

    def _extra_get(self, path: str, query: dict) -> bool:
        """返回 True 表示这个路径由这里处理掉了。"""
        # 以 ROUTES 这张运行时表为准，不再依赖类体里那个可能先于表加载的
        # EXTRA_GET 快照；否则表里有、快照里没有时会被 server 落到 404。
        if path not in web_routes.ROUTES:
            return False
        try:
            if web_routes.dispatch(self, path, query):
                return True
        except Exception as exc:  # noqa: BLE001
            log.exception("控制台接口 %s 出错", path)
            self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)
        return True

    def _errors_panel(self, query: str = "") -> None:
        from .. import safe_errors

        payload = safe_errors.panel()
        payload["config"] = safe_errors.settings()
        self._json(payload)

    def _prompt_blocks_panel(self, query: str = "") -> None:
        from .. import prompt_registry

        try:
            last = getattr(self.app.brain, "_prompt_registry_last", {}) or {}
        except AttributeError:
            last = {}
        self._json(prompt_registry.panel(self.app.cfg.get("bot.prompt", {}), last=last))

    def _ping_panel(self, query: str = "") -> None:
        """轻量探活：面板的"连不上"横幅靠它判断后端到底在不在。"""
        self._json({
            "ok": True,
            "app": "大肥鱼",
            "pid": os.getpid(),
            "uptime_seconds": int(time.time() - getattr(self.app, "started_at", time.time())),
            "now": datetime.now().isoformat(timespec="seconds"),
        })

    def _status_panel(self, query: str = "") -> None:
        self._json(self.app.status())

    def _version_panel(self) -> None:
        from .. import web_io

        self._json(web_io.build_stamp())

    def _routes_panel(self, query: str = "") -> None:
        from .. import web_routes

        self._json(web_routes.panel())

    def _state_panel(self) -> None:
        """第 2 批：state.json 的户口总览（哪个键归哪个命名空间、谁最胖、有没有没落户的）。"""
        from .. import state_schema

        try:
            state = self.app.store.state
        except AttributeError:
            self._json({"ok": False, "error": "store 还没装配好"})
            return
        payload = state_schema.panel(state)
        payload["config"] = self.app.cfg.get("bot.state", {})
        self._json(payload)

    def _health_panel(self) -> None:
        """她坏在哪儿：上游分类 / 各条后台链路 / 磁盘 / 存盘失败次数。

        2026-11-11 大检查（docs/plan-speaking-audit-1111.md）：那天记忆整理连续
        13 小时全失败、state.json 写盘失败 15 次，控制台全是绿的。
        """
        from .. import health_watch, llm

        data = {"ok": True}
        try:
            data["upstream"] = llm.health()
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._health_panel", exc)
            data["upstream"] = {"error": "%s: %s" % (type(exc).__name__, exc)}
        try:
            watch = health_watch.shared(
                self.app.cfg.get("bot.health_watch", {}) or {},
                self.app.store,
                llm_module=llm,
            )
            data.update(watch.status())
        except Exception as exc:  # noqa: BLE001
            log.warning("健康面板出错：%s", exc)
            data["ok"] = False
            data["error"] = "%s: %s" % (type(exc).__name__, exc)
        # 2026-11-15：静默异常三档（safe_errors）以前只在控制台单独一个接口，
        # 看健康的人不会去点它；这里并进健康面板，出错就在同一屏看见。
        try:
            data["silent_errors"] = health_watch.safe_panel()
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._health_panel", exc)
            data["silent_errors"] = {"ok": False, "error": type(exc).__name__}
        self._json(data)

    def _quality_panel(self) -> None:
        """近 24 小时她"能不能正常说话"——比总览更直给的一张卡。

        2026-11-17：以前要看这些数得自己写脚本翻 jsonl，于是"她今天状态好不好"
        全靠感觉。这里把三种"没说话"分开：决定不说 / 没说出去 / 漏账。
        """
        from .. import turn_trace

        try:
            data = turn_trace.quality(days=1)
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._quality_panel", exc)
            self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
            return
        data["ok"] = True
        # 一眼判红：漏账是记账 bug（目标 0），没说出去超过 5% 说明上游在抽风
        data["alerts"] = []
        if data.get("abandon_rate", 0) > 0.05:
            data["alerts"].append("漏账 %.0f%%：有回合没结账" % (data["abandon_rate"] * 100))
        if data.get("empty_rate", 0) > 0.05:
            data["alerts"].append("没说出去 %.0f%%：上游可能又在空回" % (data["empty_rate"] * 100))
        if data.get("avg_chars", 0) > 25:
            data["alerts"].append("均长 %.1f 字：又变回作文腔了" % data["avg_chars"])
        self._json(data)

    def _smoke_panel(self) -> None:
        """最近一次端到端冒烟的结果（tools/e2e_smoke.py 写的 latest.json）。"""
        path = Path(__file__).resolve().parents[2] / "data" / "smoke" / "latest.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self._json({"ok": False, "never_run": True,
                        "hint": "还没跑过：python tools/e2e_smoke.py"})
            return
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._smoke_panel", exc)
            self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})
            return
        self._json(data)

    def _act_panel(self, query: dict | None = None) -> None:
        """她最近到底做过什么（动作总线 + 有没有说话不算） 。

        2026-11-14 阶段四：以前"干过的事"散在三处账本、还只有 brain_mind 在记，
        聊天里等于没发生；现在统一进 `data/act_bus.jsonl`，这里看总数/分类/最近。
        """
        try:
            from .. import act_bus as ab
            from .. import claims_action

            data_dir = getattr(self.app.store, "dir", None)
            conf = self.app.cfg.get("bot.act_bus", {}) or {}
            bus = ab.shared(data_dir, keep_days=int(conf.get("keep_days", 30) or 30))
            days = 7
            try:
                days = int((query or {}).get("days", [7])[0])
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("core._act_panel", exc)
                days = 7
            payload = claims_action.panel(bus, days=max(1, min(90, days)))
            payload["recent_lines"] = bus.recent_summary(8)
            payload["open_items"] = bus.open_items(6)
            payload["verbs"] = list(ab.VERBS)
            payload["labels"] = dict(ab.VERB_LABEL)
            payload["config"] = conf
            try:
                from .. import act_allowance

                payload["allowance"] = act_allowance.status(
                    bus, cfg=self.app.cfg.get("bot.act_allowance", {}) or {}
                )
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("core._act_panel", exc)
                payload["allowance"] = {"ok": False}
            self._json(payload)
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._act_panel", exc)
            self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"})

    def _project_panel(self) -> None:
        """她现在手上的项目：叫什么、计划走到哪、改过哪些文件、存档在哪。

        2026-11-14 阶段三：施工改成"项目制"——不砍步数不砍时间，
        干满一段存档、下次接着干，收尾必须计划打勾 + 测试绿。
        """
        try:
            from .. import project_book
            book = project_book.ProjectBook(Path(self.app.store.dir), self.app.cfg.get("bot.self_dev", {}) or {})
            self._json(book.status())
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._project_panel", exc)
            self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"})

    def _owners_panel(self) -> None:
        """主人切面：现在认几个主人、各自怎么叫、额度系数多少。

        2026-11-14 阶段四收尾：以前"爸爸/阿明"散在代码里，姐姐被当成主号；
        现在统一从 `owner_lens` 取，这个接口就是那份表的只读视图。
        """
        from .. import owner_lens as ol

        data: dict = {"ok": True}
        try:
            data.update(ol.panel(self.app.cfg))
            data["config"] = {
                "to": self.app.cfg.get("bot.proactive.to", "") or
                      ("all" if self.app.cfg.get("bot.proactive_all_owners") else "primary"),
                "per_owner": bool(self.app.cfg.get("bot.proactive.per_owner", True)),
            }
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("core._owners_panel", exc)
            data = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
        self._json(data)

    def _forge(self, kit=None):
        """拿到造卡器（走进程级 kit，跟聊天用的是同一份）。"""
        from ..skill_forge import SkillForge
        from .. import skillkit

        return SkillForge(kit or skillkit.default_kit(reload=True), self.app.cfg, Path(__file__).resolve().parent.parent)

    def _extra_post(self, path: str, data: dict) -> bool:
        """POST 路由统一入口：查表派发（2026-11-15 第 14 批，56 条分支全部搬进 panels/posts.py）。"""
        from .posts import POST_HANDLERS

        name = POST_HANDLERS.get(path)
        if not name:
            return False
        handler = getattr(self, name, None)
        if handler is None:  # pragma: no cover - 接线错误要立刻看得见
            log.error("POST 路由 %s 指向不存在的方法 %s", path, name)
            self._json({"ok": False, "error": "handler missing: %s" % name}, 500)
            return True
        try:
            handler(data, path)
        except Exception as exc:  # noqa: BLE001
            log.exception("控制台接口 %s 出错", path)
            self._json({"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}, 500)
        return True

    def _serve_index(self) -> None:
        index = WEB_DIR / "index.html"
        if not index.exists():
            self._text("控制台页面缺失：web/index.html", 500)
            return
        body = _read_static(index)
        if not body:
            self._text("读不到控制台页面：web/index.html", 500)
            return
        body, gz = _maybe_gzip(body, self.headers.get("Accept-Encoding", ""))
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError) as exc:
            safe_errors.handle("core._serve_index", exc)
            pass
