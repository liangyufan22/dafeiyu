"""出口第二道闸的守护测试（eq_guard）。

阿明 2026-11-10：「她调记忆太过于频繁……而且喜欢用问句，太不像人类的」
拍板处置：**硬删**——超出预算的问句直接删；整句改不好就不发。

这个测试守的边界很窄、但必须一丝不苟：
- 该删的必须删（问句超预算 / 问句开场 / 说教 / 空安慰 / 低相关翻旧账）；
- **不该动的绝不能动**（一句正常话、脏话、颜文字、短问句都要逐字节不变）。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import eq_guard as eg  # noqa: E402


class TestHelpers(unittest.TestCase):
    def test_split_sentences(self):
        self.assertEqual(eg.split_sentences("你好。今天下雨！你带伞了吗？"), ["你好。", "今天下雨！", "你带伞了吗？"])

    def test_is_question_before_strip(self):
        self.assertTrue(eg.is_question("你吃了吗？"))
        self.assertTrue(eg.is_question("你在干嘛呢"))
        self.assertFalse(eg.is_question("今天好热。"))

    def test_question_count(self):
        self.assertEqual(eg.question_count("你吃了吗？今天好热。要不要一起去？"), 2)

    def test_closed_requested(self):
        self.assertTrue(eg.closed_requested("算了，不想说了"))
        self.assertTrue(eg.closed_requested("别问了"))
        self.assertFalse(eg.closed_requested("今天上班好累"))


class TestBudget(unittest.TestCase):
    def test_single_question_survives(self):
        text = "你吃了吗？"
        out, acts = eg.guard(text)
        self.assertEqual(out, text)
        self.assertEqual(acts, [])

    def test_extra_questions_dropped(self):
        text = "今天好热。你吃了吗？要不要一起玩？"
        out, acts = eg.guard(text)
        self.assertEqual(out, "今天好热。你吃了吗？")
        self.assertTrue(any("超预算" in a for a in acts))

    def test_closed_means_zero_questions(self):
        out, acts = eg.guard("那你去睡吧。明天还上班吗？", last_user_text="算了，不想说了")
        self.assertEqual(out, "那你去睡吧。")
        self.assertTrue(any("关门" in a for a in acts))

    def test_closed_single_question_becomes_empty(self):
        out, acts = eg.guard("你到底怎么了？", last_user_text="不想说")
        self.assertEqual(out, "")
        self.assertTrue(any("不发" in a for a in acts))

    def test_group_unaddressed_no_questions(self):
        out, _acts = eg.guard("他们聊得好开心。这是啥梗？", kind="group_unaddressed")
        self.assertEqual(out, "他们聊得好开心。")

    def test_plan_budget_override(self):
        plan = SimpleNamespace(allow_question=0)
        out, _acts = eg.guard("好呀。你去不去？", plan=plan)
        self.assertEqual(out, "好呀。")

    def test_no_question_opener(self):
        # 2026-11-17：默认**不再**删第一句。以前 "你吃了吗？我刚吃了。" 会被砍成
        # "我刚吃了。"，用户看到的就是答非所问/说一半；防追问靠 G3 每轮最多 1 个问句。
        out, acts = eg.guard("你知道吗？我今天在楼下看见猫了。")
        self.assertEqual(out, "你知道吗？我今天在楼下看见猫了。")
        self.assertFalse(any("开场" in a for a in acts))

    def test_question_opener_removable_when_configured(self):
        # 老行为保留成开关：显式写 true 才删
        out, acts = eg.guard(
            "你知道吗？我今天在楼下看见猫了。", cfg={"ban_question_opener": True}
        )
        self.assertEqual(out, "我今天在楼下看见猫了。")
        self.assertTrue(any("开场" in a for a in acts))


class TestAdvice(unittest.TestCase):
    def test_advice_stripped_when_listened(self):
        read = SimpleNamespace(need="被听见")
        out, acts = eg.guard("真的好烦。你应该早点睡，别想那么多。", read=read)
        # 小句级删：只摘掉"你应该早点睡"，同一句里别的半句留着（整句扔会把她的话清空）
        self.assertEqual(out, "真的好烦。别想那么多。")
        self.assertTrue(any("说教" in a for a in acts))

    def test_advice_kept_when_help_requested(self):
        read = SimpleNamespace(need="被帮")
        text = "我看看。你可以试试把缓存清了。"
        out, acts = eg.guard(text, read=read)
        self.assertEqual(out, text)
        self.assertEqual(acts, [])

    def test_empty_comfort_dropped(self):
        read = SimpleNamespace(need="被听见")
        out, acts = eg.guard("我完全理解。今天确实难受。", read=read)
        self.assertEqual(out, "今天确实难受。")
        self.assertTrue(any("空安慰" in a for a in acts))

    def test_all_empty_comfort_becomes_empty(self):
        out, _acts = eg.guard("我完全理解。一切都会好起来的。")
        self.assertEqual(out, "")


class TestMemoryRef(unittest.TestCase):
    def test_low_relevance_ref_dropped(self):
        read = SimpleNamespace(memory_top_score=0.0)
        out, acts = eg.guard("你之前不是说过想学吉他吗。今天吃啥。", read=read)
        self.assertEqual(out, "今天吃啥。")
        self.assertTrue(any("翻旧账" in a for a in acts))

    def test_high_relevance_ref_kept(self):
        read = SimpleNamespace(memory_top_score=0.8)
        text = "你之前说的那家面，我今天路过了。"
        out, acts = eg.guard(text, read=read)
        self.assertEqual(out, text)
        self.assertEqual(acts, [])

    def test_ref_kept_when_no_read(self):
        # 没给 read 时不猜——只在明确低相关时才拦，避免误伤
        text = "你还记得那家面吗？"
        out, _acts = eg.guard(text)
        self.assertEqual(out, text)


class TestNoHarm(unittest.TestCase):
    """最要紧的一组：正常的话一个字节都不许动。"""

    NORMAL = [
        "嗯，我在。",
        "今天风好大，我缩在屏幕角落里。",
        "你先去忙，我在这儿等着。",
        "哼，才、才不是特意等你的。",
        "呜……好吧，我承认有点想你。",
        "滚蛋，别在这儿说这种话。",
        "你他妈能不能别气我。",
        "这破网又断了，气死我了。",
        "刚刷到个视频，猫在空调房里睡成一团，笑死我了。",
        "白米饭真香。",
        "我把那本《龙族》又翻了一遍。",
        "嗯哼 (๑•̀ㅂ•́)و✧",
        "我记下了，明天提醒你。",
    ]

    def test_normal_lines_untouched(self):
        for line in self.NORMAL:
            out, acts = eg.guard(line)
            self.assertEqual(out, line, f"被改了：{line!r} → {out!r}")
            self.assertEqual(acts, [], f"不该有动作：{line!r} → {acts}")

    def test_kaomoji_survives_with_question_strip(self):
        out, _ = eg.guard("今天好热。你吃了吗？", )
        self.assertEqual(out, "今天好热。你吃了吗？")

    def test_disabled_switch(self):
        text = "今天好热。你吃了吗？要不要一起玩？"
        out, acts = eg.guard(text, cfg={"enabled": False})
        self.assertEqual(out, text)
        self.assertEqual(acts, [])

    def test_empty_input(self):
        self.assertEqual(eg.guard("")[0], "")
        self.assertEqual(eg.guard("   ")[0], "   ")

    def test_summary_shape(self):
        self.assertEqual(eg.summary()["module"], "eq_guard")


class TestReadShapes(unittest.TestCase):
    """判定层还没上线时上层只能给 dict —— 两种形状都得认（真机踩过：dict 读不到 need）。"""

    def test_dict_read_works(self):
        out, acts = eg.guard("真的好烦。你应该早点睡。", read={"need": "被听见"})
        self.assertEqual(out, "真的好烦。")
        self.assertTrue(any("说教" in a for a in acts))

    def test_dict_closed_zero_questions(self):
        out, acts = eg.guard("行吧。你今晚干嘛呢？", read={"closed": True})
        self.assertEqual(out, "行吧。")
        self.assertTrue(any("关门" in a for a in acts))

    def test_dict_memory_score(self):
        out, acts = eg.guard("你之前不是说要去跑步吗。", read={"memory_top_score": 0.05})
        self.assertEqual(out, "")
        self.assertTrue(any("旧账" in a for a in acts))

    def test_clause_level_keeps_good_half(self):
        out, acts = eg.guard("别难过了，你应该早点睡，下次早点休息。", read={"need": "被听见"})
        self.assertEqual(out, "别难过了，下次早点休息。")
        self.assertTrue(any("说教" in a for a in acts))

    def test_no_drop_returns_bytes_identical(self):
        text = "嗯哼 (๑•̀ㅂ•́)و✧"
        out, acts = eg.guard(text, read={"need": "被听见"})
        self.assertEqual(out, text)
        self.assertEqual(acts, [])

    def test_trailing_comma_cleaned(self):
        out, _acts = eg.guard("你应该早点睡，你需要规律作息，你要多喝水。", read={"need": "被听见"})
        self.assertEqual(out, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
