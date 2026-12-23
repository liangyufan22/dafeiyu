"""名片闸：脏话/隐私/空话/整段复述不许进 people.json。"""
from __future__ import annotations

import importlib
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import people_gate as pg  # noqa: E402


class TestClean(unittest.TestCase):
    def test_strips_control_and_space(self):
        self.assertEqual(pg.clean_text("  你好\x00  呀  ", 40), "你好 呀")

    def test_truncates(self):
        self.assertEqual(len(pg.clean_text("字" * 200, 60)), 60)

    def test_strips_trailing_punct(self):
        self.assertEqual(pg.clean_text("爱打游戏。", 40), "爱打游戏")


class TestReject(unittest.TestCase):
    def test_empty_and_short(self):
        self.assertEqual(pg.reject_reason(""), "empty")
        self.assertEqual(pg.reject_reason("嗯"), "too_short")

    def test_placeholder(self):
        for text in ("暂无", "无", "未知", "N/A", "不知道"):
            self.assertEqual(pg.reject_reason(text), "placeholder", text)

    def test_punct_only(self):
        self.assertEqual(pg.reject_reason("……"), "punct_only")

    def test_private(self):
        self.assertEqual(pg.reject_reason("手机号 13812345678"), "private")
        self.assertEqual(pg.reject_reason("邮箱 a@b.com"), "private")
        self.assertEqual(pg.reject_reason("他叫李明"), "private")

    def test_dirty(self):
        self.assertEqual(pg.reject_reason("群主吃屎"), "dirty")
        self.assertEqual(pg.reject_reason("这人傻逼"), "dirty")

    def test_hearsay_only_for_cards(self):
        text = "他说他周末回家"
        self.assertEqual(pg.reject_reason(text, kind="impression"), "hearsay")
        self.assertEqual(pg.reject_reason(text, kind="fact"), "")

    def test_good_text_passes(self):
        self.assertEqual(pg.reject_reason("周六不上课，喜欢打王者"), "")


class TestGate(unittest.TestCase):
    def test_gate_cleans_then_rejects(self):
        self.assertEqual(pg.gate("  暂无  ", 60, kind="impression"), "")
        self.assertEqual(pg.gate("  爱打游戏。 ", 60, kind="impression"), "爱打游戏")

    def test_gate_list_dedupes_and_caps(self):
        got = pg.gate_list(["爱打游戏", "爱打游戏", "暂无", "周六不上课"], 100)
        self.assertEqual(got, ["爱打游戏", "周六不上课"])

    def test_gate_list_max_items(self):
        got = pg.gate_list(["a1", "b2", "c3", "d4"], 100, max_items=2)
        self.assertEqual(len(got), 2)


class TestWiring(unittest.TestCase):
    def test_people_learn_uses_gate(self):
        src = (ROOT / "deepseek_qq" / "people.py").read_text(encoding="utf-8")
        self.assertIn("people_gate.gate_list(", src)
        self.assertIn("people_gate.gate(", src)
        self.assertIn('kind="impression"', src)
        self.assertNotIn("str(data.get(\"impression\") or \"\").strip()[:60]", src)

    def test_registered(self):
        from deepseek_qq import subsystems

        cov = subsystems.coverage()
        self.assertTrue(cov["ok"])
        src = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        self.assertIn('"people_gate"', src)

    def test_existing_cards_pass_the_gate(self):
        """现有名片不该被新闸判死（说明闸没定得太狠）。"""
        path = ROOT / "data" / "memory" / "people.json"
        if not path.exists():
            self.skipTest("没有本地 people.json，跳过存量名片检查")
        data = json.loads(path.read_text(encoding="utf-8"))
        bad = []
        for qq, profile in data.items():
            imp = str(profile.get("impression") or "")
            if imp and pg.reject_reason(imp, kind="impression"):
                bad.append((qq, imp[:20], pg.reject_reason(imp, kind="impression")))
        self.assertLessEqual(len(bad), 5, f"存量名片被判死太多：{bad[:5]}")

    def test_no_llm_in_gate(self):
        src = (ROOT / "deepseek_qq" / "people_gate.py").read_text(encoding="utf-8")
        self.assertNotIn("llm.chat(", src)
        self.assertNotIn("openai", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
