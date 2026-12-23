"""第 6 批：`web/` 包 + 路由表 —— 守护三件事。

1. 路由表是唯一真相：`EXTRA_GET` 元组与 `ROUTES` 必须**完全对上**（漏一个就 404 且不报错）；
2. 表里每个 handler 在 `Handler` 上真的存在（写错方法名 = 500，以前靠人肉打面板）；
3. `_extra_get` 里不许再有 `elif path == "/api/...":` 长链（新接口只加表）；
4. 每个接口都分到组里（面板/审计要按组展示）。
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import deepseek_qq.server as SV  # noqa: E402
from deepseek_qq import web_routes as W  # noqa: E402

SERVER_SRC = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py") + chr(10) + (ROOT / "deepseek_qq" / "console_panels.py").read_text(encoding="utf-8")


class TestTable(unittest.TestCase):
    def test_table_not_empty(self) -> None:
        self.assertGreaterEqual(len(W.ROUTES), 30)

    def test_every_route_has_group_and_desc(self) -> None:
        for path, route in W.ROUTES.items():
            self.assertIn(route.group, W.GROUPS, path)
            self.assertTrue(route.desc, path)
            self.assertTrue(route.handler.startswith("_"), path)

    def test_handlers_exist(self) -> None:
        missing = [p for p, r in W.ROUTES.items() if not hasattr(SV.Handler, r.handler)]
        self.assertEqual(missing, [], f"这些接口指了不存在的方法：{missing}")

    def test_match_and_dispatch_smoke(self) -> None:
        self.assertIsNotNone(W.match("/api/state"))
        self.assertIsNone(W.match("/api/绝对没有这个"))
        self.assertFalse(W.dispatch(object(), "/api/绝对没有这个", ""))


class TestConsistency(unittest.TestCase):
    def test_extras_match_table(self) -> None:
        declared = set(SV.Handler.EXTRA_GET)
        table = set(W.ROUTES)
        self.assertEqual(sorted(declared - table), [], "声明了但表里没有（永远 404）")
        self.assertEqual(sorted(table - declared), [], "表里有但没声明（进不来）")

    def test_no_long_elif_chain(self) -> None:
        """`_extra_get` 里不许再出现 `elif path == "/api/...` 长链。"""
        body = SERVER_SRC[SERVER_SRC.index("def _extra_get"):]
        body = body[: body.index("def _state_panel")]
        self.assertIsNone(re.search(r'elif path == "/api/', body))
        self.assertIn("web_routes.dispatch(self, path, query)", body)

    def test_panel_shape(self) -> None:
        panel = W.panel()
        self.assertTrue(panel["ok"])
        # 2026-11-15：总数改成"全集"（路由表 + server 里没登记但确实存在的），
        # 表内条数单独给 in_table，否则控制台的「接口自检」漏掉 106 个接口。
        self.assertEqual(panel["in_table"], len(W.ROUTES))
        self.assertEqual(panel["total"], len(panel["routes"]))
        self.assertEqual(sum(g["count"] for g in panel["groups"]), panel["total"])
        for row in panel["routes"]:
            for key in ("path", "handler", "group", "group_label", "desc", "uses_query", "in_table"):
                self.assertIn(key, row)


class TestWiring(unittest.TestCase):
    def test_imported(self) -> None:
        self.assertIn("web_routes", SERVER_SRC)

    def test_module_registered(self) -> None:
        src = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        self.assertIn('"web_routes"', src)

    def test_no_llm(self) -> None:
        src = (ROOT / "deepseek_qq" / "web_routes.py").read_text(encoding="utf-8")
        for bad in ("llm.chat(", "openai", "requests."):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
