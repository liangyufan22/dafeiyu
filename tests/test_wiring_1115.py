# -*- coding: utf-8 -*-
"""守卫（2026-11-15）：审计说"写了没人用"的东西，要一直有人用。

跑法：PYTHONUTF8=1 python -X utf8 tests/test_wiring_1115.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "deepseek_qq"


def src(rel: str) -> str:
    return (PKG / rel).read_text(encoding="utf-8", errors="replace")


class TestWired(unittest.TestCase):
    def test_health_panel_shows_silent_errors(self):
        s = src("panels/core.py")
        self.assertIn("health_watch.safe_panel()", s)
        self.assertIn('data["silent_errors"]', s)

    def test_safe_panel_is_public(self):
        s = src("health_watch.py")
        self.assertIn("def safe_panel(", s)
        self.assertNotIn("def _safe_panel(", s)

    def test_memory_panel_shows_context_budget(self):
        s = src("panels/memory.py")
        self.assertIn("context_settings()", s)
        self.assertIn('data["context"]', s)

    def test_pond_panel_shows_credential(self):
        s = src("panels/media.py")
        self.assertIn("has_credential()", s)
        self.assertIn('"credential": credential', s)

    def test_qzone_panel_reads_comments(self):
        s = src("panels/media.py")
        self.assertIn("fetch_comments(", s)

    def test_media_panel_has_local_cache_helper(self):
        # cached 住在 server.py，media.py 必须自己带一个延迟导入的壳
        s = src("panels/media.py")
        self.assertIn("def _cached(", s)
        self.assertIn('_cached("bili_probe"', s)

    def test_bili_listen_uses_helper(self):
        s = src("commands/media.py")
        self.assertIn("listen_bvid(", s)
        self.assertNotIn("obj.listen(bvid)", s)

    def test_notes_commands_exist(self):
        s = src("brain_commands.py")
        self.assertIn('("笔记", "笔记页", "notes")', s)
        self.assertIn('("删笔记", "delnote")', s)
        self.assertIn("delete_page(", s)

    def test_clear_done_command_and_windows_command(self):
        s = src("brain_commands.py")
        self.assertIn('("看桌面", "看窗口"', s)
        c = src("commands/checkup.py")
        self.assertIn("def _cmd_windows(", c)
        self.assertIn("list_windows(", c)

    def test_dead_helpers_are_gone(self):
        self.assertNotIn("def _touch_stamp(", src("video_watch.py"))
        self.assertNotIn("def block_of_key(", src("prompt_registry.py"))
        self.assertNotIn("def fit_text(", src("prompt_budget.py"))
        self.assertNotIn("def url_in(", src("bili_url.py"))
        # qzone_channel 自己有一条带日志的同款循环，friend_news 是第二份真相
        self.assertNotIn("def friend_news(", src("qzone_client.py"))


if __name__ == "__main__":
    sys.exit(unittest.main(verbosity=1))
