import sys
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

import except_audit  # noqa: E402
from deepseek_qq import safe_errors  # noqa: E402


class TestSafeErrors(unittest.TestCase):
    def setUp(self):
        safe_errors.reset()

    def test_safe_call_returns_default(self):
        def boom():
            raise ValueError("x")

        self.assertEqual(safe_errors.safe_call(boom, default=7, level="silent"), 7)

    def test_safe_call_passes_args(self):
        self.assertEqual(safe_errors.safe_call(max, 1, 3, default=0), 3)

    def test_silent_level_records_but_no_warning(self):
        def boom():
            raise OSError("disk")

        with self.assertNoLogs("deepseek_qq.safe_errors", level="WARNING"):
            safe_errors.safe_call(boom, default=None, level="silent", where="t.silent")
        self.assertIn("t.silent", safe_errors.counts())

    def test_log_level_warns(self):
        def boom():
            raise OSError("disk")

        with self.assertLogs("deepseek_qq.safe_errors", level="WARNING"):
            safe_errors.safe_call(boom, default=None, level="log", where="t.log")

    def test_unknown_level_falls_back_to_log(self):
        def boom():
            raise RuntimeError("x")

        with self.assertLogs("deepseek_qq.safe_errors", level="WARNING"):
            safe_errors.safe_call(boom, default=None, level="nonsense", where="t.weird")
        self.assertIn("t.weird", safe_errors.counts())

    def test_guard_decorator_swallows(self):
        @safe_errors.guard("t.deco", level="silent", default={"ok": False})
        def boom(_self):
            raise KeyError("k")

        self.assertEqual(boom(1), {"ok": False})
        self.assertEqual(safe_errors.last_errors()["t.deco"].split(":")[0], "KeyError")

    def test_guard_decorator_passthrough(self):
        @safe_errors.guard("t.deco2", level="silent")
        def fine(a, b=2):
            return a + b

        self.assertEqual(fine(1, b=5), 6)

    def test_notice_calls_health_watch(self):
        called = {}

        class FakeWatch:
            def report(self, area, ok, note=""):
                called["area"] = area
                called["ok"] = ok
                called["note"] = note

        import deepseek_qq.health_watch as hw

        old = hw.shared
        hw.shared = lambda cfg=None, store=None, **kw: FakeWatch()
        try:
            safe_errors.handle("memory.reflect", RuntimeError("bad json"), level="notice")
        finally:
            hw.shared = old
        self.assertEqual(called["area"], "memory.reflect")
        self.assertFalse(called["ok"])
        self.assertIn("bad json", called["note"])

    def test_notice_survives_health_watch_failure(self):
        import deepseek_qq.health_watch as hw

        def boom(*a, **kw):
            raise RuntimeError("watch down")

        old = hw.shared
        hw.shared = boom
        try:
            safe_errors.handle("x", RuntimeError("y"), level="notice")  # 不许抛
        finally:
            hw.shared = old
        self.assertIn("x", safe_errors.counts())

    def test_panel_shape(self):
        safe_errors.handle("a", ValueError("x"), level="silent")
        p = safe_errors.panel()
        self.assertTrue(p["ok"])
        self.assertEqual(p["total"], 1)
        self.assertEqual(p["top"][0]["where"], "a")
        self.assertIn("silent", p["levels"])


class TestExceptAudit(unittest.TestCase):
    def test_whitelist_file_exists(self):
        self.assertTrue(except_audit.WHITELIST.exists())

    def test_no_unlisted_silent_except(self):
        res = except_audit.check()
        self.assertEqual(res["unlisted"], [], f"新加的静默 except 先改 loud 或进白名单：{res['unlisted'][:5]}")

    def test_every_whitelist_entry_has_reason(self):
        res = except_audit.check()
        self.assertEqual(res["no_reason"], [])

    def test_whitelist_not_stale(self):
        res = except_audit.check()
        self.assertEqual(res["stale"], [], f"白名单里有已经不存在的位置：{res['stale'][:5]}")

    def test_scan_finds_known_silent(self):
        # 自检：造一个临时文件，确认能扫出来
        import tempfile

        tmp = Path(tempfile.mkdtemp(dir=ROOT / "data" / "tmp")) / "probe_mod.py"
        tmp.write_text(
            "def f():\n    try:\n        return 1\n    except Exception:\n        pass\n",
            encoding="utf-8",
        )
        rows = except_audit.scan(tmp)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["func"], "f")

    def test_key_is_line_independent(self):
        row = {"file": "a.py", "func": "A.f", "index": 2, "line": 99}
        self.assertEqual(except_audit.key_of(row), "a.py::A.f::2")

    def test_risky_detects_money_paths(self):
        self.assertTrue(except_audit.is_risky({"file": "llm.py", "func": "x"}))
        self.assertTrue(except_audit.is_risky({"file": "other.py", "func": "A.remember"}))

    def test_silent_ok_marker_recognized(self):
        import tempfile

        tmp = Path(tempfile.mkdtemp(dir=ROOT / "data" / "tmp")) / "probe_marked.py"
        tmp.write_text(
            "def f():\n    try:\n        return 1\n    except Exception:\n"
            "        pass  # silent-ok: 这行要不要都行，看实现\n",
            encoding="utf-8",
        )
        rows = except_audit.scan(tmp)
        self.assertTrue(rows[0]["marked"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
