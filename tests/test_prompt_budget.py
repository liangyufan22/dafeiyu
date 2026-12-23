"""提示词预算器 + 动作额度（2026-11-14 阶段四）。

盯的是四件事：
1. 每块内容先领额度，超了只截尾巴、截在体面的断点上；
2. 总数超了先丢动作摘要，**system（她的本体）永不让位**；
3. 额度只标注不拦活（超了打 over_quota），面板能看出"她今天有点上头"；
4. 四个模块都不许调模型（纯本地，零 token）。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import act_allowance, act_bus, prompt_budget  # noqa: E402


class TestSettings(unittest.TestCase):
    def test_defaults(self) -> None:
        conf = prompt_budget.settings({})
        self.assertEqual(conf["system"], 6500)
        self.assertEqual(conf["volatile"], 2200)
        self.assertEqual(conf["extra"], 2400)
        self.assertEqual(conf["act"], 600)
        self.assertEqual(conf["total"], 12000)

    def test_override_and_nested(self) -> None:
        conf = prompt_budget.settings({"budget": {"extra": 900, "total": 5000}})
        self.assertEqual(conf["extra"], 900)
        self.assertEqual(conf["total"], 5000)
        self.assertEqual(conf["system"], 6500)

    def test_bad_values_ignored(self) -> None:
        conf = prompt_budget.settings({"volatile": 0, "extra": "abc", "total": -5})
        self.assertEqual(conf["volatile"], 2200)
        self.assertEqual(conf["extra"], 2400)
        self.assertEqual(conf["total"], 12000)


class TestTrim(unittest.TestCase):
    def test_short_untouched(self) -> None:
        self.assertEqual(prompt_budget.trim("你好", 100), "你好")

    def test_cut_at_sentence(self) -> None:
        text = "第一句话讲完了。第二句话讲完了。第三句话讲完了。"
        got = prompt_budget.trim(text, 20)
        self.assertLessEqual(len(got), 21)
        self.assertTrue(got.endswith(prompt_budget.ELLIPSIS))
        self.assertNotIn("第三句", got)

    def test_cut_at_newline(self) -> None:
        text = "第一行内容比较长一点点\n第二行内容也不短\n第三行"
        got = prompt_budget.trim(text, 16)
        self.assertTrue(got.endswith(prompt_budget.ELLIPSIS))
        self.assertNotIn("第二行", got)

    def test_zero_limit_keeps(self) -> None:
        self.assertEqual(prompt_budget.trim("随便", 0), "随便")


class TestAssemble(unittest.TestCase):
    def test_slot_budget_applied(self) -> None:
        got = prompt_budget.assemble({"volatile": ["a" * 3000]}, cfg={"volatile": 2000})
        self.assertLessEqual(got["report"]["volatile"]["kept"], 2000)
        self.assertTrue(got["report"]["volatile"]["trimmed"])
        self.assertEqual(got["over"], 0)

    def test_empty_chunks_ignored(self) -> None:
        got = prompt_budget.assemble({"extra": ["", "   ", "真话"]})
        self.assertEqual(got["lines"], ["真话"])
        self.assertFalse(got["report"]["extra"]["trimmed"])

    def test_str_value_accepted(self) -> None:
        got = prompt_budget.assemble({"act": "画了个南瓜"})
        self.assertEqual(got["lines"], ["画了个南瓜"])

    def test_system_never_shed(self) -> None:
        got = prompt_budget.assemble(
            {
                "system": ["s" * 9000],
                "volatile": ["v" * 2000],
                "extra": ["e" * 3000],
                "act": ["x" * 2000],
            },
            cfg={"total": 6000},
        )
        self.assertEqual(len(got["lines"]), 1)
        self.assertTrue(got["lines"][0].startswith("s"))
        self.assertLessEqual(got["report"]["system"]["kept"], 6500)   # 本体也守 6500 的额度
        self.assertGreater(got["over"], 0)   # 只剩本体也超，认了并记下来

    def test_shed_order(self) -> None:
        got = prompt_budget.assemble(
            {"system": ["s" * 100], "volatile": ["v" * 100], "extra": ["e" * 100], "act": ["x" * 100]},
            cfg={"total": 260},
        )
        self.assertEqual(got["shed"][0], "act")

    def test_report_shape(self) -> None:
        got = prompt_budget.assemble({"extra": ["甲" * 10]})
        for key in ("raw", "kept", "chunks", "trimmed", "budget"):
            self.assertIn(key, got["report"]["extra"])
        for key in ("lines", "report", "total", "limit", "over", "shed"):
            self.assertIn(key, got)

    def test_panel(self) -> None:
        panel = prompt_budget.panel({})
        self.assertTrue(panel["ok"])
        self.assertEqual(panel["slots"]["act"], 600)
        self.assertEqual(panel["shed_order"][0], "act")


class TestAllowance(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.bus = act_bus.ActBus(self.dir)
        self.now = datetime(2026, 11, 14, 4, 0, 0)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _emit(self, n: int, verb: str = "edit_code", *, minutes: int = 0) -> None:
        for i in range(n):
            self.bus.emit(verb, object="x", result="ok", now=self.now - timedelta(minutes=i * minutes))

    def test_defaults(self) -> None:
        conf = act_allowance.settings({})
        self.assertTrue(conf["enabled"])
        self.assertEqual(conf["per_hour"], 8)
        self.assertEqual(conf["per_day"], 60)
        self.assertIn("edit_code", conf["heavy"])

    def test_counts_hour_and_day(self) -> None:
        self._emit(3)                                  # 刚才：3 条
        for _ in range(5):                             # 两小时前：5 条，算今天不算这一小时
            self.bus.emit("edit_code", object="old", result="ok",
                          now=self.now - timedelta(hours=2))
        info = act_allowance.counts(self.bus, now=self.now)
        self.assertEqual(info["hour_total"], 3)
        self.assertEqual(info["day_total"], 8)
        self.assertEqual(info["heavy_day"], 8)

    def test_over_hour(self) -> None:
        self._emit(8)
        info = act_allowance.peek(self.bus, "edit_code", now=self.now)
        self.assertEqual(info["over"], "hour")

    def test_not_over(self) -> None:
        self._emit(2)
        info = act_allowance.peek(self.bus, "search", now=self.now)
        self.assertEqual(info["over"], "")

    def test_disabled(self) -> None:
        self._emit(50)
        info = act_allowance.peek(self.bus, "edit_code", now=self.now, cfg={"enabled": False})
        self.assertEqual(info["over"], "")
        self.assertFalse(info["enabled"])

    def test_status_busy_and_top(self) -> None:
        self._emit(9)
        st = act_allowance.status(self.bus, now=self.now)
        self.assertTrue(st["busy"])
        self.assertEqual(st["top"][0]["verb"], "edit_code")

    def test_emit_marks_over_quota(self) -> None:
        self._emit(8)
        event = self.bus.emit("edit_code", object="y", result="ok", now=self.now)
        self.assertEqual(event.get("over_quota"), "hour")

    def test_emit_without_over_has_no_mark(self) -> None:
        event = self.bus.emit("search", object="y", result="ok", now=self.now)
        self.assertNotIn("over_quota", event)

    def test_no_llm_calls(self) -> None:
        for name in ("prompt_budget.py", "act_allowance.py"):
            src = (ROOT / "deepseek_qq" / name).read_text(encoding="utf-8")
            self.assertNotIn("llm.chat(", src, name)
            self.assertNotIn("openai", src, name)


class TestWiring(unittest.TestCase):
    def test_brain_reply_uses_budget(self) -> None:
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
        self.assertIn("def _budget_pieces", src)
        self.assertIn("prompt_budget.assemble(parts, cfg=conf", src)
        # 总数必须把 system 也算进来，否则 5.7k 的 system 白算（2026-11-14 修）
        self.assertIn("system_chars=len(system_text", src)
        self.assertIn('turn_trace.note("prompt_budget"', src)

    def test_act_bus_marks_quota(self) -> None:
        src = (ROOT / "deepseek_qq" / "act_bus.py").read_text(encoding="utf-8")
        self.assertIn("act_allowance.peek(self, name", src)
        self.assertIn('event["over_quota"]', src)

    def test_configs_have_keys(self) -> None:
        import json
        import _adaptive_fixture

        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            bot = data["bot"]
            self.assertIn("budget", bot["prompt"], name)
            self.assertIn(bot["prompt"]["budget"]["act"], (600, "auto"), name)
            live = _adaptive_fixture.cfg(name)
            self.assertGreater(int(live.get("bot.prompt.budget.act")), 0, name)
            self.assertIn("act_allowance", bot, name)
            self.assertGreater(int(live.get("bot.act_allowance.per_hour")), 0, name)

    def test_registered_in_subsystems(self) -> None:
        from deepseek_qq import subsystems

        cov = subsystems.coverage()
        self.assertTrue(cov["ok"])
        self.assertEqual(cov["unregistered"], [])
        src = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        self.assertIn('"act_allowance"', src)
        self.assertIn('"prompt_budget"', src)

    def test_act_panel_exposes_allowance(self) -> None:
        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        self.assertIn("act_allowance.status(", src)
        self.assertIn('payload["allowance"]', src)

    def test_system_really_trimmed(self) -> None:
        """2026-11-14：system 以前只记账不截，现在真截。"""
        from deepseek_qq.brain_reply import BrainReplyMixin

        class Stub:
            """生产代码里的 cfg 是 Config（支持 "bot.prompt" 点号路径），这里照做。"""

            class _Dotted(dict):
                """Config 支持 "bot.prompt" 这种点号 key，桩也照做。"""

                def get(self, key, default=None):
                    node = dict(self)
                    for part in str(key).split("."):
                        if not isinstance(node, dict) or part not in node:
                            return default
                        node = node[part]
                    return node

            cfg = _Dotted({"bot": {"prompt": {"budget": {"system": 200}}}})

        stub = Stub()
        short = "短" * 50
        out, info = BrainReplyMixin._fit_system(stub, short)  # noqa: SLF001
        self.assertEqual(out, short)
        self.assertEqual(info["trimmed"], 0)

        long_text = ("【身份】我是大肥鱼。" * 60)
        out, info = BrainReplyMixin._fit_system(stub, long_text)  # noqa: SLF001
        self.assertLessEqual(len(out), 200)
        self.assertGreater(info["trimmed"], 0)
        self.assertEqual(info["budget"], 200)

    def test_brain_reply_wires_fit_system(self) -> None:
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
        self.assertIn("system_text, system_fit = self._fit_system(system_text)", src)
        self.assertIn('"system_fit": system_fit', src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
