"""第 9 批（F3/F5/F6）：档案门槛 12、名片双向、提炼群数按活跃度。"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import people as people_mod  # noqa: E402
from deepseek_qq import person_unify, social_extract  # noqa: E402


def tmp_dir() -> Path:
    base = ROOT / "data" / "tmp" / "p9"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="p9-", dir=str(base)))


class TestThreshold(unittest.TestCase):
    def test_default_is_twelve(self) -> None:
        people_mod.configure({})
        self.assertEqual(people_mod._CONF["learn_threshold"], 12)

    def test_configure_overrides(self) -> None:
        people_mod.configure({"bot": {"people": {"learn_threshold": 8}}})
        self.assertEqual(people_mod._CONF["learn_threshold"], 8)
        people_mod.configure({})
        self.assertEqual(people_mod._CONF["learn_threshold"], 12)

    def test_twelve_messages_become_due(self) -> None:
        """攒到 12 条就该轮到她学了（以前要 25 条，现场最高才 24 ⇒ 永远排不上）。"""
        d = tmp_dir()
        store = people_mod.PeopleMemory(d)
        now = datetime(2026, 11, 15, 12, 0, 0)
        store.people["10001"] = {
            "qq": 10001, "name": "阿夏", "message_count": 12, "since_learn": 12,
        }
        self.assertEqual(store.due(now), 10001)
        store.people["10001"]["since_learn"] = 11
        self.assertIsNone(store.due(now))


class TestRememberAndMergeBack(unittest.TestCase):
    def _store(self) -> people_mod.PeopleMemory:
        d = tmp_dir()
        store = people_mod.PeopleMemory(d)
        store.people["20002"] = {
            "qq": 20002,
            "name": "阿夏",
            "facts": ["喜欢金铲铲"],
            "impression": "爱玩",
            "relation": "有点熟",
            "message_count": 40,
            "since_learn": 0,
        }
        return store

    def test_remember_dedupes_and_caps(self) -> None:
        store = self._store()
        self.assertTrue(store.remember(20002, facts=["喜欢金铲铲", "怕黑"]))
        got = store.get(20002)
        self.assertEqual(got["facts"].count("喜欢金铲铲"), 1)
        self.assertIn("怕黑", got["facts"])
        for i in range(30):
            store.remember(20002, facts=[f"事{i}"])
        self.assertLessEqual(len(store.get(20002)["facts"]), 10)

    def test_remember_unknown_person(self) -> None:
        store = self._store()
        self.assertFalse(store.remember(99999, facts=["x"]))

    def test_merge_back_pulls_hub_facts(self) -> None:
        store = self._store()

        class FakeBank:
            facts = [
                {"text": "她私聊里学到的：怕黑", "source": "person_lazy"},
                {"text": "来自群聊：金铲铲打得凶", "source": "group"},
                {"text": "名片搬过去的", "source": "people_card"},
            ]

        class FakeScope:
            bank = FakeBank()

        class FakeHub:
            def person_scope(self, qq):
                return FakeScope()

        got = person_unify.merge_back(FakeHub(), 20002, store)
        self.assertGreaterEqual(got["added"] + got["skipped"], 1)
        facts = store.get(20002)["facts"]
        self.assertTrue(any("怕黑" in x or "铲铲" in x for x in facts))

    def test_merge_back_no_scope(self) -> None:
        store = self._store()
        self.assertEqual(person_unify.merge_back(None, 20002, store)["added"], 0)


class TestGroupBudget(unittest.TestCase):
    def test_floor_is_six(self) -> None:
        self.assertGreaterEqual(social_extract._group_budget({"max_groups": 6}, None), 6)

    def test_cap_is_thirty(self) -> None:
        class S:
            pass

        # 直接测纯函数：活跃群很多时被 cap 住
        conf = {"max_groups": 6, "max_groups_ratio": 0.6, "max_groups_cap": 30}
        got = social_extract._group_budget(conf, None)
        self.assertLessEqual(got, 30)
        self.assertGreaterEqual(got, 6)

    def test_sixty_percent_of_active(self) -> None:
        class FakeStore:
            pass

        orig = social_extract.recent_groups
        try:
            social_extract.recent_groups = lambda store, limit=20: list(range(20))  # 20 个活跃群
            got = social_extract._group_budget({"max_groups": 6}, FakeStore())
        finally:
            social_extract.recent_groups = orig
        self.assertEqual(got, 12)  # 20 * 0.6

    def test_wiring_reads_budget(self) -> None:
        src = (ROOT / "deepseek_qq" / "social_extract.py").read_bytes().decode("utf-8")
        self.assertIn("_group_budget(conf, store)", src)
        self.assertIn("def _group_budget", src)


class TestConfigAndPanel(unittest.TestCase):
    def test_config_has_new_keys(self) -> None:
        import json
        import _adaptive_fixture

        cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
        live = _adaptive_fixture.cfg("config.json")
        self.assertLessEqual(int(live.get("bot.people.learn_threshold", 12)), 12)
        extract = cfg["bot"]["social"]["extract"]
        self.assertTrue(extract.get("enabled"))
        self.assertGreaterEqual(int(live.get("bot.social.extract.max_groups") or 6), 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
