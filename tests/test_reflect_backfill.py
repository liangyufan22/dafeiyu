"""补整理工具：能把历史读成对话、能落库、能 dry-run 不花钱。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import reflect_backfill as rb  # noqa: E402


class FakeBank:
    def __init__(self):
        self.facts: list[dict] = []
        self.episodes: list[dict] = []
        self.journals: list[dict] = []
        self.core: list[dict] = []
        self.profile: dict = {}

    def add_episode(self, text, topics=None, importance=0.6, **kw):
        self.episodes.append({"text": text, "topics": topics or []})
        return True

    def add_fact(self, text, category="其他", importance=0.6, **kw):
        if not str(text or "").strip():
            return False
        self.facts.append({"text": text, "category": category})
        return True

    def update_profile(self, data):
        if not data:
            return 0
        self.profile.update(data)
        return len(data)

    def add_core(self, text, reason=""):
        self.core.append({"text": text})
        return True

    def add_journal(self, text):
        self.journals.append({"text": text})
        return True


def write_history(path: Path, rows: list[dict]) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


class TestHistory(unittest.TestCase):
    def test_reads_and_skips_junk(self):
        tmp = Path(tempfile.mkdtemp(prefix="rb-", dir=str(ROOT / "data" / "tmp")))
        path = tmp / "100020002.jsonl"
        path.write_text(
            json.dumps({"role": "user", "text": "在吗", "ts": "2026-11-14T10:00:00"}, ensure_ascii=False) + "\n"
            + "不是 json\n"
            + json.dumps({"role": "assistant", "text": "", "ts": "2026-11-14T10:01:00"}, ensure_ascii=False) + "\n"
            + json.dumps({"role": "assistant", "text": "在的", "ts": "2026-11-14T10:02:00"}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        rows = rb.read_history(path)
        self.assertEqual([r["text"] for r in rows], ["在吗", "在的"])
        self.assertEqual(rb.read_history(tmp / "nope.jsonl"), [])

    def test_limit_keeps_tail(self):
        tmp = Path(tempfile.mkdtemp(prefix="rb-", dir=str(ROOT / "data" / "tmp")))
        path = tmp / "h.jsonl"
        write_history(path, [{"role": "user", "text": f"第{i}条", "ts": ""} for i in range(10)])
        rows = rb.read_history(path, limit=3)
        self.assertEqual([r["text"] for r in rows], ["第7条", "第8条", "第9条"])

    def test_transcript_names(self):
        text = rb.transcript_of(
            [{"role": "user", "text": "hi", "ts": ""}, {"role": "assistant", "text": "嗯", "ts": ""}], "小夏")
        self.assertIn("小夏：hi", text)
        self.assertIn("我：嗯", text)


class TestApply(unittest.TestCase):
    def test_applies_all_kinds(self):
        bank = FakeBank()
        got = rb.apply_data(bank, {
            "episode": "聊了游戏",
            "topics": ["游戏"],
            "facts": [{"text": "小夏 周六不上课", "category": "习惯", "importance": 0.8}, "她退了原神"],
            "profile": {"作息": "周末睡到中午"},
            "core": ["小夏 是第二个主人"],
            "journal": "今天聊游戏",
        }, {})
        self.assertEqual(got, {"episode": 1, "facts": 2, "profile": 1, "core": 1, "journal": 1})
        self.assertEqual(len(bank.facts), 2)
        self.assertEqual(bank.profile["作息"], "周末睡到中午")

    def test_empty_data_is_safe(self):
        bank = FakeBank()
        got = rb.apply_data(bank, {}, {})
        self.assertEqual(got, {"episode": 0, "facts": 0, "profile": 0, "core": 0, "journal": 0})

    def test_bad_fact_does_not_crash(self):
        bank = FakeBank()

        def boom(*a, **k):
            raise RuntimeError("炸了")

        bank.add_fact = boom
        got = rb.apply_data(bank, {"facts": [{"text": "x"}]}, {})
        self.assertEqual(got["facts"], 0)

    def test_digest_uses_existing_facts(self):
        bank = FakeBank()
        bank.facts = [{"text": "小夏 周六不上课"}]
        self.assertIn("小夏 周六不上课", rb.digest_of(bank))
        self.assertEqual(rb.digest_of(FakeBank()), "（还没记过什么）")


class TestWiring(unittest.TestCase):
    def test_owner_scope_per_owner(self):
        src = (ROOT / "tools" / "reflect_backfill.py").read_text(encoding="utf-8")
        self.assertIn("hub.owner_scope(qq).bank", src)
        self.assertIn("--dry-run", src)
        self.assertIn("purpose=\"reflect_backfill\"", src)

    def test_does_not_touch_primary_bank(self):
        src = (ROOT / "tools" / "reflect_backfill.py").read_text(encoding="utf-8")
        self.assertNotIn("store.bank", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
