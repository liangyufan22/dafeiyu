# -*- coding: utf-8 -*-
"""链式思考（回忆 → 推断 → 计划）的离线测试。

    python tests/test_mind_chain.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.memory import Store  # noqa: E402
from deepseek_qq.mind import Mind  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


class FakeCfg:
    def __init__(self, mind: dict | None = None):
        self.mind = mind or {"enabled": True, "interval_minutes": 0, "max_acts_per_day": 0,
                             "min_gap_minutes": 0, "timeout": 20}

    def get(self, dotted: str, default=None):
        if dotted == "bot.mind":
            return self.mind
        if dotted == "bot.proactive.quiet_hours":
            return []
        return default


class ScriptedLLM:
    """按调用顺序返回不同 JSON：链式三步 + 最后一轮主输出。"""

    def __init__(self, replies: list[dict]):
        self.replies = list(replies)
        self.calls: list[str] = []

    def chat(self, messages, **kwargs):
        self.calls.append(str(messages[-1].get("content"))[:40])
        payload = self.replies.pop(0) if self.replies else {"thoughts": ["（没有更多）"], "act": {"do": "none"}}
        return json.dumps(payload, ensure_ascii=False)


class FakeDrives:
    def __init__(self, level: float):
        self.level = level
        self.satisfied: list[str] = []

    def levels(self):
        return {"affiliation": self.level, "curiosity": 0.3}

    def tick(self, now=None):
        return self.levels()

    def satisfy(self, name, amount=0.4):
        self.satisfied.append(name)


class FakeMemory:
    def owner_scope(self):
        return "owner"

    def recall(self, scope, query, limit=6, reinforce=False):
        class Hit:
            text = "上次他说膝盖疼，我让他先歇两天"
        return [Hit()]


def make(tmp: Path, replies: list[dict], level: float = 0.8):
    store = Store(tmp)
    store.state["owner_qq"] = 10001
    store.state["last_user_at"] = (datetime.now() - timedelta(minutes=40)).isoformat(timespec="seconds")
    llm = ScriptedLLM(replies)
    drives = FakeDrives(level)
    mind = Mind(store, llm, FakeCfg(), memory_hub=FakeMemory(), drives=drives, log_path=tmp / "mind.jsonl")
    return store, llm, mind, drives


MAIN = {
    "thoughts": ["都这个点了，问一句也行"],
    "mood": "有点想他",
    "goals": [],
    "act": {"do": "message", "message": "膝盖还疼吗，别硬撑", "reason": "记着他疼"},
    "drive_satisfied": "affiliation",
}

CHAIN = [
    {"focus": "他膝盖到底好没好", "evidence": ["他说膝盖疼", "我让他歇两天"]},
    {"his_state": "大概在忙", "my_read": "问一句不过分", "risk": "他可能在开会"},
    {"options": ["直接问", "等他先开口"], "choose": "message", "why": "关心不用等"},
]


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="chain-"))
    try:
        # 1. 驱力够高 → 自动走链式
        store, llm, mind, drives = make(tmp / "a", CHAIN + [MAIN], level=0.8)
        res = mind.tick(force=True)
        check("链式被触发", res.get("deep") is True, str(res.get("deep")))
        check("跑了 4 次调用（3 步链 + 主输出）", len(llm.calls) == 4, f"{len(llm.calls)} 次：{llm.calls}")
        chain = res.get("chain") or []
        check("三步都有记录", [c.get("step") for c in chain] == ["recall", "infer", "plan"],
              str([c.get("step") for c in chain]))
        check("回忆步有产出", (chain[0].get("out") or {}).get("focus") == "他膝盖到底好没好", str(chain[0]))
        check("推断步有产出", (chain[1].get("out") or {}).get("his_state") == "大概在忙")
        check("计划步选了 message", (chain[2].get("out") or {}).get("choose") == "message")
        check("最终决定照做", (res.get("decision") or {}).get("do") == "message", str(res.get("decision")))
        check("链式记录进了 state", len((mind.state().get("last_chain") or [])) == 3)
        check("快照能看到链", len((mind.snapshot().get("last_chain") or [])) == 3)

        # 2. 驱力不高 → 只跑一轮（省 token）
        store2, llm2, mind2, _ = make(tmp / "b", [MAIN], level=0.2)
        res2 = mind2.tick(force=True)
        check("驱力低不走链式", res2.get("deep") is False, str(res2.get("deep")))
        check("只调用 1 次", len(llm2.calls) == 1, f"{len(llm2.calls)} 次")
        check("仍然有决定", (res2.get("decision") or {}).get("do") == "message")

        # 3. 强制 deep
        store3, llm3, mind3, _ = make(tmp / "c", CHAIN + [MAIN], level=0.1)
        res3 = mind3.tick(force=True, deep=True)
        check("可以强制深想", res3.get("deep") is True and len(llm3.calls) == 4, f"{len(llm3.calls)} 次")

        # 4. 链式某步失败不崩，仍能给出结果
        store4, llm4, mind4, _ = make(tmp / "d", [{}, {}, {}, MAIN], level=0.9)
        res4 = mind4.tick(force=True)
        check("链式返回空也照常跑完", res4.get("ok") is True, str(res4.get("ok")))
        check("失败时决定还在", (res4.get("decision") or {}).get("do") == "message")
        # 5. 跨重启连续性：念头 / 目标 / 驱力 / 自我认知都要还在
        store5, llm5, mind5, drives5 = make(
            tmp / "e",
            [CHAIN + [dict(MAIN, goals=[{"text": "问问他早课", "urge": 0.8}])]][0],
            level=0.7,
        )
        mind5.tick(force=True)
        before_thoughts = len(mind5.thoughts())
        before_goals = len(mind5.goals())
        store5.save_state()
        store6 = Store(tmp / "e")
        mind6 = Mind(store6, ScriptedLLM([]), FakeCfg(), drives=FakeDrives(0.5))
        check("重启后念头还在", len(mind6.thoughts()) == before_thoughts, f"{len(mind6.thoughts())}/{before_thoughts}")
        check("重启后目标还在", len(mind6.goals()) == before_goals, f"{len(mind6.goals())}/{before_goals}")
        check("重启后情绪还在", bool(mind6.state().get("mood")), str(mind6.state().get("mood")))
        check("重启后链式记录还在", len(mind6.state().get("last_chain") or []) == 3)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"链式思考测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
