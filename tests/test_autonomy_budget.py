# -*- coding: utf-8 -*-
"""v7 自主动作硬额度：配置里的 max_actions_per_hour/day 必须真的拦。"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq.brain_mind import BrainMindCore


class Cfg:
    def __init__(self, per_hour=24, per_day=160):
        self.data = {
            "bot.autonomy_v5": {
                "max_actions_per_hour": per_hour,
                "max_actions_per_day": per_day,
            }
        }

    def get(self, key, default=None):
        return self.data.get(key, default)


class Store:
    def __init__(self):
        self.state = {}


def core(per_hour=24, per_day=160, rows=None):
    obj = object.__new__(BrainMindCore)
    obj.cfg = Cfg(per_hour, per_day)
    obj.store = Store()
    obj.store.state["autonomy_budget"] = list(rows or [])
    return obj


def check(name, ok, detail=""):
    print(("[ok] " if ok else "[FAIL] ") + name + (f" -> {detail}" if detail and not ok else ""))
    if not ok:
        raise SystemExit(1)


now = datetime(2026, 12, 9, 16, 0, 0)

# 每小时上限：3 条已经用了 3 条，第 4 次必须拦
rows = [{"at": (now - timedelta(minutes=i * 5)).isoformat(timespec="seconds"), "do": "draw", "ok": True}
        for i in range(3)]
c = core(per_hour=3, per_day=160, rows=rows)
g = c._autonomy_budget(now, "draw")
check("每小时额度满会 over=hour", g["over"] == "hour", g)
check("每小时计数正确", g["hour"] == 3, g)

# 每天上限
rows = [{"at": (now - timedelta(minutes=i)).isoformat(timespec="seconds"), "do": "message", "ok": True}
        for i in range(5)]
c = core(per_hour=24, per_day=5, rows=rows)
g = c._autonomy_budget(now, "message")
check("每天额度满会 over=day", g["over"] == "day", g)
check("每天计数正确", g["day"] == 5, g)

# 没满放行
c = core(per_hour=24, per_day=160, rows=rows)
g = c._autonomy_budget(now, "message")
check("没满不拦", g["over"] == "", g)

# 两天前的旧账被清掉
old = (now - timedelta(days=3)).isoformat(timespec="seconds")
c = core(per_hour=1, per_day=1, rows=[{"at": old, "do": "draw", "ok": True}])
g = c._autonomy_budget(now, "draw")
check("旧账被清理", g["hour"] == 0 and g["day"] == 0, g)
check("旧账不会占额度", g["over"] == "", g)

# 0 表示不限
c = core(per_hour=0, per_day=0, rows=rows)
g = c._autonomy_budget(now, "message")
check("0 表示不限", g["over"] == "", g)

# mind_tick 真的会在执行前被拦住，而不是只在 helper 里算一算
class FakeMind:
    def enabled(self):
        return True

    def tick(self, now=None, force=False):
        return {"ok": True, "decision": {"do": "draw", "draw": "雨天的鲸鱼"}}

brain = object.__new__(BrainMindCore)
brain.mind = FakeMind()
brain.store = Store()
brain.cfg = Cfg(per_hour=1, per_day=160)
brain.store.state["autonomy_budget"] = [
    {"at": (now - timedelta(minutes=5)).isoformat(timespec="seconds"), "do": "draw", "ok": True}
]
out = brain.mind_tick(now)
check("mind_tick 执行前被额度拦住", "额度用完" in str(out.get("skipped")), out)
check("mind_tick 带出 budget 快照", out.get("budget", {}).get("over") == "hour", out)

print("AUTONOMY BUDGET OK")
