# -*- coding: utf-8 -*-
"""统一事实接地层测试：截图三句 + 二刷计数 + 书库 + 记忆可见性。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from deepseek_qq import grounding  # noqa: E402


class LedgerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "qzone").mkdir(parents=True, exist_ok=True)
        self.state = {}
        self.store = SimpleNamespace(state=self.state)

    def tearDown(self):
        self.tmp.cleanup()

    def _write_json(self, rel: str, payload: object):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    def _watch(self, bvid: str, title: str, at: str, viewings: int = 1):
        self._write_json("bili_watching.json", {
            "current": None,
            "finished": [{
                "video": {"bvid": bvid, "title": title, "author": "up"},
                "finished_at": at, "total_minutes": 4.3, "rounds": 2,
                "viewings": viewings,
            }],
            "view_counts": {},
        })

    def test_rewatch_needs_two_complete_views(self):
        self._watch("BV1kwyyzREji", "“从来就没有上帝，只有无产阶级”", "2026-11-27T19:20:43", 1)
        ledger = grounding.EvidenceLedger(self.root, self.store)
        text = "喂爸爸，刚二刷完那歌，烂奇迹这句戳得我鼻子一酸"
        verdicts = grounding.check_text(text, ledger, now=datetime(2026, 11, 27, 19, 43))
        self.assertTrue(verdicts)
        self.assertEqual(verdicts[0].claim.kind, "rewatch")
        self.assertFalse(verdicts[0].ok)
        self.assertIn("rounds", verdicts[0].reason)

    def test_two_complete_views_pass(self):
        self._write_json("bili_watching.json", {
            "current": None,
            "finished": [
                {"video": {"bvid": "BV1kwyyzREji", "title": "“从来就没有上帝，只有无产阶级”"},
                 "finished_at": "2026-11-27T19:20:43", "rounds": 2, "viewings": 1},
                {"video": {"bvid": "BV1kwyyzREji", "title": "“从来就没有上帝，只有无产阶级”"},
                 "finished_at": "2026-11-27T20:30:00", "rounds": 2, "viewings": 2},
            ],
        })
        ledger = grounding.EvidenceLedger(self.root, self.store)
        text = "喂爸爸，刚二刷完那歌，烂奇迹这句戳得我鼻子一酸"
        verdicts = grounding.check_text(text, ledger, now=datetime(2026, 11, 27, 20, 45))
        self.assertFalse([v for v in verdicts if v.claim.kind == "rewatch"])

    def test_single_record_with_viewings_two_passes(self):
        self._watch("BV1kwyyzREji", "“从来就没有上帝，只有无产阶级”",
                    "2026-11-27T20:30:00", 2)
        ledger = grounding.EvidenceLedger(self.root, self.store)
        verdicts = grounding.check_text(
            "喂爸爸，刚二刷完那歌，烂奇迹这句戳得我鼻子一酸",
            ledger, now=datetime(2026, 11, 27, 20, 45))
        self.assertFalse([v for v in verdicts if v.claim.kind == "rewatch"])

    def test_qzone_publish_is_evidence_but_body_is_not(self):
        self._write_json("qzone/feed.json", [{
            "tid": "tid1", "time": "2026-11-27T22:38:59",
            "text": "刚想再放那烂奇迹，才发现浏览器卡在一个没加载着的网页。",
        }])
        ledger = grounding.EvidenceLedger(self.root, self.store)
        self.assertTrue(grounding.check_text(
            "刚在空间发了条", ledger, now=datetime(2026, 11, 27, 22, 39)) == [])
        body = "刚想再放那烂奇迹，才发现浏览器卡在一个没加载着的网页。"
        verdicts = grounding.check_text(body, ledger, now=datetime(2026, 11, 27, 22, 39))
        self.assertTrue(any(v.claim.kind == "device" and not v.ok for v in verdicts))

    def test_device_requires_issue_observation(self):
        path = self.root / "pc_sense.jsonl"
        path.write_text(json.dumps({
            "at": "2026-11-27T22:30:00", "text": "在用浏览器", "kind": "browse",
            "title": "Bilibili", "issue": False,
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        ledger = grounding.EvidenceLedger(self.root, self.store)
        verdicts = grounding.check_text("浏览器卡在一个没加载着的网页", ledger,
                                        now=datetime(2026, 11, 27, 22, 38))
        self.assertTrue(verdicts)
        self.assertFalse(verdicts[0].ok)

    def test_device_issue_observation_passes(self):
        path = self.root / "pc_sense.jsonl"
        path.write_text(json.dumps({
            "at": "2026-11-27T22:30:00", "text": "在用浏览器", "kind": "browse",
            "title": "网页无法访问", "issue": True,
        }, ensure_ascii=False) + "\n", encoding="utf-8")
        ledger = grounding.EvidenceLedger(self.root, self.store)
        self.assertEqual(grounding.check_text(
            "浏览器卡在一个没加载着的网页", ledger, now=datetime(2026, 11, 27, 22, 38)), [])

    def test_book_claim_needs_real_file(self):
        ledger = grounding.EvidenceLedger(self.root, self.store)
        self.assertTrue(grounding.check_text(
            "《龙族》重读到一半，就手头这本，电子版。",
            ledger, now=datetime(2026, 11, 27, 19, 5)))
        (self.root / "books").mkdir(parents=True, exist_ok=True)
        (self.root / "books" / "龙族.txt").write_text("路明非" * 100, encoding="utf-8")
        ledger.refresh(force=True)
        self.assertFalse(grounding.check_text(
            "《龙族》重读到一半，就手头这本，电子版。",
            ledger, now=datetime(2026, 11, 27, 19, 5)))

    def test_prompt_block_does_not_quote_bad_qzone_body(self):
        self._write_json("qzone/feed.json", [{
            "tid": "tid1", "time": "2026-11-27T22:38:59",
            "text": "刚想再放那烂奇迹，才发现浏览器卡在一个没加载着的网页。",
        }])
        ledger = grounding.EvidenceLedger(self.root, self.store)
        block = grounding.prompt_block(ledger, now=datetime(2026, 11, 28, 3, 0))
        self.assertIn("空间发过一条", block)
        self.assertNotIn("没加载着的网页", block)

    def test_prompt_block_can_skip_game_evidence(self):
        self._write_json("bili_watching.json", {
            "current": None,
            "finished": [
                {"video": {"bvid": "BV2048", "title": "2048 蛇形阵 128 之后怎么补救"},
                 "finished_at": "2026-11-27T22:00:00", "viewings": 1},
                {"video": {"bvid": "BVDMSO", "title": "DMSO为什么总是除不掉?"},
                 "finished_at": "2026-11-27T22:10:00", "viewings": 1},
            ],
        })
        ledger = grounding.EvidenceLedger(self.root, self.store)
        block = grounding.prompt_block(
            ledger, now=datetime(2026, 11, 28, 3, 0), avoid=("2048", "游戏")
        )
        self.assertNotIn("2048", block)
        self.assertIn("DMSO", block)

    def test_memory_visibility(self):
        self.assertTrue(grounding.memory_visible({"verification": "verified"}))
        self.assertTrue(grounding.memory_visible({"verification": "user_stated"}))
        self.assertFalse(grounding.memory_visible({"verification": "unverified"}))
        self.assertFalse(grounding.memory_visible({"verification": "quarantined"}))
        self.assertTrue(grounding.memory_visible({}))

    def test_enforce_keeps_safe_sentence(self):
        ledger = grounding.EvidenceLedger(self.root, self.store)
        text = "今天有点累。刚想再放那烂奇迹，才发现浏览器卡在一个没加载着的网页。"
        clean, problems = grounding.enforce(text, ledger, now=datetime(2026, 11, 27, 22, 38))
        self.assertEqual(clean, "今天有点累。")
        self.assertTrue(problems)

    def test_wish_not_claim(self):
        self.assertEqual(grounding.extract_claims("我有点想再看一遍那歌"), [])

    def test_memory_bank_hides_unverified(self):
        from deepseek_qq.memory_bank import MemoryBank
        bank = MemoryBank(self.root)
        bank.add_episode("今天又看了一遍那歌", verification="unverified")
        bank.add_episode("今天看完了一遍那歌", verification="verified")
        docs = [text for kind, item, text in bank._documents()]
        self.assertFalse(any("又看了一遍" in x for x in docs))
        self.assertTrue(any("看完了一遍" in x for x in docs))


if __name__ == "__main__":
    unittest.main(verbosity=2)
