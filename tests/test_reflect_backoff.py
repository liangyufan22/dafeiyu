# -*- coding: utf-8 -*-
"""A5 守护：记忆整理失败要冷却、要降级、不能丢记忆。

以前的毛病（2026-11-10 起 13 小时）：`parse_json` 失败只 `return False`，
不设冷却、不动游标、`pending` 不减，而 `reflect_if_due` 是 60 秒一次的调度，
于是每轮重发一次 ≈3k token 的完整提示词 —— 312 次白烧约一百万 token，记忆一条没进。
"""
from __future__ import annotations

import sys
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.brain_mind import (
    REFLECT_BACKOFF_SECONDS,
    REFLECT_FALLBACK_AFTER,
    BrainMindMixin,
)


class FakeBank:
    def __init__(self):
        self.episodes = []
        self.cursor = 0

    def add_episode(self, text, topics=None, importance=0.5, mood="", verification="", **kw):
        self.episodes.append({"text": text, "importance": importance})
        return True

    def get_cursor(self, qq):
        return self.cursor

    def set_cursor(self, qq, value):
        self.cursor = value


def make_stub(**state):
    stub = SimpleNamespace()
    stub.owner_qq = 1001
    stub.owner_name = "阿明"
    stub.store = SimpleNamespace(state=dict(state), bank=FakeBank())
    stub._save_state = lambda: None
    stub.health = []
    stub._health = lambda: SimpleNamespace(report=lambda *a, **k: stub.health.append(a))
    stub.cfg = SimpleNamespace(get=lambda key, default=None: default)
    stub._reflect_lock = threading.Lock()
    stub._reflect_calls = 0

    def fake_chat(*args, **kwargs):
        stub._reflect_calls += 1
        raise RuntimeError("模型不给面子")

    stub.llm = SimpleNamespace(chat=fake_chat)
    # 把真方法挂上去（真身是 mixin，测试里用空壳顶替）
    stub._reflect_save_raw = (
        lambda chunk, cursor, every, now: BrainMindMixin._reflect_save_raw(
            stub, chunk, cursor, every, now
        )
    )
    return stub


CHUNK = [
    {"role": "user", "text": "今天好累啊", "ts": "2026-11-10T01:04:00"},
    {"role": "assistant", "text": "那先躺一会儿嘛", "ts": "2026-11-10T01:05:00"},
]


class TestBackoff(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(REFLECT_BACKOFF_SECONDS, 1800)
        self.assertEqual(REFLECT_FALLBACK_AFTER, 3)

    def test_first_failure_sets_backoff(self):
        stub = make_stub()
        now = datetime(2026, 11, 10, 1, 4, 0)
        BrainMindMixin._reflect_give_up_or_wait(stub, now, "模型不给面子", CHUNK, 0, 12)
        st = stub.store.state
        self.assertEqual(st["reflect_fails"], 1)
        self.assertIn("reflect_backoff_until", st)
        until = datetime.fromisoformat(st["reflect_backoff_until"])
        self.assertGreaterEqual(until, now + timedelta(minutes=30))

    def test_backoff_blocks_next_attempt_without_calling_model(self):
        stub = make_stub()
        now = datetime(2026, 11, 10, 1, 4, 0)
        BrainMindMixin._reflect_give_up_or_wait(stub, now, "模型不给面子", CHUNK, 0, 12)
        # 冷却期间：闸门关着，一次模型都不会调
        self.assertTrue(BrainMindMixin._reflect_waiting(stub, now + timedelta(minutes=5)))
        self.assertEqual(stub._reflect_calls, 0)

    def test_backoff_expires(self):
        stub = make_stub()
        now = datetime(2026, 11, 10, 1, 4, 0)
        BrainMindMixin._reflect_give_up_or_wait(stub, now, "模型不给面子", CHUNK, 0, 12)
        self.assertFalse(BrainMindMixin._reflect_waiting(stub, now + timedelta(minutes=45)))

    def test_waiting_false_when_no_backoff(self):
        stub = make_stub()
        self.assertFalse(BrainMindMixin._reflect_waiting(stub, datetime(2026, 11, 10)))

    def test_backoff_grows(self):
        stub = make_stub()
        now = datetime(2026, 11, 10, 1, 4, 0)
        BrainMindMixin._reflect_give_up_or_wait(stub, now, "x", CHUNK, 0, 12)
        second = datetime.fromisoformat(stub.store.state["reflect_backoff_until"])
        stub.store.state["reflect_backoff_until"] = (
            now - timedelta(seconds=1)
        ).isoformat(timespec="seconds")
        BrainMindMixin._reflect_give_up_or_wait(stub, now, "x", CHUNK, 0, 12)
        third = datetime.fromisoformat(stub.store.state["reflect_backoff_until"])
        self.assertEqual(stub.store.state["reflect_fails"], 2)
        self.assertGreater(third - now, second - now)

    def test_backoff_capped(self):
        stub = make_stub()
        now = datetime(2026, 11, 10, 1, 4, 0)
        stub.store.state["reflect_fails"] = 40
        BrainMindMixin._reflect_give_up_or_wait(stub, now, "x", CHUNK, 0, 12)
        until = datetime.fromisoformat(stub.store.state["reflect_backoff_until"])
        self.assertLessEqual(until - now, timedelta(hours=6))


class TestFallback(unittest.TestCase):
    def test_third_failure_saves_raw_episode(self):
        stub = make_stub()
        now = datetime(2026, 11, 10, 1, 4, 0)
        for i in range(3):
            BrainMindMixin._reflect_give_up_or_wait(stub, now, "不是可解析 JSON", CHUNK, 0, 12)
        self.assertEqual(len(stub.store.bank.episodes), 1)
        text = stub.store.bank.episodes[0]["text"]
        self.assertIn("今天好累啊", text)
        self.assertIn("原样留着", text)
        # 兜底成功 → 计数归零，避免"每三次又兜一次"
        self.assertEqual(stub.store.state["reflect_fails"], 0)
        # 游标要前进，否则同一批会一直重来
        self.assertEqual(stub.store.bank.cursor, len(CHUNK))

    def test_fallback_respects_importance(self):
        stub = make_stub()
        now = datetime(2026, 11, 10, 1, 4, 0)
        for i in range(3):
            BrainMindMixin._reflect_give_up_or_wait(stub, now, "x", CHUNK, 0, 12)
        # 降级存的经历不许冒充"重要记忆"
        self.assertLessEqual(stub.store.bank.episodes[0]["importance"], 0.5)

    def test_fallback_of_empty_chunk_is_safe(self):
        stub = make_stub()
        now = datetime(2026, 11, 10, 1, 4, 0)
        for i in range(3):
            BrainMindMixin._reflect_give_up_or_wait(stub, now, "x", [], 0, 12)
        self.assertEqual(stub.store.bank.episodes, [])
        self.assertIn("reflect_backoff_until", stub.store.state)

    def test_success_clears_backoff(self):
        stub = make_stub(reflect_fails=2, reflect_backoff_until="2026-11-10T05:00:00")
        src = (
            __import__("_srchelper").combine(ROOT / "deepseek_qq" / "brain_mind.py")
        )
        self.assertIn('self.store.state["reflect_fails"] = 0', src)
        self.assertIn('self.store.state.pop("reflect_backoff_until", None)', src)


class TestLessons(unittest.TestCase):
    def test_max_tokens_is_big_enough(self):
        from pathlib import Path

        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "brain_mind.py")
        self.assertIn("max_tokens=1400", src)
        self.assertNotIn("max_tokens=900", src)

    def test_no_bare_return_false_without_backoff(self):
        """`return False` 前面必须已经记过账（冷却或兜底），否则就是老的无限重试。"""
        from pathlib import Path

        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "brain_mind.py")
        self.assertNotIn(
            'self._health().report("memory_consolidate", False, "返回的不是可解析 JSON")\n                return False',
            src,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
