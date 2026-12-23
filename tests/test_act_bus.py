"""动作总线 + 认领核对（2026-11-14 阶段四）。

盯的是三件事：
1. 她做过的事只记一处（`data/act_bus.jsonl`），重复上报不重复记；
2. 聊天里那段【最近你自己做过的事】是**投影**出来的，不是另存一份；
3. 她说"我改了/我画了"时，6 小时内总线里没有对得上的动作 → 换成实话。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import act_bus, claims_action  # noqa: E402


class BusCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.bus = act_bus.ActBus(self.dir)

    def tearDown(self) -> None:
        self.tmp.cleanup()


class TestEmit(BusCase):
    def test_emit_writes_one_line(self) -> None:
        event = self.bus.emit("edit_code", object="deepseek_qq/x.py", summary="改了 x.py")
        self.assertTrue(event.get("id", "").startswith("a-"))
        self.assertEqual(event["verb"], "edit_code")
        self.assertEqual(event["result"], "ok")
        lines = (self.dir / "act_bus.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["object"], "deepseek_qq/x.py")

    def test_old_names_map_to_verbs(self) -> None:
        self.assertEqual(self.bus.emit("self_edit", object="a.py")["verb"], "edit_code")
        self.assertEqual(self.bus.emit("drawing", object="南瓜")["verb"], "draw")
        self.assertEqual(self.bus.emit("tests", object="全部")["verb"], "run_tests")

    def test_idem_dedupes(self) -> None:
        self.bus.emit("play", object="2048", idem="p1")
        self.bus.emit("play", object="2048", idem="p1")
        self.assertEqual(len(self.bus.events(days=1)), 1)

    def test_empty_verb_ignored(self) -> None:
        self.assertEqual(self.bus.emit("", object="x"), {})
        self.assertEqual(self.bus.events(days=1), [])

    def test_result_fail_recorded(self) -> None:
        self.bus.emit("edit_code", object="b.py", result="fail", summary="b.py 没改成")
        self.assertEqual(self.bus.events(days=1)[0]["result"], "fail")


class TestProjections(BusCase):
    def test_recent_summary_uses_summary_or_label(self) -> None:
        self.bus.emit("edit_code", object="c.py", summary="把 c.py 的循环改成了推导式")
        self.bus.emit("play", object="贪吃蛇")
        lines = self.bus.recent_summary(4)
        self.assertIn("把 c.py 的循环改成了推导式", lines)
        self.assertTrue(any("玩游戏" in line for line in lines))

    def test_recent_summary_marks_failure(self) -> None:
        self.bus.emit("draw", object="南瓜", result="fail")
        self.assertTrue(any("（没成）" in line for line in self.bus.recent_summary(4)))

    def test_open_items_skips_finished(self) -> None:
        self.bus.emit("edit_code", object="d.py", result="fail", summary="d.py 还没改完")
        self.bus.emit("edit_code", object="d.py", result="ok", summary="d.py 改好了")
        self.assertEqual(self.bus.open_items(5), [])

    def test_open_items_keeps_unfinished(self) -> None:
        self.bus.emit("edit_code", object="e.py", result="fail", summary="e.py 卡住了")
        self.assertIn("e.py 卡住了", self.bus.open_items(5))

    def test_stats_counts(self) -> None:
        self.bus.emit("edit_code", object="f.py")
        self.bus.emit("edit_code", object="g.py", result="fail")
        self.bus.emit("draw", object="月亮")
        stats = self.bus.stats(7)
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["verbs"]["edit_code"]["count"], 2)
        self.assertEqual(stats["verbs"]["edit_code"]["ok"], 1)
        self.assertEqual(stats["verbs"]["edit_code"]["fail"], 1)

    def test_last_of_and_touched(self) -> None:
        self.bus.emit("edit_code", object="deepseek_qq/speech_out.py", summary="改了出口")
        self.assertIsNotNone(self.bus.last_of("edit_code", hours=6))
        self.assertIsNone(self.bus.last_of("draw", hours=6))
        self.assertTrue(self.bus.touched("speech_out.py"))
        self.assertFalse(self.bus.touched("不存在的文件.py"))

    def test_old_events_outside_window(self) -> None:
        old = datetime.now() - timedelta(days=9)
        self.bus.emit("play", object="翻牌", now=old)
        self.assertEqual(self.bus.events(days=7), [])

    def test_prompt_block_has_title_and_leftovers(self) -> None:
        self.bus.emit("edit_code", object="h.py", summary="把 h.py 写好了")
        self.bus.emit("draw", object="小猫", result="fail", summary="小猫画崩了")
        block = act_bus.prompt_block(self.bus, limit=4)
        self.assertIn("【最近你自己做过的事】", block)
        self.assertIn("h.py", block)
        self.assertIn("还没做完的", block)

    def test_prompt_block_empty_when_nothing(self) -> None:
        self.assertEqual(act_bus.prompt_block(self.bus), "")

    def test_rotate_keeps_tail(self) -> None:
        # 2026-11-17：原来直接写满 MAX_LINES=20000 条，一条条 emit 要跑 150 秒
        # （每次 emit 都会过一遍 act_allowance.counts）。这里把上限临时调小，
        # 测的是"超了就砍掉多出来的、留下的正好是尾部"这个逻辑，跟具体数值无关。
        old_limit = act_bus.MAX_LINES
        act_bus.MAX_LINES = 120
        try:
            for i in range(act_bus.MAX_LINES + 40):
                self.bus.emit("play", object=f"g{i}")
            removed = self.bus.rotate()
            self.assertEqual(removed, 40)
            lines = (self.dir / "act_bus.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), act_bus.MAX_LINES)
            self.assertIn("g159", lines[-1])          # 留下的是最新的
            self.assertNotIn("g0\"", lines[0])        # 最老的已经砍掉
        finally:
            act_bus.MAX_LINES = old_limit

    def test_shared_singleton(self) -> None:
        first = act_bus.shared(self.dir)
        second = act_bus.shared(self.dir)
        self.assertIs(first, second)


class TestClaims(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.bus = act_bus.ActBus(Path(self.tmp.name))

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_detects_claims(self) -> None:
        for text in ("我给你画了个南瓜", "我把配置改好了", "我跑过测试了", "我刚学了新东西"):
            self.assertTrue(claims_action.is_claim(text), text)

    def test_questions_are_not_claims(self) -> None:
        for text in ("我改了吗", "要不要我改一下", "如果我改了会怎样", "我记住了", "我在呢"):
            self.assertFalse(claims_action.is_claim(text), text)

    def test_no_bus_passes_through(self) -> None:
        text = "我给你画了个南瓜"
        fixed, info = claims_action.check(text, bus=None)
        self.assertEqual(fixed, text)
        self.assertEqual(info, {})

    def test_claim_without_record_is_replaced(self) -> None:
        fixed, info = claims_action.check("我给你画了个南瓜，你看像不像", bus=self.bus)
        self.assertNotIn("南瓜", fixed)
        self.assertEqual(info["acted"], "claim")

    def test_claim_with_record_passes(self) -> None:
        self.bus.emit("draw", object="南瓜")
        text = "我给你画了个南瓜"
        fixed, info = claims_action.check(text, bus=self.bus)
        self.assertEqual(fixed, text)
        self.assertEqual(info["acted"], "claim_ok")

    def test_stale_record_does_not_count(self) -> None:
        old = datetime.now() - timedelta(hours=30)
        self.bus.emit("draw", object="南瓜", now=old)
        fixed, info = claims_action.check("我给你画了个南瓜", bus=self.bus, hours=6)
        self.assertEqual(info["acted"], "claim")

    def test_edit_claim_needs_edit_verb(self) -> None:
        self.bus.emit("play", object="2048")
        fixed, info = claims_action.check("我把那个循环改成推导式了", bus=self.bus)
        self.assertEqual(info["acted"], "claim")
        self.assertNotIn("推导式", fixed)

    def test_panel_shape(self) -> None:
        self.bus.emit("draw", object="云")
        payload = claims_action.panel(self.bus, days=7)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["verbs"]["draw"]["count"], 1)


class TestWiring(unittest.TestCase):
    """接线断言：改了结构要能立刻发现。"""

    def test_act_result_emits_to_bus(self) -> None:
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_mind.py")
        self.assertIn('bus.emit(', src)
        self.assertIn('source="act_result"', src)

    def test_brain_reply_injects_block(self) -> None:
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
        self.assertIn("self.act_recent_block()", src)
        # 2026-11-14 阶段四·prompt_budget：改成按槽位装配，act 单独一格
        self.assertIn('"act": [act_block]', src)
        self.assertIn("_budget_pieces(", src)

    def test_speech_out_has_claim_step(self) -> None:
        src = (ROOT / "deepseek_qq" / "speech_out.py").read_text(encoding="utf-8")
        self.assertIn('getattr(hooks, "claim", None)', src)
        self.assertIn('_run_quiet("claim"', src)

    def test_config_has_act_bus(self) -> None:
        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            self.assertIn("act_bus", data["bot"], name)
            self.assertTrue(data["bot"]["act_bus"]["to_prompt"], name)

    def test_subsystems_registered(self) -> None:
        from deepseek_qq import subsystems

        src = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        self.assertIn('"act_bus"', src)
        self.assertIn('"claims_action"', src)
        self.assertTrue(subsystems.coverage()["ok"])

    def test_no_model_calls_in_bus(self) -> None:
        for name in ("act_bus.py", "claims_action.py"):
            src = (ROOT / "deepseek_qq" / name).read_text(encoding="utf-8")
            self.assertNotIn("llm.chat(", src, name)
            self.assertNotIn("openai", src, name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
