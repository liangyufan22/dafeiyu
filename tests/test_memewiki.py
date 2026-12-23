# -*- coding: utf-8 -*-
"""梗百科（R13）的守护测试。

不依赖线上 17MB 词库：用临时 SQLite 造 4 条，守住
- 标题 / 别名 / “是什么意思”都能命中
- 不像在问梗就不注入
- 块长度有硬上限
- `knowledge_router` 里排在通用常识库之前，且不抢算数/日期
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import knowledge_router as kr, memewiki  # noqa: E402

NOW = datetime(2026, 12, 7, 20, 0, 0)


def _make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "CREATE TABLE memes(title TEXT PRIMARY KEY, slug TEXT, tags TEXT,"
            " usage TEXT, origin TEXT, other TEXT, summary TEXT, aliases TEXT)"
        )
        rows = [
            (
                "尼罗河二圣", "尼罗河二圣", "动物梗、表情包",
                "该梗主要用于调侃河马和尼罗鳄。常见用法包括：用“尼罗河二圣”代指河马与尼罗鳄。",
                "“尼罗河二圣”是网友对河马和尼罗鳄的调侃称呼。",
                "", "来源 “尼罗河二圣”是网友对河马和尼罗鳄的调侃称呼。", "尼罗河二圣",
            ),
            (
                "康神开播了", "康神开播了", "主播梗、瓦",
                "在网络社区中，看到类似卖萌场景时会刷“康神开播了”。",
                "该梗出自游戏主播陈兴玉观看康康直播时的名场面。",
                "", "来源 该梗出自游戏主播陈兴玉观看康康直播时的名场面。", "kskbl",
            ),
            (
                "歪楼", "歪楼", "网络用语、论坛文化",
                "", "", "",
                "含义 歪楼是论坛等网络讨论中的一种说法，指回复偏离主题帖原本讨论的内容。", "歪樓",
            ),
            (
                "沙发（抢楼）", "沙发（抢楼）", "网络用语、论坛文化",
                "", "", "",
                "含义 沙发指论坛里第一个回帖的位置。", "沙发,沙發,抢沙发",
            ),
        ]
        conn.executemany(
            "INSERT INTO memes(title, slug, tags, usage, origin, other, summary, aliases)"
            " VALUES(?,?,?,?,?,?,?,?)",
            rows,
        )
        conn.commit()
    finally:
        conn.close()


class TestMemeWiki(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="memewiki-test-"))
        self.db = self.tmp / "memes.db"
        _make_db(self.db)

    def test_exact_title(self):
        out = memewiki.lookup("尼罗河二圣是什么梗", path=self.db)
        self.assertTrue(out)
        self.assertEqual(out["titles"][0], "尼罗河二圣")
        self.assertGreaterEqual(out["score"], 0.9)

    def test_alias(self):
        out = memewiki.lookup("kskbl是什么梗", path=self.db)
        self.assertTrue(out)
        self.assertEqual(out["titles"][0], "康神开播了")

    def test_soft_meaning(self):
        out = memewiki.lookup("歪楼是什么意思", path=self.db)
        self.assertTrue(out)
        self.assertEqual(out["titles"][0], "歪楼")

    def test_two_char_alias_soft_meaning(self):
        out = memewiki.lookup("沙发是什么意思", path=self.db)
        self.assertTrue(out)
        self.assertEqual(out["titles"][0], "沙发（抢楼）")

    def test_no_hint_no_lookup(self):
        self.assertIsNone(memewiki.lookup("今天有点累", path=self.db))
        self.assertIsNone(memewiki.lookup("北京在哪里", path=self.db))
        self.assertIsNone(memewiki.lookup("你是什么意思", path=self.db))

    def test_block_budget(self):
        out = memewiki.lookup("尼罗河二圣是什么梗", path=self.db, max_chars=80)
        self.assertTrue(out)
        self.assertLessEqual(len(out["block"]), 80)

    def test_stats(self):
        info = memewiki.stats(self.db)
        self.assertEqual(info["rows"], 4)
        self.assertTrue(info["available"])


class TestRouterWiring(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="memewiki-router-"))
        self.db = self.tmp / "memes.db"
        _make_db(self.db)
        self._old = memewiki.DEFAULT_PATH
        memewiki.DEFAULT_PATH = self.db

    def tearDown(self):
        memewiki.DEFAULT_PATH = self._old

    def test_r13_injects_block(self):
        out = kr.lookup("尼罗河二圣是什么梗", now=NOW)
        self.assertEqual((out["tier"], out["rule"]), ("B", "R13"))
        self.assertIn("【梗百科】", out["block"])

    def test_r13_disabled(self):
        out = kr.lookup("尼罗河二圣是什么梗", now=NOW, cfg={"meme_enabled": False})
        self.assertNotEqual(out["rule"], "R13")

    def test_math_wins(self):
        out = kr.lookup("3斤等于多少克", now=NOW)
        self.assertEqual(out["rule"], "R2")

    def test_date_wins(self):
        out = kr.lookup("今天几号", now=NOW)
        self.assertEqual(out["rule"], "R3")

    def test_plain_chat_untouched(self):
        out = kr.lookup("今天有点累", now=NOW)
        self.assertEqual((out["tier"], out["block"]), ("none", ""))


class TestLiveLibrary(unittest.TestCase):
    def test_live_db_if_present(self):
        if not memewiki.available():
            self.skipTest("线上梗库不在，跳过")
        info = memewiki.stats()
        self.assertGreaterEqual(info["rows"], 6000)
        out = memewiki.lookup("尼罗河二圣是什么梗")
        self.assertTrue(out)
        self.assertIn("尼罗河二圣", out["block"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
