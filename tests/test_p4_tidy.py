# -*- coding: utf-8 -*-
"""P4 收尾守护：提示词别再说两遍 + 判定过程看得见。

这些断言都钉在"结构"上，不是钉在措辞上——措辞会改，重复和失联不会。
"""
from __future__ import annotations

import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import central_brain, human_brain, language, persona  # noqa: E402


def _read(name: str) -> str:
    # 2026-11-15 第 6 批：handler 搬到 console_panels.py，读 server.py 时一起读
    return __import__("_srchelper").combine(ROOT / "deepseek_qq" / name)


class TestDirectiveSlim(unittest.TestCase):
    """总控只留三行：情绪/意图归 social_read，策略归 eq_strategy。"""

    def test_three_lines(self) -> None:
        hb = human_brain.HumanBrain.__new__(human_brain.HumanBrain)
        hb.data = {
            "mode": "owner",
            "attention": {"focus": "阿明", "mentioned": True, "addressed": "owner"},
            "working_memory": {"topics": ["作业", "麻将"], "goal": "安慰他"},
            "tom": {"emotion": "sad", "intent": "chat"},
            "executive": {"strategy": "先接情绪", "inhibit": ["说教"]},
            "metacognition": {"uncertainty": 0.2, "flags": []},
        }
        text = hb.directive()
        lines = [line for line in text.splitlines() if line.strip()]
        self.assertLessEqual(len(lines), 4, f"总控太长了：\n{text}")
        self.assertNotIn("心理理论", text)
        self.assertNotIn("执行控制", text)
        self.assertIn("元认知", text)
        self.assertLessEqual(len(text), 130, f"总控字符数超标：{len(text)}")

    def test_no_duplicate_executive_control(self) -> None:
        src = _read("central_brain.py")
        self.assertNotIn("该说什么不该说", src)


class TestPromptSingleSource(unittest.TestCase):
    """同一条规则只能出现一处（不同措辞 = prompt_lite 的逐行去重抓不到）。"""

    def test_repeat_rule_once(self) -> None:
        src = _read("persona.py")
        self.assertNotIn("11. 同一句话", src, "第 11 条与 speech.rhythm 重复了")
        rhythm = (persona.load_persona((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json")).get("speech") or {}).get("rhythm") or []
        hits = [line for line in rhythm if "两遍" in line]
        self.assertEqual(len(hits), 1, f"节奏里应只有一条：{rhythm}")

    def test_uncertain_rule_once(self) -> None:
        src = _read("persona.py")
        self.assertNotIn("「不确定，你别当真」", src)

    def test_language_no_run_on(self) -> None:
        # 源码里每个模式都别再说"连着说"（分条规则跟它冲突）
        self.assertNotIn("一句话连着说", _read("language.py"))
        # 真跑一遍：随机分支（口头禅/颜文字/粤语/流行语）多抽几次都得干净
        lang = language.LanguageSystem.__new__(language.LanguageSystem)
        lang.store = type("S", (), {"state": {}})()
        lang._data = lambda: {"talkativeness": 1.0, "emoji_freq": 1.0}  # type: ignore[method-assign]
        random.seed(1)
        for _ in range(12):
            self.assertNotIn("一句话连着说", lang.hint_text())


class TestGuardOrder(unittest.TestCase):
    def test_trace_finish_after_guard(self) -> None:
        # 2026-11-12（P2）：出口那 11 道改写收成 speech_out.run 一个入口，
        # 所以"结账在闸之后"现在等于"结账在 speech_out.run 之后"。
        src = _read("brain_reply.py")
        body = src[src.index("def _send("):src.index("def _send_plain(")]
        finish_at = body.index("turn_trace.finish(")
        run_at = body.index("speech_out.run(")
        self.assertGreater(finish_at, run_at, "trace 结账必须在出口管线之后")
        hooks = _read("speech_out.py")
        self.assertIn("eq_guard.guard(", hooks, "出口闸还在管线里")
        self.assertIn("variety.dup_of", hooks, "去重闸还在管线里")


class TestEqPanel(unittest.TestCase):
    def test_api_registered(self) -> None:
        src = _read("server.py")
        routes = _read("web_routes.py")
        self.assertIn('"/api/eq"', src)
        self.assertIn("def _eq_panel", src)
        # 2026-11-15 第 6 批：分支长链换成一张路由表，登记在 web_routes.ROUTES 里
        self.assertIn('"/api/eq"', routes)

    def test_panel_defaults_to_7_days(self) -> None:
        src = _read("server.py")
        block = src[src.index("def _eq_panel"):src.index("def _talk_material_panel")]
        self.assertIn('_one("days", 7', block)
        self.assertIn("social_read", block)
        self.assertIn("eq_guard", block)

    def test_web_card_and_loader(self) -> None:
        web = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="eqRows"', web)
        self.assertIn("async function loadEqPanel", web)
        self.assertIn('$("eqRefresh").onclick = loadEqPanel', web)
        # TDZ 事故（2026-11-06）：接线不能在函数定义之前
        self.assertLess(web.index("async function loadEqPanel"),
                        web.index('$("eqRefresh").onclick = loadEqPanel'))


if __name__ == "__main__":
    unittest.main(verbosity=2)