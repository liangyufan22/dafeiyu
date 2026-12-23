"""共享人物图的面板投影：top_people / recent_facts / edges_by_rel + 控制台接线。

2026-11-14：图的接口早就有了（/api/social），但控制台上看不到——只在群友页
有旧的隔离库视图。这组测试守住三件事：
①三个投影在空库和真库上都不炸；②隐私档对得上；③接口与控制台前端都还接着。
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import social_graph as sg  # noqa: E402


class GraphCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="fish-socialpanel-", dir=ROOT / "data" / "tmp"))
        self.graph = sg.SocialGraph(self.tmp)
        self.now = datetime(2026, 11, 14, 20, 0, 0)

    def tearDown(self) -> None:
        try:
            self.graph.close()
        except Exception:  # noqa: BLE001
            pass

    def _seed(self) -> None:
        g = self.graph
        g.observe(1001, "阿夏", 900, "今天好累啊", now=self.now)
        g.observe(1002, "阿秋", 900, "我也累", now=self.now)
        g.add_fact("p:1001", "阿夏在准备考研", privacy="public", kind="fact",
                   src="test", now=self.now)
        g.add_fact("p:1001", "阿夏的手机号是秘密", privacy="secret", kind="fact",
                   src="test", now=self.now)
        g.add_fact("p:1002", "阿秋要搬家了", privacy="owner", kind="fact",
                   src="test", now=self.now)


class TestTopPeople(GraphCase):
    def test_empty_is_empty(self) -> None:
        self.assertEqual(self.graph.top_people(5), [])

    def test_orders_by_edges(self) -> None:
        self._seed()
        rows = self.graph.top_people(5)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["name"], "阿夏")
        self.assertGreaterEqual(rows[0]["edges"], 1)
        self.assertFalse(rows[0]["is_owner"])

    def test_limit_clamped(self) -> None:
        self._seed()
        # 0 当"没给"，回默认 8；超大值封顶 20；负数至少给 1 条
        self.assertEqual(self.graph.top_people(0), self.graph.top_people(8))
        self.assertLessEqual(len(self.graph.top_people(999)), 20)
        self.assertEqual(len(self.graph.top_people(-5)), 1)


class TestRecentFacts(GraphCase):
    def test_private_sees_all(self) -> None:
        self._seed()
        texts = [row["text"] for row in self.graph.recent_facts(20)]
        self.assertTrue(any("考研" in t for t in texts))
        self.assertTrue(any("手机号" in t for t in texts))

    def test_group_hides_private(self) -> None:
        self._seed()
        texts = [row["text"] for row in self.graph.recent_facts(20, audience="group")]
        self.assertTrue(any("考研" in t for t in texts))
        self.assertFalse(any("手机号" in t for t in texts))
        self.assertFalse(any("搬家" in t for t in texts))

    def test_row_shape(self) -> None:
        self._seed()
        row = self.graph.recent_facts(1)[0]
        for key in ("text", "about", "name", "privacy", "kind"):
            self.assertIn(key, row)
        self.assertEqual(row["name"], "阿夏")


class TestEdgesByRel(GraphCase):
    def test_counts(self) -> None:
        self._seed()
        rows = {r["rel"]: r["count"] for r in self.graph.edges_by_rel()}
        self.assertGreaterEqual(rows.get("spoke_in", 0), 2)
        self.assertGreaterEqual(rows.get("member_of", 0), 2)

    def test_empty(self) -> None:
        self.assertEqual(self.graph.edges_by_rel(), [])


class TestWiring(unittest.TestCase):
    def test_server_exposes_projections(self) -> None:
        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        self.assertIn("graph.top_people(8)", src)
        self.assertIn("graph.recent_facts(8", src)
        self.assertIn("graph.edges_by_rel()", src)

    def test_console_has_card(self) -> None:
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("她认识谁", html)
        self.assertIn("loadSocialGraph", html)
        self.assertIn("sgTop", html)
        # 刷新按钮必须真的接上（以前有过"按钮在、函数在、就是没接线"）
        self.assertIn('$("sgRefresh").onclick = loadSocialGraph;', html)
        # 而且要顶格声明：塞进别的函数体里，进页面就 ReferenceError
        self.assertIn("async function loadSocialGraph()", html)
        self.assertNotIn("  async function loadSocialGraph()", html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
