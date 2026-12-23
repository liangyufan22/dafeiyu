# -*- coding: utf-8 -*-
"""静态文件读取的回归测试（2026-11-15 首页 500 事故）。

事故成因：第 6 批把 `_read_static()` 搬进 `web_io.py`，它依赖的 `_STATIC_CACHE`
留在了 `server.py` ⇒ 控制台首页 NameError，一直 500。这套测试盯三件事：
①真读一次首页能拿到内容；②缓存命中/失效正常；③server 里不再另立一份缓存。
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import deepseek_qq.web_io as W  # noqa: E402

SERVER_SRC = (ROOT / "deepseek_qq" / "server.py").read_text(encoding="utf-8")


class TestStaticRead(unittest.TestCase):
    def test_index_readable(self) -> None:
        body = W._read_static(W.WEB_DIR / "index.html")
        self.assertGreater(len(body), 10_000)
        self.assertIn("大肥鱼", body.decode("utf-8", errors="replace"))

    def test_cache_hit_and_invalidate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "x.txt"
            p.write_text("one", encoding="utf-8")
            self.assertEqual(W._read_static(p), b"one")
            self.assertEqual(W._read_static(p), b"one")  # 第二次走缓存
            import os
            import time

            time.sleep(0.01)
            p.write_text("two", encoding="utf-8")
            os.utime(p, (time.time() + 5, time.time() + 5))
            self.assertEqual(W._read_static(p), b"two")

    def test_missing_file_is_empty(self) -> None:
        self.assertEqual(W._read_static(W.WEB_DIR / "nope-does-not-exist.html"), b"")

    def test_cache_owned_by_web_io(self) -> None:
        self.assertIn("_STATIC_CACHE", vars(W))
        # server 里不该再有一份（两份缓存会导致改了文件首页不刷新）
        self.assertNotIn("_STATIC_CACHE: dict", SERVER_SRC)
        self.assertNotIn("_STATIC_CACHE = {", SERVER_SRC)


if __name__ == "__main__":
    unittest.main(verbosity=2)
