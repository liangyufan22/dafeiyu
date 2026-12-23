# -*- coding: utf-8 -*-
"""技能回放：成功任务 → 技能库 → 新任务不逐步调模型。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.agent_runtime import AgentRuntime, JobStore  # noqa: E402
from deepseek_qq.skill_bank import SkillBank  # noqa: E402

PASS = 0
FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ok] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f"：{detail}" if detail else ""))


class FakeDesktop:
    def page_info(self):
        return {"ok": True, "title": "桌面", "text": "目录已建好"}

    def cdp_info(self):
        return {"ok": False}


class FakeBridge:
    def __init__(self):
        self.calls = []

    def available(self, cap):
        return True

    def call(self, cap, args):
        self.calls.append((cap, args))
        return {"ok": True, "message": "建好了"}


def main():
    with tempfile.TemporaryDirectory(prefix="pc_replay_") as td:
        base = Path(td)
        store = JobStore(base)
        bank = SkillBank(base)
        source_job = store.new("新建一个测试目录")
        source_job["status"] = "done"
        source_job["done_expect"] = "目录已建好"
        source_job["history"] = [
            {"cap": "file.mkdir", "args": {"path": "桌面/测试目录"}, "ok": True},
        ]
        skill = bank.learn(source_job)
        check("成功任务生成技能", skill is not None)
        check("技能有步骤", len(skill["steps"]) == 1 if skill else False)

        bridge = FakeBridge()
        runtime = AgentRuntime(store=store, bridge=bridge, desktop=FakeDesktop(), llm=None,
                               skill_bank=bank, allowed_hosts=[])
        job = runtime.start("再建一个同样的测试目录", replay_skill_id=skill["skill_id"])
        result = runtime.run(job["job_id"], confirmed=True)
        check("技能回放完成", result.get("status") == "done", str(result))
        check("回放没有调模型", runtime.llm is None)
        check("回放执行了真实一步", bridge.calls == [("file.mkdir", {"path": "桌面/测试目录"})],
              str(bridge.calls))
        check("回放置信度上升", bank.get(skill["skill_id"])["confidence"] >= 0.7,
              str(bank.get(skill["skill_id"])["confidence"]))

    print(f"PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
