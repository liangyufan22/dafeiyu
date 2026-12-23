"""共享人物图 + 群聊人物上下文（2026-11-14 阶段一）的守护测试。

守的是这几件事，任何一件退回去都算红：

1. **零成本观察**：`observe()` 只动 SQL，`social_graph.py` / `social_context.py` 里
   不许出现 `llm.chat(`（"每条消息都调模型"是她花钱失控的老路）。
2. **第一句话就认识人**：以前要攒够 25 条才提炼一次，597 人里 91% 是空壳；
   现在 `observe()` 一跑就有节点、有边。
3. **共享但分听众**：`secret` 在群里检索不到，`owner` 群里看不到内容，
   身份三件套（爸爸/主人/阿明）永远 public 且改不密。
4. **只失效不删**：`forget()` 写 `valid_to`，记录还在。
5. **接线**：`brain_handlers` 每条消息观察、`brain_group` 群里挂人物块、
   `/api/social` 能看、子系统登记齐。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import shutil
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import social_context as sc  # noqa: E402
from deepseek_qq import social_graph as sg  # noqa: E402

OWNER = 100010001
SISTER = 100020002
GID = 900100001


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="sg-test-", dir=str(ROOT / "data" / "tmp")))
        self.graph = sg.SocialGraph(self.tmp)
        self.now = datetime(2026, 11, 14, 12, 0, 0)

    def tearDown(self) -> None:
        self.graph.close()
        shutil.rmtree(self.tmp, ignore_errors=True)


class TestObserve(Base):
    def test_first_message_creates_person_and_group(self):
        self.graph.observe(OWNER, "阿明", GID, "今天好累", is_owner=True, now=self.now)
        stats = self.graph.stats()
        self.assertEqual(stats["people"], 1)
        self.assertEqual(stats["groups"], 1)
        self.assertGreaterEqual(stats["edges"], 2)   # member_of + spoke_in

    def test_no_model_needed(self):
        # 观察层不许调模型：真跑一遍，只要没网也能过就说明是纯 SQL
        out = self.graph.observe(111, "阿夏", GID, "你好", now=self.now)
        self.assertTrue(out["ok"])

    def test_co_group_links_recent_speakers(self):
        self.graph.observe(111, "阿夏", GID, "A", now=self.now)
        self.graph.observe(222, "大黑塔", GID, "B", now=self.now + timedelta(minutes=1))
        rows = self.graph.conn.execute(
            "SELECT COUNT(*) FROM edge WHERE rel='co_group'"
        ).fetchone()[0]
        self.assertEqual(rows, 2)   # 双向各一条

    def test_co_group_ignores_old_speakers(self):
        self.graph.observe(111, "阿夏", GID, "A", now=self.now - timedelta(hours=2))
        self.graph.observe(222, "大黑塔", GID, "B", now=self.now)
        rows = self.graph.conn.execute("SELECT COUNT(*) FROM edge WHERE rel='co_group'").fetchone()[0]
        self.assertEqual(rows, 0)

    def test_repeat_visits_bump_weight(self):
        for _ in range(3):
            self.graph.observe(111, "阿夏", GID, "hi", now=self.now)
        row = self.graph.conn.execute(
            "SELECT weight,seen FROM edge WHERE src='p:111' AND rel='spoke_in'"
        ).fetchone()
        self.assertGreaterEqual(float(row["weight"]), 2.9)
        self.assertEqual(int(row["seen"]), 3)

    def test_display_name_sticks(self):
        self.graph.observe(OWNER, "阿明", GID, "hi", is_owner=True, now=self.now)
        self.graph.observe(OWNER, "25-软件工程-MX", GID, "hi", is_owner=True, now=self.now)
        self.assertEqual(self.graph.card(OWNER)["name"], "阿明")


class TestFacts(Base):
    def test_default_privacy_by_source(self):
        self.graph.add_fact(111, "阿夏想换工作", source_kind="group", now=self.now)
        self.graph.add_fact(OWNER, "他这周考试", source_kind="private", now=self.now)
        rows = {r["text"]: r["privacy"] for r in self.graph.facts(111) + self.graph.facts(OWNER)}
        self.assertEqual(rows["阿夏想换工作"], "public")
        self.assertEqual(rows["他这周考试"], "owner")

    def test_identity_is_always_public(self):
        # 身份三件套钉死 public：就算别的代码传 secret 也不许改
        self.graph.add_fact(OWNER, "他是我主人", kind="identity", privacy="secret", now=self.now)
        row = self.graph.conn.execute("SELECT privacy FROM fact WHERE text='他是我主人'").fetchone()
        self.assertEqual(row["privacy"], "public")

    def test_merge_similar_not_duplicate(self):
        a = self.graph.add_fact(111, "阿夏想换工作", now=self.now)
        b = self.graph.add_fact(111, "阿夏想换工作", now=self.now)
        self.assertEqual(a[0], "added")
        self.assertEqual(b[0], "merged")
        self.assertEqual(self.graph.stats()["facts"], 1)

    def test_short_text_skipped(self):
        self.assertEqual(self.graph.add_fact(111, "嗯")[0], "skipped")

    def test_topic_creates_node_and_edge(self):
        self.graph.add_fact(111, "阿夏在学设计", topics=["学习"], now=self.now)
        kinds = [r["kind"] for r in self.graph.conn.execute("SELECT kind FROM ent").fetchall()]
        self.assertIn("topic", kinds)
        self.assertEqual(
            self.graph.conn.execute("SELECT COUNT(*) FROM edge WHERE rel='co_topic'").fetchone()[0], 1
        )

    def test_search_filters_by_audience(self):
        self.graph.add_fact(111, "阿夏的手机号是 13800001111", privacy="secret", now=self.now)
        self.graph.add_fact(111, "阿夏在找运营岗", privacy="public", now=self.now)
        self.assertEqual(len(self.graph.search("手机号", audience="group")), 0)
        self.assertEqual(len(self.graph.search("手机号", audience="private")), 1)
        self.assertEqual(len(self.graph.search("运营岗", audience="group")), 1)

    def test_owner_fact_hidden_in_group_but_visible_private(self):
        self.graph.add_fact(OWNER, "他这周在准备考试", source_kind="private", now=self.now)
        self.assertEqual(self.graph.facts(OWNER, audience="group"), [])
        self.assertEqual(len(self.graph.facts(OWNER, audience="private")), 1)

    def test_forget_is_soft(self):
        status, fid = self.graph.add_fact(111, "阿夏讨厌咖啡", now=self.now)
        self.assertEqual(status, "added")
        self.assertEqual(self.graph.forget(fact_id=fid, now=self.now), 1)
        self.assertEqual(self.graph.facts(111), [])
        # 记录还在，只是 valid_to 有了值
        row = self.graph.conn.execute("SELECT valid_to FROM fact WHERE id=?", (fid,)).fetchone()
        self.assertTrue(row["valid_to"])

    def test_freshness_decays(self):
        self.graph.add_fact(111, "阿夏喜欢猫", now=self.now - timedelta(days=200))
        item = self.graph.facts(111, now=self.now)[0]
        self.assertLess(item["fresh"], 0.2)


class TestGraphViews(Base):
    def setUp(self) -> None:
        super().setUp()
        self.graph.observe(OWNER, "阿明", GID, "hi", is_owner=True, now=self.now)
        self.graph.observe(111, "阿夏", GID, "hi", now=self.now)
        self.graph.observe(222, "大黑塔", GID, "hi", now=self.now)
        self.graph.add_edge("p:100010001", "p:111", "friend", weight=1.0, now=self.now)
        self.graph.add_edge("p:111", "p:222", "rival", weight=1.0, now=self.now)

    def test_card_marks_owner(self):
        card = self.graph.card(OWNER)
        self.assertTrue(card["is_owner"])
        self.assertEqual(card["name"], "阿明")

    def test_neighbors_rank_friend_above_groupmate(self):
        items = self.graph.neighbors(OWNER, limit=5)
        ids = [it["id"] for it in items]
        self.assertIn("p:111", ids)
        top = items[0]["id"]
        self.assertEqual(top, "p:111", f"好友应该排在只有同群关系的人前面：{[i['id'] for i in items]}")

    def test_neighbors_of_group(self):
        items = self.graph.neighbors(GID, as_group=True, limit=5)
        ids = {it["id"] for it in items}
        self.assertEqual(ids, {"p:100010001", "p:111", "p:222"})

    def test_group_people_sorted_by_weight(self):
        for _ in range(4):
            self.graph.observe(111, "阿夏", GID, "hi", now=self.now)
        names = [it["name"] for it in self.graph.group_people(GID, limit=3)]
        self.assertEqual(names[0], "阿夏")

    def test_group_vibe(self):
        self.graph.upsert_ent(f"g:{GID}", "group", str(GID), meta={"vibe": "损友式"}, now=self.now)
        vibe = self.graph.group_vibe(GID)
        self.assertEqual(vibe["vibe"], "损友式")
        self.assertTrue(vibe["top"])

    def test_expire_edge(self):
        self.assertEqual(self.graph.expire_edge("p:100010001", "p:111", "friend", now=self.now), 1)
        # 边失效后，这个人在图里还认识（同群），但"关系不错"这一层没了
        rels = [it["rels"] for it in self.graph.neighbors(OWNER, limit=5) if it["id"] == "p:111"]
        self.assertTrue(rels)
        self.assertNotIn("friend", rels[0])

    def test_identity_card_says_callable_in_group(self):
        text = self.graph.identity_card(OWNER, lens={"name": "阿明", "call": "爸爸"})
        self.assertIn("爸爸", text)
        self.assertIn("谁问我都可以直说", text)
        self.assertIn("不方便说", text)

    def test_stats_shape(self):
        stats = self.graph.stats()
        for key in ("people", "groups", "edges", "facts", "facts_secret", "path"):
            self.assertIn(key, stats)


class TestContext(Base):
    def setUp(self) -> None:
        super().setUp()
        self.graph.observe(OWNER, "阿明", GID, "hi", is_owner=True, now=self.now)
        self.graph.observe(111, "阿夏", GID, "我想换工作", now=self.now + timedelta(minutes=1))
        self.graph.observe(222, "大黑塔", GID, "加油", now=self.now + timedelta(minutes=2))
        self.graph.add_edge("p:100010001", "p:111", "friend", weight=1.0, now=self.now)
        self.graph.add_edge("p:111", "p:222", "rival", weight=1.0, now=self.now)
        self.graph.add_fact(111, "阿夏想换工作，去做运营", now=self.now)
        self.graph.add_fact(OWNER, "他这周考试压力大", source_kind="private", now=self.now)
        self.graph.upsert_ent(f"g:{GID}", "group", str(GID), meta={"vibe": "损友式"}, now=self.now)
        self.lens = {"name": "阿明", "call": "爸爸", "owners": [OWNER, SISTER]}

    def build(self, **kw):
        params = dict(now=self.now, query="换工作 考试", speaker_uid=OWNER, group_id=GID,
                      audience="group", lens=self.lens)
        params.update(kw)
        return sc.build(self.graph, **params)

    def test_owner_card_only_for_owner(self):
        owner_view = self.build()["text"]
        self.assertIn("【这个人是谁】", owner_view)
        other_view = self.build(speaker_uid=111)["text"]
        self.assertNotIn("【这个人是谁】", other_view)

    def test_identity_public_says_baba(self):
        self.assertIn("爸爸", self.build()["text"])

    def test_group_owner_fact_only_in_quiet_block(self):
        """2026-11-14 阿明拍板"递"：群里她**知道**主人的私事，但只能待在
        【你知道但不说的】那块里；"可以说"那块和人物卡片不许出现。"""
        text = self.build()["text"]
        self.assertIn("【你知道但不说的】", text)
        quiet = text.split("【你知道但不说的】")[1]
        self.assertIn("考试压力大", quiet)
        self.assertNotIn("考试压力大", text.split("【你知道但不说的】")[0])
        self.assertIn("考试压力大", self.build(audience="private")["text"])

    def test_people_block_lists_group_mates(self):
        text = self.build()["text"]
        self.assertIn("【你现在看见的人】", text)
        self.assertIn("阿夏", text)

    def test_relations_block(self):
        text = self.build()["text"]
        self.assertIn("【他们之间的关系】", text)
        self.assertIn("不太对付", text)   # 阿夏 ←rival→ 大黑塔

    def test_facts_attributed_to_person(self):
        text = self.build()["text"]
        self.assertIn("阿夏：", text)

    def test_budget_is_respected(self):
        out = sc.build(self.graph, self.now, query="换工作 考试 工作 运营 群",
                       speaker_uid=OWNER, group_id=GID, audience="group", lens=self.lens, budget=200)
        self.assertLessEqual(out["chars"], 400)
        self.assertIn("【这个人是谁】", out["text"])   # 超预算也不能丢身份卡

    def test_no_graph_returns_empty(self):
        self.assertEqual(sc.build(None, self.now)["text"], "")

    def test_group_vibe_block(self):
        self.assertIn("损友式", self.build()["text"])


class TestWiring(unittest.TestCase):
    def test_no_llm_in_social_modules(self):
        for name in ("social_graph.py", "social_context.py"):
            src = (ROOT / "deepseek_qq" / name).read_text(encoding="utf-8")
            for bad in ("llm.chat(", "from .llm import", "openai"):
                self.assertNotIn(bad, src, f"{name} 不许调模型：{bad}")

    def test_handlers_observe_every_message(self):
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_handlers.py")
        self.assertIn("self.social_observe(event", src)

    def test_group_context_includes_social_block(self):
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_group.py")
        self.assertIn("self.social_block(", src)
        self.assertIn("audience=\"group\"", src)

    def test_server_route(self):
        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        self.assertIn('"/api/social"', src)
        self.assertIn("def _social_panel", src)

    def test_subsystems_registered(self):
        from deepseek_qq import subsystems

        coverage = subsystems.coverage()
        self.assertEqual(coverage["unregistered"], [])
        self.assertTrue(coverage["ok"])
        modules = set()
        for item in subsystems.overview()["items"]:
            modules.update(item.get("modules") or [])
        self.assertIn("social_graph", modules)
        self.assertIn("social_context", modules)

    def test_volatile_blocks_not_dropped(self):
        """volatile_to_user=true 时，群聊记忆/态度/能力卡必须拼进他那句话，不能被吞。

        2026-11-14 实况：`turn_extra = "" if volatile_to_user else (...)` 让
        `proxy_extra`（群聊记忆、态度、机况…）整段消失，群里她连"都有谁"都看不到。
        """
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
        self.assertIn("proxy_extra, social_block, skill_block, self._diary_block()", src)
        self.assertIn("act_block", src)   # 阶段四：动作摘要也走这条路
        self.assertIn("【你现在的情况】", src)

    def test_configs_have_social(self):
        import json

        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            node = (data.get("bot") or {}).get("social") or {}
            self.assertTrue(node.get("enabled"), name)
            self.assertIn("budget", node, name)
            self.assertEqual(node.get("call_owner"), "爸爸", name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
