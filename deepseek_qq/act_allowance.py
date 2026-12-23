"""动作额度：她一小时、一天最多折腾几件事。

为什么要有这个（2026-11-14 阶段四）：
动作进了总线之后就能数了。没数之前她一天能改 253 次代码（self_dev 占当天 token 47%），
控制台看不出来"她今天是不是有点上头"。

这里**不拦她**，只做两件事：
1. `peek()`：这次动作之后，本小时/今天各几件、有没有超（超了就在事件上打 `over_quota`）；
2. `status()`：给控制台一个"她现在有多忙"的视图。

真正砍不砍、砍谁，是人（阿明）看面板决定，或者以后接进"要不要开始新项目"的判断里。
额度本身也在配置里：`bot.act_allowance = {enabled, per_hour, per_day, heavy, heavy_per_day}`。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from . import adaptive

DEFAULT_CFG = {
    "enabled": True,
    "per_hour": 8,
    "per_day": 60,
    "heavy": ("edit_code", "restart", "run_tests"),
    "heavy_per_day": 12,
}

HEAVY_DEFAULT = ("edit_code", "restart", "run_tests")
# 分类：重活（占她手上时间）/ 轻活（一句话的事）/ 观察（她自己看东西，不算"动了手"）
KIND_OF = {
    "edit_code": "heavy",
    "restart": "heavy",
    "run_tests": "heavy",
    "write_test": "heavy",
    "write_diary": "medium",
    "write_memory": "medium",
    "draw": "medium",
    "play": "medium",
    "touch_qzone": "medium",
    "send_message": "medium",
    "edit_profile": "medium",
    "learn": "light",
    "search": "light",
}
MAX_SCAN = 2000   # 最多往回看这么多条事件


def settings(cfg: dict | None = None) -> dict[str, Any]:
    raw = cfg or {}
    if "act_allowance" in raw and isinstance(raw.get("act_allowance"), dict):
        raw = raw["act_allowance"]
    out: dict[str, Any] = dict(DEFAULT_CFG)
    for key in ("per_hour", "per_day", "heavy_per_day"):
        try:
            val = int(raw.get(key) or 0)
        except (TypeError, ValueError):
            val = 0
        if val > 0:
            out[key] = val
    if "enabled" in raw:
        out["enabled"] = bool(raw.get("enabled"))
    heavy = raw.get("heavy")
    if isinstance(heavy, (list, tuple)) and heavy:
        out["heavy"] = tuple(str(h).strip() for h in heavy if str(h or "").strip())
    elif heavy is None:
        out["heavy"] = HEAVY_DEFAULT
    # 2026-11-23：额度不再用 8/60/12 这套固定数；由 adaptive 按全系统负载现算。
    for key in ("per_hour", "per_day", "heavy_per_day"):
        try:
            out[key] = int(adaptive.resolve_scalar(f"bot.act_allowance.{key}", out.get(key)))
        except Exception:  # noqa: BLE001  # silent-ok: adaptive 未 bind 时保留传入默认
            continue
    return out


_TS_MEMO: dict[str, datetime | None] = {}


def _parse(at: str) -> datetime | None:
    """解析时间戳，带一层记忆。

    2026-11-17：`counts` 每记一件动作都要把最近 2000 条扫一遍，逐条
    `datetime.fromisoformat`。时间戳是整秒的，同一秒里往往堆着好几条，
    记忆化之后绝大多数都是命中（实测 test_act_bus 20040 次 emit 从 O(n²)
    的上百秒降到可接受）。
    """
    key = str(at)
    if key in _TS_MEMO:
        return _TS_MEMO[key]
    try:
        value: datetime | None = datetime.fromisoformat(key)
    except (TypeError, ValueError):
        value = None
    if len(_TS_MEMO) > 4096:      # 别无限长；清一次就够了
        _TS_MEMO.clear()
    _TS_MEMO[key] = value
    return value


def counts(bus, *, now: datetime | None = None, cfg: dict | None = None) -> dict[str, Any]:
    """从总线里数：这一小时、今天各几件，涉及哪些动作。"""
    conf = settings(cfg)
    now = now or datetime.now()
    hour_ago = now - timedelta(hours=1)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = []
    try:
        # 2026-11-17：只取尾巴这么多条再筛日期。以前是 `events(days=2)` 把整个
        # cache（最多 MAX_LINES=20000 条）全扫一遍再交给下面截断，emit 里每记一件
        # 都调一次 → 真正变成 O(n²)（test_act_bus 跑 20040 次 emit 要几分钟）。
        rows = bus.events(days=2, max_rows=MAX_SCAN, now=now) or []
    except Exception:  # noqa: BLE001
        rows = []
    # 只数最近 2000 条（一天不可能超过这个量），并从尾巴往回走、遇到昨天就停，
    # 这样 emit 里每记一件都调一次也不会变成 O(n²)。
    tail = rows[-MAX_SCAN:] if len(rows) > MAX_SCAN else rows
    hour: dict[str, int] = {}
    day: dict[str, int] = {}
    heavy_day = 0
    for row in reversed(tail):
        at = _parse(row.get("at"))
        if at is None:
            continue
        if at < day_start:
            break                      # 更早的都不算今天，收工
        if at > now:
            continue
        verb = str(row.get("verb") or "")
        if at >= day_start:
            day[verb] = day.get(verb, 0) + 1
            if verb in conf["heavy"]:
                heavy_day += 1
        if at >= hour_ago:
            hour[verb] = hour.get(verb, 0) + 1
    return {
        "hour_total": sum(hour.values()),
        "day_total": sum(day.values()),
        "hour": hour,
        "day": day,
        "heavy_day": heavy_day,
        "config": {k: (list(v) if isinstance(v, tuple) else v) for k, v in conf.items()},
        "limits": {
            "per_hour": conf["per_hour"],
            "per_day": conf["per_day"],
            "heavy_per_day": conf["heavy_per_day"],
        },
    }


def peek(
    bus,
    verb: str,
    *,
    now: datetime | None = None,
    cfg: dict | None = None,
    extra: bool = True,
) -> dict[str, Any]:
    """看一眼"算上这一件"会不会超。

    `extra=True` 表示把当前这件也算进去（emit 写盘前调用时的语义）。
    """
    conf = settings(cfg)
    info = counts(bus, now=now, cfg=cfg)
    if not conf["enabled"]:
        return {**info, "over": "", "verb": verb, "enabled": False}
    add = 1 if extra else 0
    over: list[str] = []
    if info["hour_total"] + add > conf["per_hour"]:
        over.append("hour")
    if info["day_total"] + add > conf["per_day"]:
        over.append("day")
    if str(verb) in conf["heavy"] and info["heavy_day"] + add > conf["heavy_per_day"]:
        over.append("heavy")
    return {**info, "over": ",".join(over), "verb": verb, "enabled": True}


def status(bus, *, now: datetime | None = None, cfg: dict | None = None) -> dict[str, Any]:
    """控制台用：现在有多忙、最常干的动作、有没有超。"""
    conf = settings(cfg)
    info = counts(bus, now=now, cfg=cfg)
    top = sorted(info["day"].items(), key=lambda kv: -kv[1])[:6]
    return {
        "ok": True,
        "enabled": conf["enabled"],
        "hour_total": info["hour_total"],
        "day_total": info["day_total"],
        "heavy_day": info["heavy_day"],
        "limits": info["limits"],
        "busy": info["hour_total"] >= conf["per_hour"] or info["day_total"] >= conf["per_day"],
        "top": [{"verb": verb, "count": count} for verb, count in top],
        "config": {k: (list(v) if isinstance(v, tuple) else v) for k, v in conf.items()},
    }
