"""第 5 批 `reply/` 拆分的第一刀：时间说法只留一份（`deepseek_qq/reply_text.py`）。

守护三件事：
1. "隔了多久"的人话只有一处实现（`reply_text.human_gap`），`brain_util.human_gap` 只是门面；
2. `gap_note / stamp / history_line / trim_history` 的形状别漂；
3. 防回退：`brain_reply.py` 里不许再自己拼"隔了 X 小时"的说法。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import re
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import brain_util, reply_text as rt  # noqa: E402

NOW = datetime(2026, 11, 15, 2, 0, 0)


class TestHumanGap(unittest.TestCase):
    def test_seconds(self) -> None:
        self.assertEqual(rt.human_gap(NOW - timedelta(seconds=5), NOW), "刚刚")
        self.assertEqual(rt.human_gap(NOW, NOW), "刚刚")

    def test_minutes(self) -> None:
        self.assertEqual(rt.human_gap(NOW - timedelta(minutes=1), NOW), "1 分钟前")
        self.assertEqual(rt.human_gap(NOW - timedelta(minutes=59), NOW), "59 分钟前")

    def test_hours(self) -> None:
        self.assertEqual(rt.human_gap(NOW - timedelta(hours=1), NOW), "1 小时前")
        self.assertEqual(rt.human_gap(NOW - timedelta(hours=23), NOW), "23 小时前")

    def test_days(self) -> None:
        self.assertEqual(rt.human_gap(NOW - timedelta(days=1), NOW), "1 天前")
        self.assertEqual(rt.human_gap(NOW - timedelta(days=9), NOW), "9 天前")

    def test_bad_input(self) -> None:
        self.assertEqual(rt.human_gap(None, NOW), "还没聊过")
        self.assertEqual(rt.human_gap("不是时间", NOW), "还没聊过")

    def test_brain_util_is_a_facade(self) -> None:
        """老调用点（brain_util.human_gap）必须与真实现完全一致。"""
        for delta in (timedelta(seconds=3), timedelta(minutes=12), timedelta(hours=5), timedelta(days=3)):
            then = NOW - delta
            self.assertEqual(brain_util.human_gap(then, NOW), rt.human_gap(then, NOW))


class TestParseAt(unittest.TestCase):
    def test_iso(self) -> None:
        got = rt.parse_at("2026-11-15T01:30:00")
        self.assertEqual(got, datetime(2026, 11, 15, 1, 30))

    def test_space_and_slash(self) -> None:
        self.assertEqual(rt.parse_at("2026-11-15 01:30"), datetime(2026, 11, 15, 1, 30))
        self.assertEqual(rt.parse_at("2026/11/15T01:30:00"), datetime(2026, 11, 15, 1, 30))

    def test_datetime_passthrough(self) -> None:
        self.assertIs(rt.parse_at(NOW), NOW)

    def test_junk(self) -> None:
        for bad in ("", None, "abc", "昨天", "2026-11-15"):
            self.assertIsNone(rt.parse_at(bad))


class TestGapNote(unittest.TestCase):
    def test_with_iso(self) -> None:
        got = rt.gap_note("2026-11-15T01:00:00", NOW)
        self.assertEqual(got, "【距上一句隔了1 小时】")

    def test_with_datetime(self) -> None:
        got = rt.gap_note(NOW - timedelta(hours=4), NOW)
        self.assertIn("距上一句", got)
        self.assertIn("4 小时", got)

    def test_short_gap_not_marked(self) -> None:
        self.assertEqual(rt.gap_note(NOW - timedelta(minutes=5), NOW), "")

    def test_floor_configurable(self) -> None:
        got = rt.gap_note(NOW - timedelta(minutes=5), NOW, floor_seconds=60)
        self.assertIn("5 分钟", got)

    def test_no_time_no_note(self) -> None:
        self.assertEqual(rt.gap_note(None, NOW), "")
        self.assertEqual(rt.gap_note("abc", NOW), "")

    def test_no_double_prefix(self) -> None:
        once = rt.gap_note(NOW - timedelta(hours=2), NOW)
        twice = rt.stamp(once + "他：在吗", NOW - timedelta(hours=2), now=NOW)
        self.assertEqual(twice, once + "他：在吗")


class TestPartOfDay(unittest.TestCase):
    def test_buckets(self) -> None:
        self.assertEqual(rt.part_of_day(3), "凌晨")
        self.assertEqual(rt.part_of_day(7), "早上")
        self.assertEqual(rt.part_of_day(10), "上午")
        self.assertEqual(rt.part_of_day(12), "中午")
        self.assertEqual(rt.part_of_day(15), "下午")
        self.assertEqual(rt.part_of_day(18), "傍晚")
        self.assertEqual(rt.part_of_day(21), "晚上")
        self.assertEqual(rt.part_of_day(23), "深夜")
        self.assertEqual(rt.part_of_day(0), "凌晨")

    def test_bad_input(self) -> None:
        self.assertEqual(rt.part_of_day("x"), "中午")
        self.assertEqual(rt.part_of_day(25), "凌晨")


class TestHistoryLine(unittest.TestCase):
    def test_roles(self) -> None:
        self.assertEqual(rt.history_line("user", "在吗"), "他：在吗")
        self.assertEqual(rt.history_line("assistant", "在呢"), "你：在呢")

    def test_with_gap(self) -> None:
        got = rt.history_line("user", "在吗", NOW - timedelta(hours=2), now=NOW)
        self.assertTrue(got.startswith("【距上一句隔了2 小时】"))
        self.assertTrue(got.endswith("他：在吗"))

    def test_empty(self) -> None:
        self.assertEqual(rt.history_line("user", "   "), "")

    def test_trim_history(self) -> None:
        lines = [f"第{i}" for i in range(60)]
        kept = rt.trim_history(lines, 40)
        self.assertEqual(len(kept), 40)
        self.assertEqual(kept[-1], "第59")
        self.assertEqual(len(rt.trim_history(["a", "", "  ", "b"], 40)), 2)


class TestWiring(unittest.TestCase):
    def test_brain_util_delegates(self) -> None:
        src = (ROOT / "deepseek_qq" / "brain_util.py").read_text(encoding="utf-8")
        self.assertIn("from . import reply_text", src)
        self.assertIn("return reply_text.human_gap(then, now)", src)

    def test_no_duplicate_gap_wording(self) -> None:
        """`brain_reply.py` 不许再自己拼"隔了几小时"——说法只能有一处。"""
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
        self.assertIsNone(re.search(r"隔了\s*\{?\s*(seconds|minutes|hours)", src))
        self.assertNotIn('"隔了几个小时"', src)

    def test_panel(self) -> None:
        panel = rt.panel()
        self.assertTrue(panel["ok"])
        self.assertEqual(panel["module"], "reply_text")
        self.assertIn("晚上", panel["time_words"])

    def test_no_llm_calls(self) -> None:
        src = (ROOT / "deepseek_qq" / "reply_text.py").read_text(encoding="utf-8")
        for bad in ("llm.chat(", "openai", "requests."):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
