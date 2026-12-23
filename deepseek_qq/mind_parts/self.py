# -*- coding: utf-8 -*-
"""自重启、模型配置、状态与健康（2026-11-15 从 brain_mind.py 机械拆出，方法体没改）"""

from __future__ import annotations

from .. import safe_errors

import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
import json
import logging
import random
from .. import qzone, turn_trace, vision
from ..dialogue_planner import DialoguePlanner
from ..intent_gate import IntentGate
from .. import health_watch, llm
from ..llm import LLMError, parse_json
from .. import llm as _llm_module
from ..moment_quality import (
    day_material,
    learning_material,
    too_similar,
    window_due,
)
from ..self_build import clean_intent
from ..self_build import extract as extract_build
from ..onebot import MessageEvent, OneBotError
from ..persona import build_system_prompt, effective_interests, effective_traits, load_persona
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
REFLECT_BACKOFF_SECONDS = 1800
REFLECT_BACKOFF_MAX = 6 * 3600
REFLECT_FALLBACK_AFTER = 3
from ..brain_mind import Any, DialoguePlanner, IntentGate, Path, _llm_module, datetime, effective_interests, effective_traits, health_watch, log, parse_iso, threading, time, timedelta


class MindSelf:

    def restart_self(self, reason: str = "", delay: float = 8.0, dry_run: bool = False) -> dict[str, Any]:
        """改完自己的代码后重启，让新代码真的生效。

        不硬杀自己：先派一个独立进程（脱离本进程树，DSH 重启也不会带走）等一会儿再
        `launcher.py --start`，然后本进程照常退出。启动器起来后会核对 pending_verify，
        新代码要是起不来，它会自动回滚最近一次备份再拉起来。
        dry_run=True 只回一份"打算怎么重启"，不真的派进程、不退出（测试用）。
        """
        import os as _os
        import subprocess as _sp
        import sys as _sys

        # 2026-11-15 拆包后这里是 deepseek_qq/mind_parts/self.py：
        # 项目根在往上三层（拆包前在 brain_mind.py 时是 parents[1]）。
        root = Path(__file__).resolve().parents[2]
        if not (root / "launcher.py").exists():
            root = Path(__file__).resolve().parents[1]
        launcher = root / "launcher.py"
        helper = root / "tools" / "self_restart_helper.py"
        if not launcher.exists() or not helper.exists():
            return {"ok": False, "error": "找不到 launcher.py / self_restart_helper.py，不能自杀重启"}
        py = Path(_sys.executable)
        cand = py.with_name("pythonw.exe")
        pyw = cand if cand.exists() else py
        wait = int(max(6.0, delay)) + 20
        # 放哨进程：等旧进程退干净 → 拉 launcher --start → 盯面板是否真的回来，不行重试三轮
        cmd = [str(pyw), str(helper), "--wait", str(wait), "--python", str(pyw), "--tries", "3"]
        if dry_run:
            return {"ok": True, "dry_run": True, "launcher": str(launcher),
                    "helper": str(helper), "python": str(pyw), "cmd": cmd}
        flags = 0
        for name in ("DETACHED_PROCESS", "CREATE_NO_WINDOW", "CREATE_NEW_PROCESS_GROUP"):
            flags |= getattr(_sp, name, 0)
        try:
            _sp.Popen(
                cmd, cwd=str(root), creationflags=flags, close_fds=True,
                stdin=_sp.DEVNULL, stdout=_sp.DEVNULL, stderr=_sp.DEVNULL,
            )
        except Exception as exc:  # noqa: BLE001
            log.warning("派重启进程失败：%s", exc)
            return {"ok": False, "error": str(exc)}

        def _bye() -> None:
            time.sleep(max(2.0, delay))
            try:
                self._save_state()
            except Exception:  # noqa: BLE001
                # 这里吞掉等于"重启前的那点记忆悄悄丢了"，至少留个堆栈
                log.exception("自重启前保存 state 失败（记忆可能丢一点）")
            log.info("她自己重启（%s），%.0f 秒后由放哨的进程拉起", reason[:40], delay)
            _os._exit(0)

        try:
            self.act_bus().emit(
                "restart",
                object=reason[:60] or "自己重启",
                result="ok",
                summary=f"决定重启一下自己：{reason[:40] or '没写原因'}",
                source="restart_self",
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("自重启没记进总线：%s", exc)
        threading.Thread(target=_bye, name="self-restart", daemon=True).start()
        return {"ok": True, "restart_in": max(2.0, delay), "reason": reason[:80]}
    def _after_self_edit(self, out: dict[str, Any], intent: str) -> dict[str, Any]:
        """她改完代码后的收尾：导入自检 → 不过就回滚 → 过了就重启让功能生效。"""
        report: dict[str, Any] = {}
        changed = [c for c in (out.get("changed") or []) if c]
        py_files = [c for c in changed if str(c).endswith(".py")]
        if py_files:
            smoke = self.self_dev.smoke(py_files)
            report["smoke"] = smoke
            if not smoke.get("ok"):
                rollback = self.self_dev.rollback()
                self.self_dev.clear_pending()
                report["rollback"] = rollback
                log.warning("改完导入炸了，已回滚：%s", str(smoke.get("error"))[:120])
                # 2026-11-16：不回滚细节/报错原文给主人看（里面有 traceback 片段）。
                # 只留一句查表人话，让她显得真实但不暴露后台。
                if self.owner_qq:
                    from .. import state_lines
                    self._send_plain(self.owner_qq, state_lines.pick("failed"))
                return report
        want_restart = bool(changed) and bool(self.cfg.get("bot.self_dev.auto_restart", True))
        if want_restart or self.self_dev.pending_restart():
            reason = f"self-edit: {intent[:60]}"
            note = self.self_dev.request_restart(reason)
            report["restart"] = note
            self._pending_restart = reason
        return report
    def _apply_restart_if_due(self, now: datetime | None = None) -> dict[str, Any]:
        """有"该重启了"的请求就执行。带冷却，防止她连环重启把自己憋死。"""
        dev = getattr(self, "self_dev", None)
        if dev is None:
            return {}
        req = dev.take_restart()
        if not req:
            return {}
        if not self.cfg.get("bot.self_dev.auto_restart", True):
            return {"skipped": "auto_restart 关着，不自动重启"}
        now = now or datetime.now()
        cooldown = float(self.cfg.get("bot.self_dev.restart_cooldown_minutes", 15))
        last = parse_iso(self.store.state.get("self_restart_at"))
        if last and (now - last) < timedelta(minutes=cooldown):
            return {"skipped": f"重启冷却中（{cooldown:.0f} 分钟一次）"}
        self.store.state["self_restart_at"] = now.isoformat(timespec="seconds")
        self._save_state()
        delay = float(self.cfg.get("bot.self_dev.restart_delay", 8))
        log.info("她要求重启生效：%s", str(req.get("reason") or "")[:60])
        out = self.restart_self(str(req.get("reason") or "自修改"), delay=delay)
        if not out.get("ok"):
            log.warning("重启没派成：%s", out.get("error"))
            if self.owner_qq:
                self._send_plain(self.owner_qq, "我想重启让新代码生效，但没派成，等下再试。")
        return out
    def _build_brain_llm(self) -> Any:
        """规划/思考用的实例：跟主模型同一条上游（key/base/model 全由 deepseek.* 决定）。

        brain.* 只保留"这次要多少 token、想不想思考"这类调用参数，
        不再单独配 apikey / 上游 —— 免得同一个她跑在两家上游上。
        """
        cfg_brain = self.cfg.get("brain", {}) or {}
        if not cfg_brain.get("enabled", True):
            return self.llm
        try:
            from .. import llm_factory

            llm = llm_factory.build(
                self.cfg,
                purpose="brain",
                temperature=0.2,
                max_tokens=int(cfg_brain.get("max_tokens") or 2600),
                timeout=int(cfg_brain.get("timeout") or 60),
                thinking=str(cfg_brain.get("thinking") or "").strip() or None,
                reasoning_effort=str(cfg_brain.get("reasoning_effort") or "").strip() or None,
            )
            llm.monitor = getattr(self, "token_monitor", None)
            return llm
        except Exception as exc:  # noqa: BLE001
            log.warning("大脑模型初始化失败，回退主模型：%s", exc)
            return self.llm
    def brain_status(self) -> dict[str, Any]:
        cfg_brain = self.cfg.get("brain", {}) or {}
        # 现在上游以大肥鱼主配置为准，脑子这份不再自己配 key
        try:
            from ..llm_factory import endpoint

            ep = endpoint(self.cfg)
        except Exception as _e198:  # noqa: BLE001
            safe_errors.handle("mind_parts/self.brain_status", _e198)
            ep = {"api_key": "", "base_url": "", "model": ""}
        configured = bool(ep.get("api_key"))
        return {
            "enabled": bool(cfg_brain.get("enabled", True)),
            "configured": configured,
            "follows_primary": True,
            "primary_base_url": ep.get("base_url"),
            "primary_model": ep.get("model"),
            "using_fallback": self.brain_llm is self.llm,
            # 这两个字段现在是"它实际在用的上游"，= 主配置（不再是脑子自己那份）
            "base_url": ep.get("base_url") or "",
            "model": ep.get("model") or "",
            "max_tokens": int(cfg_brain.get("max_tokens") or 0),
        }
    def configure_brain_model(self, data: dict[str, Any]) -> dict[str, Any]:
        if "enabled" in data:
            self.cfg.set("brain.enabled", bool(data.get("enabled")))
        # 上游以大肥鱼主配置为准：这里给 key/接口/模型，就写到 deepseek.*（不再存 brain.*）
        from .. import llm_factory

        key = str(data.get("api_key") or "").strip()
        if key and key != "******":
            self.cfg.set("deepseek.api_key", key)
            llm_factory.apply(self, api_key=key)
        for field in ("base_url", "model"):
            value = str(data.get(field) or "").strip()
            if value:
                self.cfg.set(f"deepseek.{field}", value)
                llm_factory.apply(self, **{field: value})
        for field in ("max_tokens", "timeout"):
            if data.get(field):
                self.cfg.set(f"brain.{field}", int(data.get(field)))
        self.cfg.save()
        self.brain_llm = self._build_brain_llm()
        self.intent_gate = IntentGate(self.brain_llm)
        self.dialogue_planner = DialoguePlanner(self.brain_llm)
        return self.brain_status()
    def token_monitor_tick(self, now: datetime | None = None) -> None:
        notice = self.token_monitor.consume_notice()
        if not notice or not self.owner_qq:
            return
        try:
            self.token_monitor.apply_runtime_fixes(self.llm)
        except Exception as _e242:  # noqa: BLE001
            safe_errors.handle("mind_parts/self.token_monitor_tick", _e242)
            pass
        triggers = "；".join(notice.get("triggers") or [])
        fixes = "；".join(notice.get("fixes") or []) or "已暂停模型调用"
        message = (
            "【Token 监控】检测到异常，已自动停止模型调用。\n"
            f"原因：{triggers[:260]}\n"
            f"处理：{fixes[:160]}\n"
            f"恢复时间：{notice.get('until') or '稍后'}\n"
            "控制台「设置 → Token 统计」可查看详情并手动恢复。"
        )
        try:
            self.onebot.send_private(self.owner_qq, message)
        except Exception:  # noqa: BLE001
            log.warning("Token 监控通知发送失败", exc_info=True)
    def status(self) -> dict[str, Any]:
        login = self.onebot.login_info()
        tasks_dir = self.cfg.data_dir / "tasks"
        sticker_dir = self.cfg.data_dir / "stickers"
        collected = sticker_dir / "collected"
        return {
            "ok": True,
            "persona": self.persona.get("name"),
            "identity": self.persona.get("identity"),
            "llm": getattr(self.llm, "name", "unknown"),
            "model": self.cfg.get("deepseek.model"),
            "owner_qq": self.owner_qq,
            "owner_name": self.owner_name,
            "onebot": login,
            "summary": self.store.summary(),
            "location": self.persona.get("location") or {},
            "knowledge": self.knowledge.stats(),
            "skills": len(self.skills.list()),
            "blocked_bots": len(self.store.state.get("blocked_bots") or {}),
            "group_rate": self.cfg.get("bot.group_rate", {}) or {},
            "human": self._human_state(),
            "sleep": self._sleep_status(),
            "environment": self.store.state.get("environment") or {},
            "qzone": {
                "enabled": bool((self.cfg.get("bot.qzone", {}) or {}).get("enabled", True)),
                "last": self.store.state.get("qzone") or {},
                "count": len(self.qzone_posts()),
            },
            "activity": self.store.state.get("activity")
            or {"kind": "idle", "label": "在发呆", "place": "desk"},
            "proactive_enabled": bool(self.cfg.get("bot.proactive.enabled", True)),
            "moments_enabled": bool(self.cfg.get("bot.moments.enabled", True)),
            "learning_enabled": bool(self.cfg.get("bot.learning.enabled", True)),
            "web_enabled": bool(self.cfg.get("bot.web.enabled", True)),
            "vision_enabled": bool(self.cfg.get("bot.vision.enabled", True)),
            "comfort": self.comfort_status(),
            "token_guard": self.token_monitor.status(),
            "agency": self.agency.status(),
            "catch_up": self.catch_up.status(),
            "human_brain": self.human_brain.status(),
            "brain_model": self.brain_status(),
            "llm_health": _llm_module.health(),
            "quiet_hours": self.cfg.get("bot.proactive.quiet_hours"),
            "moment_at": self.cfg.get("bot.moments.daily_at"),
            "traits": effective_traits(self.persona, self.store.state),
            "base_traits": self.persona.get("traits") or {},
            "trait_drift": self.store.state.get("trait_drift") or {},
            "interests": effective_interests(self.persona, self.store.state),
            "learned_interests": self.store.state.get("learned_interests") or [],
            "value_note": self.store.state.get("value_note") or "",
            "love_anchor": self.persona.get("love_anchor") or "",
            "people_count": len(self.store.people.people),
            "tasks_count": len(list(tasks_dir.glob("*.md"))) if tasks_dir.exists() else 0,
            "sticker_count": sum(
                1 for p in sticker_dir.rglob("*")
                if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp")
            ) if sticker_dir.exists() else 0,
            "sticker_collected": sum(
                1 for p in collected.glob("*")
                if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp")
            ) if collected.exists() else 0,
            "proxy_count": len(self.store.state.get("proxy_chats") or {}),
            "autonomy": self.cfg.get("bot.autonomy") or {},
            "permissions": {
                "allow_other_private": bool(self.cfg.get("bot.allow_other_private", True)),
                "friend_auto_accept": bool(self.cfg.get("bot.friend_auto_accept", True)),
                "group_invite_auto_accept": bool(self.cfg.get("bot.group_invite_auto_accept", True)),
                "group_reply_all": bool(self.cfg.get("bot.group_reply_all", True)),
                "group_reply_chance": float(self.cfg.get("bot.group_reply_chance", 0.15)),
                "group_engaged_minutes": float(self.cfg.get("bot.group_engaged_minutes", 5)),
            },
        }
    def _health(self):
        """健康上报器（和定时巡检共用一份，见 health_watch.shared）。"""
        inst = getattr(self, "_health_watch", None)
        if inst is None:
            inst = health_watch.shared(
                self.cfg.get("bot.health_watch", {}) or {}, self.store, llm_module=llm,
            )
            self._health_watch = inst
        return inst
