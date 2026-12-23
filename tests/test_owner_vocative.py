"""称呼跟着主人档案走：改 config 一处，提示词全跟着变。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
Q = ROOT / "deepseek_qq"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import diary, mind, owner_lens  # noqa: E402

PRIMARY = 100010001
SECOND = 100020002
CFG = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))


def cfg_with_call(call: str) -> dict:
    data = json.loads(json.dumps(CFG))
    data["bot"]["owner_profiles"]["100010001"]["call"] = call
    return data


def src(name: str) -> str:
    return __import__("_srchelper").combine(Q / name)


class TestLens(unittest.TestCase):
    def test_phrase_uses_profiles(self):
        self.assertEqual(owner_lens.phrase(CFG), "阿明（爸爸）")
        self.assertEqual(owner_lens.phrase(CFG, SECOND), "小夏（姐姐）")

    def test_call_follows_config(self):
        self.assertEqual(owner_lens.call_for(cfg_with_call("老梁"), PRIMARY), "老梁")
        # 姐姐不受影响
        self.assertEqual(owner_lens.call_for(cfg_with_call("老梁"), SECOND), "姐姐")


class TestMind(unittest.TestCase):
    class Stub:
        def __init__(self, cfg):
            self.cfg = cfg

    def test_system_prompt_follows_call(self):
        text = mind.Mind._system_prompt(self.Stub(CFG))  # noqa: SLF001
        self.assertIn("你叫他爸爸", text)
        other = mind.Mind._system_prompt(self.Stub(cfg_with_call("老梁")))  # noqa: SLF001
        self.assertIn("你叫他老梁", other)
        self.assertNotIn("你叫他爸爸", other)

    def test_system_prompt_not_crash_on_bad_cfg(self):
        text = mind.Mind._system_prompt(self.Stub({"bot": {"owners": []}}))  # noqa: SLF001
        self.assertIn("蓝色鲸鱼", text)

    def test_uses_helper_in_chat(self):
        text = src("mind.py")
        self.assertIn("self._system_prompt()", text)
        self.assertNotIn('{"role": "system", "content": SYSTEM}', text)


class TestDiary(unittest.TestCase):
    def test_prompt_carries_owner(self):
        text = diary._build_prompt({"owner": "阿明（爸爸）"})  # noqa: SLF001
        self.assertIn("写你和他（阿明（爸爸））", text)

    def test_prompt_falls_back(self):
        text = diary._build_prompt({})  # noqa: SLF001
        self.assertIn("阿明/爸爸", text)

    def test_materials_fill_owner(self):
        text = src("brain_ticks.py")
        self.assertIn('materials["owner"] = owner_lens.phrase(', text)


class TestBiliVoice(unittest.TestCase):
    def test_share_prompt_uses_ctx(self):
        from deepseek_qq import bili_voice

        text = bili_voice.share_prompt(
            {"call_owner": "老梁", "owner_name": "梁哥"},
            {"title": "测试视频"}, {"summary": "看了个东西"}, 60)
        self.assertIn("一声老梁", text)
        self.assertIn("发给梁哥", text)

    def test_share_prompt_default(self):
        from deepseek_qq import bili_voice

        text = bili_voice.share_prompt(None, {"title": "t"}, {"summary": "s"}, 60)
        self.assertIn("一声爸爸", text)

    def test_ctx_fills_call(self):
        text = src("brain_ticks.py")
        self.assertIn('"call_owner": self._owner_call(),', text)


class TestNoHardcode(unittest.TestCase):
    def test_cost_alert_not_hardcoded(self):
        text = src("brain_ticks.py")
        self.assertNotIn('f"爸爸，今天已经烧了', text)
        self.assertIn("owner_lens.call_for(self.cfg, self.owner_qq)", text)

    def test_diary_template_not_hardcoded(self):
        text = src("diary.py")
        self.assertNotIn("写你和他（阿明/爸爸）", text)
        self.assertIn("{owner}", text)

    def test_bili_prompt_not_hardcoded(self):
        text = src("bili_voice.py")
        self.assertNotIn("（一声爸爸/喂/你看）", text)
        self.assertNotIn("想随手发给阿明", text)

    def test_no_llm_in_lens(self):
        text = src("owner_lens.py")
        self.assertNotIn("llm.chat(", text)
        self.assertNotIn("openai", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
