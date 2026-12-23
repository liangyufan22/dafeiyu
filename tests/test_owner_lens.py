"""主人切面（owner_lens）与它的接线。

阿明 2026-11-14 拍板：`100020002` 是第二个主人，叫她「姐姐」，权限和主号一样，
但她那份记忆不做隐私打码。以前"阿明/爸爸"散在 people/social/主动消息里，
姐姐进群会被当成主人本人 —— 这个测试就是钉住"按 uid 分人"这件事。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import re
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import owner_lens as ol  # noqa: E402

PRIMARY = 100010001
SECOND = 100020002

BASE = {
    "bot": {
        "owners": [PRIMARY, SECOND],
        "owner_name": "阿明",
        "social": {"call_owner": "爸爸"},
        "owner_profiles": {
            str(SECOND): {"name": "小夏", "call": "姐姐",
                          "relation": "第二个主人，权限和主号一样"},
        },
    }
}


class Cfg(dict):
    """最小可用的 cfg：跟 `deepseek_qq.config.Config.get` 一样支持点号路径。"""

    def get(self, dotted, default=None):
        node = self
        if not isinstance(dotted, str) or "." not in dotted:
            return dict.get(self, dotted, default)
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


def make_cfg(**patch) -> Cfg:
    data = json.loads(json.dumps(BASE))
    data["bot"].update(patch or {})
    return Cfg(data)


class TestProfiles(unittest.TestCase):
    def test_primary_first_is_baba(self):
        prof = ol.profiles(make_cfg())
        self.assertEqual(list(prof), [str(PRIMARY), str(SECOND)])
        self.assertEqual(prof[str(PRIMARY)]["call"], "爸爸")
        self.assertEqual(prof[str(PRIMARY)]["name"], "阿明")
        self.assertTrue(prof[str(PRIMARY)]["primary"])

    def test_second_is_jiejie(self):
        prof = ol.profiles(make_cfg())
        self.assertEqual(prof[str(SECOND)]["call"], "姐姐")
        self.assertEqual(prof[str(SECOND)]["name"], "小夏")
        self.assertFalse(prof[str(SECOND)]["primary"])
        self.assertFalse(prof[str(SECOND)]["protect"])

    def test_default_weight_and_protect(self):
        prof = ol.profiles(make_cfg())
        self.assertEqual(prof[str(PRIMARY)]["weight"], 1.0)
        self.assertEqual(prof[str(SECOND)]["weight"], 0.6)
        self.assertTrue(prof[str(PRIMARY)]["protect"])

    def test_without_overrides_second_gets_default_names(self):
        cfg = make_cfg(owner_profiles={})
        prof = ol.profiles(cfg)
        self.assertEqual(prof[str(SECOND)]["call"], "姐姐")
        self.assertEqual(prof[str(SECOND)]["name"], "第二个主人")

    def test_owners_dedup_and_skip_bad(self):
        cfg = make_cfg(owners=[PRIMARY, 0, -5, SECOND, PRIMARY, "x"])
        self.assertEqual(ol.owners(cfg), [PRIMARY, SECOND])

    def test_no_owners_no_profiles(self):
        self.assertEqual(ol.profiles(make_cfg(owners=[])), {})


class TestLookups(unittest.TestCase):
    def test_call_and_name(self):
        cfg = make_cfg()
        self.assertEqual(ol.call_for(cfg, PRIMARY), "爸爸")
        self.assertEqual(ol.call_for(cfg, SECOND), "姐姐")
        self.assertEqual(ol.name_for(cfg, SECOND), "小夏")

    def test_guest(self):
        cfg = make_cfg()
        self.assertEqual(ol.call_for(cfg, 123456), "")
        self.assertFalse(ol.is_owner(cfg, 123456))
        self.assertEqual(ol.weight_for(cfg, 123456), 0.3)
        self.assertTrue(ol.lens(cfg, 123456)["guest"])

    def test_bad_uid(self):
        cfg = make_cfg()
        self.assertFalse(ol.is_owner(cfg, "abc"))
        self.assertEqual(ol.call_for(cfg, None), "")

    def test_is_owner_by_string(self):
        self.assertTrue(ol.is_owner(make_cfg(), str(SECOND)))

    def test_view_shape(self):
        view = ol.view(make_cfg())
        self.assertEqual(view["call"], "爸爸")
        self.assertEqual(view["owners"], [PRIMARY, SECOND])
        self.assertEqual(view["profiles"][str(SECOND)]["call"], "姐姐")

    def test_panel_shape(self):
        panel = ol.panel(make_cfg())
        self.assertTrue(panel["ok"])
        self.assertEqual(len(panel["people"]), 2)
        calls = {row["uid"]: row["call"] for row in panel["people"]}
        self.assertEqual(calls[PRIMARY], "爸爸")
        self.assertEqual(calls[SECOND], "姐姐")


class TestIdentityCard(unittest.TestCase):
    def test_card_uses_per_uid_call(self):
        from deepseek_qq import social_context as sc  # noqa: F401
        from deepseek_qq import social_graph as sg

        graph = sg.SocialGraph.__new__(sg.SocialGraph)   # 只用 identity_card，不碰库
        view = ol.view(make_cfg())
        card = graph.identity_card(SECOND, lens=view)
        self.assertIn("小夏", card)
        self.assertIn("姐姐", card)
        self.assertNotIn("阿明本人", card)

    def test_card_primary_still_baba(self):
        from deepseek_qq import social_graph as sg

        graph = sg.SocialGraph.__new__(sg.SocialGraph)
        card = graph.identity_card(PRIMARY, lens=ol.view(make_cfg()))
        self.assertIn("爸爸", card)
        self.assertIn("阿明", card)


class TestProactiveTargets(unittest.TestCase):
    """主动消息发给谁：默认只主号；`bot.proactive.to=all` 才两个人各发各的。"""

    def _targets(self, **bot_patch):
        from deepseek_qq.brain_reply import BrainReplyMixin

        cfg = make_cfg(**bot_patch)
        stub = SimpleNamespace(cfg=cfg, owner_qq=PRIMARY)
        return BrainReplyMixin._owner_targets(stub)

    def test_primary_only_by_default(self):
        self.assertEqual(self._targets(proactive={"to": "primary"}), [PRIMARY])

    def test_all(self):
        self.assertEqual(self._targets(proactive={"to": "all"}), [PRIMARY, SECOND])

    def test_legacy_key_still_works(self):
        self.assertEqual(self._targets(proactive={}, proactive_all_owners=True),
                         [PRIMARY, SECOND])

    def test_new_key_wins_over_legacy(self):
        self.assertEqual(self._targets(proactive={"to": "primary"}, proactive_all_owners=True),
                         [PRIMARY])

    def test_second_owner_backs_off_after_unanswered(self):
        """2026-11-22：小夏 连续收到 21 条「姐姐～…蹭蹭」没回，不能再追发。"""
        from deepseek_qq.brain_reply import BrainReplyMixin

        class FakeStore:
            def history(self, uid, limit=30):
                return [{"role": "user", "text": "在忙"}] + [
                    {"role": "assistant", "text": f"姐姐～第{i}条，你最近在忙啥呀，蹭蹭",
                     "proactive": True}
                    for i in range(3)
                ]

        cfg = make_cfg(proactive={"to": "all"})
        stub = SimpleNamespace(cfg=cfg, owner_qq=PRIMARY, store=FakeStore())
        self.assertEqual(BrainReplyMixin._owner_targets(stub), [PRIMARY])

    def test_normal_reply_does_not_count_as_unanswered(self):
        """普通回复不是主动追发：小夏 回一句后，不能因为机器人正常回一句就再次退避。"""
        from deepseek_qq.brain_reply import BrainReplyMixin

        class FakeStore:
            def history(self, uid, limit=30):
                return [
                    {"role": "user", "text": "刚忙完"},
                    {"role": "assistant", "text": "嗯，那你先歇会儿。"},
                ]

        cfg = make_cfg(
            proactive={"to": "all"},
            owner_profiles={
                str(SECOND): {"name": "小夏", "call": "姐姐",
                              "relation": "第二个主人，权限和主号一样",
                              "proactive_max_unanswered": 1},
            },
        )
        stub = SimpleNamespace(cfg=cfg, owner_qq=PRIMARY, store=FakeStore())
        self.assertEqual(BrainReplyMixin._owner_targets(stub), [PRIMARY, SECOND])

    def test_second_owner_resumes_after_her_reply(self):
        from deepseek_qq.brain_reply import BrainReplyMixin

        class FakeStore:
            def history(self, uid, limit=30):
                return [
                    {"role": "assistant", "text": "姐姐～在忙啥呀，蹭蹭"},
                    {"role": "assistant", "text": "姐姐～在忙啥呀，蹭蹭"},
                    {"role": "user", "text": "刚忙完"},
                ]

        cfg = make_cfg(proactive={"to": "all"})
        stub = SimpleNamespace(cfg=cfg, owner_qq=PRIMARY, store=FakeStore())
        self.assertEqual(BrainReplyMixin._owner_targets(stub), [PRIMARY, SECOND])

    def test_second_owner_respects_quiet_until(self):
        from deepseek_qq.brain_reply import BrainReplyMixin

        class FakeStore:
            state = {"owner_proactive_mute": {str(SECOND): "2099-01-01T00:00:00"}}

            def history(self, uid, limit=30):
                return []

        cfg = make_cfg(proactive={"to": "all"})
        stub = SimpleNamespace(cfg=cfg, owner_qq=PRIMARY, store=FakeStore())
        self.assertEqual(BrainReplyMixin._owner_targets(stub), [PRIMARY])

    def test_primary_can_quiet_proactive_too(self):
        from deepseek_qq.brain_reply import BrainReplyMixin

        class FakeStore:
            state = {"owner_proactive_mute": {str(PRIMARY): "2099-01-01T00:00:00"}}

            def history(self, uid, limit=30):
                return []

        cfg = make_cfg(proactive={"to": "primary"})
        stub = SimpleNamespace(cfg=cfg, owner_qq=PRIMARY, store=FakeStore())
        self.assertEqual(BrainReplyMixin._owner_targets(stub), [])


class TestPeopleContext(unittest.TestCase):
    def _people(self):
        from deepseek_qq.people import PeopleMemory

        people = PeopleMemory.__new__(PeopleMemory)
        import threading
        people.lock = threading.Lock()
        people.people = {
            str(SECOND): {"is_owner": True, "groups": {"1": {"name": "测试群"}},
                          "names": ["小夏"], "facts": [], "impression": "", "relation": "",
                          "message_count": 98},
            str(PRIMARY): {"is_owner": True, "groups": {"1": {"name": "测试群"}},
                           "names": ["阿明"], "facts": [], "impression": "", "relation": "",
                           "message_count": 1746},
        }
        return people

    def test_second_owner_not_called_yufan(self):
        text = self._people().context(SECOND, 1, True, owner_name="小夏", owner_call="姐姐",
                                      owner_relation="第二个主人，权限和主号一样",
                                      is_primary=False)
        self.assertIn("小夏", text)
        self.assertIn("姐姐", text)
        self.assertNotIn("阿明本人", text)
        self.assertNotIn("对他用你平时的黏人语气", text)

    def test_primary_keeps_old_tone(self):
        text = self._people().context(PRIMARY, 1, True, owner_name="阿明", owner_call="爸爸",
                                      owner_relation="主人", is_primary=True)
        self.assertIn("爸爸", text)
        self.assertIn("黏人", text)

    def test_legacy_call_without_kwargs(self):
        text = self._people().context(PRIMARY, 1, True)
        self.assertIn("阿明本人", text)


class TestComposeForOwner(unittest.TestCase):
    """两个人各写各的主动消息：称呼、素材、由头都不一样，还得能认出"重复了"。"""

    def _stub(self, replies, *, per_owner=True, history=None):
        from deepseek_qq.brain_reply import BrainReplyMixin

        class FakeLLM:
            def __init__(self):
                self.replies = list(replies)
                self.prompts: list[str] = []

            def chat(self, messages, **kw):
                self.prompts.append("\n".join(str(m.get("content") or "") for m in messages))
                return self.replies.pop(0) if self.replies else "嗯"

        class FakeStore:
            def history(self, uid, limit=18):
                return list(history or [])

        class Hub:
            def owner_scope(self, uid):
                return SimpleNamespace(kind="owner", ident=str(uid))

            def build_context(self, scope, query, *, budget=None):
                return f"（{scope.ident} 自己的记忆）"

        class Stub(BrainReplyMixin):
            def __init__(self):
                self.cfg = make_cfg(proactive={"to": "all", "per_owner": per_owner})
                self.llm = FakeLLM()
                self.store = FakeStore()
                self.memory_hub = Hub()
                self.owner_qq = PRIMARY
                self.sent = []

            def _send_plain(self, uid, text, proactive=False, kind="notice"):
                self.sent.append((uid, text))
                return True

        return Stub()

    def test_second_owner_is_jiejie_not_baba(self):
        stub = self._stub(["姐姐我写完代码啦"])
        out = stub._compose_for_owner(SECOND, "notice", base_text="刚写完便签插件")
        self.assertEqual(out, "姐姐我写完代码啦")
        prompt = stub.llm.prompts[0]
        self.assertIn("姐姐", prompt)
        self.assertIn("别喊爸爸", prompt)
        self.assertIn("刚写完便签插件", prompt)
        self.assertIn(str(SECOND), prompt)

    def test_second_owner_old_template_not_fed_back(self):
        old = "姐姐～鱼有点担心你，手心都冒汗了，也不知道咋说…你最近到底在忙啥呀，蹭蹭"
        stub = self._stub(["姐姐，刚看到窗外的云"], history=[
            {"role": "assistant", "text": old},
        ])
        stub._compose_for_owner(SECOND, "notice", base_text="刚写完便签插件")
        prompt = stub.llm.prompts[0]
        self.assertNotIn("你最近到底在忙啥", prompt)
        self.assertIn("刚写完便签插件", prompt)

    def test_primary_uses_baba_and_his_own_memory(self):
        stub = self._stub(["爸爸我写完啦"])
        stub._compose_for_owner(PRIMARY, "notice")
        prompt = stub.llm.prompts[0]
        self.assertIn("爸爸", prompt)
        self.assertIn(f"（{PRIMARY} 自己的记忆）", prompt)

    def test_avoid_rewrites_when_too_similar(self):
        stub = self._stub(["姐姐我在写代码呀", "姐姐我刚在敲便签"])
        out = stub._compose_for_owner(SECOND, "notice", avoid="姐姐我在写代码呀")
        self.assertEqual(out, "姐姐我刚在敲便签")
        self.assertEqual(len(stub.llm.prompts), 2)
        self.assertIn("太像了", stub.llm.prompts[1])

    def test_different_from_avoid_kept(self):
        stub = self._stub(["姐姐你吃饭了没"])
        out = stub._compose_for_owner(SECOND, "notice", avoid="爸爸我写完代码了")
        self.assertEqual(out, "姐姐你吃饭了没")
        self.assertEqual(len(stub.llm.prompts), 1)

    def test_empty_reply_returns_blank(self):
        stub = self._stub(["   "])
        self.assertEqual(stub._compose_for_owner(SECOND), "")

    def test_send_owner_plain_composes_per_person(self):
        stub = self._stub(["爸爸我回来啦", "姐姐我回来啦"])
        stub._send_owner_plain("我回来啦", "wake")
        self.assertEqual([uid for uid, _ in stub.sent], [PRIMARY, SECOND])
        self.assertNotEqual(stub.sent[0][1], stub.sent[1][1])
        # 给姐姐写稿时要把主号那句当"别重复"的参照
        self.assertIn("爸爸我回来啦", stub.llm.prompts[1])

    def test_per_owner_off_sends_same_text(self):
        stub = self._stub([], per_owner=False)
        stub._send_owner_plain("我回来啦", "wake")
        self.assertEqual([text for _, text in stub.sent], ["我回来啦", "我回来啦"])
        self.assertEqual(stub.llm.prompts, [])

    def test_same_seed_different_framing_not_rewritten(self):
        # 两个人都要提"便签插件敲完了"，但说法不同 —— 不该被判重复
        stub = self._stub(["姐姐～便签插件敲完啦，你最近在忙啥呀"])
        out = stub._compose_for_owner(
            SECOND, "notice", base_text="刚把便签插件敲完",
            avoid="爸爸～便签插件搞定啦，快夸夸我")
        self.assertIn("姐姐", out)
        self.assertEqual(len(stub.llm.prompts), 1)

    def test_gist_helper(self):
        from deepseek_qq.brain_reply import _same_gist

        self.assertTrue(_same_gist("姐姐我在写代码呀", "姐姐我在写代码啊"))
        self.assertFalse(_same_gist("姐姐我在写代码", "爸爸你吃饭了没"))


class TestWiring(unittest.TestCase):
    def test_configs_have_owner_profiles(self):
        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            self.assertIsInstance(data["bot"].get("owner_profiles"), dict, name)
            # primary / all 都合法；只要求"写明了"，别默认成空
            self.assertIn(data["bot"]["proactive"].get("to"), ("primary", "all"), name)

    def test_social_lens_uses_owner_lens(self):
        src = (ROOT / "deepseek_qq" / "brain_memory.py").read_text(encoding="utf-8")
        self.assertIn("_owner_lens.view(self.cfg)", src)

    def test_reply_passes_owner_face(self):
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
        self.assertIn("_owner_lens.lens(self.cfg, event.user_id)", src)
        self.assertIn("**owner_face", src)

    def test_server_route(self):
        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        self.assertIn('"/api/owners"', src)
        self.assertIn("def _owners_panel", src)

    def test_subsystems_registered(self):
        src = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        self.assertIn('"owner_lens"', src)

    def test_module_is_pure(self):
        src = (ROOT / "deepseek_qq" / "owner_lens.py").read_text(encoding="utf-8")
        self.assertFalse(re.search(r"llm\.chat\(|openai|import requests", src))

    def test_no_hardcoded_yufan_in_identity_card(self):
        src = (ROOT / "deepseek_qq" / "social_graph.py").read_text(encoding="utf-8")
        # 默认值还在（群里没配置时兜底），但必须能被 lens 覆盖
        self.assertIn('mine.get("call")', src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
