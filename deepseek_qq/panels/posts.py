"""`do_POST` 的处理函数（2026-11-15 第 14 批）。

原来 `Handler.do_POST` 里一条 200 行的 if/elif 长链，56 条分支全手写 —— 路由表和代码两处清单，
必有漏（`EXTRA_GET` 手抄漏一条就是 404 且一声不响）。这里把分支逐条搬成方法，用 `POST_HANDLERS`
一张字典做唯一清单；`server.py` 只剩"查表 → 404"。

约束：只搬逻辑，不顺手改行为。方法签名统一 `(self, data: dict) -> None`，
返回靠 `self._json(...)`（与 GET 侧一致）。
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger("deepseek_qq.panels.posts")

POST_HANDLERS: dict[str, str] = {
    "/api/send": "_post_send",
    "/api/moment": "_post_moment",
    "/api/surprise": "_post_surprise",
    "/api/proactive": "_post_proactive",
    "/api/moments-toggle": "_post_moments_toggle",
    "/api/learning-toggle": "_post_learning_toggle",
    "/api/mute": "_post_mute",
    "/api/sleep": "_post_sleep",
    "/api/test": "_post_test",
    "/api/memory/hub/consolidate": "_post_memory_hub_consolidate",
    "/api/mind/tick": "_post_mind_tick",
    "/api/self-dev/action": "_post_self_dev_action",
    "/api/qq-status": "_post_qq_status",
    "/api/trace/rerun": "_post_trace_rerun",
    "/api/ledger/action": "_post_ledger_action",
    "/api/diary/write": "_post_diary_write",
    "/api/capability/action": "_post_capability_action",
    "/api/bili/note-action": "_post_bili_note_action",
    "/api/bili/follow-action": "_post_bili_follow_action",
    "/api/diary/generate": "_post_diary_generate",
    "/api/log/clear": "_post_log_clear",
    "/api/stickers/action": "_post_stickers_action",
    "/api/pond/run": "_post_pond_run",
    "/api/bili-voice": "_post_bili_voice",
    "/api/voice": "_post_voice",
    "/api/game-mode": "_post_game_mode",
    "/api/pet": "_post_pet_switch",
    "/api/memory/bank/action": "_post_memory_bank_action",
    "/api/learn/digest": "_post_learn_digest",
    "/api/quit": "_post_quit",
    "/api/avatar/random": "_post_avatar_random",
    "/api/memory/reflect": "_post_memory_reflect",
    "/api/memory/core": "_post_memory_core",
    "/api/memory/forget": "_post_memory_forget",
    "/api/self-dev/progress": "_post_self_dev_progress",
    "/api/outbox": "_post_outbox",
    "/api/bili-feed": "_post_bili_feed",
    "/api/permissions": "_post_permissions",
    "/api/other-chat": "_post_other_chat",
    "/api/friend-plans": "_post_friend_plans",
    "/api/blocked-bots": "_post_blocked_bots",
    "/api/attitudes": "_post_attitudes",
    "/api/conversation/send": "_post_conversation_send",
    "/api/group-social": "_post_group_social",
    "/api/people/important": "_post_people_important",
    "/api/comfort": "_post_comfort",
    "/api/comfort/analyze": "_post_comfort_analyze",
    "/api/stickers/upload": "_post_stickers_upload",
    "/api/stickers/delete": "_post_stickers_delete",
    "/api/stickers/toggle": "_post_stickers_toggle",
    "/api/comfort/stop": "_post_comfort_stop",
    "/api/comfort/clear": "_post_comfort_clear",
    "/api/token-guard/reset": "_post_token_guard_reset",
    "/api/token-guard/action": "_post_token_guard_action",
    "/api/qzone/refresh": "_post_qzone_refresh",
    "/api/qzone/settings": "_post_qzone_settings",
    "/api/system/start": "_post_system_start",
    "/api/model": "_post_model",
    "/api/brain-model": "_post_brain_model",
    "/api/model/test": "_post_model_test",
    "/api/config": "_post_config",
    "/api/proxies/end": "_post_proxies_end",
    "/api/stickers/collect": "_post_stickers_collect",
    "/api/tasks/delete": "_post_tasks_delete",
    "/api/action": "_post_action",
    "/api/self-edit/propose": "_post_self_edit_propose",
    "/api/self-edit/apply": "_post_self_edit_propose",
    "/api/self-edit/rollback": "_post_self_edit_propose",
}


class PanelPosts:
    """56 条 POST 路由（全部走 POST_HANDLERS，别再单写 elif）。"""

    EXTRA_POST = tuple(POST_HANDLERS)

    def _post_send(self, data: dict, path: str = "") -> None:
        """POST /api/send（2026-11-15 从 server.do_POST 搬来）。"""
        text = str(data.get("text") or "").strip()
        try:
            gid = int(data.get("group_id") or 0) or None
        except (TypeError, ValueError):
            gid = None
        self._json(self.app.brain.manual_send(
            text, voice=bool(data.get("voice")), group_id=gid
        ))

    def _post_moment(self, data: dict, path: str = "") -> None:
        """POST /api/moment（2026-11-15 从 server.do_POST 搬来）。"""
        content = str(data.get("content") or "").strip() or None
        # 面板是他自己点的，越过每日限额
        self._json(self.app.brain.publish_moment(content, force=True))

    def _post_surprise(self, data: dict, path: str = "") -> None:
        """POST /api/surprise（2026-11-15 从 server.do_POST 搬来）。"""
        self._json({"ok": self.app.brain.surprise_owner()})

    def _post_proactive(self, data: dict, path: str = "") -> None:
        """POST /api/proactive（2026-11-15 从 server.do_POST 搬来）。"""
        enabled = bool(data.get("enabled"))
        self.app.cfg.set("bot.proactive.enabled", enabled)
        self.app.cfg.save()
        self._json({"ok": True, "enabled": enabled})

    def _post_moments_toggle(self, data: dict, path: str = "") -> None:
        """POST /api/moments-toggle（2026-11-15 从 server.do_POST 搬来）。"""
        enabled = bool(data.get("enabled"))
        self.app.cfg.set("bot.moments.enabled", enabled)
        self.app.cfg.save()
        self._json({"ok": True, "enabled": enabled})

    def _post_learning_toggle(self, data: dict, path: str = "") -> None:
        """POST /api/learning-toggle（2026-11-15 从 server.do_POST 搬来）。"""
        enabled = bool(data.get("enabled"))
        self.app.cfg.set("bot.learning.enabled", enabled)
        self.app.cfg.save()
        self._json({"ok": True, "enabled": enabled})

    def _post_mute(self, data: dict, path: str = "") -> None:
        """POST /api/mute（2026-11-15 从 server.do_POST 搬来）。"""
        minutes = int(data.get("minutes") or 60)
        until = datetime.now() + timedelta(minutes=minutes)
        self.app.store.state["muted_until"] = until.isoformat(timespec="seconds")
        self.app.store.save_state()
        self._json({"ok": True, "until": until.isoformat(timespec="seconds")})

    def _post_sleep(self, data: dict, path: str = "") -> None:
        """POST /api/sleep（2026-11-15 从 server.do_POST 搬来）。"""
        action = str(data.get("action") or "").strip().lower()
        if action == "wake":
            self._json({"ok": True, "sleep": self.app.brain.manual_wake()})
        elif action == "sleep":
            hours_raw = data.get("hours")
            hours = float(hours_raw) if hours_raw not in (None, "", 0) else None
            self._json({"ok": True, "sleep": self.app.brain.manual_sleep(hours=hours)})
        elif action == "status":
            self._json({"ok": True, "sleep": self.app.brain._sleep_status()})
        else:
            self._json({"ok": False, "error": "action must be sleep/wake/status"}, 400)

    def _post_test(self, data: dict, path: str = "") -> None:
        """POST /api/test（2026-11-15 从 server.do_POST 搬来）。"""
        text = str(data.get("text") or "在吗").strip()
        self._json(self.app.brain.preview_reply(text))

    def _post_memory_hub_consolidate(self, data: dict, path: str = "") -> None:
        """POST /api/memory/hub/consolidate（2026-11-15 从 server.do_POST 搬来）。"""
        self._json({"ok": True, "result": self.app.brain.memory_hub_tick()})

    def _post_mind_tick(self, data: dict, path: str = "") -> None:
        """POST /api/mind/tick（2026-11-15 从 server.do_POST 搬来）。"""
        self._json({"ok": True, "result": self.app.brain.mind_tick(force=True)})

    def _post_self_dev_action(self, data: dict, path: str = "") -> None:
        """POST /api/self-dev/action（2026-11-15 从 server.do_POST 搬来）。"""
        self._self_dev_action(data)

    def _post_qq_status(self, data: dict, path: str = "") -> None:
        """POST /api/qq-status（2026-11-15 从 server.do_POST 搬来）。"""
        self._qq_status(data)

    def _post_stickers_action(self, data: dict, path: str = "") -> None:
        """POST /api/stickers/action（2026-11-15 从 server.do_POST 搬来）。"""
        self._stickers_action(data)

    def _post_pond_run(self, data: dict, path: str = "") -> None:
        """POST /api/pond/run（2026-11-15 从 server.do_POST 搬来）。"""
        self._pond_run(data)

    def _post_bili_voice(self, data: dict, path: str = "") -> None:
        """POST /api/bili-voice（2026-11-15 从 server.do_POST 搬来）。"""
        self._bili_voice(data)

    def _post_voice(self, data: dict, path: str = "") -> None:
        """POST /api/voice（2026-11-15 从 server.do_POST 搬来）。"""
        self._voice_action(data)

    def _post_game_mode(self, data: dict, path: str = "") -> None:
        """POST /api/game-mode（2026-11-15 从 server.do_POST 搬来）。"""
        self._game_mode_action(data)

    def _post_pet_switch(self, data: dict, path: str = "") -> None:
        """POST /api/pet：显示/隐藏、过来/回去，或 toggle。"""
        body = getattr(self.app.brain, "pet_body", None)
        if body is None:
            self._json({"ok": False, "error": "身体层没接上"})
            return
        action = str(data.get("action") or "").strip().lower()
        if action in ("possess", "抢鼠标", "附身", "mischief", "捣乱", "release", "松手", "放开"):
            self._json({"ok": False, "error": "这个功能已经删了。"})
            return
        if action in ("come", "过来"):
            self._json(body.come_here())
            return
        if action in ("corner", "回去", "回去角落"):
            self._json(body.go_corner())
            return
        if action in ("show", "显示", "开"):
            self._json(body.set_visible(True))
            return
        if action in ("hide", "隐藏", "关"):
            self._json(body.set_visible(False))
            return
        if action in ("pet", "pethead", "touch", "摸摸", "摸头", "摸摸头", "抚摸"):
            self._json(body.pet_head(
                source=str(data.get("source") or "dsh-pet"),
                kind=str(data.get("kind") or "tap"),
                duration_ms=int(data.get("duration_ms") or 0),
            ))
            return
        if action in ("ask", "ask_pet", "求摸", "要摸"):
            self._json(body.maybe_ask_for_pet(force=True, reason="dashboard"))
            return
        if action in ("refresh", "status", "状态"):
            self._json(body.presence())
            return
        if "visible" in data:
            on = bool(data.get("visible"))
        elif "toggle" in data or action in ("toggle", "开关", "切换"):
            on = not body.visible()
        else:
            on = not body.visible()
        result = body.set_visible(on)
        self._json(result)

    def _post_memory_bank_action(self, data: dict, path: str = "") -> None:
        """POST /api/memory/bank/action（2026-11-15 从 server.do_POST 搬来）。"""
        self._memory_bank_action(data)

    def _post_learn_digest(self, data: dict, path: str = "") -> None:
        """POST /api/learn/digest（2026-11-15 从 server.do_POST 搬来）。"""
        self._learn_digest_probe(data)

    def _post_quit(self, data: dict, path: str = "") -> None:
        """POST /api/quit（2026-11-15 从 server.do_POST 搬来）。"""
        self._json({"ok": True, "bye": "正在退出"})
        self._schedule_quit()
        return

    def _post_avatar_random(self, data: dict, path: str = "") -> None:
        """POST /api/avatar/random（2026-11-15 从 server.do_POST 搬来）。"""
        changed = self.app.brain.maybe_change_avatar(force=True)
        self._json(
            {
                "ok": changed,
                "current": self.app.store.state.get("current_avatar"),
            }
        )

    def _post_memory_reflect(self, data: dict, path: str = "") -> None:
        """POST /api/memory/reflect（2026-11-15 从 server.do_POST 搬来）。"""
        changed = self.app.brain.reflect_if_due(force=True)
        self._json(
            {
                "ok": True,
                "changed": changed,
                "stats": self.app.store.bank.stats(),
            }
        )

    def _post_memory_core(self, data: dict, path: str = "") -> None:
        """POST /api/memory/core（2026-11-15 从 server.do_POST 搬来）。"""
        text = str(data.get("text") or "").strip()
        added = self.app.store.bank.add_core(text, reason="控制台置顶")
        self._json({"ok": True, "added": added})

    def _post_memory_forget(self, data: dict, path: str = "") -> None:
        """POST /api/memory/forget（2026-11-15 从 server.do_POST 搬来）。"""
        keyword = str(data.get("keyword") or "").strip()
        self._json({"ok": True, "removed": self.app.store.bank.forget(keyword)})

    def _post_self_dev_progress(self, data: dict, path: str = "") -> None:
        """POST /api/self-dev/progress（2026-11-15 从 server.do_POST 搬来）。"""
        action = str(data.get("action") or "").strip()
        if action == "dismiss":
            self._json({"ok": True, **self.app.brain.build_progress.dismiss()})
        else:
            self._json({"ok": True, **self.app.brain.build_progress.snapshot()})

    def _post_outbox(self, data: dict, path: str = "") -> None:
        """POST /api/outbox（2026-11-15 从 server.do_POST 搬来）。"""
        self._outbox(data)

    def _post_bili_feed(self, data: dict, path: str = "") -> None:
        """POST /api/bili-feed（2026-11-15 从 server.do_POST 搬来）。"""
        self._bili_feed(data)

    def _post_permissions(self, data: dict, path: str = "") -> None:
        """POST /api/permissions（2026-11-15 从 server.do_POST 搬来）。"""
        cfg = self.app.cfg
        for key in (
            "allow_other_private",
            "friend_auto_accept",
            "group_invite_auto_accept",
            "group_join_auto_accept",
            "group_reply_all",
            "people_learning",
        ):
            if key in data:
                cfg.set(f"bot.{key}", bool(data[key]))
        if "people_learning" in data:
            cfg.set("bot.people_learning", bool(data["people_learning"]))
        if "self_edit_auto" in data:
            cfg.set("bot.self_edit.auto_apply", bool(data["self_edit_auto"]))
        if isinstance(data.get("voice_guard"), dict):
            current = dict(cfg.get("bot.voice_guard") or {})
            current.update({k: v for k, v in data["voice_guard"].items() if k in
                           ("enabled", "max_kaomoji", "max_actions", "max_chars", "log")})
            cfg.set("bot.voice_guard", current)
        if "curiosity_enabled" in data:
            current = dict(cfg.get("bot.curiosity") or {})
            current["enabled"] = bool(data["curiosity_enabled"])
            cfg.set("bot.curiosity", current)
        if "curiosity_max_per_day" in data:
            current = dict(cfg.get("bot.curiosity") or {})
            current["max_per_day"] = int(data["curiosity_max_per_day"])
            cfg.set("bot.curiosity", current)
        if "curiosity_interval_hours" in data:
            current = dict(cfg.get("bot.curiosity") or {})
            current["interval_hours"] = float(data["curiosity_interval_hours"])
            cfg.set("bot.curiosity", current)
        for key in ("group_reply_chance", "group_cooldown_minutes", "group_engaged_minutes"):
            if key in data:
                cfg.set(f"bot.{key}", float(data[key]))
        if "mention_free_member_limit" in data or "mention_base_chance" in data:
            gate = dict(cfg.get("bot.group_mention_gate") or {})
            if "mention_free_member_limit" in data:
                gate["free_member_limit"] = max(0, min(100, int(data["mention_free_member_limit"])))
            if "mention_base_chance" in data:
                gate["base_chance"] = max(0.0, min(1.0, float(data["mention_base_chance"])))
            cfg.set("bot.group_mention_gate", gate)
        if "group_hourly_limit" in data or "group_daily_limit" in data:
            rate = dict(cfg.get("bot.group_rate") or {})
            if "group_hourly_limit" in data:
                rate["max_per_hour"] = max(0, min(100, int(data["group_hourly_limit"])))
            if "group_daily_limit" in data:
                rate["max_per_day"] = max(0, min(1000, int(data["group_daily_limit"])))
            cfg.set("bot.group_rate", rate)
        if "group_humanize" in data:
            current = dict(cfg.get("bot.group_humanize") or {})
            current["enabled"] = bool(data["group_humanize"])
            cfg.set("bot.group_humanize", current)
        if "vision_enabled" in data:
            cfg.set("bot.vision.enabled", bool(data["vision_enabled"]))
        if "stickers_auto_collect" in data:
            current = dict(cfg.get("bot.stickers") or {})
            current["auto_collect"] = bool(data["stickers_auto_collect"])
            cfg.set("bot.stickers", current)
        if isinstance(data.get("autonomy"), dict):
            current = dict(cfg.get("bot.autonomy") or {})
            current.update(data["autonomy"])
            cfg.set("bot.autonomy", current)
        if isinstance(data.get("group_turn"), dict):
            cur = dict(cfg.get("bot.group_turn") or {})
            got = data["group_turn"]
            if "enabled" in got:
                cur["enabled"] = bool(got["enabled"])
            if "stranger_need_known" in got:
                cur["stranger_need_known"] = bool(got["stranger_need_known"])
            if "gap_seconds" in got:
                cur["gap_seconds"] = max(0, min(120, int(float(got["gap_seconds"]))))
            if "step1_chance" in got:
                cur["step1_chance"] = max(0.0, min(1.0, float(got["step1_chance"])))
            if "insert_per_hour" in got:
                cur["insert_per_hour"] = max(0, min(30, int(float(got["insert_per_hour"]))))
            if "max_inserts_per_circle" in got:
                cur["max_inserts_per_circle"] = max(0, min(6, int(float(
                    got["max_inserts_per_circle"]))))
            cfg.set("bot.group_turn", cur)
        cfg.save()
        self._json({"ok": True, **self._permission_data()})

    def _post_other_chat(self, data: dict, path: str = "") -> None:
        """POST /api/other-chat（2026-11-15 从 server.do_POST 搬来）。"""
        self._update_other_chat(data)

    def _post_friend_plans(self, data: dict, path: str = "") -> None:
        """POST /api/friend-plans（2026-11-15 从 server.do_POST 搬来）。"""
        self._update_friend_plans(data)

    def _post_blocked_bots(self, data: dict, path: str = "") -> None:
        """POST /api/blocked-bots（2026-11-15 从 server.do_POST 搬来）。"""
        self._update_blocked_bots(data)

    def _post_attitudes(self, data: dict, path: str = "") -> None:
        """POST /api/attitudes（2026-11-15 从 server.do_POST 搬来）。"""
        self._update_attitude(data)

    def _post_conversation_send(self, data: dict, path: str = "") -> None:
        """POST /api/conversation/send（2026-11-15 从 server.do_POST 搬来）。"""
        self._send_conversation(data)

    def _post_group_social(self, data: dict, path: str = "") -> None:
        """POST /api/group-social（2026-11-15 从 server.do_POST 搬来）。"""
        self._update_group_social(data)

    def _post_people_important(self, data: dict, path: str = "") -> None:
        """POST /api/people/important（2026-11-15 从 server.do_POST 搬来）。"""
        self._update_important_person(data)

    def _post_comfort(self, data: dict, path: str = "") -> None:
        """POST /api/comfort（2026-11-15 从 server.do_POST 搬来）。"""
        self._comfort_send(data)

    def _post_comfort_analyze(self, data: dict, path: str = "") -> None:
        """POST /api/comfort/analyze（2026-11-15 从 server.do_POST 搬来）。"""
        self._comfort_analyze(data)

    def _post_stickers_upload(self, data: dict, path: str = "") -> None:
        """POST /api/stickers/upload（2026-11-15 从 server.do_POST 搬来）。"""
        self._stickers_upload(data)

    def _post_stickers_delete(self, data: dict, path: str = "") -> None:
        """POST /api/stickers/delete（2026-11-15 从 server.do_POST 搬来）。"""
        self._stickers_delete(data)

    def _post_stickers_toggle(self, data: dict, path: str = "") -> None:
        """POST /api/stickers/toggle（2026-11-15 从 server.do_POST 搬来）。"""
        self._stickers_toggle(data)

    def _post_comfort_stop(self, data: dict, path: str = "") -> None:
        """POST /api/comfort/stop（2026-11-15 从 server.do_POST 搬来）。"""
        self._comfort_stop(data)

    def _post_comfort_clear(self, data: dict, path: str = "") -> None:
        """POST /api/comfort/clear（2026-11-15 从 server.do_POST 搬来）。"""
        self._comfort_clear(data)

    def _post_token_guard_reset(self, data: dict, path: str = "") -> None:
        """POST /api/token-guard/reset（2026-11-15 从 server.do_POST 搬来）。"""
        self.app.brain.token_monitor.reset()
        self._json({"ok": True, "guard": self.app.brain.token_monitor.status()})

    def _post_token_guard_action(self, data: dict, path: str = "") -> None:
        """POST /api/token-guard/action（2026-11-15 从 server.do_POST 搬来）。"""
        action = str(data.get("action") or "").strip()
        monitor = self.app.brain.token_monitor
        if action == "today":
            monitor.allow_for(until_today=True)
        elif action == "hour":
            monitor.allow_for(minutes=60)
        elif action == "trip":
            monitor.manual_trip()
        elif action == "reset":
            monitor.reset()
        else:
            self._json({"ok": False, "error": "action 必须是 today/hour/trip/reset"}, 400)
            return
        self._json({"ok": True, "guard": monitor.status()})

    def _post_qzone_refresh(self, data: dict, path: str = "") -> None:
        """POST /api/qzone/refresh（2026-11-15 从 server.do_POST 搬来）。"""
        self._json(self.app.brain.qzone_tick(force=True))

    def _post_qzone_settings(self, data: dict, path: str = "") -> None:
        """POST /api/qzone/settings（2026-11-15 从 server.do_POST 搬来）。"""
        self._update_qzone(data)

    def _post_system_start(self, data: dict, path: str = "") -> None:
        """POST /api/system/start（2026-11-15 从 server.do_POST 搬来）。"""
        self._start_system()

    def _post_model(self, data: dict, path: str = "") -> None:
        """POST /api/model（2026-11-15 从 server.do_POST 搬来）。"""
        self._update_model(data)

    def _post_brain_model(self, data: dict, path: str = "") -> None:
        """POST /api/brain-model（2026-11-15 从 server.do_POST 搬来）。"""
        self._update_brain_model(data)

    def _post_model_test(self, data: dict, path: str = "") -> None:
        """POST /api/model/test（2026-11-15 从 server.do_POST 搬来）。"""
        self._test_model(data)

    def _post_config(self, data: dict, path: str = "") -> None:
        """POST /api/config（2026-11-15 从 server.do_POST 搬来）。"""
        self._update_config(data)

    def _post_proxies_end(self, data: dict, path: str = "") -> None:
        """POST /api/proxies/end（2026-11-15 从 server.do_POST 搬来）。"""
        qq = str(data.get("qq") or "").strip()
        proxies = self.app.store.state.get("proxy_chats") or {}
        proxies.pop(qq, None)
        self.app.store.state["proxy_chats"] = proxies
        target = self.app.store.state.get("action_target") or {}
        if str(target.get("qq")) == qq:
            self.app.store.state.pop("action_target", None)
        self.app.store.save_state()
        self._json({"ok": True})

    def _post_stickers_collect(self, data: dict, path: str = "") -> None:
        """POST /api/stickers/collect（2026-11-15 从 server.do_POST 搬来）。"""
        url = str(data.get("url") or "").strip()
        message = self.app.brain._collect_from_url(url)
        self._json({"ok": True, "message": message})

    def _post_tasks_delete(self, data: dict, path: str = "") -> None:
        """POST /api/tasks/delete（2026-11-15 从 server.do_POST 搬来）。"""
        name = Path(str(data.get("name") or "")).name
        path = self.app.cfg.data_dir / "tasks" / name
        if name.endswith(".md") and path.exists():
            path.unlink()
            self._json({"ok": True})
        else:
            self._json({"ok": False, "error": "not found"}, 404)

    def _post_action(self, data: dict, path: str = "") -> None:
        """POST /api/action（2026-11-15 从 server.do_POST 搬来）。"""
        kind = str(data.get("action") or "send_private")
        target = str(data.get("target") or "").strip()
        message = str(data.get("message") or "").strip()
        if not target or not message:
            self._json({"ok": False, "error": "target and message required"}, 400)
            return
        if kind == "send_group":
            gid, name_or_error = self.app.brain._resolve_group(target)
            if not gid:
                self._json({"ok": False, "error": name_or_error}, 404)
                return
            self.app.brain.onebot.send_group(gid, message)
        else:
            qq, name_or_error = self.app.brain._resolve_friend(target)
            if not qq:
                self._json({"ok": False, "error": name_or_error}, 404)
                return
            self.app.brain.onebot.send_private(qq, message)
            self.app.brain._enable_proxy(qq, 30)
            self.app.brain._set_active_target(qq, name_or_error or str(qq))
        self._json({"ok": True})

    def _post_self_edit_propose(self, data: dict, path: str = "") -> None:
        """POST /api/self-edit/propose / /api/self-edit/apply / /api/self-edit/rollback（2026-11-15 从 server.do_POST 搬来）。"""
        editor = self.app.brain.self_editor
        if path.endswith("/propose"):
            goal = str(data.get("goal") or "").strip()
            self._json(editor.propose(goal))
        elif path.endswith("/apply"):
            edit_id = str(data.get("id") or "").strip()
            self._json(editor.apply(edit_id))
        else:
            edit_id = str(data.get("id") or "").strip()
            self._json(editor.rollback(edit_id))

    # ---- 2026-11-15 第 14 批：从 server.py 的 EXTRA_POST 搬来（面板里已有同名方法，这里做签名适配）
    def _post_trace_rerun(self, data: dict, path: str = "") -> None:
        self._trace_rerun(data)

    def _post_diary_write(self, data: dict, path: str = "") -> None:
        self._diary_write(data)

    def _post_ledger_action(self, data: dict, path: str = "") -> None:
        self._ledger_action(data)

    def _post_capability_action(self, data: dict, path: str = "") -> None:
        self._capability_action(data)

    def _post_bili_note_action(self, data: dict, path: str = "") -> None:
        self._bili_note_action(data)

    def _post_bili_follow_action(self, data: dict, path: str = "") -> None:
        self._bili_follow_action(data)

    def _post_diary_generate(self, data: dict, path: str = "") -> None:
        """让日记现在写一篇（会调模型，控制台"写日记"按钮用）。"""
        self._json({"ok": True, "result": self.app.brain.diary_tick(force=True)})

    def _post_log_clear(self, data: dict, path: str = "") -> None:
        """清空 data/bot.log（控制台"清日志"按钮用）。"""
        log_path = Path(str(self.app.cfg.get("bot.data_dir", "data"))) / "bot.log"
        try:
            log_path.write_text("", encoding="utf-8")
            self._json({"ok": True})
        except OSError as exc:
            self._json({"ok": False, "error": str(exc)}, 500)
