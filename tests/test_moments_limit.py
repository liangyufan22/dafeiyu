# -*- coding: utf-8 -*-
"""说说限额与"记得自己发了几条"的测试。"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import sys
import threading
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


print("== 配置：说说一天几条 ==")
import _adaptive_fixture
cfg_raw = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))["bot"]["moments"]
cfg = _adaptive_fixture.cfg("config.json")
check("max_per_day 交给自适应", cfg_raw.get("max_per_day") == "auto", str(cfg_raw.get("max_per_day")))
check("一天至少能发一条", int(cfg.get("bot.moments.max_per_day")) >= 1,
      str(cfg.get("bot.moments.max_per_day")))
check("两条之间至少半小时", float(cfg.get("bot.moments.min_gap_hours")) >= 0.5,
      str(cfg.get("bot.moments.min_gap_hours")))
check("随机检查间隔非零", float(cfg.get("bot.moments.random_check_minutes")) > 0,
      str(cfg.get("bot.moments.random_check_minutes")))

print("== 代码：限额必须在唯一出口 ==")
src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_mind.py")
check("publish_moment 有 force 参数", "force: bool = False" in src)
check("限额写在 publish_moment 里", '今天已经发了' in src)
check("刚发过就会拦", "刚发过，还得等" in src)
check("moment_tick 不再被 0 掐死", "per_day > 0 and int(self.store.state" in src)
check("生成时会告诉她今天几条", "你今天已经发了" in src)

cmds = (ROOT / "deepseek_qq" / "brain_commands.py").read_text(encoding="utf-8")
check("/说说 空参数会报数", "今天发了 {today} 条说说" in cmds)
check("他亲口让发时越过限额", "force=True" in cmds)

reply = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
check("聊天旁注里带今天的条数", "【今天说说】" in reply)
check("旁注要求照实说别猜", "照实说，别猜" in reply)

print("== 真机行为：连续调用会被拦 ==")
import tempfile

from deepseek_qq.brain_mind import BrainMindMixin  # noqa: E402


class FakeStore:
    def __init__(self):
        self.state = {"daily": {"date": datetime.now().date().isoformat(), "moments": 3}}
        self.bank = None
        self.sent = []

    def roll_day(self, now=None):
        today = (now or datetime.now()).date().isoformat()
        if (self.state.get("daily") or {}).get("date") != today:
            self.state["daily"] = {"date": today, "moments": 0}

    def recent_moment_texts(self, n=3):
        return ["已经发过的一条"]

    def save_state(self):
        pass


class Stub:
    store = FakeStore()
    _moment_guard = threading.Lock()
    cfg_data = {"bot": {"moments": {"enabled": True, "max_per_day": 3, "min_gap_hours": 2.5}}}

    class _Cfg:
        def __init__(self, data):
            self.data = data

        def get(self, key, default=None):
            cur = self.data
            for part in key.split("."):
                if not isinstance(cur, dict) or part not in cur:
                    return default
                cur = cur[part]
            return cur

    cfg = None

    def _set_activity(self, *a, **k):
        pass


Stub.cfg = Stub._Cfg(Stub.cfg_data)
stub = Stub()
stub._last_moment_time = lambda: datetime.now() - timedelta(minutes=10)   # 刚发过
out = BrainMindMixin.publish_moment(stub, manual="再来一条", force=False)
check("今天满 3 条就发不出去了", out.get("ok") is False, str(out))
check("拒绝理由是人话", "今天已经发了" in str(out.get("error")), str(out.get("error")))

stub2 = Stub()
stub2.store = FakeStore()
stub2.store.state["daily"]["moments"] = 1
stub2._last_moment_time = lambda: datetime.now() - timedelta(minutes=10)
out2 = BrainMindMixin.publish_moment(stub2, manual="再来一条", force=False)
check("间隔不够也发不出去", out2.get("ok") is False, str(out2))
check("间隔不够会说还等多久", "还得等" in str(out2.get("error")), str(out2.get("error")))

print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
raise SystemExit(0 if FAIL == 0 else 1)
