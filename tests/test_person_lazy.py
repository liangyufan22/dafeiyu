"""C-2：规则名片 + 随用随学（2026-11-14）。

阿明的原话：「91% 的人一个字都没有」+「lazy 提炼是什么」。
这一组测试钉住四件事：
1. 名片是她自己的口吻，只写真发生过的事，一个评价词都不许有；
2. 信息不够就给最短的那句（或者空），绝不编；
3. 随用随学有额度、有缓存、失败能退回名片；
4. 接线在（私聊/群里点名才学、`/他是谁` 能查、配置与登记齐）。
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import people_card, person_lazy  # noqa: E402

NOW = datetime(2026, 11, 14, 18, 30)


def profile(**kw):
    base = {
        "qq": 12345,
        "names": ["阿夏"],
        "groups": {"1": {"name": "水友群", "count": 50, "last_seen": "2026-11-14T16:00:00"}},
        "facts": [],
        "impression": "",
        "relation": "",
        "message_count": 87,
        "since_learn": 3,
        "last_seen": "2026-11-14T16:00:00",
        "is_owner": False,
    }
    base.update(kw)
    return base


class TestRuleCard(unittest.TestCase):
    def test_card_says_her_own_words(self):
        text = people_card.card(profile(), logs=[], now=NOW, group_names={"1": "水友群"})
        self.assertIn("这人我见过", text)
        self.assertIn("阿夏", text)
        self.assertIn("水友群", text)
        self.assertIn("今天下午", text)
        # 不说"该用户/发言 87 条"这种统计腔
        self.assertNotIn("该用户", text)
        self.assertNotIn("条消息", text)

    def test_no_group_name_never_uses_nickname_as_group(self):
        """profile.groups[*].name 是群名片（常常是昵称）——不能拿它当群名说
        "在『轻松望野』说过话"这种怪句子。真群名拿不到就只说"在群里"。"""
        text = people_card.card(profile(), logs=[], now=NOW)
        self.assertIn("在群里说过话", text)
        self.assertNotIn("在「水友群」说过话", text)

    def test_card_drops_evaluative_quote(self):
        text = people_card.card(profile(), logs=[{"ts": "2026-11-14T16:00:00", "text": "他看起来很热心"}], now=NOW)
        self.assertNotIn("热心", text)
        self.assertIn("得真跟她/他聊过才知道", text)

    def test_card_keeps_real_quote(self):
        text = people_card.card(
            profile(), logs=[{"ts": "2026-11-14T16:00:00", "text": "今天好热啊[em]e100[/em]"}], now=NOW
        )
        self.assertIn("今天好热啊", text)
        self.assertNotIn("[em]", text)

    def test_no_count_no_card(self):
        self.assertEqual(people_card.card({"message_count": 0}), "")

    def test_relative_time_buckets(self):
        self.assertEqual(people_card._rel_time("2026-11-14T18:25:00", NOW), "刚才")
        self.assertEqual(people_card._rel_time("2026-11-13T20:00:00", NOW), "昨天")
        self.assertEqual(people_card._rel_time("2026-11-12T20:00:00", NOW), "前天")
        self.assertEqual(people_card._rel_time("2026-11-09T20:00:00", NOW), "5天前")
        self.assertEqual(people_card._rel_time("", NOW), "")

    def test_impression_present_no_hedge(self):
        text = people_card.card(profile(impression="爱开玩笑"), logs=[], now=NOW)
        self.assertNotIn("得真跟她/他聊过才知道", text)

    def test_from_files_missing_dir_is_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(people_card.from_files(Path(tmp), 999), "")


class FakePeople:
    """最小 PeopleMemory 替身：只要 get/_logs/_save/people/lock。"""

    def __init__(self, data_dir: Path, prof=None, logs=None):
        import threading

        self.dir = Path(data_dir)
        self.data_dir = Path(data_dir)
        self.people = {"12345": prof if prof is not None else profile()}
        self.lock = threading.Lock()
        self._logs_data = logs if logs is not None else []
        self.saved = 0

    def get(self, qq):
        return self.people.get(str(qq))

    def _logs(self, qq, limit=30):
        return list(self._logs_data)[-limit:]

    def _save(self):
        self.saved += 1


class FakeLLM:
    def __init__(self, reply=None, boom=None):
        self.calls = 0
        self.reply = reply if reply is not None else json.dumps(
            {
                "facts": ["想换工作去做运营", "喜欢玩金铲铲"],
                "impression": "说话直",
                "relation": "有点熟",
            },
            ensure_ascii=False,
        )
        self.boom = boom

    def chat(self, messages, **kw):
        self.calls += 1
        if self.boom:
            raise self.boom
        return self.reply


def logs(n=10):
    return [{"ts": f"2026-11-14T1{i % 10}:00:00", "name": "阿夏", "text": f"第{i}句话"} for i in range(n)]


class TestLazy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="fish-lazy-", dir=str(ROOT / "data" / "tmp"))
        self.data = Path(self.tmp)
        self.people = FakePeople(self.data, logs=logs(12))

    def test_learns_once_and_caches(self):
        llm = FakeLLM()
        got = person_lazy.ensure(12345, self.people, llm=llm, now=NOW, data_dir=self.data)
        self.assertTrue(got["learned"])
        self.assertIn("想换工作去做运营", got["text"])
        self.assertEqual(llm.calls, 1)
        again = person_lazy.ensure(12345, self.people, llm=llm, now=NOW + timedelta(hours=1), data_dir=self.data)
        self.assertTrue(again["cached"])
        self.assertEqual(llm.calls, 1)
        self.assertIn("想换工作去做运营", again["text"])

    def test_cache_expires(self):
        llm = FakeLLM()
        person_lazy.ensure(12345, self.people, llm=llm, now=NOW, data_dir=self.data)
        person_lazy.ensure(
            12345, self.people, llm=llm, now=NOW + timedelta(hours=30), data_dir=self.data
        )
        self.assertEqual(llm.calls, 2)

    def test_budget_blocks(self):
        llm = FakeLLM()
        cfg = {"bot": {"people": {"lazy": {"per_day": 1}}}}
        person_lazy.ensure(12345, self.people, llm=llm, cfg=cfg, now=NOW, data_dir=self.data)
        # 造一个新的人，缓存不命中但额度已用完
        self.people.people["67890"] = profile(qq=67890, names=["阿黄"], impression="")
        got = person_lazy.ensure(67890, self.people, llm=llm, cfg=cfg, now=NOW, data_dir=self.data)
        self.assertEqual(got["reason"], "over_budget")
        self.assertEqual(llm.calls, 1)
        self.assertTrue(got["text"])  # 名片兜底，不是空

    def test_few_logs_falls_back_to_card(self):
        self.people._logs_data = logs(2)
        llm = FakeLLM()
        got = person_lazy.ensure(12345, self.people, llm=llm, now=NOW, data_dir=self.data)
        self.assertEqual(got["reason"], "few_logs")
        self.assertEqual(llm.calls, 0)
        self.assertIn("这人我见过", got["text"])

    def test_llm_failure_falls_back(self):
        got = person_lazy.ensure(12345, self.people, llm=FakeLLM(boom=RuntimeError("boom")), now=NOW, data_dir=self.data)
        self.assertEqual(got["reason"], "llm_failed")
        self.assertIn("这人我见过", got["text"])

    def test_bad_json_falls_back(self):
        got = person_lazy.ensure(12345, self.people, llm=FakeLLM(reply="不是 JSON"), now=NOW, data_dir=self.data)
        self.assertEqual(got["reason"], "bad_json")

    def test_disabled(self):
        llm = FakeLLM()
        got = person_lazy.ensure(
            12345, self.people, llm=llm,
            cfg={"bot": {"people": {"lazy": {"enabled": False}}}}, now=NOW, data_dir=self.data,
        )
        self.assertEqual(got["reason"], "disabled")
        self.assertEqual(llm.calls, 0)

    def test_learned_content_gated(self):
        """脏话和手机号进不了名片（走 people_gate）。"""
        llm = FakeLLM(reply=json.dumps(
            {"facts": ["他手机号 13800138000", "操你妈"], "impression": "傻逼", "relation": ""},
            ensure_ascii=False,
        ))
        got = person_lazy.ensure(12345, self.people, llm=llm, now=NOW, data_dir=self.data)
        self.assertNotIn("13800138000", got["text"])
        self.assertNotIn("操你妈", got["text"])

    def test_writes_profile_and_hub(self):
        class FakeHub:
            def __init__(self):
                self.saved = []

            def person_scope(self, qq):
                return f"person:{qq}"

            def remember(self, scope, kind, text, **kw):
                self.saved.append((scope, kind, text))
                return ("added", "x")

        hub = FakeHub()
        person_lazy.ensure(12345, self.people, hub=hub, llm=FakeLLM(), now=NOW, data_dir=self.data)
        self.assertEqual(len(hub.saved), 2)
        self.assertEqual(hub.saved[0][0], "person:12345")
        self.assertEqual(self.people.people["12345"]["impression"], "说话直")

    def test_panel_shape(self):
        got = person_lazy.panel(cfg={"bot": {"people": {"lazy": {"per_day": 7}}}}, data_dir=self.data)
        self.assertTrue(got["ok"])
        self.assertEqual(got["config"]["per_day"], 7)
        self.assertIn("today", got)


class TestWiring(unittest.TestCase):
    def _src(self, rel):
        return __import__("_srchelper").combine(ROOT / rel)

    def test_people_context_uses_card(self):
        src = self._src("deepseek_qq/people.py")
        self.assertIn("people_card as _people_card", src)
        self.assertIn("card = _people_card.for_qq(self, qq, name_hint=current_name, with_name=False)", src)

    def test_brain_reply_calls_lazy(self):
        src = self._src("deepseek_qq/brain_reply.py")
        self.assertIn("_person_lazy.ensure(", src)
        self.assertIn("person_lazy", src)
        self.assertIn("person_text or self.store.people.context(", src)
        self.assertIn('turn_trace.note("person_lazy"', src)

    def test_command_wired(self):
        src = self._src("deepseek_qq/brain_commands.py")
        self.assertIn('"他是谁"', src)
        self.assertIn("def _cmd_who", src)
        self.assertIn("person_lazy.ensure(", src)

    def test_configs_have_lazy(self):
        import _adaptive_fixture

        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            lazy = data["bot"]["people"]["lazy"]
            self.assertTrue(lazy["enabled"])
            live = _adaptive_fixture.cfg(name)
            self.assertLessEqual(int(live.get("bot.people.lazy.per_day")), 60, name)
            self.assertGreaterEqual(float(live.get("bot.people.lazy.cache_hours")), 1, name)

    def test_registered(self):
        from deepseek_qq import subsystems as S

        keys = S._keys_of(["people", "people_card", "person_lazy"])
        self.assertIn("bot.people.lazy", keys)
        self.assertTrue(S.coverage()["ok"])

    def test_api_exposes_lazy(self):
        src = self._src("deepseek_qq/server.py")
        self.assertIn('payload["lazy"]', src)
        self.assertIn("person_lazy as _person_lazy", src)

    def test_no_model_calls_in_card(self):
        src = self._src("deepseek_qq/people_card.py")
        for bad in ("llm.chat(", "openai", "import requests"):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
