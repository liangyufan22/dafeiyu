# -*- coding: utf-8 -*-
"""2026-11-06 说话方式整治：上游错误话术 / 颜文字乱贴 / 肢体动作 / 占位符 / 节奏。

阿明原话（m09645）：「再学习一下大肥鱼的说话方式，现在说话怪怪的」。
参考 whyever77/dafeiyu-astrbot 的 v2.1 人格 + 本机实测（见 docs 与桌面记录）。
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import comfort, llm, voice_guard  # noqa: E402
from _adaptive_fixture import cfg as _adaptive_cfg  # noqa: E402

# 颜文字冷却、动作去重都改成 adaptive 现算了；给测试一份固定假状态。
_adaptive_cfg()
POLLUTED = "模型请求失败，请稍后重试或更换模型"


class TestUpstreamErrorText(unittest.TestCase):
    """中转站把错误当正文返回：绝不入库、绝不发送。"""

    def test_recognises_polluted_phrases(self):
        for text in (
            POLLUTED,
            "模型请求失败，请稍后重试",
            "insufficient_user_quota",
            "Upstream service temporarily unavailable",
            "rate limit exceeded",
            "余额不足，请充值",
            "请求过于频繁，请稍后再试",
        ):
            self.assertTrue(llm.looks_like_error_text(text), text)

    def test_normal_talk_not_flagged(self):
        for text in (
            "这是一张猫的图片",
            "我昨天修了那个 bug，报错是 502，需要更换模型吗？",
            "这模型不行，我要更换模型了哈哈",
            "今晚吃白饭",
            "",
        ):
            self.assertFalse(llm.looks_like_error_text(text), text)

    def test_long_text_not_flagged(self):
        self.assertFalse(llm.looks_like_error_text("模型请求失败" + "啊" * 200))

    def test_guard_drops_it_even_with_kaomoji(self):
        for text in (POLLUTED, POLLUTED + " ( •̀ ω •́ )✧", POLLUTED + " (˶ᵔ ᵕ ᵔ˶)"):
            res = voice_guard.guard(text)
            self.assertTrue(res.dropped, text)
            self.assertEqual(res.text, "")
            self.assertIn("上游错误话术", res.reasons)


class TestPlaceholder(unittest.TestCase):
    def test_placeholder_only_dropped(self):
        for text in ("[表情]", "[图片]", "[语音]", "[表情]\n", "？", "?", "？？"):
            res = voice_guard.guard(text)
            self.assertTrue(res.dropped, text)
            self.assertIn("占位符不是话", res.reasons)

    def test_real_sentence_with_placeholder_kept(self):
        res = voice_guard.guard("[表情] 这张好可爱")
        self.assertFalse(res.dropped)
        self.assertIn("这张好可爱", res.text)


class TestBodyActions(unittest.TestCase):
    """她没有手没有腿：(扶额)(摊手)(捂着肚子)(揉揉眼睛) 都不许原样说出去。"""

    def setUp(self):
        voice_guard._LAST_OPEN_ACTION["at"] = 0.0

    def test_human_limbs_translated(self):
        # 每条都从"没有上一条动作"开始，免得被"动作连发"规则清掉
        cases = {
            "（扶额）行吧": "鳍",
            "（摊手）那就不是鱼的问题": "鳍",
            "（捂着肚子）撑死鱼了": "缩了一下",
            "(揉揉眼睛) 你再说一遍": "眼睛",
        }
        for text, keyword in cases.items():
            voice_guard._LAST_OPEN_ACTION["at"] = 0.0
            res = voice_guard.guard(text)
            self.assertIn(keyword, res.text, f"{text} → {res.text}")
            self.assertIn("肢体动作→屏幕动作", res.reasons)

    def test_no_human_limb_words_left(self):
        for bad in ("扶额", "摊手", "捂着肚子", "揉揉眼睛", "跺脚", "叉腰"):
            voice_guard._LAST_OPEN_ACTION["at"] = 0.0
            res = voice_guard.guard(f"（{bad}）啊这")
            self.assertNotIn(bad, res.text, f"{bad} 还留在句子里：{res.text}")

    def test_kaomoji_not_treated_as_action(self):
        text = "哎，今天又没吃上饭 (｡•́︿•̀｡)"
        res = voice_guard.guard(text)
        self.assertEqual(res.text, text)

    def test_consecutive_open_actions_thinned(self):
        first = voice_guard.guard("（鱼鳍搭在屏幕边上，整条鱼往下滑了滑）行吧")
        self.assertTrue(first.text.startswith("(") or first.text.startswith("（"))
        second = voice_guard.guard("（鱼鳍搭在屏幕边上，整条鱼往下滑了滑）那就这样")
        self.assertIn("动作连发", second.reasons)
        self.assertTrue(second.text.startswith("那就这样"), second.text)

    def test_far_apart_actions_kept(self):
        voice_guard.guard("（鱼鳍搭在屏幕边上，整条鱼往下滑了滑）行吧")
        voice_guard._LAST_OPEN_ACTION["at"] -= 10_000   # 假装过了很久
        again = voice_guard.guard("（鱼鳍搭在屏幕边上，整条鱼往下滑了滑）又来了")
        self.assertNotIn("动作连发", again.reasons)


class _Store:
    def __init__(self):
        self.state: dict = {}


class _Brain:
    """只放 _maybe_kaomoji 需要的东西（不是真 brain，所以要手动补类属性）。"""

    def __init__(self, chance=1.0):
        self.cfg = {"bot.humanize": {"kaomoji_chance": chance}}
        self.persona = {"speech": {"kaomoji": ["(｡•́︿•̀｡)", "(๑•̀ㅂ•́)و✧", "(￣▽￣)"]}}
        self.store = _Store()
        from deepseek_qq.brain_reply import BrainReplyMixin

        self._TECH_WORDS = BrainReplyMixin._TECH_WORDS


class TestKaomojiBudget(unittest.TestCase):
    def _kao(self, brain, text):
        from deepseek_qq.brain_reply import BrainReplyMixin

        return BrainReplyMixin._maybe_kaomoji(brain, text)

    def test_normal_sentence_can_get_one(self):
        brain = _Brain(chance=1.0)
        out = self._kao(brain, "今天好累呀，想躺会儿")
        self.assertNotEqual(out, "今天好累呀，想躺会儿")
        self.assertEqual(len(brain.store.state["kaomoji_log"]), 1)

    def test_technical_or_error_text_untouched(self):
        brain = _Brain(chance=1.0)
        for text in (POLLUTED, "接口 502 了，鱼看了日志", "token 超了 120 万", "这个版本装了没"):
            self.assertEqual(self._kao(brain, text), text, text)

    def test_cooldown_prevents_every_message(self):
        brain = _Brain(chance=1.0)
        first = self._kao(brain, "今天好累呀")
        self.assertNotEqual(first, "今天好累呀")
        second = self._kao(brain, "那我们先这样吧")
        self.assertEqual(second, "那我们先这样吧")   # 十分钟内不再挂

    def test_does_not_repeat_recent_kaomoji(self):
        brain = _Brain(chance=1.0)
        brain.store.state["kaomoji_log"] = [
            {"at": (datetime.now() - timedelta(hours=2)).isoformat(timespec="seconds"), "kao": "(｡•́︿•̀｡)"},
            {"at": (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds"), "kao": "(๑•̀ㅂ•́)و✧"},
        ]
        out = self._kao(brain, "今天好累呀")
        self.assertNotIn("(｡•́︿•̀｡)", out)
        self.assertNotIn("(๑•̀ㅂ•́)و✧", out)

    def test_already_has_kaomoji_or_emoji(self):
        brain = _Brain(chance=1.0)
        for text in ("好累呀 (´･ω･`)", "好累呀🐟", "好累呀😤"):
            self.assertEqual(self._kao(brain, text), text, text)


class TestComfortKaomoji(unittest.TestCase):
    def test_default_chance_lowered(self):
        import inspect

        sig = inspect.signature(comfort.add_kaomoji)
        default = sig.parameters["chance"].default
        self.assertTrue(default is None or default <= 0.5, str(default))

    def test_no_immediate_repeat(self):
        comfort._LAST_KAOMOJI["text"] = ""
        comfort._LAST_KAOMOJI["at"] = 0.0
        base = "别急，慢慢来"
        first = comfort.add_kaomoji(base, {"humor_ok": False}, chance=1.0)
        second = comfort.add_kaomoji(base, {"humor_ok": False}, chance=1.0)
        # 颜文字不一定以括号结尾（(づ｡◕‿‿◕｡)づ 这种），所以比"接在后面的那段"而不是正则
        self.assertNotEqual(first, base)
        self.assertNotEqual(second, base)
        self.assertNotEqual(first[len(base):].strip(), second[len(base):].strip())


class TestPersonaRhythm(unittest.TestCase):
    def test_persona_json_has_rhythm_and_samples(self):
        data = json.loads(((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json")).read_text(encoding="utf-8"))
        speech = data.get("speech") or {}
        self.assertGreaterEqual(len(speech.get("rhythm") or []), 6)
        self.assertGreaterEqual(len(speech.get("samples") or []), 3)

    def test_prompt_renders_them(self):
        from deepseek_qq import persona as P

        data = json.loads(((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json")).read_text(encoding="utf-8"))
        text = P.build_system_prompt(
            data, {"mind": {"goals": []}, "chat_count": 0}, None, datetime(2026, 11, 6, 19, 0)
        )
        # 小标题故意不带【】：带了会被 section_of/merge 当成新大块切走
        self.assertIn("说话的节奏：", text)
        self.assertIn("口吻参考", text)
        self.assertIn("问句要带「？」", text)
        self.assertNotIn("别拿问号收尾", text)
        self.assertLessEqual(len(text), 8200)

    def test_config_chances_lowered(self):
        import _adaptive_fixture

        cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
        bot = cfg.get("bot") or {}
        live = _adaptive_fixture.cfg("config.json")
        self.assertIn(bot["humanize"]["kaomoji_chance"], ("auto", 0.3))
        self.assertLessEqual(float(live.get("bot.humanize.kaomoji_chance")), 0.5)
        self.assertLessEqual(float(live.get("bot.comfort.kaomoji_chance")), 0.85)


if __name__ == "__main__":
    unittest.main(verbosity=2)