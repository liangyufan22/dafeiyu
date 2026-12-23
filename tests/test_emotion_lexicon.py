"""情绪词表扩充后的准头测试（2026-11-10，P4-A）。

旧词表只有 116 个正词，中文最常见的"否定式 / 口语 / 被动句"全判成平静；
这里钉住的是**真实说法**，不是词典里的书面词。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import eq_strategy as st  # noqa: E402
from deepseek_qq import social_read as sr  # noqa: E402

# (原话, 情绪, 最低强度)
CASES = [
    ("我今天被老师骂了，心情很不好", "难过", 2),
    ("被骂了", "难过", 2),
    ("心情很不好", "难过", 3),
    ("开心不起来", "难过", 2),
    ("被同事阴了", "难过", 2),
    ("破防了", "难过", 2),
    ("烦躁", "生气", 2),
    ("烦死了真的", "生气", 2),
    ("不太想说话", "疲惫", 2),
    ("累死了", "疲惫", 3),
    ("老板催得紧", "焦虑", 2),
    ("明天要考试，有点慌", "焦虑", 2),
    ("没人理我", "孤独", 2),
    ("今天被夸了，嘿嘿", "开心", 2),
]

# 别人在催、夸、自述计划——不能误判成她的情绪
NO_FALSE_POSITIVE = ["我在催他交作业", "我催了他三遍", "明天早点起床", "在吗"]


class TestEmotionLexicon(unittest.TestCase):
    def test_real_phrases(self) -> None:
        for text, want, min_level in CASES:
            with self.subTest(text=text):
                name, level, _val = sr.detect_emotion(text)
                self.assertEqual(name, want, f"{text!r} 判成了 {name}")
                self.assertGreaterEqual(level, min_level, f"{text!r} 强度只有 {level}")

    def test_no_false_positive(self) -> None:
        for text in NO_FALSE_POSITIVE:
            with self.subTest(text=text):
                name, _level, _val = sr.detect_emotion(text)
                self.assertEqual(name, "平静", f"{text!r} 被判成 {name}")

    def test_negation_flips(self) -> None:
        # "不开心" 不能因为含 "开心" 就判成开心
        name, _level, val = sr.detect_emotion("今天一点也不开心")
        self.assertEqual(name, "难过")
        self.assertLess(val, 0)

    def test_intensity_ordering(self) -> None:
        _n, weak, _v = sr.detect_emotion("有点累")
        _n, strong, _v = sr.detect_emotion("累死了，一点力气都没有")
        self.assertLess(weak, strong)

    def test_priority_breaks_tie(self) -> None:
        # 同分时按危险程度取（受伤 > 羞耻 > 生气 > 焦虑 > 难过 …）
        name, _level, _val = sr.detect_emotion("被人骂了，好丢人")
        self.assertIn(name, ("羞耻", "难过", "受伤"))

    def test_need_and_strategy_follow(self) -> None:
        read = sr.read_turn("心情很不好，不想说话")
        self.assertIn(read["emotion"], ("难过", "疲惫"))
        self.assertEqual(read["need"], "要空间")
        plan = st.choose(read)
        self.assertEqual(plan["strategy"], "陪着")
        self.assertEqual(plan["allow_question"], 0)


# 这些词手写的 350 词表里没有，只能从 DLUT 大词表里认出来
LEXICON_ONLY = [
    ("今天有点心灰意冷", "难过"),
    ("窝火", "生气"),
    ("怯场了", "羞耻"),
    ("这一路真是颠沛流离", "难过"),
    ("心里堵得慌", "难过"),
    ("属实有点想家", "孤独"),
    ("没人陪我说话", "孤独"),
]


class TestBigLexicon(unittest.TestCase):
    """大连理工情感词汇本体库（DLUT）接进来的那 1.8 万词。"""

    def test_lexicon_loaded(self) -> None:
        self.assertGreater(sr.lexicon_size(), 10000, "大词表没加载上")

    def test_lexicon_only_words(self) -> None:
        for text, want in LEXICON_ONLY:
            with self.subTest(text=text):
                name, _level, _val = sr.detect_emotion(text)
                self.assertEqual(name, want, f"{text!r} 判成了 {name}")

    def test_attribution_in_file(self) -> None:
        from pathlib import Path as _P

        path = _P(sr.__file__).with_name("lexicons") / "emotion_lexicon.tsv"
        head = path.read_text(encoding="utf-8")[:400]
        self.assertIn("大连理工", head)
        self.assertIn("情报学报", head)

    def test_evaluative_words_do_not_count_as_emotion(self) -> None:
        # NN/NE 两个"评价坏东西"的类别故意没收，否则"对不起我迟到了"会被判成他在生气
        name, _l, _v = sr.detect_emotion("对不起我迟到了")
        self.assertEqual(name, "难过")
        for text in ("这个方案有点脏乱", "报表做得糟报"):
            with self.subTest(text=text):
                self.assertNotEqual(sr.detect_emotion(text)[0], "生气")

    def test_fast_enough(self) -> None:
        import time

        start = time.perf_counter()
        for _ in range(200):
            sr.detect_emotion("我今天被老师骂了，心情很不好，什么都不想干")
        per = (time.perf_counter() - start) / 200 * 1000
        self.assertLess(per, 6.0, f"一次判定 {per:.1f}ms，太慢了")


class TestHighEqLines(unittest.TestCase):
    """高情商话术库：不是让模型背，是给它一个"劲头"。"""

    def test_every_strategy_has_samples(self) -> None:
        for name in st.STRATEGIES:
            with self.subTest(strategy=name):
                self.assertGreaterEqual(len(st.EQ_LINES.get(name) or ()), 2, f"{name} 没有样板句")

    def test_samples_are_short(self) -> None:
        for name, lines in st.EQ_LINES.items():
            for line in lines:
                with self.subTest(strategy=name, line=line):
                    self.assertLessEqual(len(line), 40, "样板句太长，她照着说就成小作文了")

    def test_avoid_list_exists(self) -> None:
        joined = "".join(st.EQ_AVOID)
        for bad in ("否定", "讲道理", "抢话题", "总结"):
            self.assertIn(bad, joined)

    def test_hint_carries_sample_when_comforting(self) -> None:
        read = sr.read_turn("说真的我有点撑不住了，什么都不想干")
        plan = st.choose(read)
        text = st.hint(plan)
        self.assertIn("别照抄", text)
        self.assertIn("不要提问", text)

    def test_hint_quiet_on_small_talk(self) -> None:
        read = sr.read_turn("今天天气不错")
        plan = st.choose(read)
        self.assertNotIn("别照抄", st.hint(plan), "闲聊不用塞样板句")


if __name__ == "__main__":
    unittest.main(verbosity=2)