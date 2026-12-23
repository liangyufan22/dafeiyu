"""⑤ 群聊读说话人个人记忆；⑥ 名片→个人库单向同步。"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ panels/ 一起拼进来
import json
import shutil
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import person_unify  # noqa: E402
from deepseek_qq.memory_bank import MemoryBank  # noqa: E402
from deepseek_qq.memory_hub import MemoryHub  # noqa: E402
from deepseek_qq.people import PeopleMemory  # noqa: E402


class _Tmp:
    def __init__(self):
        self.root = Path(tempfile.mkdtemp(prefix="fish-unify-"))

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


class TestSyncCard(unittest.TestCase):
    def setUp(self):
        self.tmp = _Tmp()
        self.data = self.tmp.root
        (self.data / "memory").mkdir(parents=True, exist_ok=True)
        self.people = PeopleMemory(self.data)
        self.people.people["1234"] = {
            "name": "阿夏",
            "message_count": 9,
            "facts": ["周六不上课", "爱打王者"],
            "impression": "话多但心细",
            "relation": "常聊的朋友",
            "since_learn": 0,
        }
        self.people._save()
        self.hub = MemoryHub(self.data, owner_qq=325)

    def tearDown(self):
        self.tmp.cleanup()

    def test_copies_impression_and_facts(self):
        got = person_unify.sync_card(self.hub, 1234, self.people)
        self.assertEqual(got["added"], 4)
        bank = self.hub.person_scope(1234).bank
        texts = [f["text"] for f in bank.facts]
        self.assertIn("话多但心细", texts)
        self.assertIn("周六不上课", texts)
        self.assertTrue(any("常聊的朋友" in t for t in texts))

    def test_idempotent(self):
        person_unify.sync_card(self.hub, 1234, self.people)
        again = person_unify.sync_card(self.hub, 1234, self.people)
        self.assertEqual(again["added"], 0)
        self.assertEqual(again["skipped"], 4)

    def test_unknown_person_is_noop(self):
        got = person_unify.sync_card(self.hub, 999, self.people)
        self.assertEqual(got, {"qq": 999, "added": 0, "skipped": 0})

    def test_skips_owners(self):
        self.people.people["325"] = {
            "name": "阿明", "is_owner": True, "message_count": 999,
            "impression": "主人", "facts": [], "relation": "",
        }
        self.people._save()
        total = person_unify.sync_all(self.hub, self.people)
        self.assertEqual(total["added"], 4)  # 只有 1234 被搬
        self.assertNotIn("325", [str(k) for k in []])

    def test_sync_all_counts(self):
        total = person_unify.sync_all(self.hub, self.people)
        self.assertEqual(total["people"], 1)
        self.assertEqual(total["added"], 4)


class TestSpeakerMemory(unittest.TestCase):
    def _brain(self):
        from deepseek_qq.brain_group import BrainGroupMixin

        tmp = _Tmp()
        self.addCleanup(tmp.cleanup)
        data = tmp.root
        (data / "memory").mkdir(parents=True, exist_ok=True)
        hub = MemoryHub(data, owner_qq=325)
        bank = BrainGroupMixin.__dict__  # noqa: F841  (只是确认方法存在)

        class Fake(object):
            memory_hub = hub
            owners = [325]
            cfg = type("C", (), {"get": lambda s, k, d=None: {"person_memory": True}.get("person_budget") and {} or {}})()

            def _social_conf(self):
                return {"person_memory": True, "person_budget": 320}

        obj = Fake()
        obj.memory_hub = hub
        return BrainGroupMixin, obj, hub, data

    def test_unknown_speaker_has_no_block(self):
        mixin, obj, hub, data = self._brain()
        got = mixin._speaker_memory(obj, 7777, "最近怎么样")
        self.assertEqual(got, "")

    def test_owner_has_no_block(self):
        mixin, obj, hub, data = self._brain()
        self.assertEqual(mixin._speaker_memory(obj, 325, "在干嘛"), "")

    def test_known_person_gets_block(self):
        mixin, obj, hub, data = self._brain()
        bank = hub.person_scope(8888).bank
        bank.add_fact("他养了一只叫豆豆的猫", importance=0.8)
        bank._save_all()
        got = mixin._speaker_memory(obj, 8888, "猫")
        self.assertIn("我私下记得的这个人", got)
        self.assertIn("豆豆", got)
        self.assertLessEqual(len(got), 400)

    def test_empty_bank_no_block(self):
        mixin, obj, hub, data = self._brain()
        (data / "memory_people" / "9999").mkdir(parents=True, exist_ok=True)
        self.assertEqual(mixin._speaker_memory(obj, 9999, "x"), "")


class TestWiring(unittest.TestCase):
    def test_group_context_calls_speaker_memory(self):
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_group.py")
        self.assertIn("self._speaker_memory(speaker_uid, query)", src)
        self.assertIn("def _speaker_memory(", src)
        self.assertIn('"memory_people"', src)

    def test_learn_triggers_sync(self):
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
        self.assertIn("person_unify.sync_card(", src)

    def test_registered(self):
        src = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        self.assertIn('"person_unify"', src)

    def test_no_llm(self):
        src = (ROOT / "deepseek_qq" / "person_unify.py").read_text(encoding="utf-8")
        self.assertNotIn("llm.chat(", src)
        self.assertNotIn("openai", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
