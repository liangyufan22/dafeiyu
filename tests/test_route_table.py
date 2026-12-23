# -*- coding: utf-8 -*-
"""路由表一体化（2026-11-15 两个真事故的回归）。

事故一：`_read_static()` 搬进 web_io 时把 `_STATIC_CACHE` 落在 server ⇒ 首页 500。
事故二：新接口只在 web_routes 登记、忘了往 server.EXTRA_GET 手抄 ⇒ `_extra_get`
        第一行就 return False，接口 404 且日志无声（/api/version 当场中招）。
所以盯三件事：①EXTRA_GET 必须由路由表推导；②每个登记的路由都有真方法；
③前端指纹能算出来。
"""

from __future__ import annotations

import importlib
import inspect
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import server, web_io, web_routes as W  # noqa: E402


def _panel_methods() -> set[str]:
    names: set[str] = set()
    for mod_path in (ROOT / "deepseek_qq" / "panels").glob("*.py"):
        if mod_path.stem.startswith("__"):
            continue
        mod = importlib.import_module(f"deepseek_qq.panels.{mod_path.stem}")
        for _, obj in inspect.getmembers(mod, inspect.isclass):
            names |= {n for n, _ in inspect.getmembers(obj, inspect.isfunction)}
    return names


class TestRouteTable(unittest.TestCase):
    def test_extra_get_derived(self) -> None:
        self.assertEqual(tuple(server.Handler.EXTRA_GET), tuple(W.ROUTES))

    def test_extra_get_not_hand_copied(self) -> None:
        src = (ROOT / "deepseek_qq" / "server.py").read_text(encoding="utf-8")
        idx = src.index("EXTRA_GET =")
        line = src[idx : src.index("\n", idx)]
        self.assertIn("web_routes.ROUTES", line)

    def test_every_route_has_handler(self) -> None:
        have = _panel_methods()
        missing = [f"{r.handler} ({p})" for p, r in W.ROUTES.items() if r.handler not in have]
        self.assertEqual(missing, [])

    def test_build_stamp(self) -> None:
        a = web_io.build_stamp()
        self.assertTrue(a["ok"])
        self.assertEqual(len(a["build"]), 16)
        self.assertGreaterEqual(a["files"], 1)

    def test_version_route_registered(self) -> None:
        self.assertIn("/api/version", W.ROUTES)

    def test_all_get_routes_in_table(self) -> None:
        """GET 侧一条不留：扫到的 /api 路径必须全部在表里（老 if/elif 链已删干净）。"""
        missing = sorted(set(W.server_routes()) - set(W.ROUTES))
        self.assertEqual(missing, [])
        self.assertEqual(sorted(set(W.GET_PATHS) - set(W.ROUTES)), [])

    def test_server_routes_ignores_docstrings(self) -> None:
        """文档/注释里举例的 "/api/x" 不算真路由（否则体检永远报有接口没进表）。"""
        self.assertNotIn("/api/x", W.server_routes())
        self.assertNotIn("/api", W.server_routes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
