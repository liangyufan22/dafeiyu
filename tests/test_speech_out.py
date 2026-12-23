# -*- coding: utf-8 -*-
"""speech_out：出口管线（P2，2026-11-12）。

要守住的三件事：
1. 四类规则各一个入口，顺序固定（identity → fact → format → tone）；
2. 把话删空 / 群里撞复读时，**先请模型换一句**，换不出来才丢（以前直接丢 = 她装死）；
3. 兜底句只在上游真挂时用，而且必须说实话（不许"假装自己说错话"）。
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

from deepseek_qq import speech_out  # noqa: E402


class FakeHooks:
    """一个听话的假 brain：每步把 text 包一层，方便看顺序。"""

    def __init__(self, *, tone_out=None, tone_acts=None, dup_at=None, vary_to=None,
                 fmt_out=None):
        self.seen: list[str] = []
        self.tone_out = tone_out
        self.tone_acts = tone_acts or []
        self.dup_at = dup_at          # 文本命中这个子串时 dup_of 才算撞车
        self.vary_to = vary_to
        self.fmt_out = fmt_out
        self.noted: list[str] = []

    def _mark(self, name, text):
        self.seen.append(name)
        return text

    def privacy(self, text):
        return self._mark("privacy", text.replace("我主人的手机号", "这个不方便说"))

    def loyalty(self, text):
        return self._mark("loyalty", text)

    def capability(self, text):
        return self._mark("capability", text.replace("我陪你打游戏", "我出不了屏幕"))

    def media_fact(self, text):
        return self._mark("media_fact", text.replace("画好了", "还没画成"))

    def fmt(self, text):
        self.seen.append("fmt")
        return self.fmt_out if self.fmt_out is not None else text.replace("**", "")

    def mandarin(self, text):
        return self._mark("mandarin", text)

    def clock(self, text):
        return self._mark("clock", text)

    def tone(self, text):
        self._mark("tone", text)
        if callable(self.tone_out):
            return self.tone_out(text), list(self.tone_acts)
        if self.tone_out is not None:
            return self.tone_out, list(self.tone_acts)
        return text, list(self.tone_acts)

    def rage(self, text):
        return self._mark("rage", text)

    def dup(self, text):
        if self.dup_at and self.dup_at in text:
            return text
        return ""

    def vary(self, text):
        return self.vary_to if self.vary_to is not None else text

    def note(self, text):
        self.noted.append(text)


class TestPipeline(unittest.TestCase):
    def test_four_classes_in_order(self):
        h = FakeHooks()
        out = speech_out.run("**想你** 画好了", h, cfg={"rewrite": False})
        self.assertFalse(out.dropped)
        self.assertEqual(
            [n for n in h.seen if n != "fmt"][0], "privacy")
        order = [n for n in h.seen]
        self.assertLess(order.index("privacy"), order.index("media_fact"))
        self.assertLess(order.index("media_fact"), order.index("fmt"))
        self.assertLess(order.index("fmt"), order.index("tone"))
        self.assertTrue(out.acts, "改过就要记账")

    def test_acts_are_prefixed_with_class(self):
        h = FakeHooks()
        out = speech_out.run("我陪你打游戏", h, cfg={"rewrite": False})
        self.assertTrue(any(a.startswith("identity:") for a in out.acts), out.acts)

    def test_clean_text_passes_untouched(self):
        h = FakeHooks()
        out = speech_out.run("今天有点累", h, cfg={"rewrite": False})
        self.assertEqual(out.text, "今天有点累")
        self.assertEqual(out.acts, [])
        self.assertEqual(h.noted, ["今天有点累"])

    def test_empty_input_is_dropped(self):
        out = speech_out.run("   ", FakeHooks())
        self.assertTrue(out.dropped)
        self.assertEqual(out.reason, "空话")

    def test_classes_metadata(self):
        self.assertEqual(speech_out.CLASSES, ("identity", "fact", "format", "tone"))
        for name in speech_out.CLASSES:
            self.assertIn(name, speech_out.CLASS_LABEL)

    def test_enabled_false_passes_raw_text(self):
        h = FakeHooks()
        out = speech_out.run("**画好了** 我陪你打游戏", h, cfg={"enabled": False})
        self.assertEqual(out.text, "**画好了** 我陪你打游戏")
        self.assertEqual(h.seen, [], "关掉就一步都不跑")
        self.assertEqual(out.acts, [])


class TestRewriteInsteadOfDrop(unittest.TestCase):
    def test_tone_emptying_triggers_rewrite(self):
        # 真实现里换出来的句子是另一句，能过闸；这里用"只把问句删空"模拟
        h = FakeHooks(tone_out=lambda t: "" if "？" in t or "?" in t else t,
                      tone_acts=["删了问句"])
        calls = []

        def rewrite(raw, why):
            calls.append(why)
            return "这句换了个说法"

        out = speech_out.run("你怎么还不睡？", h, rewrite=rewrite)
        self.assertFalse(out.dropped, "不该直接丢，应该换一句")
        self.assertEqual(out.text, "这句换了个说法")
        self.assertTrue(out.rewritten)
        self.assertEqual(len(calls), 1)
        self.assertIn("删空", calls[0])

    def test_rewrite_failure_keeps_dropping(self):
        h = FakeHooks(tone_out="")
        out = speech_out.run("嗯？", h, rewrite=lambda raw, why: "")
        self.assertTrue(out.dropped)
        self.assertIn("换不出来", out.reason)

    def test_no_rewrite_hook_still_drops(self):
        h = FakeHooks(tone_out="")
        out = speech_out.run("嗯？", h)
        self.assertTrue(out.dropped)

    def test_rewrite_disabled_by_cfg(self):
        h = FakeHooks(tone_out="")
        called = []
        out = speech_out.run("嗯？", h, cfg={"rewrite": False},
                             rewrite=lambda raw, why: called.append(1) or "换一句")
        self.assertTrue(out.dropped)
        self.assertEqual(called, [])

    def test_duplicate_in_group_rewrites(self):
        h = FakeHooks(dup_at="刚说过")
        calls = []
        out = speech_out.run("刚说过的话", h, is_group=True,
                             rewrite=lambda raw, why: calls.append(why) or "另一句")
        self.assertFalse(out.dropped)
        self.assertEqual(out.text, "另一句")
        self.assertIn("群", calls[0])

    def test_duplicate_falls_back_to_vary_then_variation(self):
        h = FakeHooks(dup_at="刚说过", vary_to="换了说法的同一句")
        out = speech_out.run("刚说过的话", h, is_group=True,
                             rewrite=lambda raw, why: "刚说过的一句话又撞车")
        self.assertFalse(out.dropped)
        self.assertEqual(out.text, "换了说法的同一句")

    def test_duplicate_without_way_out_is_dropped(self):
        h = FakeHooks(dup_at="刚说过", vary_to=None)
        out = speech_out.run("刚说过的话", h, is_group=True,
                             rewrite=lambda raw, why: "刚说过的话")
        self.assertTrue(out.dropped)
        self.assertIn("复读", out.reason)

    def test_rewritten_text_is_noted(self):
        h = FakeHooks(dup_at="刚说过")
        speech_out.run("刚说过的话", h, is_group=True,
                       rewrite=lambda raw, why: "全新的句子")
        self.assertIn("全新的句子", h.noted)


class TestStageSafety(unittest.TestCase):
    def test_stage_exception_does_not_lose_text(self):
        class Boom(FakeHooks):
            def privacy(self, text):
                raise RuntimeError("炸了")

        out = speech_out.run("还在吧", Boom(), cfg={"rewrite": False})
        self.assertEqual(out.text, "还在吧")

    def test_identity_emptying_drops_with_reason(self):
        h = FakeHooks()
        h.media_fact = lambda text: ""
        out = speech_out.run("画好了，给你看", h, cfg={"rewrite": False})
        self.assertTrue(out.dropped)
        self.assertIn("fact", out.reason)

    def test_long_list_is_not_truncated_by_pipeline(self):
        h = FakeHooks()
        body = "第一行\n第二行\n第三行"
        out = speech_out.run(body, h, cfg={"rewrite": False})
        self.assertIn("第三行", out.text)


class TestStallLines(unittest.TestCase):
    def test_stall_lines_say_the_truth(self):
        joined = "".join(speech_out.HONEST_STALLS)
        for bad in ("鱼鳍打滑", "走神", "重来重来", "脑子卡", "泡水里"):
            self.assertNotIn(bad, joined, "兜底句不许假装是自己说错话")
        self.assertTrue(
            any(k in joined for k in ("连不上", "断网", "网路", "不通")),
            "总得有一句说清是连不上",
        )

    def test_stall_line_avoids_recent(self):
        pool = list(speech_out.HONEST_STALLS)
        for _ in range(8):
            line = speech_out.stall_line(pool)
            self.assertNotIn(line, pool[-2:], "别跟刚才那两句一样")
            pool.append(line)

    def test_panel_shape(self):
        p = speech_out.panel()
        self.assertEqual([c["name"] for c in p["classes"]], list(speech_out.CLASSES))
        self.assertEqual(len(p["stalls"]), len(speech_out.HONEST_STALLS))
        self.assertTrue(p["rewrite_on_drop"])


class TestBrainWiring(unittest.TestCase):
    SRC = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")

    def test_send_uses_pipeline(self):
        self.assertIn("speech_out.run(", self.SRC)
        # 适配层住在 speech_out.py（brain_reply 里多一个 __init__ 会跟 brain.py 撞名）
        self.assertIn("speech_out.BrainHooks(self, event)", self.SRC)
        hooks = (ROOT / "deepseek_qq" / "speech_out.py").read_text(encoding="utf-8")
        self.assertIn("class BrainHooks:", hooks)

    def test_old_flat_chain_is_gone(self):
        self.assertNotIn("text = self._privacy_safe(text, event)\n        text = self._capability_safe", self.SRC)

    def test_stall_lines_come_from_module(self):
        self.assertIn("_STALL_LINES = speech_out.HONEST_STALLS", self.SRC)

    def test_skip_one_liner_when_breaker_open(self):
        self.assertIn("breaker_open", self.SRC)

    def test_pipeline_result_is_traced(self):
        self.assertIn('turn_trace.note("speech_out"', self.SRC)


if __name__ == "__main__":
    unittest.main(verbosity=2)
