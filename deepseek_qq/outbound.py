# -*- coding: utf-8 -*-
"""唯一的外发裁判：她什么时候可以主动找他说话。

**为什么要有这个模块**

以前每个子系统自己判断"能不能发"：惊喜 tick 看 `in_quiet_hours`，学习 tick 只看
`_sleep_active`，鱼塘报告谁都不看 —— 于是她睡着以后还会给主人发 B 站视频链接
（2026-10-29 凌晨被本人抓到）。这种"各写各的闸"注定漏。

现在所有**主动**外发（B 站分享、鱼塘报告、惊喜、主动找他、说说、安慰素材推送…）
只问这一个函数：`Outbound.check(now, kind)`。
- 能发 → 立刻发；
- 不能发（她在睡 / 安静时段 / 说好别打扰）→ **进 outbox 队列**，醒来或天亮补一句，
  而不是丢或者硬发。

被动回复（用户自己发消息过来）**不走这个闸** —— 他半夜说话，她当然要回。

队列落 `state["outbox"]`，一条条攒着；醒来时 `flush()` 合成**一句话**发出去，
不会一口气吐出十条（那就成机器通报了）。
"""

from __future__ import annotations

from . import safe_errors

import logging
import re
from datetime import datetime, timedelta
from typing import Any

from .brain_util import in_quiet_hours, parse_iso
from .bili_url import BV_RE, URL_RE, SHORT_HOSTS
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
from . import adaptive

log = logging.getLogger(__name__)

# 哪些外发算"主动"：这些一律要过闸
ACTIVE_KINDS = ("bili_share", "bili_pond", "surprise", "proactive", "moment",
                "comfort", "greeting", "reminder", "feed_line", "care")

# 重试次数、队列上限、主动长度、补发时限全部由 adaptive 现算；这里不留快照。

# 2026-11-16（实测 13,785 条聊天记录）：
#   339 条主动消息里 89 条带 B 站链接（26.1%），主动均长 50.9 字（比被动还长）。
#   真人分享视频是说一句感受，不会甩 BV 号；主动消息也不该是长篇。
# 所以：分享型主动消息一律不许带链接，且限长（硬顶 35 字、目标 ≤26）。
SHORT_KINDS = ("bili_share", "bili_pond", "proactive", "moment", "feed_line")


def _has_link(text: str) -> bool:
    """带不带链接。正则只从 bili_url 拿，不在这里另写一份（test_bili_url 守这条）。"""
    s = str(text or "")
    if URL_RE.search(s) or BV_RE.search(s):
        return True
    return any(host in s for host in SHORT_HOSTS)


# 醒来补发：超过多久的旧话不再补，由 adaptive 按当前节奏现算。


def _cut_short(text: str, limit: int) -> str:
    """在 limit 字以内找个自然断点收住，不要硬切半句。"""
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    head = s[:limit]
    for mark in ("。", "！", "？", "，", "、"):
        pos = head.rfind(mark)
        if pos >= int(limit * 0.5):
            return head[:pos + 1] if mark in "。！？" else head[:pos]
    return head


def _now(now: datetime | None = None) -> datetime:
    return now or datetime.now()


def _sleep_reason(brain: Any, now: datetime) -> str:
    """她在不在睡；顺便处理"睡到自然醒"的到期。"""
    check = getattr(brain, "_sleep_active", None)
    if callable(check):
        try:
            if check(now):
                return "她在睡"
        except Exception as exc:  # noqa: BLE001
            log.debug("查睡眠状态失败：%s", exc)
    return ""


def _quiet_reason(brain: Any, now: datetime, *, proactive: bool = True) -> str:
    """安静时段（默认 23:30-08:00）—— 他说过这时候别打扰。

    2026-11-16 修：这个闸**只服务主动外发**（见模块 docstring：被动回复不走这里）。
    以前的「他刚说过话 20 分钟内就放行」本意是"他半夜找我我得回"，但因为
    `check()` 只给主动消息用，这条例外实际只放行了**主动**——他熬夜时她整夜都能发，
    实测 0-6 点 36 条主动就是这么来的。现在主动在安静时段**没有例外**；
    例外只在显式 `proactive=False` 时生效。
    """
    hours = None
    for key in ("bot.proactive.quiet_hours", "bot.surprises.quiet_hours",
                "bot.bili_learn.quiet_hours"):
        try:
            value = brain.cfg.get(key)
        except Exception as _e67:  # noqa: BLE001
            safe_errors.handle("outbound._quiet_reason", _e67, level="notice")
            value = None
        if value:
            hours = value
            break
    if not hours:
        hours = ["23:30", "08:00"]
    if not in_quiet_hours(now, hours):
        return ""
    if proactive:
        return "安静时段"
    # 被动回复：他刚说过话说明他还醒着，那就照常回（不能"他半夜找我我不理"）
    try:
        last_user = parse_iso(brain.store.state.get("last_user_at"))
        minutes = float((brain.cfg.get("bot.proactive.quiet_allow_if_owner_active_minutes", 20) or 20))
        if last_user and (now - last_user).total_seconds() < minutes * 60:
            return ""
    except Exception as _e82:  # noqa: BLE001
        safe_errors.handle("outbound._quiet_reason", _e82, level="notice")
    return "安静时段"


class Outbound:
    """外发闸 + 延迟队列。"""

    _LEAD_RE = re.compile(
        r"^(?:(?:刚才想跟你说的|刚才想说的|憋了一晚上，还是想说|憋了一晚上)[：:]\s*)+"
    )

    @staticmethod
    def _strip_lead(text: str) -> str:
        """去掉外发补写时反复叠加的前缀，避免出现三遍‘刚才想跟你说的’。"""
        return Outbound._LEAD_RE.sub("", str(text or "")).strip()

    def __init__(self, brain: Any):
        self.brain = brain

    # ------------------------------------------------------------------ 状态
    @property
    def state(self) -> dict[str, Any]:
        return self.brain.store.state

    def queue(self) -> list[dict[str, Any]]:
        rows = self.state.setdefault("outbox", [])
        if not isinstance(rows, list):
            self.state["outbox"] = rows = []
        return rows

    def pending(self) -> int:
        return len(self.queue())

    # ------------------------------------------------------------------ 判断
    def check(self, now: datetime | None = None, kind: str = "") -> tuple[bool, str]:
        """能不能现在主动找他。返回 (可以吗, 原因)。"""
        now = _now(now)
        try:
            # 2026-11-06 修：写端（brain_commands / brain_handlers / server）一直写的是
            # muted_until，这里却读 mute_until，于是 /静音 从上线起就没生效过。
            # 两个键都认，兼容手改过的老 state。
            muted_until = parse_iso(
                self.state.get("muted_until") or self.state.get("mute_until")
            )
            if muted_until and now < muted_until:
                return False, "他说过先别打扰"
        except Exception as _e120:  # noqa: BLE001
            safe_errors.handle("outbound.check", _e120, level="notice")
            pass
        reason = _sleep_reason(self.brain, now) or _quiet_reason(self.brain, now, proactive=True)
        if reason:
            return False, reason
        # 2026-11-23：主动消息的总闸。以前只有老 `proactive_tick` 检查
        # `min_gap/max_per_day`；意识循环（mind）那条路每 20 分钟就能自己说一句，
        # 实测 小夏 一天被主动找了 17 次。现在所有主动发送（含 B站分享/补发）
        # 都要过这里，先看间隔，再看今天说够没有。
        try:
            p = self.brain.cfg.get("bot.proactive", {}) or {}
            if not bool(p.get("enabled", True)):
                return False, "主动消息关着"
            last = parse_iso(self.state.get("last_proactive_at"))
            gap = int(p.get("min_gap_minutes", 20) or 20)
            if last and (now - last) < timedelta(minutes=max(0, gap)):
                return False, f"刚主动说过，还没到 {gap} 分钟"
            cap = int(p.get("max_per_day", 10) or 0)
            store = getattr(self.brain, "store", None)
            roll = getattr(store, "roll_day", None) if store is not None else None
            if callable(roll):
                try:
                    roll(now)
                except Exception as _e_roll:  # noqa: BLE001
                    safe_errors.handle("outbound.check::roll_day", _e_roll, level="silent")
            daily = (self.state.get("daily") or {})
            if cap > 0 and int(daily.get("proactive", 0) or 0) >= cap:
                return False, f"今天主动次数到 {cap} 次了"
        except Exception as _e_rate:  # noqa: BLE001
            safe_errors.handle("outbound.check::rate", _e_rate, level="notice")
        return True, ""

    def can_ping(self, now: datetime | None = None, kind: str = "") -> bool:
        return self.check(now, kind)[0]

    # ------------------------------------------------------------------ 发送
    def defer(self, text: str, kind: str = "", meta: dict[str, Any] | None = None,
              now: datetime | None = None) -> None:
        """先攒着，醒来再一起说。"""
        text = str(text or "").strip()
        if not text:
            return
        rows = self.queue()
        rows.append({
            "at": _now(now).isoformat(timespec="seconds"),
            "kind": str(kind or "")[:24],
            "text": text[:600],
            "meta": dict(meta or {}),
            "tries": int((meta or {}).get("tries") or 0),
        })
        del rows[:-adaptive.max_queue()]
        log.info("外发被挡（%s），先攒着：%s", kind or "主动", text[:40])

    def requeue(self, text: str, kind: str = "", meta: dict[str, Any] | None = None,
                reason: str = "", now: datetime | None = None) -> bool:
        """发不出去的话一律回队列，别丢。

        以前 `outbound.send` 和 `_send_plain` 发送失败只 `log.warning`，
        消息当场就没了（`send_private_msg` 被 NapCat 拒收 94 次 = 94 句话白丢）。
        重试次数由 adaptive 按当前压力现算，超过上限才认命，并留一条日志说明原因。
        """
        text = str(text or "").strip()
        if not text:
            return False
        meta = dict(meta or {})
        tries = int(meta.get("tries") or 0) + 1
        if tries > adaptive.max_tries():
            log.warning("这条攒了 %d 次仍发不出去，放弃：%s（%s）", tries - 1, text[:40], str(reason)[:60])
            return False
        meta["tries"] = tries
        meta["last_error"] = str(reason)[:120]
        rows = self.queue()
        rows.append({
            "at": _now(now).isoformat(timespec="seconds"),
            "kind": str(kind or "notice")[:24],
            "text": text[:600],
            "meta": meta,
            "tries": tries,
        })
        del rows[:-adaptive.max_queue()]
        log.warning("发不出去，先攒着（第 %d 次）：%s", tries, text[:40])
        return True

    def _targets(self) -> list[int]:
        """主动消息发给谁：默认只有**主号**（阿明）。

        2026-11-06 修：以前发给每一个主人，同一句原封不动抄送两份，
        两个私聊窗口混成一份。要抄送全部主人得显式开 `bot.proactive_all_owners`。
        """
        targets: list[int] = []
        handled = False
        # 2026-11-23：外发和私聊主动共用同一份“现在该发给谁”的判断。
        # 以前这里自己把主号无条件塞进去，主人 `/主动 关` 后，B站分享/提醒
        # 仍会从这条老路径继续发；现在主号也必须过静默和所属人判断。
        target_fn = getattr(self.brain, "_owner_targets", None)
        if callable(target_fn):
            try:
                targets = [int(x) for x in (target_fn() or []) if int(x or 0) > 0]
                handled = True
            except Exception as exc:  # noqa: BLE001
                _se.handle("outbound.py::Outbound._targets", exc, level="log")
                targets = []
        if handled:
            return targets
        primary = int(getattr(self.brain, "owner_qq", 0) or 0)
        if not primary:
            try:
                primary = int((self.brain.cfg.get("bot.owners") or [0])[0] or 0)
            except (TypeError, ValueError):
                primary = 0
        fallback: list[int] = [primary] if primary else []
        # 老 brain / 测试桩没有 `_owner_targets`：保留 2026-11-06 的老语义，
        # 显式开了 `proactive_all_owners` 才抄送全部主人。
        try:
            if self.brain.cfg.get("bot.proactive_all_owners", False):
                for x in (self.brain.cfg.get("bot.owners") or []):
                    uid = int(x)
                    if uid > 0 and uid not in fallback:
                        fallback.append(uid)
        except (TypeError, ValueError) as exc:
            _se.handle("outbound.py::Outbound._targets::fallback", exc, level="log")
        return fallback

    def send(self, text: str, kind: str = "", meta: dict[str, Any] | None = None,
             now: datetime | None = None, sender: Any = None) -> bool:
        """能发就发（发给**每一个主人**），不能发就排队。返回"是否真的发出去了"。"""
        text = str(text or "").strip()
        if not text:
            return False
        # 主动/定时消息也过鱼八股：这些路径不经过 brain_reply 的出口层。
        try:
            from . import voice_profile
            text = voice_profile.repair(text)
            if kind in ACTIVE_KINDS:
                styled = voice_profile.style_rewrite(
                    text, getattr(self.brain, "llm", None),
                    context=f"主动外发：{kind or 'proactive'}",
                    proactive=True,
                )
                if styled == "":
                    log.info("主动消息只剩模板骨架，拆完没内容，这句不发：%s", text[:60])
                    return False
                if styled and styled != text:
                    log.info("主动消息鱼八股结构改写：%s -> %s", text[:50], styled[:50])
                    text = voice_profile.repair(styled)
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("outbound.py::Outbound.send::voice_repair", exc, level="silent")
        if not text:
            return False
        if kind in ACTIVE_KINDS:
            try:
                from . import voice_profile as _vp_generic
                if _vp_generic.is_generic_proactive(text):
                    log.info("主动消息只有“在吗/忙啥”的空开场，这条不发：%s", text[:50])
                    return False
            except Exception as _e_generic:  # noqa: BLE001
                _se.handle("outbound.send::generic", _e_generic, level="log")
        # 2026-11-16：分享型主动消息不许带链接、不许太长。
        # 实测 26% 的主动消息在贴 B 站 URL——那是"转发"，不是"说话"。
        if kind in SHORT_KINDS:
            if _has_link(text):
                log.warning("主动消息带链接，拒发（%s）：%s", kind or "主动", text[:60])
                return False
            if len(text) > adaptive.proactive_max_chars():
                text = _cut_short(text, adaptive.proactive_max_chars())
        # 2026-11-17：半截 URL 兜底。voice_guard 旧版把 https:// 削成裸 http，
        # _has_link 只认完整链接所以拦不住；截断也可能切出孤儿 http。这里统一抹掉。
        try:
            from . import outlet_polish as _op
            text = _op.strip_broken_url(text)
        except Exception as _e_broken:  # noqa: BLE001
            _se.handle("outbound.send::broken_url", _e_broken, level="log")
        if not text:
            return False
        ok, why = self.check(now, kind)
        if not ok:
            self.defer(text, kind, meta, now)
            return False
        targets = self._targets()
        sender_fn = sender or getattr(self.brain, "_send_owner_plain", None)
        sent_any = False
        errors: list[BaseException] = []
        for uid in targets:
            try:
                if sender_fn is not None and sender is None:
                    # `_send_plain` 自己会吞异常，并且负责"被挡就 defer / 发失败就 requeue"。
                    # 2026-11-17 修：以前完全忽略它的返回值，只要没抛异常就当发成功，
                    # 于是 `send()` 对上层回 True（B站分享会记"今天发过了"），实际上一条没出去。
                    try:
                        ok = self.brain._send_plain(
                            uid, text, proactive=True, kind=kind, style_checked=True
                        )
                    except TypeError as exc:
                        # 兼容旧的自定义 brain / 测试桩：没有 style_checked 就退回原调用。
                        if "style_checked" not in str(exc):
                            raise
                        ok = self.brain._send_plain(uid, text, proactive=True, kind=kind)
                    if ok:
                        sent_any = True
                elif sender is not None:
                    sender(uid, text)
                    sent_any = True
                else:
                    if self.brain.onebot.send_private(uid, text):
                        sent_any = True
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
                log.warning("主动消息发给 %s 失败：%s", uid, exc)
        if not sent_any and errors:
            # 只有"真的抛异常"才在这里补一次入队；`_send_plain` 返回 False 时
            # 它已经自己 defer/requeue 过了，再塞一次就重复了。
            self.requeue(text, kind, meta, reason=str(errors[-1] or ""), now=now)
        return sent_any

    # ------------------------------------------------------------------ 补发
    def flush(self, now: datetime | None = None, limit: int = 3) -> bool:
        """醒来/天亮：把攒下的话合成一句发出去。"""
        now = _now(now)
        rows = self.queue()
        if not rows:
            return False
        # 2026-11-16：超过 90 分钟的旧话不再补发。
        # 夜里攒下的话早上一次性倒出来（"憋了一晚上，还是想说"×N），
        # 比不说更像机器；浅眠那套 AI 伴侣的做法是"醒了不吵人"。
        fresh: list[dict[str, Any]] = []
        dropped = 0
        for row in rows:
            try:
                when = datetime.fromisoformat(str(row.get("at") or ""))
            except (ValueError, TypeError):
                fresh.append(row)
                continue
            if (now - when) <= timedelta(minutes=adaptive.stale_minutes()):
                fresh.append(row)
            else:
                dropped += 1
        if dropped:
            log.info("醒来补发：丢掉 %d 条超过 %d 分钟的旧话", dropped, adaptive.stale_minutes())
            rows[:] = fresh
        if not rows:
            return False
        ok, _ = self.check(now)
        if not ok:
            return False
        items = rows[: max(1, int(limit))]
        line = self.compose(items, now)
        if not line:
            del rows[: len(items)]
            return False
        # 注意：先发再删。以前是"先删再发"，补发失败时这几条就永久丢了。
        try:
            for uid in self._targets():
                self.brain._send_plain(uid, line, proactive=True, kind="outbox")
        except Exception as exc:  # noqa: BLE001
            log.warning("补发攒下的消息失败（留在队列里下次再试）：%s", exc)
            for item in items:
                item["tries"] = int(item.get("tries") or 0) + 1
            rows[:] = [r for r in rows if int(r.get("tries") or 0) <= adaptive.max_tries()]
            return False
        del rows[: len(items)]
        self.state["outbox_last_flush"] = now.isoformat(timespec="seconds")
        return True

    @staticmethod
    def compose(items: list[dict[str, Any]], now: datetime | None = None) -> str:
        """把攒的几条压成一句人话（不列清单，不做播报）。

        措辞看"攒了多久"：他刚说话顺手补的，就说"刚才想说的"；
        真睡了一夜才补的，才说"憋了一晚上"。
        """
        if not items:
            return ""
        texts = [
            Outbound._strip_lead(str(row.get("text") or ""))
            for row in items
            if str(row.get("text") or "").strip()
        ]
        # 同一句被重复入队时只留一条，别把一句话说三遍。
        texts = list(dict.fromkeys(t for t in texts if t))
        if not texts:
            return ""
        now = now or datetime.now()
        oldest = None
        for row in items:
            try:
                when = datetime.fromisoformat(str(row.get("at") or ""))
            except ValueError:
                continue
            if oldest is None or when < oldest:
                oldest = when
        hours = ((now - oldest).total_seconds() / 3600.0) if oldest else 0.0
        picked = [t for t in texts[:3]]
        lead = "憋了一晚上，还是想说：" if hours >= 3 else "刚才想跟你说的："
        if len(picked) == 1:
            body = picked[0][:300]
            return body if hours < 1.5 else f"憋了一晚上，还是想说：{body}"[:320]
        # 一次补发最多带三条，**每一条都要出现**（以前只拼前两条，第三条被默默吞掉）
        head = picked[0][:200]
        rest = [t[:140] for t in picked[1:]]
        return (lead + head + "\n" + "\n".join(rest))[:420]

    def status(self) -> dict[str, Any]:
        rows = self.queue()
        return {
            "pending": len(rows),
            "items": [{"at": r.get("at"), "kind": r.get("kind"), "text": str(r.get("text"))[:60]}
                      for r in rows[-6:]],
            "last_flush": self.state.get("outbox_last_flush") or "",
            "can_ping_now": self.can_ping(),
        }
