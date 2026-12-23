"""「别每轮翻旧账」的守护测试（记忆配额 / 相关度门槛 / 账本过期）。

阿明 2026-11-10：「她调记忆太过于频繁了，几乎每一次都提到我之前随口说的事情」

实测病根：
- `memory_bank.py` 配额 9/6/2/3、核心 **12 条**每轮都灌；
- 检索打分里"重要性/新鲜度"占大头，跟这句话**没关系**的记忆也能凑满配额；
- `timeline_context()` 更狠：不管问什么，都把最近三天的记忆端上来；
- `life_ledger` 把"你今晚打算几点睡"记成计划，两天后还在念。

这个测试守：核心 6 条、related-only、时间线只在相关时出现、
模糊回忆只在"他真在提旧事"时出现、账本的过期计划不进常驻提示词。
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import life_ledger, memory_bank  # noqa: E402

NOW = datetime(2026, 11, 10, 20, 0, 0)


def _bank() -> memory_bank.MemoryBank:
    return memory_bank.MemoryBank(Path(tempfile.mkdtemp(prefix="membank-")))


class TestCaps(unittest.TestCase):
    def test_caps_are_trimmed(self):
        self.assertEqual(memory_bank.CONTEXT_CAPS["facts"], 6)
        self.assertEqual(memory_bank.CONTEXT_CAPS["episodes"], 4)
        self.assertEqual(memory_bank.CONTEXT_CORE_LIMIT, 6)

    def test_core_limited_to_six(self):
        bank = _bank()
        for i in range(20):
            bank.add_core(f"关于他的第 {i} 件事")
        text = bank.context_for_prompt("今天天气怎么样", now=NOW)
        block = [b for b in text.split("\n\n") if "我记得的几件小事" in b]
        self.assertTrue(block, text)
        lines = [ln for ln in block[0].split("\n") if ln.startswith("- ")]
        self.assertEqual(len(lines), 6)

    def test_old_title_gone(self):
        bank = _bank()
        bank.add_core("他叫阿明")
        text = bank.context_for_prompt("你好", now=NOW)
        self.assertNotIn("绝对不能忘的事", text)


class TestRelevanceGate(unittest.TestCase):
    def test_unrelated_fact_not_injected(self):
        bank = _bank()
        bank.add_fact("阿明讨厌三角洲行动这个游戏", importance=0.9)
        text = bank.context_for_prompt("今天中午吃什么好呢", now=NOW)
        self.assertNotIn("三角洲", text)

    def test_related_fact_injected(self):
        bank = _bank()
        bank.add_fact("阿明讨厌三角洲行动这个游戏", importance=0.9)
        text = bank.context_for_prompt("三角洲那个游戏你玩过吗", now=NOW)
        self.assertIn("三角洲", text)

    def test_match_field_exists(self):
        bank = _bank()
        bank.add_fact("阿明讨厌三角洲行动这个游戏")
        hits = bank.recall_hits("三角洲好玩吗", now=NOW, reinforce=False)
        self.assertTrue(hits)
        self.assertIn("match", hits[0])
        self.assertGreater(hits[0]["match"], 0)

    def test_timeline_silent_when_unrelated(self):
        bank = _bank()
        bank.add_episode("那天他带我去看了猫", topics=["猫"])
        bus = bank.context_for_prompt("今天中午吃什么好呢", now=NOW)
        self.assertNotIn("看了猫", bus)

    def test_timeline_speaks_when_related(self):
        bank = _bank()
        bank.add_episode("那天他带我去看了猫", topics=["猫"])
        near = bank.context_for_prompt("你还记得上次我们一起做什么了吗", now=NOW)
        self.assertIn("看了猫", near)


class TestLedger(unittest.TestCase):
    def _ledger(self) -> life_ledger.Ledger:
        return life_ledger.Ledger(Path(tempfile.mkdtemp(prefix="ledger-")))

    def test_question_is_not_a_plan(self):
        book = self._ledger()
        rows = book.from_text("你今晚打算几点睡", now=NOW)
        self.assertEqual([r for r in rows if r["kind"] == "plan"], [])

    def test_commitment_is_a_plan(self):
        book = self._ledger()
        rows = book.from_text("我明天打算去修车", now=NOW)
        self.assertTrue([r for r in rows if r["kind"] == "plan"])

    def test_overdue_not_in_context(self):
        book = self._ledger()
        book.add("plan", "去修车", due="2026-11-07")
        self.assertNotIn("修车", book.context(NOW))

    def test_future_in_context(self):
        book = self._ledger()
        book.add("plan", "去修车", due="2026-11-12")
        self.assertIn("修车", book.context(NOW))


if __name__ == "__main__":
    unittest.main(verbosity=2)