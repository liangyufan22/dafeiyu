"""第 2 批下半段：`state.json` 双读（顶层键 + `_ns` 命名空间同时可读）的守门测试。

这层的意义：物理迁移不再是一次性改 600 多行的大手术，而是一个命名空间一个
命名空间地搬；搬的过程中读写代码一行都不用改，随时可以 `--revert-ns` 回滚。
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import state_schema, state_store  # noqa: E402
from deepseek_qq.memory import Store  # noqa: E402


def tmpdir(name: str) -> Path:
    base = ROOT / "data" / "tmp" / "state_dual"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=name + "-", dir=base))


class TestDualRead(unittest.TestCase):
    def setUp(self):
        self.st = state_store.DualState({
            "owner_name": "阿明",
            "mood": {"value": "calm"},
            "_ns": {"body": {"machine": {"gpu": "3060"}, "sleep": 3}},
        })

    def test_flat_key_readable(self):
        self.assertEqual(self.st["owner_name"], "阿明")
        self.assertEqual(self.st.get("mood"), {"value": "calm"})
        self.assertIn("owner_name", self.st)

    def test_nested_key_readable(self):
        self.assertEqual(self.st["machine"], {"gpu": "3060"})
        self.assertEqual(self.st.get("sleep"), 3)
        self.assertIn("machine", self.st)

    def test_missing_key(self):
        self.assertIsNone(self.st.get("nope"))
        self.assertNotIn("nope", self.st)
        with self.assertRaises(KeyError):
            _ = self.st["nope"]

    def test_keys_merge_without_duplicates(self):
        keys = self.st.keys()
        self.assertEqual(sorted(keys), ["machine", "mood", "owner_name", "sleep"])
        self.assertNotIn("_ns", keys)
        self.assertEqual(len(self.st), 4)

    def test_items_and_iter(self):
        pairs = dict(self.st.items())
        self.assertEqual(pairs["machine"], {"gpu": "3060"})
        self.assertEqual(sorted(iter(self.st)), sorted(self.st.keys()))

    def test_home_of(self):
        self.assertEqual(self.st.home_of("mood"), "flat")
        self.assertEqual(self.st.home_of("machine"), "body")
        self.assertEqual(self.st.home_of("nope"), "missing")

    def test_bad_ns_value_is_ignored(self):
        st = state_store.DualState({"a": 1, "_ns": "坏了"})
        self.assertEqual(st["a"], 1)
        self.assertEqual(st.nested, {})


class TestWriteBack(unittest.TestCase):
    def setUp(self):
        self.st = state_store.DualState({
            "a": 1,
            "_ns": {"body": {"b": 2}},
        })

    def test_flat_write_stays_flat(self):
        self.st["a"] = 9
        self.assertEqual(self.st.flat_data()["a"], 9)
        self.assertEqual(self.st.nested, {"body": {"b": 2}})

    def test_nested_write_stays_nested(self):
        self.st["b"] = 7
        self.assertEqual(self.st.nested["body"]["b"], 7)
        self.assertNotIn("b", self.st.flat_data())

    def test_new_key_goes_flat(self):
        self.st["c"] = 3
        self.assertEqual(self.st.flat_data()["c"], 3)

    def test_setdefault_and_update(self):
        self.assertEqual(self.st.setdefault("b", 0), 2)
        self.st.update({"b": 5, "d": 4})
        self.assertEqual(self.st["b"], 5)
        self.assertEqual(self.st.flat_data()["d"], 4)
        self.assertEqual(self.st.nested["body"]["b"], 5)

    def test_pop_both_sides(self):
        self.assertEqual(self.st.pop("a"), 1)
        self.assertEqual(self.st.pop("b"), 2)
        self.assertNotIn("a", self.st)
        self.assertNotIn("b", self.st)
        self.assertEqual(self.st.pop("zzz", "x"), "x")

    def test_del_both_sides(self):
        del self.st["a"]
        del self.st["b"]
        self.assertEqual(self.st.keys(), [])
        with self.assertRaises(KeyError):
            del self.st["a"]


class TestToPlain(unittest.TestCase):
    def test_roundtrip_keeps_ns(self):
        st = state_store.DualState({"a": 1, "_ns": {"body": {"b": 2}}})
        raw = dict(st.to_plain())
        self.assertEqual(raw["_ns"], {"body": {"b": 2}})
        again = state_store.DualState(json.loads(json.dumps(raw)))
        self.assertEqual(again["a"], 1)
        self.assertEqual(again["b"], 2)

    def test_plain_helper_passes_plain_dict(self):
        self.assertEqual(state_store.plain({"a": 1}), {"a": 1})
        st = state_store.DualState({"a": 1, "_ns": {"body": {"b": 2}}})
        self.assertEqual(state_store.plain(st)["_ns"], {"body": {"b": 2}})

    def test_size_accounting(self):
        st = state_store.DualState({"a": "x" * 100, "_ns": {"body": {"b": "y" * 50}}})
        lay = st.layout()
        self.assertEqual(lay["flat_keys"], 1)
        self.assertEqual(lay["nested_keys"], 1)
        self.assertEqual(lay["namespaces"], {"body": 1})
        self.assertGreater(lay["nested_chars"], 40)


class TestMigrate(unittest.TestCase):
    def test_move_and_revert_idempotent(self):
        st = state_store.DualState({"mood": 1, "sleep": 2, "other": 3})
        got = st.move_to_namespace("body")
        self.assertEqual(got["count"], 3)
        self.assertEqual(st.nested["body"], {"mood": 1, "sleep": 2, "other": 3})
        self.assertEqual(st.flat_data(), {})
        self.assertEqual(st.move_to_namespace("body")["count"], 0)

        back = st.move_to_top("body")
        self.assertEqual(back["count"], 3)
        self.assertEqual(st.flat_data(), {"mood": 1, "sleep": 2, "other": 3})
        self.assertEqual(st.nested, {})
        self.assertEqual(st.move_to_top("body")["count"], 0)

    def test_move_selected_keys_only(self):
        st = state_store.DualState({"mood": 1, "sleep": 2})
        got = st.move_to_namespace("body", ["mood"])
        self.assertEqual(got["moved"], ["mood"])
        self.assertEqual(st["sleep"], 2)
        self.assertEqual(st["mood"], 1)

    def test_revert_keeps_value(self):
        st = state_store.DualState({"a": 1})
        st.move_to_namespace("core")
        st.move_to_top("core")
        self.assertEqual(st["a"], 1)
        self.assertEqual(st.nested, {})


class TestVerify(unittest.TestCase):
    def test_clean_file_passes(self):
        d = tmpdir("clean")
        p = d / "state.json"
        p.write_text(json.dumps({"a": 1, "_ns": {"body": {"b": 2}}}), encoding="utf-8")
        out = state_store.verify(p)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["readable_keys"], 2)
        self.assertEqual(out["duplicates"], [])

    def test_duplicate_key_flagged(self):
        d = tmpdir("dupe")
        p = d / "state.json"
        p.write_text(json.dumps({"a": 1, "_ns": {"body": {"a": 2}}}), encoding="utf-8")
        out = state_store.verify(p)
        self.assertFalse(out["ok"])
        self.assertEqual(out["duplicates"][0]["key"], "a")

    def test_missing_file_ok(self):
        d = tmpdir("missing")
        out = state_store.verify(d / "nope.json")
        self.assertTrue(out["ok"])
        self.assertEqual(out["readable_keys"], 0)

    def test_broken_file_reported(self):
        d = tmpdir("broken")
        p = d / "state.json"
        p.write_text("{不是 json", encoding="utf-8")
        out = state_store.verify(p)
        self.assertFalse(out["ok"])
        self.assertIn("error", out)
        self.assertEqual(state_store.load(p).keys(), [])

    def test_misfiled_with_schema(self):
        d = tmpdir("misfile")
        p = d / "state.json"
        p.write_text(json.dumps({"_ns": {"core": {"machine": {}}}}), encoding="utf-8")
        out = state_store.verify(p, schema=state_schema)
        self.assertFalse(out["ok"])
        self.assertEqual(out["misfiled"][0]["key"], "machine")


class TestStoreIntegration(unittest.TestCase):
    def test_store_state_is_dual_and_saves_ns(self):
        d = tmpdir("store")
        store = Store(d, owner_name="阿明")
        self.assertIsInstance(store.state, state_store.DualState)
        store.state.setdefault("mood", {})
        before = store.state["mood"]
        store.state.move_to_namespace("body", ["mood"])
        self.assertEqual(store.state["mood"], before)
        store.save_state()

        raw = json.loads((d / "state.json").read_text(encoding="utf-8"))
        self.assertIn("_ns", raw)
        self.assertIn("mood", raw["_ns"]["body"])
        self.assertNotIn("mood", raw)

        again = Store(d, owner_name="阿明")
        self.assertEqual(again.state["mood"], before)
        self.assertEqual(again.state.home_of("mood"), "body")

    def test_panel_reports_layout(self):
        d = tmpdir("panel")
        store = Store(d, owner_name="阿明")
        store.state.move_to_namespace("body", ["mood"])
        out = state_schema.panel(store.state)
        self.assertIn("layout", out)
        self.assertGreaterEqual(out["layout"]["nested_keys"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
