"""记忆准入闸门（v2.0 S0）：最小对立对与「默认零写入」。

盯的是阿明那句「我随口提的在改东西就不要特意记」和
「你要区分什么要特意记住，有些就听一下就行了」。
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

from deepseek_qq.memory_admission import MemoryAdmission  # noqa: E402


class TestLevels(unittest.TestCase):
    def setUp(self) -> None:
        self.g = MemoryAdmission(cfg={"shadow_only": False})

    def test_minimal_pair_casual_vs_explicit(self) -> None:
        a = self.g.decide("我在改个东西，等会儿再说")
        b = self.g.decide("帮我记一下，下周三提醒我交作业")
        self.assertFalse(a.write)
        self.assertEqual(a.level, "L1")
        self.assertTrue(b.write)
        self.assertEqual(b.level, "L2")
        self.assertEqual(b.reason_code, "explicit_user_request")

    def test_self_commit_is_not_a_request(self) -> None:
        d = self.g.decide("我保证明天交")
        self.assertEqual(d.level, "L0")
        self.assertFalse(d.write)
        self.assertEqual(d.reason_code, "self_commit_not_request")

    def test_third_party_and_vague_reference(self) -> None:
        for text, code in (("我妈让我记得买菜", "third_party_hearsay"),
                           ("他叫团子", "vague_third_person")):
            d = self.g.decide(text)
            self.assertEqual(d.level, "L0")
            self.assertEqual(d.reason_code, code)

    def test_completion_event_deactivates(self) -> None:
        self.assertEqual(self.g.decide("改完了，跑通了").level, "CLOSE")
        self.assertEqual(self.g.decide("算了", has_open_loop=True).level, "CLOSE")
        self.assertEqual(self.g.decide("算了").level, "L0")

    def test_private_and_self_generated_rejected(self) -> None:
        self.assertEqual(self.g.decide("我的手机号是 13800138000").level, "L0")
        d = self.g.decide("我在改东西", attributed_to="assistant")
        self.assertEqual(d.reason_code, "self_generated_not_evidence")

    def test_l3_needs_reuse(self) -> None:
        self.assertFalse(self.g.review_shadow("米饭"))
        self.assertTrue(self.g.review_shadow("米饭"))


class TestGateProperties(unittest.TestCase):
    def test_many_writers_one_gate(self) -> None:
        g = MemoryAdmission(cfg={"shadow_only": False})
        self.assertFalse(g.admit("self_agency", "我在改东西").write)
        self.assertEqual(g.admit("unknown_module", "帮我记一下").reason_code,
                         "unknown_writer")

    def test_retrieval_does_not_strengthen_open_loops(self) -> None:
        g = MemoryAdmission()
        # MemoryBank 的 S+=1/t=0 会让「每追问一次」把挂念练得更牢
        for level in ("L0", "L1", "L2", "CLOSE"):
            self.assertFalse(g.note_retrieval(level))
        self.assertTrue(g.note_retrieval("L4"))

    def test_shadow_only_records_but_does_not_write(self) -> None:
        g = MemoryAdmission(cfg={"shadow_only": True})
        g.decide("帮我记一下明天交作业")
        v = g.view()
        self.assertEqual(v["stats"]["would_write"], 1)
        self.assertEqual(v["persisted_from_this_gate"], 0)
        self.assertTrue(v["zero_entries_is_legal"])

    def test_rejections_carry_reason_code(self) -> None:
        g = MemoryAdmission(cfg={"shadow_only": False})
        g.decide("嗯")
        g.decide("我在改东西")
        g.decide("帮我记一下")
        self.assertTrue(any(k.startswith("reason:") for k in g.stats))
        self.assertEqual(len(g.audit), 3)
        self.assertNotIn("user", g.audit[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
