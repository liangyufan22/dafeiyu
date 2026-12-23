"""她的定时任务：mind 这一域（从 brain_ticks.py 拆出来，方法体未改）。"""
from __future__ import annotations

from .. import safe_errors

from ..brain_ticks import (  # noqa: F401 —— 常量/工具都还在原文件
    Any,
    MessageEvent,
    OneBotError,
    datetime,
    in_quiet_hours,
    log,
    parse_iso,
    random,
    timedelta,
)


class TicksMind:
    """mind 相关的定时任务。"""

    def linker_tick(self, now: datetime | None = None) -> dict[str, Any]:
        """跨系统联动心跳：让情绪、关系、驱力、兴趣互相影响一次。"""
        now = now or datetime.now()
        if self._sleep_active(now):
            return {}
        try:
            from .. import linker

            return linker.synapse(self, now)
        except Exception as exc:  # noqa: BLE001
            log.warning("联动心跳失败：%s", exc)
            return {}

    def _do_surprise(self, now: datetime) -> bool:
        kind = random.choices(("card", "memory"), weights=(8, 2), k=1)[0]
        try:
            if kind == "memory":
                data = self.store.bank.export()
                episodes = data.get("episodes") or []
                if episodes:
                    summary = str(random.choice(episodes).get("summary") or "").strip()
                    if summary:
                        line = "突然想起：" + summary[:160]
                        self.onebot.send_private(self.owner_qq, line)
                        self.store.append_history(
                            self.owner_qq, "assistant", line,
                            proactive=True, name=self.persona.get("name"),
                        )
                        return True
                kind = "card"
            if kind == "card":
                text = random.choice(self.SURPRISE_CARDS)
                path = self.surprises.card(text)
                return self._send_owner_image(path, "给你个小惊喜")
        except Exception as exc:  # noqa: BLE001
            log.warning("小惊喜生成失败：%s", exc)
        return False

    def surprise_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        settings = self.cfg.get("bot.surprises", {}) or {}
        if not settings.get("enabled", True) or not self.owner_qq:
            return False
        if self._sleep_active(now):
            return False
        if in_quiet_hours(now, settings.get("quiet_hours")):
            return False
        self.store.roll_day(now)
        if int(self.store.state["daily"].get("surprise", 0)) >= int(
            settings.get("max_per_day", 2)
        ):
            return False
        last = parse_iso(self.store.state.get("last_surprise_at"))
        if last is None:
            self.store.state["last_surprise_at"] = now.isoformat(timespec="seconds")
            self._save_state()
            return False
        if now - last < timedelta(hours=float(settings.get("min_gap_hours", 4))):
            return False
        last_user = parse_iso(self.store.state.get("last_user_at"))
        if last_user and now - last_user < timedelta(
            minutes=float(settings.get("min_idle_minutes", 25))
        ):
            return False
        if random.random() > float(settings.get("chance", 0.12)):
            return False
        self.store.state["last_surprise_at"] = now.isoformat(timespec="seconds")
        self._set_activity("surprise", "在准备惊喜", "desk")
        ok = self._do_surprise(now)
        if ok:
            self.store.bump("surprise", now)
        self._save_state()
        return ok

    def _surprise_now(self, event: MessageEvent) -> bool:
        self._set_activity("surprise", "在准备惊喜", "desk")
        text = random.choice(self.SURPRISE_CARDS)
        try:
            path = self.surprises.card(text)
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("ticks/mind._surprise_now", exc)
            self._send(event, f"想给你画个小东西，没画出来：{exc}")
            return True
        try:
            self.onebot.send_private_image(self.owner_qq, str(path))
            rel = path.resolve().relative_to(self.cfg.data_dir.resolve()).as_posix()
            if not event.is_group:
                self.store.append_history(event.user_id, "user", event.text, name=event.nickname)
            self.store.append_history(
                event.user_id, "assistant", "给你个小惊喜",
                image=rel, name=self.persona.get("name"),
            )
        except OneBotError as exc:
            self._send(event, f"图片发不出去：{exc}")
        return True

    def surprise_owner(self) -> bool:
        """控制台按钮：直接给她主人掉一张小卡片。"""
        self._set_activity("surprise", "在准备惊喜", "desk")
        try:
            path = self.surprises.card(random.choice(self.SURPRISE_CARDS))
        except Exception as exc:  # noqa: BLE001
            log.warning("小惊喜生成失败：%s", exc)
            return False
        return self._send_owner_image(path, "给你个小惊喜")
