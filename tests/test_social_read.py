"""读空气层（social_read）的守护测试。

阿明 2026-11-10：她要能先读懂"他这句话要什么"，再决定怎么接。
这份判定的准头比覆盖度重要：判错了会让她更不懂事，所以宁可保守。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import eq_strategy as st  # noqa: E402
from deepseek_qq import social_read as sr  # noqa: E402


class TestEmotion(unittest.TestCase):
    def test_tired(self):
        name, level, val = sr.detect_emotion("累死了，不想动了")
        self.assertEqual(name, "疲惫")
        self.assertGreaterEqual(level, 3)
        self.assertLess(val, 0)

    def test_angry(self):
        name, _level, _val = sr.detect_emotion("今天真的烦死了，凭什么这样")
        self.assertEqual(name, "生气")

    def test_happy(self):
        name, _level, val = sr.detect_emotion("哈哈哈太好了，我搞定了")
        self.assertEqual(name, "开心")
        self.assertGreater(val, 0)

    def test_neutral_plain(self):
        name, level, _val = sr.detect_emotion("在吗")
        self.assertIn(name, ("平静", "孤独", "焦虑"))
        self.assertGreaterEqual(level, 1)

    def test_intensity_scales(self):
        _n1, low, _v1 = sr.detect_emotion("有点累")
        _n2, high, _v2 = sr.detect_emotion("太累了！！要命")
        self.assertGreater(high, low)


class TestNeed(unittest.TestCase):
    def test_listened(self):
        read = sr.read_turn("今天被骂了，心里难受，就是觉得委屈")
        self.assertEqual(read["need"], "被听见")
        self.assertFalse(read["closed"])

    def test_closed(self):
        read = sr.read_turn("算了，不想说了")
        self.assertEqual(read["need"], "要空间")
        self.assertTrue(read["closed"])

    def test_advice(self):
        self.assertEqual(sr.read_turn("这个报错怎么办")["need"], "要办法")

    def test_seek_agree(self):
        self.assertEqual(sr.read_turn("我是不是应该跟他道歉")["need"], "被理解")

    def test_company(self):
        self.assertEqual(sr.read_turn("在吗，陪你聊会")["need"], "被陪")

    def test_question_fact(self):
        self.assertEqual(sr.read_turn("明天几号")["need"], "要答案")

    def test_plain_chat(self):
        self.assertEqual(sr.read_turn("今天风扇有点吵")["need"], "闲聊")


class TestSpeechActAndOccasion(unittest.TestCase):
    def test_acts(self):
        self.assertEqual(sr.detect_speech_act("今天好热"), "陈述")
        self.assertEqual(sr.detect_speech_act("你睡了吗"), "提问")
        self.assertEqual(sr.detect_speech_act("这事怎么办"), "求方法")
        self.assertEqual(sr.detect_speech_act("算了不说了"), "关门")
        self.assertEqual(sr.detect_speech_act("晚安"), "告别")
        self.assertEqual(sr.detect_speech_act("哈哈哈笑死"), "玩笑")
        # 「什么都不想干」「没什么好说的」是陈述，不是提问
        self.assertEqual(sr.detect_speech_act("今天累死了，什么都不想干"), "陈述")
        self.assertEqual(sr.detect_speech_act("没什么好说的"), "关门")
        self.assertEqual(sr.detect_speech_act("你吃什么"), "提问")

    def test_occasion(self):
        self.assertEqual(sr.detect_occasion(is_group=True, addressed=True, hour=12), "group_addressed")
        self.assertEqual(sr.detect_occasion(is_group=True, addressed=False, hour=12), "group_unaddressed")
        self.assertEqual(sr.detect_occasion(is_group=False, addressed=True, hour=2), "night")
        self.assertEqual(sr.detect_occasion(is_group=False, addressed=True, hour=14), "private")

    def test_distance_passthrough(self):
        self.assertEqual(sr.read_turn("你好", relation="stranger")["distance"], "stranger")
        self.assertEqual(sr.read_turn("你好", relation="owner")["distance"], "owner")
        self.assertEqual(sr.read_turn("你好", relation="bogus")["distance"], "group")


class TestKeywordAndHint(unittest.TestCase):
    def test_keywords_drop_filler(self):
        kws = sr.keywords("我今天加班到十点，老板还在群里骂人")
        self.assertTrue(kws)
        self.assertNotIn("今天", kws)
        self.assertNotIn("什么", kws)
        self.assertLessEqual(len(kws), 6)

    def test_hint_positive_wording(self):
        read = sr.read_turn("累死了")
        hint = sr.prompt_hint(read, plan={"allow_question": 0})
        self.assertIn("被听见", hint)
        self.assertIn("不要提问", hint)
        # 提示词里不许出现"不能说……"式否定堆叠（会反而诱导）
        self.assertNotIn("不许报天气", hint)

    def test_as_prompt_block(self):
        read = sr.read_turn("我今天加班到十点，老板还在群里骂人")
        block = sr.as_prompt_block(read, sr.keywords("我今天加班到十点"))
        self.assertTrue(block.startswith("【他这一句】"))


class TestStrategy(unittest.TestCase):
    def test_closed_gives_no_question(self):
        read = sr.read_turn("算了，不想说了")
        plan = st.choose(read)
        self.assertEqual(plan["strategy"], "陪着")
        self.assertEqual(plan["allow_question"], 0)
        self.assertIn("追问", "、".join(plan["bans"]))

    def test_grief_blocks_advice(self):
        read = sr.read_turn("真的好难受，心里空落落的，哭了一晚上")
        plan = st.choose(read)
        self.assertEqual(plan["strategy"], "接情绪")
        self.assertEqual(plan["allow_question"], 0)
        self.assertIn("给建议", plan["bans"])

    def test_asked_for_help_gets_advice(self):
        read = sr.read_turn("这个报错怎么办")
        plan = st.choose(read)
        self.assertEqual(plan["strategy"], "给建议")
        self.assertEqual(plan["allow_question"], 1)

    def test_group_unaddressed_quiet(self):
        read = sr.read_turn("他俩在聊游戏", is_group=True, addressed=False)
        plan = st.choose(read)
        self.assertEqual(plan["max_sentences"], 1)

    def test_stranger_no_question(self):
        read = sr.read_turn("你好呀", relation="stranger", is_group=True, addressed=True)
        plan = st.choose(read)
        self.assertEqual(plan["allow_question"], 0)

    def test_hint_text(self):
        plan = st.choose(sr.read_turn("算了，不想说了"))
        text = st.hint(plan)
        self.assertIn("陪着", text)
        self.assertIn("不要提问", text)

    def test_disabled_cfg(self):
        plan = st.choose(sr.read_turn("累死了"), cfg={"enabled": False})
        self.assertEqual(plan["why"], "没读到判定")

    def test_ohter_keys_survive(self):
        plan = st.choose(None)
        for key in ("strategy", "allow_question", "max_sentences", "bans", "why"):
            self.assertIn(key, plan)


if __name__ == "__main__":
    unittest.main(verbosity=2)