# -*- coding: utf-8 -*-
"""整机连接（阶段4）：意识闭环 —— 她做的事要"心里有数"。

以前：成功只安抚驱力，失败只写日志；不做成事不开心、做不成也不长记性，
"她做的事"和"她自己的状态"是割裂的。
现在 `_note_act_result()` 统一回写四处：心情/压力、记忆、自我模型、act_log。
"""

from __future__ import annotations

import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain_mind import BrainMindMixin  # noqa: E402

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
        self.episodes = []
        self.journals = []

    def add_episode(self, summary, topics=None, importance=0.5, kind="event", **kw):
        self.episodes.append({"summary": summary, "topics": topics or [], "kind": kind})
        return True

    def add_journal(self, text, **kw):
        self.journals.append(text)
        return True


class FakeStore:
    def __init__(self):
        self.state = {"mood": {"valence": 0.1, "energy": 0.6, "label": "平静"},
                      "human": {"stress": 0.2, "energy": 0.7}}
        self.bank = FakeBank()
        self.lock = threading.Lock()

    def save_state(self):
        return None


class FakeSelfModel:
    def __init__(self):
        self.actions = []

    def note_action(self, kind, detail="", now=None, **kw):
        self.actions.append((kind, detail))


class Stub:
    _note_act_result = BrainMindMixin._note_act_result
    _save_state = lambda self: None

    def __init__(self):
        self.store = FakeStore()
        self.self_model = FakeSelfModel()


print("== 做成事：心情变好、写进经历、记进自我模型 ==")
s = Stub()
v0 = s.store.state["mood"]["valence"]
s._note_act_result("learn", True, "学了三角洲压枪")
mood = s.store.state["mood"]
check("心情变好了", mood["valence"] > v0, f"{v0} -> {mood['valence']}")
check("压力降了", s.store.state["human"]["stress"] <= 0.2, str(s.store.state["human"]["stress"]))
check("写了一条经历进记忆", len(s.store.bank.episodes) == 1, str(s.store.bank.episodes))
check("经历里带上了做了什么", "学了三角洲压枪" in s.store.bank.episodes[0]["summary"])
check("自我模型记了一笔", any(k.startswith("act_") for k, _ in s.self_model.actions))
check("行为日志有记录", len(s.store.state.get("act_log") or []) == 1)

print("== 做不成：心情变差、写进日记（长记性）、压力上升 ==")
s2 = Stub()
v0 = s2.store.state["mood"]["valence"]
st0 = s2.store.state["human"]["stress"]
s2._note_act_result("edit", False, "测试没通过")
check("心情变差", s2.store.state["mood"]["valence"] < v0, f"{v0} -> {s2.store.state['mood']['valence']}")
check("压力上升", s2.store.state["human"]["stress"] > st0, str(s2.store.state["human"]["stress"]))
check("写进日记（这条没成）", len(s2.store.bank.journals) == 1 and "没做成" in s2.store.bank.journals[0])
check("没写成经历", len(s2.store.bank.episodes) == 0)
check("行为日志记了失败", (s2.store.state.get("act_log") or [{}])[0].get("ok") is False)

print("== 上下限：连着成功 / 连着失败都不会飘 ==")
s3 = Stub()
for _ in range(40):
    s3._note_act_result("learn", True, "又学了点")
check("心情不会冲上天（≤0.75）", s3.store.state["mood"]["valence"] <= 0.75, str(s3.store.state["mood"]["valence"]))
for _ in range(80):
    s3._note_act_result("edit", False, "又没成")
check("心情不会跌到底（≥-0.6）", s3.store.state["mood"]["valence"] >= -0.6, str(s3.store.state["mood"]["valence"]))
check("压力封顶 1.0", s3.store.state["human"]["stress"] <= 1.0, str(s3.store.state["human"]["stress"]))
check("行为日志有上限（≤30 条）", len(s3.store.state.get("act_log") or []) <= 30,
      str(len(s3.store.state.get("act_log") or [])))

print(f"\n整机连接阶段4测试全部通过 [OK] （{PASS} 项）" if FAIL == 0 else f"\n失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
