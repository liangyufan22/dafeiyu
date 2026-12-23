"""NoRecordGuard（v1.3）：随口一句默认零写入。

文件名沿用 mention_ledger.py，但语义已不是账本，是写入许可闸门。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.mention_ledger import NoRecordGuard  # noqa: E402


class TestNoRecord(unittest.TestCase):
    def setUp(self) -> None:
        self.g = NoRecordGuard(cfg={"shadow_only": False})
        self.t0 = 1000.0

    def test_casual_never_persists(self) -> None:
        self.assertFalse(self.g.should_persist("我在改个东西，等会儿再说"))
        self.assertIsNone(self.g.observe_user("我在改个东西，等会儿再说", self.t0))
        self.assertFalse(self.g.may_raise("我在改个东西，等会儿再说", self.t0 + 60))
        self.assertEqual(self.g.view()["persisted_items"], 0)

    def test_explicit_commitment_goes_to_existing_ledger(self) -> None:
        self.assertTrue(self.g.should_persist("记得提醒我明天交作业"))
        d = self.g.observe_user("记得提醒我明天交作业", self.t0)
        self.assertEqual(d["route"], "life_ledger")
        self.assertTrue(d["persist"])

    def test_care_at_most_once(self) -> None:
        text = "我发烧了"
        self.assertEqual(self.g.observe_user(text, self.t0)["route"], "self_agency")
        self.assertTrue(self.g.may_raise(text, self.t0 + 60))
        self.g.note_raised(text)
        self.assertFalse(self.g.may_raise(text, self.t0 + 90))

    def test_done_clears_in_memory_window(self) -> None:
        self.g.observe_user("我在改东西", self.t0)
        self.assertEqual(self.g.observe_user("改完了", self.t0 + 60)["route"], "close")
        self.assertEqual(len(self.g._recent), 0)

    def test_shadow_mode_does_not_block(self) -> None:
        g = NoRecordGuard(cfg={"shadow_only": True})
        text = "我在改个东西"
        g.observe_user(text, self.t0)
        self.assertTrue(g.may_raise(text, self.t0 + 60))
        self.assertEqual(g.view()["stats"]["would_block_shadow"], 1)

    def test_sweep_legacy_removes_only_casual_loops(self) -> None:
        state = {"_ns": {"mind": {"self_agency": {"open_loops": [
            {"text": "我在改个东西，等会再说", "reason": "他刚提到一件之后会发生的事"},
            {"text": "late", "reason": "刚才提到身体/吃饭/天气，想再问一句"},
        ]}}}}
        self.assertEqual(self.g.sweep_legacy(state), 1)
        self.assertEqual(len(state["_ns"]["mind"]["self_agency"]["open_loops"]), 1)

    def test_view_has_no_content(self) -> None:
        v = self.g.view()
        self.assertEqual(v["persisted_items"], 0)
        self.assertNotIn("text", v)
        self.assertNotIn("topics", v)


if __name__ == "__main__":
    unittest.main(verbosity=2)
