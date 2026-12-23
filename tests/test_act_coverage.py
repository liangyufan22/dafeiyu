"""动作总线覆盖率（第 7 批验收，2026-11-15）。

计划里的验收线是"act_bus 覆盖率 ≥90%"。以前这个数字无从算起：
只有 brain_mind 一处 emit。现在 `tools/act_coverage.py` 把 12 个动词
逐个点名到实现位置，再用 AST 检查那里有没有记账。

这个测试守两件事：
1. 覆盖率不许跌回 90% 以下（谁新加"她自己做的事"却没记账，这里会红）；
2. 每个动作点都必须指向真实存在的函数（改名/搬家后不许悄悄失效）。
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_tool():
    path = ROOT / "tools" / "act_coverage.py"
    spec = importlib.util.spec_from_file_location("act_coverage_tool", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class TestActCoverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tool = _load_tool()
        cls.data = cls.tool.report()

    def test_every_action_point_exists(self):
        missing = [f"{r['file']}:{r['func']}" for r in self.data["rows"] if r["status"] == "missing"]
        self.assertEqual(missing, [], f"这些动作点指向的函数不存在（改名了？）：{missing}")

    def test_rate_at_least_90(self):
        self.assertGreaterEqual(
            self.data["rate"], 90.0,
            f"动作总线覆盖率掉到 {self.data['rate']}%：{self.data['uncovered_verbs']}",
        )

    def test_all_twelve_verbs_covered(self):
        self.assertEqual(self.data["uncovered_verbs"], [])
        self.assertEqual(self.data["verbs_covered"], self.data["verbs"])

    def test_verbs_are_real_verbs(self):
        from deepseek_qq import act_bus

        unknown = sorted(set(self.tool.ACTION_POINTS) - set(act_bus.VERBS))
        self.assertEqual(unknown, [], f"覆盖率表里出现了不存在的动词：{unknown}")

    def test_new_emits_wired(self):
        """这次补的四处必须真的在源码里（搬家时不许丢）。"""
        cases = {
            "brain_ticks.py": ['"touch_qzone"', '"learn"'],
            "brain_mind.py": ['"send_message"', '"restart"'],
            "brain_handlers.py": ['"search"'],
            "self_dev.py": ['"write_test"', '"run_tests"', "_emit_bus("],
        }
        import _srchelper

        for rel, needles in cases.items():
            src = _srchelper.combine(ROOT / "deepseek_qq" / rel)
            for needle in needles:
                with self.subTest(file=rel, needle=needle):
                    self.assertIn(needle, src)

    def test_self_dev_emit_uses_bus(self):
        src = (ROOT / "deepseek_qq" / "self_dev.py").read_text(encoding="utf-8", errors="replace")
        self.assertIn("from . import act_bus", src)
        self.assertIn("act_bus.shared(Path(self.root) / \"data\")", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
