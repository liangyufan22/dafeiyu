"""阶段二：隐私三档真的生效了吗。

四件事必须成立：
1. 主人身份是公开的——群里她说"我主人阿明"不会被拦（以前词表里有"阿明"，教了也用不出来）。
2. 手机号/邮箱/真实全名这类硬规则照旧拦。
3. 标成 secret 的事，换个说法讲出来也要被拦（词表拦不到的那种）。
4. 只标 owner 的事，群里模糊化，私聊原样。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import privacy_lens as pl  # noqa: E402
from deepseek_qq import social_context as sc  # noqa: E402
from deepseek_qq import social_graph as sg  # noqa: E402

OWNER = 100010001
SISTER = 100020002
MATE = 900100016


def build_graph(tmp: Path) -> sg.SocialGraph:
    graph = sg.SocialGraph(tmp / "data")
    graph.upsert_ent(f"p:{OWNER}", "person", "阿明", now=datetime.now())
    graph.upsert_ent(f"p:{MATE}", "person", "冬凛雪", now=datetime.now())
    graph.upsert_ent("g:100", "group", "测试群", now=datetime.now())
    graph.add_fact(OWNER, "他妈妈上个月在医院住了两周，做了个小手术", privacy="secret",
                   kind="fact", source_kind="private", importance=0.9, src="chat")
    graph.add_fact(OWNER, "他最近在准备昇腾算子大赛，天天熬夜", privacy="owner",
                   kind="fact", source_kind="private", importance=0.7, src="chat")
    graph.add_fact(OWNER, "他叫阿明，是我主人，我喊他爸爸", privacy="public",
                   kind="identity", source_kind="owner", importance=1.0, src="policy")
    return graph


class TestHardRules(unittest.TestCase):
    def test_phone_blocked_in_group(self):
        out, info = pl.filter_text("他手机号 13812345678", audience="group")
        self.assertEqual(out, pl.REFUSE_LINE)
        self.assertEqual(info["acted"], "hard")

    def test_email_blocked(self):
        out, _ = pl.filter_text("发我邮箱 a.b@qq.com", audience="group")
        self.assertEqual(out, pl.REFUSE_LINE)

    def test_full_name_blocked_but_short_name_ok(self):
        out, _ = pl.filter_text("李明今天没睡好", audience="group")
        self.assertEqual(out, pl.REFUSE_LINE)
        out2, info2 = pl.filter_text("阿明今天没睡好", audience="group")
        self.assertEqual(out2, "阿明今天没睡好")       # 身份公开，名字放行
        self.assertFalse(info2)

    def test_owner_private_chat_not_blocked(self):
        out, _ = pl.filter_text("他手机号 13812345678", audience="owner")
        self.assertIn("13812345678", out)


class TestFactLevel(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.graph = build_graph(Path(self.tmp.name))

    def tearDown(self):
        self.graph.close()
        self.tmp.cleanup()

    def test_secret_fact_reworded_is_caught(self):
        """换一种说法也拦得住——这是词表做不到的部分。"""
        sentence = "他妈妈上个月在医院住了两周，还做了个小手术"
        out, info = pl.filter_text(sentence, audience="group", graph=self.graph)
        self.assertEqual(out, pl.REFUSE_LINE)
        self.assertEqual(info["acted"], "secret")

    def test_owner_fact_deflected_in_group(self):
        """2026-11-14 C-1：默认从 soften 改成 deflect——"他最近有点事"本身就在提示"这儿有事"。"""
        out, info = pl.filter_text("他最近在准备昇腾算子大赛，天天熬夜", audience="group", graph=self.graph)
        self.assertEqual(out, pl.DEFLECT_LINE)
        self.assertEqual(info["acted"], "owner")

    def test_owner_fact_soften_still_available(self):
        """想退回旧口径就配 owner_action="soften"。"""
        out, _ = pl.filter_text("他最近在准备昇腾算子大赛，天天熬夜", audience="group",
                                graph=self.graph, cfg={"owner_action": "soften"})
        self.assertEqual(out, pl.SOFTEN_LINE)

    def test_owner_fact_full_in_private(self):
        text = "他最近在准备昇腾算子大赛，天天熬夜"
        out, info = pl.filter_text(text, audience="owner", graph=self.graph)
        self.assertEqual(out, text)
        self.assertFalse(info)

    def test_public_fact_untouched(self):
        text = "他叫阿明，是我主人，我喊他爸爸"
        out, info = pl.filter_text(text, audience="group", graph=self.graph)
        self.assertEqual(out, text)

    def test_unrelated_sentence_untouched(self):
        text = "今天群里好安静啊"
        out, info = pl.filter_text(text, audience="group", graph=self.graph)
        self.assertEqual(out, text)
        self.assertFalse(info)

    def test_disabled_returns_original(self):
        text = "他妈妈上个月在医院住了两周，还做了个小手术"
        out, _ = pl.filter_text(text, audience="group", graph=self.graph,
                                cfg={"enabled": False})
        self.assertEqual(out, text)

    def test_panel_counts(self):
        panel = pl.panel(self.graph)
        self.assertEqual(panel["counts"].get("secret"), 1)
        self.assertEqual(panel["counts"].get("owner"), 1)
        self.assertGreaterEqual(panel["counts"].get("public"), 1)
        self.assertTrue(panel["recent"])


class TestGroupOwnerCard(unittest.TestCase):
    """他不在说话时，群里也得知道"她有个主人、叫什么叫什么"。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.graph = build_graph(Path(self.tmp.name))
        self.lens = {"name": "阿明", "call": "爸爸", "owners": [OWNER, SISTER]}

    def tearDown(self):
        self.graph.close()
        self.tmp.cleanup()

    def test_owner_public_line_present_for_stranger(self):
        out = sc.build(self.graph, datetime.now(), query="你们主人是谁",
                       speaker_uid=MATE, group_id=100, audience="group", lens=self.lens)
        self.assertIn("【群里的主人】", out["text"])
        self.assertIn("爸爸", out["text"])

    def test_owner_card_present_when_owner_speaks(self):
        out = sc.build(self.graph, datetime.now(), query="在吗",
                       speaker_uid=OWNER, group_id=100, audience="group", lens=self.lens)
        self.assertIn("【这个人是谁】", out["text"])

    def test_owner_private_facts_not_in_group_block(self):
        out = sc.build(self.graph, datetime.now(), query="他妈妈怎么样",
                       speaker_uid=MATE, group_id=100, audience="group", lens=self.lens)
        self.assertNotIn("医院", out["text"])
        self.assertNotIn("昇腾算子大赛", out["text"])


class TestWiring(unittest.TestCase):
    def test_safety_terms_no_longer_contain_owner_name(self):
        src = (ROOT / "deepseek_qq" / "brain_safety.py").read_text(encoding="utf-8")
        self.assertNotIn('"阿明", "MX"', src)
        self.assertIn("身份是公开的", src)
        self.assertIn("privacy_lens", src)

    def test_privacy_command_exists(self):
        import _srchelper
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_commands.py")
        self.assertIn('("隐私", "保密", "privacy")', src)
        self.assertIn("def _cmd_privacy", src)

    def test_mark_private_tool_exists(self):
        src = (ROOT / "tools" / "mark_private.py").read_text(encoding="utf-8")
        self.assertIn("--dry-run", src)
        self.assertIn("choices=[\"public\", \"owner\", \"secret\"]", src)

    def test_configs_have_fact_level_keys(self):
        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            conf = json.loads((ROOT / name).read_text(encoding="utf-8"))
            priv = conf["bot"]["privacy"]
            for key in ("enabled", "secret_action", "owner_action", "match_ratio", "min_grams"):
                self.assertIn(key, priv, f"{name} 缺 {key}")
            self.assertNotIn("阿明", priv.get("terms") or [])   # 身份公开
            self.assertIn("李明", priv.get("terms") or [])

    def test_module_registered(self):
        from deepseek_qq import subsystems

        cov = subsystems.coverage()
        self.assertEqual(cov["unregistered"], [])
        self.assertTrue(cov["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
