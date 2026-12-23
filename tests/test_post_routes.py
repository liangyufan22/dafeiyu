"""POST 路由的棘轮：所有 POST 都必须登记在 `panels/posts.py::POST_HANDLERS`。

沿革：
- 第 6 批把 GET 全量搬进 `web_routes.ROUTES`（86 条），POST 那 56 条暂时冻结在 `server.py` 的 if/elif 链里；
- 2026-11-15 第 14 批把 56 条全部搬进 `deepseek_qq/panels/posts.py`，`server.py` 只剩 404 兜底；
- 于是这里的口径从"老链只减不增"升级成"**老链必须为 0**"，新接口只能进 `POST_HANDLERS`。
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import post_ratchet  # noqa: E402
from deepseek_qq import web_routes  # noqa: E402
from deepseek_qq.panels import posts  # noqa: E402


class TestPostRoutes(unittest.TestCase):
    def test_inline_chain_is_empty(self) -> None:
        now = set(web_routes.post_inline_paths())
        self.assertEqual(sorted(now), [], "POST 新接口请登记到 panels/posts.py::POST_HANDLERS，别在 server.py 加 elif")
        self.assertEqual(post_ratchet.BASELINE, set(), "基线已清零（56 条全部进表），别再加回来")

    def test_every_handler_exists(self) -> None:
        missing = [p for p, name in posts.POST_HANDLERS.items() if not hasattr(posts.PanelPosts, name)]
        self.assertEqual(missing, [], "POST_HANDLERS 里有指向不存在方法的键")
        self.assertGreaterEqual(len(posts.POST_HANDLERS), 55)

    def test_paths_look_like_api(self) -> None:
        for path in posts.POST_HANDLERS:
            self.assertTrue(path.startswith("/api/"), path)

    def test_panel_reports_inline(self) -> None:
        panel = web_routes.panel()
        self.assertEqual(panel["post_inline"], len(web_routes.post_inline_paths()))
        self.assertEqual(sorted(panel["post_inline_paths"]), sorted(web_routes.post_inline_paths()))

    def test_core_posts_registered(self) -> None:
        for path in ("/api/send", "/api/test", "/api/config", "/api/quit"):
            self.assertIn(path, posts.POST_HANDLERS)

    def test_server_has_no_post_branches(self) -> None:
        src = (ROOT / "deepseek_qq" / "server.py").read_text(encoding="utf-8")
        body = src[src.index("def do_POST"):]
        self.assertEqual(re.findall(r'path == "/api/[^"]+"', body), [], "server.py 的 do_POST 里还有分支")

    def test_extra_post_routes_present(self) -> None:
        """`server.py` 原来那条 `EXTRA_POST` 元组里的 8 条（搬迁时差点整体漏掉）。"""
        for path in ("/api/trace/rerun", "/api/diary/write", "/api/diary/generate",
                     "/api/ledger/action", "/api/capability/action", "/api/log/clear",
                     "/api/bili/note-action", "/api/bili/follow-action"):
            self.assertIn(path, posts.POST_HANDLERS, f"{path} 搬表时掉了")
            self.assertTrue(hasattr(posts.PanelPosts, posts.POST_HANDLERS[path]), path)

    def test_frontend_post_calls_registered(self) -> None:
        """前端发起的每个 POST 后端都必须有处理函数（2026-11-15 漏了 8 条，靠这条兜住）。"""
        web = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        called = set(re.findall(r'api\("(/api/[a-z0-9\-_/]+)"\s*,\s*\{[^}]*method:\s*"POST"', web))
        missing = sorted(p for p in called if p not in posts.POST_HANDLERS)
        self.assertEqual(missing, [], "前端在调用、后端没登记")


if __name__ == "__main__":
    unittest.main(verbosity=2)
