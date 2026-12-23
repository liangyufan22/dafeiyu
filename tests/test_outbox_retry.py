# -*- coding: utf-8 -*-
"""A6 守护：主动消息发不出去要进队列，不许当场消失。

体检：`发消息最终失败（send_private_msg，重试 N 次）… NTEvent serviceAndMethod:
NodeIKernelMsgService/sendMsg` 出现 94 次 —— 每次只打一行 WARNING，那句话就没了。
"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import outbound as ob  # noqa: E402
from deepseek_qq import adaptive  # noqa: E402
from _adaptive_fixture import cfg as _adaptive_cfg  # noqa: E402

# 这个测试不经过 Brain，但重试/队列/补发阈值现在全是 adaptive 现算的；
# 绑定一份固定假状态，才测得到真实的运行时路径，而不是未绑定的空值。
_adaptive_cfg()


class FakeStore:
    def __init__(self):
        self.state = {"outbox": []}


class FakeBrain:
    def __init__(self, fail=False):
        self.cfg = {}
        self.owner_qq = 1001
        self.store = FakeStore()
        self.onebot = self
        self.fail = fail

    def send_private(self, uid, text):
        if self.fail:
            raise RuntimeError("NTEvent serviceAndMethod:NodeIKernelMsgService/sendMsg")
        return [{"ok": True}]

    def _send_plain(self, uid, text, proactive=False, kind=""):
        if self.fail:
            raise RuntimeError("NTEvent")
        return True


class TestRequeue(unittest.TestCase):
    def test_requeue_appends_with_tries(self):
        brain = FakeBrain()
        out = ob.Outbound(brain)
        self.assertTrue(out.requeue("你好", kind="notice", reason="NTEvent"))
        rows = brain.store.state["outbox"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["tries"], 1)
        self.assertIn("NTEvent", rows[0]["meta"]["last_error"])

    def test_requeue_gives_up_after_max(self):
        brain = FakeBrain()
        out = ob.Outbound(brain)
        meta = None
        for _ in range(adaptive.max_tries()):
            self.assertTrue(out.requeue("你好", meta=meta))
            meta = {"tries": brain.store.state["outbox"][-1]["tries"]}
        # 第 4 次超上限：不再进队列，免得永远堵着
        self.assertFalse(out.requeue("你好", meta=meta))
        self.assertEqual(len(brain.store.state["outbox"]), adaptive.max_tries())

    def test_send_failure_goes_to_queue(self):
        brain = FakeBrain(fail=True)
        out = ob.Outbound(brain)
        out.check = lambda now=None, kind="": (True, "")   # 跳过"能发吗"那层
        ok = out.send("这句话发不出去")
        self.assertFalse(ok)
        rows = brain.store.state["outbox"]
        self.assertEqual(len(rows), 1)
        self.assertIn("这句话发不出去", rows[0]["text"])

    def test_send_success_does_not_queue(self):
        brain = FakeBrain()
        out = ob.Outbound(brain)
        out.check = lambda now=None, kind="": (True, "")
        self.assertTrue(out.send("正常一句"))
        self.assertEqual(brain.store.state["outbox"], [])

    def test_flush_keeps_items_when_send_fails(self):
        brain = FakeBrain(fail=True)
        out = ob.Outbound(brain)
        out.check = lambda now=None, kind="": (True, "")
        out.defer("攒着的一句")
        ok = out.flush()
        self.assertFalse(ok)
        rows = brain.store.state["outbox"]
        self.assertEqual(len(rows), 1, "补发失败不能把攒的话弄丢")
        self.assertGreaterEqual(rows[0]["tries"], 1)

    def test_flush_drops_after_max_tries(self):
        brain = FakeBrain(fail=True)
        out = ob.Outbound(brain)
        out.check = lambda now=None, kind="": (True, "")
        out.defer("攒着的一句")
        brain.store.state["outbox"][0]["tries"] = adaptive.max_tries()
        out.flush()
        self.assertEqual(brain.store.state["outbox"], [], "超过上限就别永远堵着")

    def test_flush_clears_queue_on_success(self):
        brain = FakeBrain()
        out = ob.Outbound(brain)
        out.check = lambda now=None, kind="": (True, "")
        out.defer("攒着的一句")
        self.assertTrue(out.flush())
        self.assertEqual(brain.store.state["outbox"], [])


class TestWiring(unittest.TestCase):
    def test_send_plain_requeues(self):
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
        self.assertIn("outbound.requeue(", src)
        self.assertIn("NTEvent … sendMsg", src)

    def test_outbound_max_tries_is_runtime(self):
        self.assertGreaterEqual(adaptive.max_tries(), 1)
        self.assertLessEqual(adaptive.max_tries(), 12)

    def test_meta_tries_survives(self):
        brain = FakeBrain()
        out = ob.Outbound(brain)
        out.requeue("a", meta={"tries": 1})
        self.assertEqual(brain.store.state["outbox"][0]["tries"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
