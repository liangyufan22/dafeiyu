
import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import prompt_registry as pr  # noqa: E402


class TestTable(unittest.TestCase):
    def test_blocks_registered(self):
        self.assertGreaterEqual(len(pr.BLOCKS), 18)
        for key, blk in pr.BLOCKS.items():
            self.assertEqual(key, blk.key)
            self.assertTrue(blk.title and "【" not in blk.title)
            self.assertGreater(blk.budget, 0)
            self.assertIn(blk.audience, ("all", "private", "group"))

    def test_settings_override(self):
        got = pr.settings({"blocks": {"act": {"budget": 42, "audience": "group"}}})
        self.assertEqual(got["act"]["budget"], 42)
        self.assertEqual(got["act"]["audience"], "group")
        # 非法值不回退成 0/None
        bad = pr.settings({"blocks": {"act": {"budget": -5, "audience": 3}}})
        self.assertEqual(bad["act"]["budget"], pr.BLOCKS["act"].budget)

    def test_block_lookup(self):
        self.assertIsNotNone(pr.block_of_title("最近你自己做过的事"))
        self.assertIsNone(pr.block_of_title("根本不存在的块"))


class TestRender(unittest.TestCase):
    def test_render_by_key_and_title(self):
        lines, info = pr.render({
            "act": "【最近你自己做过的事】今天改了便签插件",
            "群里的近况": "阿夏刚说话了",
        }, audience="group")
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("【最近你自己做过的事】"))
        self.assertTrue(lines[1].startswith("【群里的近况】"))
        self.assertEqual(info["blocks"]["act"]["raw"], len("【最近你自己做过的事】今天改了便签插件"))

    def test_budget_trims(self):
        lines, info = pr.render({"act": "【最近你自己做过的事】" + "改" * 2000})
        self.assertLessEqual(info["blocks"]["act"]["kept"], pr.BLOCKS["act"].budget)
        self.assertTrue(info["blocks"]["act"]["trimmed"])

    def test_unknown_block_skipped_or_raises(self):
        lines, info = pr.render({"野块": "【野块】x"})
        self.assertEqual(lines, [])
        self.assertEqual(info["skipped"], ["野块"])
        with self.assertRaises(KeyError):
            pr.render({"野块": "x"}, strict=True)
        with self.assertRaises(KeyError):
            pr.render({"野块": "x"}, cfg={"registry_strict": True})

    def test_audience_filter(self):
        lines, info = pr.render({"social_group": "【群里的近况】群里在聊金铲铲"}, audience="private")
        self.assertEqual(lines, [])
        lines2, _ = pr.render({"social_group": "【群里的近况】群里在聊金铲铲"}, audience="group")
        self.assertEqual(len(lines2), 1)

    def test_empty_text_ignored(self):
        lines, info = pr.render({"act": "   "})
        self.assertEqual(lines, [])
        self.assertEqual(info["blocks"], {})


class TestAudit(unittest.TestCase):
    def test_clean_prompt(self):
        got = pr.audit("【最近你自己做过的事】x\n【群里的近况】y")
        self.assertTrue(got["ok"])
        self.assertEqual(got["unknown_count"], 0)

    def test_unknown_titles_reported(self):
        got = pr.audit("【胡说八道】x\n【此刻】y")
        self.assertFalse(got["ok"])
        self.assertIn("胡说八道", got["unknown"])
        self.assertNotIn("此刻", got["unknown"])

    def test_panel_shape(self):
        got = pr.panel({})
        for key in ("ok", "blocks", "volatile", "table", "total_budget", "last"):
            self.assertIn(key, got)
        self.assertTrue(got["ok"])


class TestWiring(unittest.TestCase):
    def test_brain_reply_uses_registry(self):
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
        self.assertIn("def _registry_fit(self", src)
        self.assertIn("self._registry_fit(got.get(\"lines\")", src)
        self.assertIn('"registry": stats', src)

    def test_server_route_registered(self):
        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        routes = (ROOT / "deepseek_qq" / "web_routes.py").read_text(encoding="utf-8")
        self.assertIn('"/api/prompt-blocks"', src)
        # 2026-11-15 第 6 批：分支长链换成路由表，所以这里是"元组里一次 + 表里一次"
        self.assertEqual(src.count('"/api/prompt-blocks"'), 1)
        self.assertIn('"/api/prompt-blocks"', routes)

    def test_subsystems_registered(self):
        from deepseek_qq import subsystems as S

        src = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        self.assertIn('"prompt_registry"', src)
        cov = S.coverage()
        self.assertTrue(cov["ok"])
        self.assertEqual(cov["unregistered"], [])

    def test_configs_have_registry_flag(self):
        import json

        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            cfg = json.loads((ROOT / name).read_text(encoding="utf-8"))
            self.assertIn("registry", cfg["bot"]["prompt"])

    def test_module_never_calls_model(self):
        src = (ROOT / "deepseek_qq" / "prompt_registry.py").read_text(encoding="utf-8")
        for bad in ("llm.chat(", "openai", "requests.post"):
            self.assertNotIn(bad, src)

    def test_persona_blocks_registered(self):
        """人设正文那 9 块必须登记（2026-11-15 之前它们全是"野块"，面板看不见）。"""
        for title in ("开场", "身份", "你的世界", "性格", "说话", "关系",
                      "底线", "小毛病", "聊天原则"):
            blk = pr.block_of_title(title)
            self.assertIsNotNone(blk, f"【{title}】没登记")
            self.assertFalse(blk.volatile, f"【{title}】是常驻人设，不该标 volatile")

    def test_registry_fit_accepts_titles_with_space(self):
        """`_registry_fit` 的标题正则不许把 【你写过的日记】 这种带空格的漏掉。"""
        from deepseek_qq import brain_reply  # noqa: F401 —— 先载入，免得 reply 包循环导入
        from deepseek_qq.reply.context import ReplyContext

        class _Stub(ReplyContext):
            def __init__(self):
                self.cfg = {"bot": {"prompt": {}}}

        stub = _Stub()
        out, stats = ReplyContext._registry_fit(
            stub, ["【你写过的日记】今天吃了三碗白米饭", "【根本没这块】野内容"]
        )
        self.assertEqual(len(out), 2, "内容不许被吞")
        self.assertIn("diary", stats["used"])
        self.assertEqual(stats["unknown"], ["根本没这块"])

    def test_panel_sees_last_round(self):
        """面板要看得见"最近一轮"——brain 对象和面板不是同一个，所以走模块级记账。"""
        pr.note_last({"ok": True, "blocks": 3, "unknown": ["野块A"], "used": {"act": 10}})
        got = pr.panel({})
        self.assertEqual(got["last"]["blocks"], 3)
        self.assertEqual(got["last"]["unknown"], ["野块A"])
        # 显式传入时以传入的为准
        self.assertEqual(pr.panel({}, last={"blocks": 1})["last"]["blocks"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
