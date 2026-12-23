"""第 2 批：状态收敛（`state.json` 180 键 → 7 个命名空间）的守护测试。

盯三件事：
1. 真 state 里每个键都有户口（`unknown == {}`）——拼错的键会掉进来；
2. 命名空间的读写门面不改磁盘结构（读到的就是原值、写进去立刻可见）；
3. `/api/state` 接线在（服务端有分支、模块已登记、配置有两份）。
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import state_schema as ss  # noqa: E402


class TestNamespace(unittest.TestCase):
    def test_all_namespaces_exist(self) -> None:
        for ns in ("core", "daily", "chat", "mind", "body", "soc", "sys"):
            self.assertIn(ns, ss.NAMESPACES)

    def test_rules_cover_common(self) -> None:
        self.assertEqual(ss.namespace_of("mood"), "body")
        self.assertEqual(ss.namespace_of("machine"), "body")
        self.assertEqual(ss.namespace_of("last_user_at"), "chat")
        self.assertEqual(ss.namespace_of("group_engaged"), "soc")
        self.assertEqual(ss.namespace_of("owner_name"), "core")
        self.assertEqual(ss.namespace_of("daily"), "daily")
        self.assertEqual(ss.namespace_of("mind"), "mind")
        self.assertEqual(ss.namespace_of("self"), "mind")

    def test_empty_key_is_sys(self) -> None:
        self.assertEqual(ss.namespace_of(""), "sys")
        self.assertEqual(ss.namespace_of(None), "sys")

    def test_unknown_is_recorded(self) -> None:
        ss.reset_unknown()
        ss.namespace_of("这个键一定不存在_abc")
        self.assertIn("这个键一定不存在_abc", ss.unknown_keys())
        ss.reset_unknown()
        self.assertEqual(ss.unknown_keys(), {})

    def test_unknown_does_not_raise(self) -> None:
        self.assertEqual(ss.namespace_of("另一个没户口的键_xyz"), "sys")


class TestRealState(unittest.TestCase):
    def setUp(self) -> None:
        path = ROOT / "data" / "state.json"
        if not path.exists():
            self.skipTest("没有真 state.json")
        # 第 2 批物理迁移之后顶层键是 0、全在 `_ns` 里 —— 必须走双读加载，
        # 直接用 json.loads 会只看见一个 `_ns`（那时 snapshot 会把它当没落户的键）。
        from deepseek_qq import state_store

        self.state = state_store.load(path)
    def test_every_key_has_home(self) -> None:
        """真数据里不许有没落户的键——拼错的键就是靠这条抓出来的。"""
        snap = ss.snapshot(self.state)
        self.assertEqual(snap["unknown"], {}, f"没落户的键：{sorted(snap['unknown'])}")

    def test_namespaces_add_up(self) -> None:
        snap = ss.snapshot(self.state)
        total = sum(r["keys"] for r in snap["namespaces"])
        self.assertEqual(total, snap["total_keys"])

    def test_snapshot_shape(self) -> None:
        snap = ss.snapshot(self.state)
        for key in ("ok", "namespaces", "total_keys", "total_chars", "unknown", "schema"):
            self.assertIn(key, snap)
        self.assertTrue(snap["ok"])
        self.assertEqual(len(snap["schema"]), snap["total_keys"])

    def test_panel_drops_schema(self) -> None:
        panel = ss.panel(self.state)
        self.assertNotIn("schema", panel)
        self.assertIn("rules", panel)


class TestView(unittest.TestCase):
    def setUp(self) -> None:
        self.state = {"mood": {"valence": 0.5}, "owner_name": "阿明", "last_user_at": "x"}

    def test_read_write_roundtrip(self) -> None:
        body = ss.view(self.state, "body")
        self.assertEqual(body.get("mood"), {"valence": 0.5})
        body.set("mood", {"valence": -0.2})
        self.assertEqual(self.state["mood"], {"valence": -0.2})

    def test_keys_filtered(self) -> None:
        body = ss.view(self.state, "body")
        self.assertEqual(body.keys(), ["mood"])
        self.assertEqual(ss.view(self.state, "core").keys(), ["owner_name"])
        self.assertEqual(ss.view(self.state, "chat").keys(), ["last_user_at"])

    def test_data_and_size(self) -> None:
        body = ss.view(self.state, "body")
        self.assertEqual(body.data(), {"mood": {"valence": 0.5}})
        self.assertGreater(body.size(), 0)

    def test_pop(self) -> None:
        core = ss.view(self.state, "core")
        self.assertEqual(core.pop("owner_name"), "阿明")
        self.assertNotIn("owner_name", self.state)

    def test_bad_namespace(self) -> None:
        with self.assertRaises(ValueError):
            ss.view(self.state, "不存在的空间")

    def test_empty_namespace_defaults_to_sys(self) -> None:
        self.assertEqual(ss.view(self.state, "").namespace, "sys")


class TestWiring(unittest.TestCase):
    def test_server_has_route(self) -> None:
        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        self.assertIn('"/api/state"', src)
        self.assertIn("def _state_panel", src)
        self.assertIn("state_schema.panel(state)", src)

    def test_module_registered(self) -> None:
        src = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        self.assertIn('"state_schema"', src)

    def test_configs_have_state_block(self) -> None:
        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            self.assertIn("state", data.get("bot", {}), name)

    def test_no_llm_calls(self) -> None:
        src = (ROOT / "deepseek_qq" / "state_schema.py").read_text(encoding="utf-8")
        for bad in ("llm.chat(", "openai", "requests."):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
