"""群聊提炼层（social_extract）：每天每群一次，把聊天抽成事实与关系写进人物图。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ panels/ 一起拼进来
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import social_extract as sx  # noqa: E402


class FakeGraph:
    def __init__(self):
        self.facts: list[dict] = []
        self.edges: list[dict] = []
        self.ents: list[dict] = []
        self.fail_facts = False

    def add_fact(self, about, text, **kw):
        if self.fail_facts:
            raise RuntimeError("写不进去")
        status = "merged" if any(f["text"] == text for f in self.facts) else "added"
        self.facts.append({"about": about, "text": text, **kw})
        return status, "f-%d" % len(self.facts)

    def add_edge(self, src, dst, rel, **kw):
        self.edges.append({"src": src, "dst": dst, "rel": rel, **kw})

    def upsert_ent(self, eid, kind, name, **kw):
        self.ents.append({"eid": eid, "kind": kind, "name": name, **kw})


class FakeStore:
    def __init__(self, tmp: Path, groups: dict[int, list[dict]]):
        self.dir = tmp
        (tmp / "groups").mkdir(parents=True, exist_ok=True)
        self._groups = groups
        for gid in groups:
            (tmp / "groups" / f"{gid}.jsonl").write_text('{"text":"x"}\n', encoding="utf-8")
        self.state: dict = {}

    def group_history(self, gid, limit=16):
        return list(self._groups.get(int(gid), []))[-limit:]


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = 0

    def chat(self, messages, **kw):
        self.calls += 1
        if not self.replies:
            raise RuntimeError("没有更多回复")
        return self.replies.pop(0)


def rows(count: int, base: datetime | None = None) -> list[dict]:
    base = base or datetime.now()
    out = []
    for i in range(count):
        out.append({"user_id": 100 + (i % 3), "nickname": f"人{i % 3}",
                    "text": f"第{i}句话", "at": (base - timedelta(minutes=i)).strftime("%Y-%m-%dT%H:%M")})
    return out


GOOD = json.dumps({
    "facts": [{"qq": 101, "text": "最近在准备考研", "kind": "fact"},
              {"qq": 102, "text": "周末去看了演唱会", "kind": "event"}],
    "relations": [{"a": 101, "b": 102, "rel": "friend", "note": "老一起出现"}],
    "vibe": "热闹轻松",
}, ensure_ascii=False)


class TestBasics(unittest.TestCase):
    def test_settings_defaults(self):
        conf = sx.settings(None)
        self.assertTrue(conf["enabled"])
        self.assertEqual(conf["min_messages"], 8)
        self.assertEqual(conf["max_groups"], 6)

    def test_settings_override(self):
        conf = sx.settings({"min_messages": 3, "bogus": 1})
        self.assertEqual(conf["min_messages"], 3)
        self.assertNotIn("bogus", conf)

    def test_parse_plain(self):
        self.assertEqual(sx.parse(GOOD)["vibe"], "热闹轻松")

    def test_parse_fenced(self):
        self.assertTrue(sx.parse("```json\n" + GOOD + "\n```").get("facts"))

    def test_parse_garbage(self):
        self.assertEqual(sx.parse("我觉得挺好的"), {})
        self.assertEqual(sx.parse(""), {})

    def test_prompt_has_rules_and_lines(self):
        text = sx.build_prompt(rows(3), group_name="测试群")
        self.assertIn("手机号", text)
        self.assertIn("测试群", text)
        self.assertIn("人0(100)：", text)


class TestApply(unittest.TestCase):
    def test_facts_and_relations_written(self):
        graph = FakeGraph()
        stats = sx.apply(graph, sx.parse(GOOD), group_id=555, prov="g:555:2026-11-14")
        self.assertEqual(stats["facts"], 1)
        self.assertEqual(stats["events"], 1)
        self.assertEqual(stats["relations"], 1)
        self.assertEqual(graph.facts[0]["about"], "p:101")
        self.assertEqual(graph.facts[0]["privacy"], "public")
        self.assertEqual(graph.facts[0]["prov"], "g:555:2026-11-14")
        self.assertEqual(graph.edges[0]["rel"], "friend")
        self.assertEqual(graph.ents[-1]["eid"], "g:555")

    def test_bad_rows_skipped(self):
        graph = FakeGraph()
        stats = sx.apply(graph, {"facts": [{"qq": 0, "text": "没人"},
                                           {"qq": "abc", "text": "乱码"},
                                           {"qq": 101, "text": "短"}], "relations": [{"a": 1, "b": 1}]},
                         group_id=1)
        self.assertEqual(stats["skipped"], 3)
        self.assertEqual(graph.facts, [])

    def test_unknown_rel_becomes_co_topic(self):
        graph = FakeGraph()
        sx.apply(graph, {"relations": [{"a": 1, "b": 2, "rel": "暗恋"}]}, group_id=1)
        self.assertEqual(graph.edges[0]["rel"], "co_topic")

    def test_duplicate_fact_merged_not_counted(self):
        graph = FakeGraph()
        data = {"facts": [{"qq": 101, "text": "最近在准备考研"}]}
        sx.apply(graph, data, group_id=1)
        stats = sx.apply(graph, data, group_id=1)
        self.assertEqual(stats["facts"], 0)

    def test_write_error_counted_not_raised(self):
        graph = FakeGraph()
        graph.fail_facts = True
        stats = sx.apply(graph, {"facts": [{"qq": 101, "text": "一条事实"}]}, group_id=1)
        self.assertEqual(stats["skipped"], 1)


class TestDue(unittest.TestCase):
    def test_due_then_marked(self):
        state: dict = {}
        now = datetime(2026, 11, 14, 10, 0)
        self.assertTrue(sx.due(state, 555, now=now))
        sx.mark(state, 555, now=now, stats={"facts": 1})
        self.assertFalse(sx.due(state, 555, now=now))
        self.assertTrue(sx.due(state, 555, now=now + timedelta(days=1)))

    def test_book_trimmed(self):
        state: dict = {}
        now = datetime(2026, 11, 14, 10, 0)
        for gid in range(80):
            sx.mark(state, gid, now=now)
        self.assertLessEqual(len(state["social_extract"]), 60)


class TestRun(unittest.TestCase):
    def _store(self, n=12):
        tmp = Path(tempfile.mkdtemp(prefix="sx-", dir=str(ROOT / "data" / "tmp")))
        return FakeStore(tmp, {555: rows(n), 556: rows(n)})

    def test_disabled(self):
        store = self._store()
        out = sx.run(store, FakeGraph(), FakeLLM([GOOD]), store.state, cfg={"enabled": False})
        self.assertTrue(out["disabled"])

    def test_no_graph(self):
        store = self._store()
        out = sx.run(store, None, FakeLLM([]), store.state)
        self.assertFalse(out["ok"])

    def test_too_few_messages_skipped(self):
        store = self._store(n=3)
        llm = FakeLLM([GOOD, GOOD])
        out = sx.run(store, FakeGraph(), llm, store.state)
        self.assertEqual(out["groups"], 0)
        self.assertEqual(llm.calls, 0)

    def test_one_group_extracted_and_marked(self):
        store = self._store()
        graph = FakeGraph()
        out = sx.run(store, graph, FakeLLM([GOOD]), store.state, cfg={"max_groups": 1})
        self.assertEqual(out["groups"], 1)
        self.assertEqual(out["facts"], 1)
        self.assertEqual(out["relations"], 1)
        self.assertTrue(store.state["social_extract"])

    def test_once_per_day(self):
        store = self._store()
        llm = FakeLLM([GOOD, GOOD, GOOD, GOOD])
        sx.run(store, FakeGraph(), llm, store.state, cfg={"max_groups": 5})
        first = llm.calls
        sx.run(store, FakeGraph(), llm, store.state, cfg={"max_groups": 5})
        self.assertEqual(llm.calls, first)   # 同一天不再提炼

    def test_max_groups_cap(self):
        store = self._store()
        llm = FakeLLM([GOOD, GOOD, GOOD])
        out = sx.run(store, FakeGraph(), llm, store.state, cfg={"max_groups": 1})
        self.assertEqual(out["groups"], 1)
        self.assertEqual(llm.calls, 1)

    def test_llm_error_skipped_not_crash(self):
        store = self._store()
        out = sx.run(store, FakeGraph(), FakeLLM([]), store.state, cfg={"max_groups": 1})
        self.assertEqual(out["groups"], 0)
        self.assertTrue(out["skipped"])

    def test_unparsable_marked_so_no_retry(self):
        store = self._store()
        llm = FakeLLM(["我不太懂", "我不太懂", "我不太懂"])
        out = sx.run(store, FakeGraph(), llm, store.state, cfg={"max_groups": 1})
        self.assertEqual(out["groups"], 0)
        self.assertTrue(out["skipped"])
        self.assertTrue(store.state["social_extract"])


class TestStatusAndWiring(unittest.TestCase):
    def test_status_shape(self):
        tmp = Path(tempfile.mkdtemp(prefix="sx2-", dir=str(ROOT / "data" / "tmp")))
        store = FakeStore(tmp, {555: rows(12)})
        data = sx.status(store, FakeGraph(), store.state)
        self.assertTrue(data["ok"])
        self.assertIn(555, data["pending"])
        self.assertEqual(data["groups_seen"], 0)

    def test_registered_and_scheduled(self):
        sub = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        self.assertIn('"social_extract"', sub)
        sched = (ROOT / "deepseek_qq" / "scheduler.py").read_text(encoding="utf-8") + (
            ROOT / "deepseek_qq" / "ticks_table.py").read_text(encoding="utf-8")
        self.assertIn("social_extract_tick", sched)
        ticks = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
        self.assertIn("def social_extract_tick", ticks)
        cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
        self.assertTrue(cfg["bot"]["social"]["extract"]["enabled"])
        self.assertIn("max_tokens", cfg["bot"]["social"]["extract"])

    def test_no_direct_openai(self):
        src = (ROOT / "deepseek_qq" / "social_extract.py").read_text(encoding="utf-8")
        self.assertNotIn("openai", src)
        self.assertNotIn("import requests", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
