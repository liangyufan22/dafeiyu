"""调度表（2026-11-15 第 4 批）。

以前 `scheduler.tick()` 里手抄 **60 行** `self._run(...)` / `self._run_bg(...)`：
加一个 tick 要改两个文件（ticks 里写方法、scheduler 里抄一行），而且"配置关掉就不排"
那段 `if self._feature(...)` 得自己记得包。抄错一处就是"任务永远不跑"（`qzone_read`
就这么白建了三个星期）。

现在只有这一张表：`TICKS`。`scheduler.tick()` 照着它跑一遍即可。
每行：

    name     任务名（`status()` / 面板 / 退避账本都用它）
    every    间隔秒数，或 `lambda cfg: float(...)`（按配置算）
    call     `lambda brain, now: ...`（**不要**在这里写 self，调度器会把 brain 传进来）
    bg       True = 丢线程池（慢任务），False = 同步跑
    feature  需要 `bot.<feature>.enabled` 为真才排（None = 永远排）
    gate     额外条件 `lambda cfg: bool`（可选）

顺序就是执行顺序：先把和当前对话相关的快任务跑完，再跑中频、低频重任务。
"""

from __future__ import annotations

from typing import Any, Callable

Interval = float | Callable[[Any], float]


_MISS = object()


def cfg_get(conf: Any, path: str, default: Any = None) -> Any:
    """按点号路径取配置。

    先试点号整串（真 Config 认这个），再退回逐层字典遍历
    ——**普通 dict 用点号整串去取永远返回默认值**，踩过这个坑。
    """
    if hasattr(conf, "get"):
        try:
            got = conf.get(path, _MISS)
        except Exception:  # noqa: BLE001
            got = _MISS
        if got is not _MISS:
            return got
    node: Any = conf
    for part in path.split("."):
        if not isinstance(node, dict):
            return default
        if part not in node:
            return default
        node = node.get(part)
    return default if node is None else node


def _sec(conf: Any, path: str, default: float) -> float:
    """从配置取一个数（点号路径），取不到/非法就用默认。"""
    got = cfg_get(conf, path, default)
    try:
        value = float(got)
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _moment_due(brain: Any, now: Any) -> None:
    if brain.moment_due(now):
        brain.publish_moment(now=now)


def _conclusions(brain: Any, now: Any) -> dict[str, Any]:
    """归纳结论（inductive）：只读事实与经历，自己在 conclusion.due() 里节流。

    延迟导入：conclusion 只依赖 memory_bank 的只读字段，不进主链路。
    """
    from . import conclusion

    return conclusion.tick(brain, now)


# 一行 = 一个调度任务。加新 tick：在 brain_ticks 里写方法，然后**只在这里加一行**。
TICKS: list[dict[str, Any]] = [
    # 0. 游戏模式侦测（它自己不能被"游戏模式"跳过，否则永远退不出来）
    dict(name="game_mode", every=60, call=lambda b, n: b.game_mode_tick(n), bg=False),
    # 0.5 电脑只读巡检：刷新世界卡缓存，不发消息、不调模型
    dict(
        name="pc_watch", every=60, call=lambda b, n: b.pc_watch_tick(n), bg=True,
        gate=lambda cfg: bool(cfg_get(cfg, "bot.pc.enabled", True)),
    ),
    # 1. 和当前对话直接相关的快任务
    dict(name="sleep", every=30, call=lambda b, n: b.sleep_tick(n), bg=False),
    dict(name="catch_up", every=30, call=lambda b, n: b.catch_up_tick(n), bg=False),
    dict(name="comfort", every=30, call=lambda b, n: b.comfort_tick(n), bg=False),
    dict(name="reminder", every=30, call=lambda b, n: b.reminder_tick(n), bg=False),
    dict(name="mood", every=30, call=lambda b, n: b.mood_tick(n), bg=False),
    dict(name="away", every=60, call=lambda b, n: b._away_tick(n), bg=False),
    dict(name="human_brain", every=30, call=lambda b, n: b.human_brain.tick(n), bg=False),
    dict(name="token_monitor", every=30, call=lambda b, n: b.token_monitor_tick(n), bg=False),
    # proactive 的老模板已交给意识循环，配置里关掉就整条不排
    dict(name="proactive", every=30, call=lambda b, n: b.proactive_tick(n), bg=False, feature="proactive"),
    # 2. 中等频率：心理/行为/记忆/群聊，不抢消息路径
    dict(name="machine", every=60, call=lambda b, n: b._machine_tick(n), bg=False),
    dict(name="social_extra", every=120, call=lambda b, n: b._social_extra_tick(n), bg=False),
    dict(name="environment", every=120, call=lambda b, n: b.environment_tick(n), bg=False),
    dict(name="linker", every=180, call=lambda b, n: b.linker_tick(n), bg=False),
    dict(name="psychology", every=60, call=lambda b, n: b.psychology.tick(n), bg=False),
    dict(name="cognition", every=60, call=lambda b, n: b.cognition.tick(n), bg=False),
    dict(name="behavior", every=60, call=lambda b, n: b.behavior.tick(n), bg=False),
    dict(name="language", every=60, call=lambda b, n: b.language.tick(n), bg=False),
    dict(name="central", every=60, call=lambda b, n: b.central.tick(n), bg=False),
    dict(name="qzone", every=120, call=lambda b, n: b.qzone_tick(n), bg=False),
    # 只读通道：把看见的说说写进记忆（曾经只定义没排，等于白建）
    dict(name="qzone_read", every=1200, call=lambda b, n: b.qzone_read_tick(n), bg=True, feature="qzone"),
    dict(name="signature", every=300, call=lambda b, n: b.signature_tick(n), bg=False, feature="signature"),
    dict(name="memory_router", every=180, call=lambda b, n: b.memory_router_tick(n), bg=True),
    dict(name="memory_hub", every=300, call=lambda b, n: b.memory_hub_tick(n), bg=True),
    dict(name="bili_pond", every=300, call=lambda b, n: b.bili_pond_tick(n), bg=False),
    dict(
        name="bili_learn",
        every=lambda cfg: _sec(cfg, "bot.bili_learn.tick_minutes", 30) * 60,
        call=lambda b, n: b.bili_learn_tick(n),
        bg=False,
    ),
    dict(name="outbox", every=120, call=lambda b, n: b.outbox_tick(n), bg=False),
    dict(name="growth", every=1800, call=lambda b, n: b.growth_tick(n), bg=False),
    dict(name="diary", every=600, call=lambda b, n: b.diary_tick(n), bg=True, feature="diary"),
    dict(name="life_ledger", every=300, call=lambda b, n: b.ledger_tick(n), bg=False, feature="life_ledger"),
    # v5：自主性内核的常驻感知/同步。和 Mind.tick 解耦——就算意识循环这一拍没跑，
    # 群聊旁听、动作、日记、B 站、项目也一直在进同一本生活流。
    dict(name="life_core", every=60, call=lambda b, n: b.life.maintain(n, deep=True), bg=False, feature="life_kernel"),
    dict(
        name="bili_follow",
        every=lambda cfg: _sec(cfg, "bot.bili_follow.interval_hours", 3) * 3600,
        call=lambda b, n: b.bili_follow_tick(n),
        bg=True,
        feature="bili_follow",
    ),
    dict(name="people_care", every=1800, call=lambda b, n: b.people_care_tick(n), bg=True, feature="people_care"),
    # 2026-12-09 阿明要求：自动玩游戏已删除，不再挂任何定时器。
    # 身体：每分钟问一次“现在能不能动一下”；真正的间隔/空闲/敏感窗口
    # 由 pet_body.tick 判断，不在这里堆条件。
    dict(name="body", every=60, call=lambda b, n: b.body_tick(n), bg=True, feature="body"),
    dict(name="tmp_cleanup", every=86400, call=lambda b, n: b.tmp_cleanup_tick(n), bg=True, feature="tmp_cleanup"),
    dict(name="health", every=300, call=lambda b, n: b.health_tick(n), bg=True, feature="health_watch"),
    dict(name="cost_alert", every=1800, call=lambda b, n: b.cost_alert_tick(n), bg=True, feature="cost_alert"),
    dict(name="mind", every=60, call=lambda b, n: b.mind_tick(n), bg=True),
    dict(name="self_restart", every=60, call=lambda b, n: b._apply_restart_if_due(n), bg=False),
    dict(name="group_memory", every=300, call=lambda b, n: b.group_memory_tick(n), bg=True),
    dict(name="people", every=300, call=lambda b, n: b.people_tick(n), bg=True),
    dict(name="other_chat", every=120, call=lambda b, n: b.other_chat_tick(n), bg=False, feature="other_chat"),
    dict(
        name="friend_initiative",
        every=300,
        call=lambda b, n: b.friend_initiative_tick(n),
        bg=True,
        feature="friend_initiative",
    ),
    dict(name="friend_daily", every=120, call=lambda b, n: b.friend_daily_tick(n), bg=False, feature="friend_daily"),
    dict(name="group_social", every=120, call=lambda b, n: b.group_social_tick(n), bg=False, feature="group_social"),
    dict(name="moment_tick", every=120, call=lambda b, n: b.moment_tick(n), bg=False, feature="moments"),
    dict(name="moment", every=60, call=_moment_due, bg=False, feature="moments"),
    # 3. 低频重任务：记忆整理、学习、扩展，避免每 30 秒抢模型
    dict(name="reflect", every=60, call=lambda b, n: b.reflect_if_due(n), bg=True),
    dict(name="consolidate", every=120, call=lambda b, n: b.consolidate_if_needed(n), bg=False),
    # 归纳结论：跨主题、跨时间才看得出的规律（"他周三晚上通常不回消息"这一层）
    dict(name="conclusions", every=3600, call=_conclusions, bg=True),
    dict(name="social_learning", every=600, call=lambda b, n: b.social_learning_tick(n), bg=False),
    dict(name="social_extract", every=1800, call=lambda b, n: b.social_extract_tick(n), bg=True, feature="social"),
    dict(name="relations", every=3600, call=lambda b, n: b.relation_tick(n), bg=False, feature="social"),
    dict(name="week_card", every=3600, call=lambda b, n: b.week_card_tick(n), bg=True, feature="social"),
    dict(name="group_trace", every=3600, call=lambda b, n: b.group_trace_tick(n), bg=True, feature="social"),
    dict(name="auto_self_edit", every=600, call=lambda b, n: b.auto_self_edit_tick(n), bg=False, feature="self_edit"),
    dict(
        name="self_extension",
        every=600,
        call=lambda b, n: b.self_extension_tick(n),
        bg=False,
        feature="self_extension",
    ),
    dict(name="surprise", every=300, call=lambda b, n: b.surprise_tick(n), bg=False, feature="surprises"),
    dict(
        name="maybe_avatar",
        every=3600,
        call=lambda b, n: b.maybe_change_avatar(n),
        bg=False,
        gate=lambda cfg: bool((cfg_get(cfg, "bot.profile.auto_avatar", False) or False)),
    ),
]

BY_NAME = {row["name"]: row for row in TICKS}


def interval_of(row: dict[str, Any], cfg: Any) -> float:
    every = row.get("every", 60)
    if callable(every):
        try:
            got = float(every(cfg))
        except (TypeError, ValueError):
            return 60.0
        return got if got > 0 else 60.0
    try:
        got = float(every)
    except (TypeError, ValueError):
        return 60.0
    return got if got > 0 else 60.0


def feature_on(row: dict[str, Any], cfg: Any) -> bool:
    """`feature` 关卡：配置 `bot.<name>.enabled` 为假就不排这条。"""
    name = row.get("feature")
    if not name:
        return True
    node = cfg_get(cfg, f"bot.{name}", {})
    if isinstance(node, dict):
        return bool(node.get("enabled", True))
    return True


def gate_on(row: dict[str, Any], cfg: Any) -> bool:
    gate = row.get("gate")
    if not callable(gate):
        return True
    try:
        return bool(gate(cfg))
    except Exception:  # noqa: BLE001
        return False


def names() -> list[str]:
    return [row["name"] for row in TICKS]
