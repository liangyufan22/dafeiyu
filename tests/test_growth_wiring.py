# -*- coding: utf-8 -*-
"""成长系统接线守护（`growth.py` 以前整个模块没有任何调用者）。

以前：快照、里程碑、周报全是死代码，连 `/成长` 命令都没有，她也没有任何"长期方向"。
现在：`growth_tick` 每天记一行快照、里程碑达成写进念头（会进提示词）+ 过外发闸告诉他、
每 7 天出一份周报；`mind` 的提示词里有"下一件事"；面板 `/api/growth` 能看。
"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import growth  # noqa: E402
from deepseek_qq.brain_ticks import BrainTicksMixin  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakeBank:
    def __init__(self):
        self.facts = [{"text": f"事实{i}", "status": "active"} for i in range(12)]
        self.episodes = [{"summary": f"事{i}", "ts": datetime.now().isoformat(timespec="seconds"),
                          "topics": ["测试"]} for i in range(8)]
        self.journal = [{"text": f"日记{i}"} for i in range(5)]
        self.core = [{"text": f"核心{i}"} for i in range(3)]


class FakeStore:
    def __init__(self):
        self.state = {"human": {"relationship_messages": 20, "relationship_depth": 0.22}}
        self.bank = FakeBank()
        self.thoughts = []
        self.saved = 0

    def add_thought(self, text):
        self.thoughts.append(text)
        self.state.setdefault("thoughts", []).append(text)

    def save_state(self):
        self.saved += 1


class FakeCfg:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)

    def get(self, key, default=None):
        return default


class FakeSelfModel:
    def __init__(self):
        self.actions = []

    def note_action(self, kind, detail="", now=None):
        self.actions.append((kind, detail))


class FakeOutbound:
    def __init__(self):
        self.sent = []
        self.deferred = []

    def send(self, text, kind="", meta=None, now=None, sender=None):
        self.sent.append((kind, text))
        return True

    def defer(self, text, kind="", meta=None, now=None):
        self.deferred.append((kind, text))


class Stub:
    growth_tick = BrainTicksMixin.growth_tick
    persona = {"name": "大肥鱼"}

    def __init__(self):
        self._dir = tempfile.mkdtemp()
        self.store = FakeStore()
        self.cfg = FakeCfg(self._dir)
        self.self_model = FakeSelfModel()
        self.outbound = FakeOutbound()

    def _save_state(self):
        self.store.save_state()


print("== 快照：一天只记一行 ==")
stub = Stub()
now = datetime(2026, 10, 29, 9, 0)
out1 = stub.growth_tick(now)
check("第一次跑了会记快照", out1.get("snapshot") is True, str(out1))
files = list(Path(stub.cfg.data_dir).glob("growth.jsonl"))
check("growth.jsonl 落盘了", bool(files) and files[0].exists())
rows = growth.history(stub.cfg.data_dir, 10)
check("同一天只有一行", len(rows) == 1, str(len(rows)))
out2 = stub.growth_tick(now + timedelta(hours=3))
check("同一天第二次不再写", out2.get("snapshot") is False, str(out2))
out3 = stub.growth_tick(now + timedelta(days=1))
check("第二天又记一行", out3.get("snapshot") is True)
check("两天两条", len(growth.history(stub.cfg.data_dir, 10)) == 2)

print("== 里程碑：她会想到、会想跟他说 ==")
check("counters 算得出来", growth.counters(stub.store)["memories"] > 0)
stub.store.state["growth"] = {"milestones": []}
fresh = growth.check_milestones(stub.store, stub.persona)
check("有新解锁的里程碑", bool(fresh), str(fresh))
stub2 = Stub()
stub2.store.state["growth"] = {"milestones": []}
out = stub2.growth_tick(now)
check("growth_tick 把里程碑写进念头（会进提示词）",
      any("达成" in t for t in stub2.store.thoughts), str(stub2.store.thoughts[:2]))
check("里程碑会过外发闸告诉他", any(k == "growth" for k, _ in stub2.outbound.sent),
      str(stub2.outbound.sent[:2]))
again = growth.check_milestones(stub2.store, stub2.persona)
check("同一条里程碑不会重复庆祝", again == [], str(again))

print("== 周报 + 下一站 ==")
report = growth.weekly_report(stub.store, stub.cfg.data_dir, now)
check("周报有内容", "这周回顾" in report, report[:60])
check("周报提到攒了多少记忆", "记忆攒到" in report)
nxt = growth.next_target(stub.store)
check("能算出下一站（长期方向）", nxt is not None and nxt.get("remain", 0) > 0, str(nxt))
summary = growth.summary_text(stub.store, stub.persona)
check("/成长 的摘要有人话", "认识" in summary and "关系深度" in summary, summary[:60])

stub3 = Stub()
stub3.growth_tick(now)
# 2026-11-16：周报不再发消息（它是内部统计，带 `-` 列表和「记忆攒到 N 条」，
# 发出去一眼机器人）。改成只存 state，用户主动问或在面板里看。
check("周报存进 state（不发消息）",
      bool(stub3.store.state.get("growth_weekly")) and "这周回顾" in str(stub3.store.state.get("growth_weekly")))
check("周报不再占用外发额度", not any("这周回顾" in text for _, text in stub3.outbound.sent),
      str(stub3.outbound.sent)[:160])
stub3.growth_tick(now + timedelta(days=1))
weekly_again = [t for k, t in stub3.outbound.sent if "这周回顾" in t]
check("一周内也不会有周报消息", len(weekly_again) == 0, str(len(weekly_again)))

print(f"\n成长系统接线测试全部通过 [OK] （{PASS} 项）" if FAIL == 0 else f"\n失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
