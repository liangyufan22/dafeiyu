# -*- coding: utf-8 -*-
"""404 路由缺口的诊断日志：记 path / 是否带 token / UA，不落 token 原文。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import web_routes  # noqa: E402
from deepseek_qq.server import Handler  # noqa: E402


class TestRouteMiss(unittest.TestCase):
    def test_logs_path_without_token_value(self):
        handler = object.__new__(Handler)
        handler.headers = {"User-Agent": "pytest-ua"}
        with self.assertLogs("deepseek_qq.server", level="WARNING") as cm:
            handler._log_route_miss("GET", "/api/nope", {"token": ["secret-token"]})
        text = "\n".join(cm.output)
        self.assertIn("route_miss", text)
        self.assertIn("/api/nope", text)
        self.assertIn("pytest-ua", text)
        self.assertNotIn("secret-token", text)
        self.assertIn("token=True", text)

    def test_no_query_still_logs(self):
        handler = object.__new__(Handler)
        handler.headers = {}
        with self.assertLogs("deepseek_qq.server", level="WARNING") as cm:
            handler._log_route_miss("GET", "/old")
        self.assertIn("token=False", "\n".join(cm.output))


class TestExtraGet(unittest.TestCase):
    def test_dispatch_handler_returns_true(self):
        """路由表命中后必须让 server 停止；返回 None 会造成先 200 再 404。"""
        handler = object.__new__(Handler)
        path = next(iter(web_routes.ROUTES))
        old = web_routes.dispatch
        web_routes.dispatch = lambda *_a, **_k: True
        try:
            self.assertIs(handler._extra_get(path, {}), True)
        finally:
            web_routes.dispatch = old


if __name__ == "__main__":
    unittest.main(verbosity=2)
