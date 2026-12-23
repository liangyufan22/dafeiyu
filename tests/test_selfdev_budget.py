# -*- coding: utf-8 -*-
"""B1 守护：她自己的施工预算要收紧，测试别每次都跑全量。

体检发现的两件事：
1. `bot.self_dev.max_steps: 0` 在 `self_coder.py:112` 被理解成 **200 步**
   （注释写"不限制"，实际是 200）——一次施工能干到 70 万 token，
   2026-11-12 一天 self_dev 吃掉全系统 47% 的 token。
2. 每次 `action=test` 都串行跑 `bot.self_dev.tests` 里 **129 个文件**，
   而一次施工只有 1800 秒预算 —— 预算几乎全花在跑测试上。
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.self_coder import SelfCoder
from deepseek_qq.self_dev import SelfDev


class FakeCfg(dict):
    def get(self, key, default=None):
        node = self
        for part in str(key).split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


def dev_with(cfg: dict) -> SelfDev:
    return SelfDev(ROOT, None, FakeCfg(cfg))


class TestStepBudget(unittest.TestCase):
    def test_zero_means_unlimited_project_mode(self):
        # 2026-11-14 阶段三：0 = 不砍步数。一件大事算一个项目，靠"干满存档 + 收尾闸"兜底，
        # 而不是靠砍成 40 步（那会让她把插件拆成十几次施工）。
        cfg = FakeCfg({"bot": {"self_dev": {"max_steps": 0}}})
        coder = SelfCoder(SimpleDev(), None, cfg)
        self.assertEqual(coder.max_steps, 0)
        self.assertEqual(coder.budget_seconds, 0)

    def test_explicit_max_steps_wins(self):
        cfg = FakeCfg({"bot": {"self_dev": {"max_steps": 12}}})
        self.assertEqual(SelfCoder(SimpleDev(), None, cfg).max_steps, 12)

    def test_budget_seconds_thirty_minutes_is_gone(self):
        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            sd = data["bot"]["self_dev"]
            # 开源示例默认：给有限的步数/时间预算，并保留存档与收尾闸
            self.assertGreater(int(sd["budget_seconds"]), 0, name)
            self.assertGreater(int(sd["max_steps"]), 0, name)
            self.assertGreater(sd.get("soft_checkpoint_seconds", 0), 0, name)
            self.assertGreaterEqual(sd.get("done_retries", 0), 1, name)
            self.assertTrue(sd.get("project"), name)


class SimpleDev:
    def allow_code(self):
        return False


class TestPickTests(unittest.TestCase):
    def test_changed_module_picks_its_test(self):
        dev = dev_with({"bot": {"self_dev": {"tests": []}}})
        picked = dev.pick_tests(["deepseek_qq/diary.py"], 12)
        self.assertIn("tests/test_diary.py", picked)

    def test_always_tests_included(self):
        dev = dev_with({"bot": {"self_dev": {"tests": []}}})
        picked = dev.pick_tests(["deepseek_qq/diary.py"], 12)
        for rel in SelfDev.ALWAYS_TESTS:
            self.assertIn(rel, picked)

    def test_nothing_changed_still_returns_gate(self):
        dev = dev_with({"bot": {"self_dev": {"tests": []}}})
        self.assertEqual(list(dev.pick_tests([], 12)), list(SelfDev.ALWAYS_TESTS))

    def test_new_test_file_always_runs(self):
        dev = dev_with({"bot": {"self_dev": {"tests": []}}})
        picked = dev.pick_tests(["tests/test_reflect_backoff.py"], 12)
        self.assertEqual(picked[0], "tests/test_reflect_backoff.py")

    def test_limit_respected(self):
        dev = dev_with({"bot": {"self_dev": {"tests": []}}})
        picked = dev.pick_tests(["deepseek_qq/brain_reply.py"], 4)
        self.assertLessEqual(len(picked), 4)

    def test_no_more_than_twelve_by_default(self):
        dev = dev_with({"bot": {"self_dev": {"tests": []}}})
        self.assertLessEqual(len(dev.pick_tests(["deepseek_qq/brain_reply.py"], 12)), 12)

    def test_quick_tests_off_uses_full_list(self):
        cfg = FakeCfg({"bot": {"self_dev": {"tests": ["tests/test_structure.py"], "quick_tests": False}}})
        dev = SelfDev(ROOT, None, cfg)
        captured = {}
        dev._audit = lambda *a, **k: None
        real_run = __import__("subprocess").run

        def fake_run(cmd, **kwargs):
            captured.setdefault("scripts", []).append(cmd[1])

            class R:
                returncode = 0
                stdout = "ok"
                stderr = ""

            return R()

        import subprocess as sp

        old = sp.run
        sp.run = fake_run
        try:
            dev.run_tests()
        finally:
            sp.run = old
        self.assertEqual(len(captured.get("scripts") or []), 1)

    def test_explicit_scripts_win(self):
        dev = dev_with({"bot": {"self_dev": {"tests": ["tests/test_structure.py"], "quick_tests": True}}})
        seen = []
        dev_to_file = None

        import subprocess as sp

        class R:
            returncode = 0
            stdout = "ok"
            stderr = ""

        old = sp.run
        sp.run = lambda cmd, **kw: (seen.append(Path(cmd[1]).name), R())[1]
        try:
            dev.run_tests(["tests/test_final.py"])
        finally:
            sp.run = old
        self.assertEqual(seen, ["test_final.py"])


class TestWiring(unittest.TestCase):
    def test_coder_passes_changed_to_tests(self):
        src = (ROOT / "deepseek_qq" / "self_coder.py").read_text(encoding="utf-8")
        self.assertIn("run_tests(changed=changed)", src)
        self.assertNotIn("self.max_steps = 200", src)

    def test_dev_has_pick_tests(self):
        self.assertTrue(callable(getattr(SelfDev, "pick_tests", None)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
