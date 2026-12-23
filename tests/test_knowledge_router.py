"""常识三档路由（R1~R12）的守护测试。

阿明 2026-11-10 拍板：本地知识库上（jieba + FTS5 + ConceptNet 中文）。
这儿守的边界：
- 能算的必须**用工具算对**（算错数比不说话更丢人）
- 时间敏感的**绝不**用本地库回答
- 命中率不够就**不注入**（宁缺勿错）
- 拼接长度有硬上限，别把提示词撑爆
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import kb_sources, kb_store, knowledge_router as kr  # noqa: E402

NOW = datetime(2026, 11, 10, 20, 0, 0)


class TestTierA(unittest.TestCase):
    def test_a_block_short(self):
        block = kr.a_block(NOW)
        self.assertLessEqual(len(block), 400)
        self.assertIn("常识底线", block)
        self.assertIn("1斤=500克", block)
        self.assertIn("2026-11-10", block)

    def test_a_block_disabled(self):
        self.assertEqual(kr.a_block(NOW, cfg={"enabled": False}), "")


class TestToolTier(unittest.TestCase):
    def test_r1_math(self):
        out = kr.lookup("123*45等于几", now=NOW)
        self.assertEqual((out["tier"], out["rule"]), ("C", "R1"))
        self.assertIn("5535", out["block"])

    def test_r1_math_orally(self):
        out = kr.lookup("72除以8是多少", now=NOW)
        self.assertEqual(out["rule"], "R1")
        self.assertIn("9", out["block"])

    def test_r1_square(self):
        out = kr.lookup("12的平方", now=NOW)
        self.assertIn("144", out["block"])

    def test_r2_unit(self):
        out = kr.lookup("3斤等于多少克", now=NOW)
        self.assertEqual(out["rule"], "R2")
        self.assertIn("1500克", out["block"])

    def test_r2_cross_kind_refused(self):
        out = kr.lookup("3斤等于多少米", now=NOW)
        self.assertEqual(out["rule"], "R2")
        self.assertIn("不是同一类", out["block"])

    def test_r3_date(self):
        out = kr.lookup("今天几号", now=NOW)
        self.assertEqual(out["rule"], "R3")
        self.assertIn("2026-11-10", out["block"])

    def test_r4_holiday_beyond_table(self):
        out = kr.lookup("2029年元旦放假吗", now=NOW)
        self.assertEqual(out["rule"], "R4")
        self.assertTrue(out["block"])

    def test_r5_weather_uses_realtime(self):
        out = kr.lookup("明天会下雨吗", now=NOW, weather={"text": "小雨", "temp": 18})
        self.assertEqual(out["rule"], "R5")
        self.assertIn("小雨", out["block"])

    def test_r5_no_weather_no_number(self):
        out = kr.lookup("明天会下雨吗", now=NOW, weather=None)
        self.assertEqual(out["rule"], "R5")
        self.assertIn("别编", out["block"])

    def test_r10_time_sensitive_never_local(self):
        out = kr.lookup("今年最新的 iPhone 是哪款", now=NOW)
        self.assertEqual((out["tier"], out["rule"]), ("C", "R10"))
        self.assertIn("实时", out["block"])


class TestKnowledgeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="kb-test-"))
        self.db = self.tmp / "kb.sqlite"
        self._old = kb_store.DEFAULT_PATH
        kb_store.DEFAULT_PATH = self.db
        kb_store.clear(self.db)
        kb_store.add(
            [
                {"subject": "北京", "relation": "是", "object": "中国的首都"},
                {"subject": "故宫", "relation": "位于", "object": "北京"},
                {"subject": "握手", "relation": "是", "object": "见面的礼节"},
                {"subject": "医院", "relation": "在", "object": "生病的时候去"},
            ],
            self.db,
        )

    def tearDown(self):
        kb_store.DEFAULT_PATH = self._old

    def test_roundtrip(self):
        self.assertEqual(kb_store.stats(self.db)["rows"], 4)
        hits = kb_store.search("北京在哪里", path=self.db)
        self.assertTrue(hits)
        self.assertIn("北京", hits[0]["subject"] + hits[0]["object"])

    def test_duplicate_ignored(self):
        added = kb_store.add([{"subject": "北京", "relation": "是", "object": "中国的首都"}], self.db)
        self.assertEqual(added, 0)

    def test_generic_words_do_not_match(self):
        # "的时候"这种口水词对上不算相关（曾经把医院那条配给"别人难过的时候"）
        hits = kb_store.search("别人难过的时候怎么办", path=self.db)
        self.assertFalse([h for h in hits if h["subject"] == "医院"])

    def test_threshold_returns_empty(self):
        self.assertEqual(kb_store.search("量子纠缠的退相干", path=self.db), [])

    def test_b_tier_injects_with_source(self):
        out = kr.lookup("北京在哪里", now=NOW)
        self.assertEqual(out["tier"], "B")
        self.assertIn("来源", out["block"])

    def test_b_block_length_capped(self):
        kb_store.add(
            [
                {
                    "subject": f"北京的第{i}条常识",
                    "relation": "是",
                    "object": "一条很长很长的测试用常识文本，用来验证拼接上限",
                }
                for i in range(40)
            ],
            self.db,
        )
        out = kr.lookup("北京的第1条常识是什么", now=NOW, cfg={"b_max_chars": 200})
        self.assertLessEqual(len(out["block"]), 200)

    def test_nothing_matched_no_block(self):
        out = kr.lookup("今天有点累", now=NOW)
        self.assertEqual((out["tier"], out["block"]), ("none", ""))

    def test_disabled(self):
        out = kr.lookup("3斤等于多少克", now=NOW, cfg={"enabled": False})
        self.assertEqual(out["tier"], "none")


class TestImport(unittest.TestCase):
    def test_tsv_and_conceptnet(self):
        tmp = Path(tempfile.mkdtemp(prefix="kb-import-"))
        db = tmp / "kb.sqlite"
        old = kb_store.DEFAULT_PATH
        kb_store.DEFAULT_PATH = db
        try:
            tsv = tmp / "a.tsv"
            tsv.write_text("主语\t关系\t宾语\t置信度\n饺子\t是\t北方过年的食物\t0.9\n", encoding="utf-8")
            info = kb_sources.import_file(tsv, kind="tsv", source="handbook")
            self.assertEqual(info["added"], 1)
            cn = tmp / "cn.csv"
            cn.write_text(
                '/c/zh/北京\t/c/zh/RelatedTo\t/c/zh/天安门\t{"weight": 3.0}\n'
                "/c/en/Beijing\t/c/en/RelatedTo\t/c/en/X\t{}\n",
                encoding="utf-8",
            )
            info = kb_sources.import_file(cn, kind="conceptnet", min_conf=0.3)
            self.assertEqual(info["added"], 1)
            self.assertEqual(kb_store.stats(db)["rows"], 2)
        finally:
            kb_store.DEFAULT_PATH = old


class TestNoModelCalls(unittest.TestCase):
    def test_pure_rules(self):
        for name in ("knowledge_router.py", "kb_store.py", "kb_sources.py"):
            src = (ROOT / "deepseek_qq" / name).read_text(encoding="utf-8")
            for banned in ("llm.chat", "import llm", "from .llm", "openai", "llm_factory"):
                self.assertNotIn(banned, src, f"{name} 里不该有 {banned}")


if __name__ == "__main__":
    unittest.main(verbosity=2)