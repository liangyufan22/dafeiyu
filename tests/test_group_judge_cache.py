# -*- coding: utf-8 -*-
"""B3 守护：群聊判断模型要花在刀刃上。

体检：`group_judge` 107 次 / 41,218 token，而且在所有本地闸之前就调模型；
紧接着的"对他没耐心/火气大就不接"是纯本地判断，白花一次模型往返。
改法（2026-11-12）：①态度闸提到 judge 之前；②judge 结论 90 秒内复用。
"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import brain_reply, group_judge  # noqa: E402

SRC = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")


class TestSourceOrder(unittest.TestCase):
    def test_attitude_gate_before_judge(self):
        i_att = SRC.find("对他的耐心")
        i_judge = SRC.find("self._group_verdict(event, history, now)")
        self.assertGreater(i_att, 0)
        self.assertGreater(i_judge, 0)
        self.assertLess(i_att, i_judge, "态度闸要先于判断模型（先免费否掉再花钱）")

    def test_attitude_gate_only_once(self):
        self.assertEqual(SRC.count("对他的耐心"), 1, "别留两份一样的闸")

    def test_judge_called_through_helper(self):
        self.assertNotIn("group_judge.judge(\n                    self.brain_llm", SRC)


class TestVerdictCache(unittest.TestCase):
    def make(self, verdict):
        calls = []

        def fake_judge(client, text, history, **kw):
            calls.append(text)
            return dict(verdict)

        orig = group_judge.judge
        group_judge.judge = fake_judge
        self.addCleanup(lambda: setattr(group_judge, "judge", orig))
        self.calls = calls
        stub = SimpleNamespace(
            store=SimpleNamespace(state={}),
            brain_llm=None,
            llm=None,
            persona={"name": "大肥鱼"},
            GROUP_JUDGE_TTL=90,
            GROUP_JUDGE_CACHE_MAX=40,
        )
        return stub

    def verdict(self, stub, text="哈哈哈", mentioned=False, now=None):
        event = SimpleNamespace(group_id=123, text=text, mentioned=mentioned)
        return brain_reply.BrainReplyMixin._group_verdict(
            stub, event, [], now or datetime(2026, 11, 12, 21, 0))

    def test_second_identical_message_uses_cache(self):
        stub = self.make({"speak": True, "tone": "轻松"})
        self.verdict(stub)
        self.verdict(stub)
        self.assertEqual(len(self.calls), 1, "90 秒内同一句话不该再问一次模型")

    def test_different_text_calls_model(self):
        stub = self.make({"speak": True})
        self.verdict(stub, "哈哈哈")
        self.verdict(stub, "在干嘛")
        self.assertEqual(len(self.calls), 2)

    def test_mention_state_is_part_of_key(self):
        stub = self.make({"speak": True})
        self.verdict(stub, "在吗", mentioned=False)
        self.verdict(stub, "在吗", mentioned=True)
        self.assertEqual(len(self.calls), 2, "被点名和没被点名结论可能不同")

    def test_cache_expires(self):
        stub = self.make({"speak": True})
        base = datetime(2026, 11, 12, 21, 0)
        self.verdict(stub, "哈哈哈", now=base)
        self.verdict(stub, "哈哈哈", now=base + timedelta(seconds=600))
        self.assertEqual(len(self.calls), 2, "过期后要重新问")

    def test_cache_is_bounded(self):
        stub = self.make({"speak": True})
        for i in range(60):
            self.verdict(stub, "句子%d" % i)
        self.assertLessEqual(len(stub.store.state["group_judge_cache"]), 40)

    def test_cache_records_last_verdict(self):
        stub = self.make({"speak": False, "why": "在聊别人的事"})
        out = self.verdict(stub)
        self.assertFalse(out.get("speak"))
        self.assertEqual(stub.store.state["last_group_judge"]["verdict"]["why"], "在聊别人的事")

    def test_broken_cache_does_not_crash(self):
        stub = self.make({"speak": True})
        stub.store.state["group_judge_cache"] = ["垃圾", 3, None]
        self.verdict(stub)
        self.assertEqual(len(self.calls), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
