# -*- coding: utf-8 -*-
"""控制台两个新面板（调度 / 成本）的守护测试。

面板只读，但要保证：
- 每个任务都给出「上次什么时候跑、该多久跑一次、跳过几次、报过错没有」；
- 失败了记得下来（不用翻日志），超过应有间隔 3 倍能被标出来；
- 调度器没起来时接口不能炸，得老实说"没开"。
"""
from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import server as srv  # noqa: E402
from deepseek_qq.scheduler import Scheduler  # noqa: E402

PASS = 0
FAIL = 0


def check(name, ok, extra=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakeBrain:
    def __init__(self):
        self.game_mode = None
        self.token_monitor = SimpleNamespace(
            status=lambda: {
                "ok": True,
                "daily_total": 123456,
                "window_tokens": 4000,
                "window_calls": 3,
                "system_breakdown": {"聊天": {"tokens": 100000}},
                "hard_threshold": 0,
                "will_trip": False,
            },
            _recent=[{"cached": 900}, {"cached": 100}],
        )


def make_sched():
    sched = Scheduler.__new__(Scheduler)
    sched.brain = FakeBrain()
    sched.interval = 30.0
    sched._last = {}
    sched._running = set()
    sched._skips = {}
    sched._intervals = {}
    sched._cost = {}
    sched._errors = {}
    sched._pool = SimpleNamespace(_max_workers=6)
    sched._game_mode_skip = lambda name: False
    return sched


print("[1] 跑过的任务进面板")
sched = make_sched()
now = datetime.now()
sched._run("fast_task", now, 60, lambda: None)
st = sched.status()
check("任务数对得上", st["task_count"] == 1 and len(st["tasks"]) == 1, str(st["tasks"]))
row = st["tasks"][0]
check("有任务名", row["name"] == "fast_task", str(row))
check("有上次时间", bool(row["last"]))
check("有应有间隔", row["every"] == 60, str(row))
check("有耗时", "seconds" in row and row["seconds"] >= 0, str(row))
check("刚跑完不算超期", row["late"] is False, str(row))
check("没失败", row["failures"] == 0 and row["last_error"] == "", str(row))
check("有 workers", st["workers"] == 6)
check("last_runs 兼容老字段", "fast_task" in st["last_runs"])

print("[2] 超期能标出来")
sched2 = make_sched()
sched2._last["sleepy"] = datetime.now() - timedelta(hours=5)
sched2._intervals["sleepy"] = 60.0
st2 = sched2.status()
check("超期被点名", st2["late"] == ["sleepy"], str(st2["late"]))
check("行内标黄", st2["tasks"][0]["late"] is True, str(st2["tasks"][0]))

print("[3] 跳过计数")
sched3 = make_sched()
sched3._skips = {"slow_task": 7}
sched3._last["slow_task"] = datetime.now()
sched3._intervals["slow_task"] = 300.0
row = sched3.status()["tasks"][0]
check("跳过次数带出来", row["skips"] == 7, str(row))

print("[4] 失败记账")
sched4 = make_sched()


def boom():
    raise ValueError("模型超时")


sched4._run("bad_task", datetime.now(), 60, boom)
st4 = sched4.status()
row = st4["tasks"][0]
check("失败了不崩", st4["task_count"] == 1)
check("记了失败次数", row["failures"] == 1, str(row))
check("记了错误原文", "模型超时" in row["last_error"] and "ValueError" in row["last_error"], str(row))
check("记了时间", bool(row["error_at"]))
check("failing 里有它", st4["failing"] == ["bad_task"], str(st4["failing"]))
sched4._run("bad_task", datetime.now(), 0, boom)
check("再失败一次累加", sched4.status()["tasks"][0]["failures"] == 2)
check("有失败的任务排前面", sched4.status()["tasks"][0]["name"] == "bad_task")

print("[5] 慢任务算慢")
sched5 = make_sched()
sched5._last["slow"] = datetime.now()
sched5._intervals["slow"] = 60.0
sched5._cost["slow"] = 9.5
row = sched5.status()["tasks"][0]
check("慢任务标出来", row["slow"] is True and row["seconds"] == 9.5, str(row))

print("[6] /api/scheduler 接口")
cap = {}


def fake_self(app):
    def _json(payload, status=200):
        cap["payload"] = payload
        cap["status"] = status

    return SimpleNamespace(app=app, _json=_json)


sched6 = make_sched()
sched6._run("mind", datetime.now(), 60, lambda: None)
app = SimpleNamespace(scheduler=sched6, brain=FakeBrain())
srv.Handler._scheduler_panel(fake_self(app))
check("接口 ok", cap["payload"].get("ok") is True, str(cap["payload"])[:200])
check("接口 enabled", cap["payload"].get("enabled") is True)
check("接口带任务", cap["payload"].get("tasks") and cap["payload"]["tasks"][0]["name"] == "mind")

app_none = SimpleNamespace(scheduler=None, brain=SimpleNamespace())
srv.Handler._scheduler_panel(fake_self(app_none))
check("没开调度也不炸", cap["payload"].get("enabled") is False and cap["payload"]["tasks"] == [], str(cap["payload"]))

print("[7] /api/cost 接口")
import json
import tempfile
from datetime import datetime as _dt

usage_dir = Path(tempfile.mkdtemp(prefix="costtest_"))
_today = _dt.now()
_yday = _today - timedelta(days=1)
rows = [
    {"at": _today.isoformat(timespec="seconds"), "purpose": "chat", "prompt": 1000, "completion": 100, "total": 1100, "cache_hit": 400},
    {"at": _today.isoformat(timespec="seconds"), "purpose": "mind", "prompt": 500, "completion": 50, "total": 550, "cache_hit": 100},
    {"at": _yday.isoformat(timespec="seconds"), "purpose": "chat", "prompt": 2000, "completion": 200, "total": 2200, "cache_hit": 900},
]
(usage_dir / "usage.jsonl").write_text(
    "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
)
app2 = SimpleNamespace(
    scheduler=None,
    brain=FakeBrain(),
    cfg=SimpleNamespace(data_dir=usage_dir),
)
srv.Handler._cost_panel(fake_self(app2), {})
pay = cap["payload"]
check("成本接口 ok", pay.get("ok") is True, str(pay)[:200])
check("今日 token 来自 usage.jsonl", pay.get("daily_total") == 1650, str(pay.get("daily_total")))
check("最近窗口有数（不再恒 0）", pay.get("window_calls") >= 2, str(pay.get("window_calls")))
check("按用途拆分在", "聊天" in (pay.get("breakdown") or {}), str(pay.get("breakdown")))
check("今日缓存命中换算", pay.get("cache_hit_tokens") == 500, str(pay.get("cache_hit_tokens")))
check("缓存率是百分比", pay.get("cache_rate") == round(500 / 1500 * 100, 1), str(pay.get("cache_rate")))
check("按天序列在（走势图有东西可画）", isinstance(pay.get("by_day"), list) and len(pay["by_day"]) == 2, str(pay.get("by_day")))
check("每天带 token 数", [d.get("tokens") for d in pay["by_day"]] == [2200, 1650], str(pay.get("by_day")))
check("按用途带真 token", (pay.get("by_purpose") or [{}])[0].get("tokens") == 3300, str(pay.get("by_purpose")[:2]))
check("有 traces 摘要", isinstance(pay.get("traces"), dict), str(type(pay.get("traces"))))
srv.Handler._cost_panel(fake_self(app2), {"days": ["30"]})
check("days 参数生效", cap["payload"].get("days") == 30, str(cap["payload"].get("days")))
srv.Handler._cost_panel(fake_self(app2), {"days": ["999"]})
check("days 上限夹住", cap["payload"].get("days") == 30)
srv.Handler._cost_panel(fake_self(app2), {"days": ["abc"]})
check("days 乱写不炸", isinstance(cap["payload"].get("days"), int))
app_bare = SimpleNamespace(scheduler=None, brain=FakeBrain())
srv.Handler._cost_panel(fake_self(app_bare), {})
check("没有 cfg 也能出面板", cap["payload"].get("ok") is True and cap["payload"].get("by_day") == [], str(cap["payload"])[:200])

print("[8] 路径已登记")
check("/api/scheduler 在 EXTRA_GET", "/api/scheduler" in srv.Handler.EXTRA_GET)
check("/api/cost 在 EXTRA_GET", "/api/cost" in srv.Handler.EXTRA_GET)

print(f"\nPASS {PASS} / FAIL {FAIL}")
sys.exit(1 if FAIL else 0)