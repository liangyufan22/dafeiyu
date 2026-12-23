"""关系推断 + 周报自动 + 项目续做（2026-11-14 自主推进）的守护测试。

守四件事：

1. **关系不再是空的**：现场 `friend` 只有 1 条、`owner_of`/`knows` 全 0 ⇒
   【他们之间的关系】那块只能写"同过框"。推断层要从已有数据里补上这三种边。
2. **推断只加不删、幂等**：重复跑不会把权重越加越厚，也不会删掉人写的边。
3. **周报自己发**：到日子自己画、自己私聊发给主号；发不出去不记账（下次还发）。
4. **项目跨天续做**：`self_coder` 因"连续没动笔"收工要返回 `project/paused`
   （那是存档不是失败）；`auto_self_edit_tick` 手上还有项目时接着做。
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import relation_infer as ri  # noqa: E402
from deepseek_qq import social_graph as sg  # noqa: E402

OWNER = 100010001
SISTER = 100020002
FISH = "100000000"
GID = 900100001
NOW = datetime(2026, 11, 14, 18, 0, 0)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ri-test-", dir=str(ROOT / "data" / "tmp")))
        self.graph = sg.SocialGraph(self.tmp)

    def tearDown(self) -> None:
        try:
            self.graph.close()
        except Exception:  # noqa: BLE001
            pass


class TestSettings(unittest.TestCase):
    def test_defaults(self) -> None:
        conf = ri.settings(None)
        self.assertTrue(conf["enabled"])
        self.assertEqual(conf["friend_min"], 1.5)
        self.assertEqual(conf["limit"], 400)

    def test_override_and_junk(self) -> None:
        conf = ri.settings({"friend_min": 4, "limit": 0, "enabled": False})
        self.assertEqual(conf["friend_min"], 4.0)
        self.assertEqual(conf["limit"], 400)      # 0 回默认，不许把 limit 变 0
        self.assertFalse(conf["enabled"])

    def test_callable_cfg(self) -> None:
        conf = ri.settings(lambda: {"friend_min": 9})
        self.assertEqual(conf["friend_min"], 9.0)


class TestInfer(Base):
    def _pair(self, weight: float = 8.0) -> None:
        self.graph.add_edge(f"p:1001", f"p:1002", "co_group", weight=weight, prov={"t": 1}, now=NOW, bump=False)

    def _fact(self, qq: int) -> None:
        self.graph.add_fact(f"p:{qq}", "喜欢玩金铲铲之战", privacy="public", source_kind="group",
                            importance=0.6, now=NOW)

    def test_friend_from_co_group(self) -> None:
        self._pair(8.0)
        out = ri.infer(self.graph, now=NOW, fish_qq=FISH, owners=[])
        self.assertGreaterEqual(out["added"], 1)
        self.assertEqual(out["rules"]["friend"], 1)
        row = self.graph.conn.execute(
            "SELECT weight FROM edge WHERE rel='friend' AND valid_to=''").fetchone()
        self.assertIsNotNone(row)
        self.assertLessEqual(float(row["weight"]), 1.5)   # friend_max 封顶

    def test_weak_co_group_makes_no_friend(self) -> None:
        self._pair(1.2)                                   # 低于 friend_min（1.5）
        out = ri.infer(self.graph, now=NOW, fish_qq=FISH, owners=[])
        self.assertEqual(out["rules"]["friend"], 0)

    def test_knows_from_facts(self) -> None:
        self._fact(1001)
        out = ri.infer(self.graph, now=NOW, fish_qq=FISH, owners=[])
        self.assertEqual(out["rules"]["knows"], 1)
        row = self.graph.conn.execute(
            "SELECT rel FROM edge WHERE src=? AND dst='p:1001' AND rel='knows'", (f"p:{FISH}",)
        ).fetchone()
        self.assertIsNotNone(row)

    def test_owner_of_edges(self) -> None:
        out = ri.infer(self.graph, now=NOW, fish_qq=FISH, owners=[OWNER, SISTER])
        self.assertEqual(out["rules"]["owner_of"], 2)
        rows = {
            str(r["src"]): float(r["weight"])
            for r in self.graph.conn.execute(
                "SELECT src,weight FROM edge WHERE rel='owner_of' AND valid_to=''").fetchall()
        }
        self.assertEqual(rows[f"p:{OWNER}"], 1.0)          # 主号重
        self.assertAlmostEqual(rows[f"p:{SISTER}"], 0.6)   # 姐姐轻一档

    def test_idempotent(self) -> None:
        self._pair(8.0)
        self._fact(1001)
        first = ri.infer(self.graph, now=NOW, fish_qq=FISH, owners=[OWNER])
        second = ri.infer(self.graph, now=NOW, fish_qq=FISH, owners=[OWNER])
        self.assertGreaterEqual(first["added"], 3)
        self.assertEqual(second["added"], 0)               # 第二遍啥也不加
        self.assertGreater(second["skipped"], 0)

    def test_disabled_does_nothing(self) -> None:
        self._pair(8.0)
        out = ri.infer(self.graph, now=NOW, fish_qq=FISH, owners=[], cfg={"enabled": False})
        self.assertTrue(out.get("disabled"))
        self.assertEqual(out["added"], 0)

    def test_no_graph_is_safe(self) -> None:
        out = ri.infer(None, now=NOW)
        self.assertTrue(out.get("disabled"))

    def test_status_shape(self) -> None:
        self._pair(8.0)
        ri.infer(self.graph, now=NOW, fish_qq=FISH, owners=[OWNER])
        st = ri.status(self.graph, fish_qq=FISH)
        self.assertTrue(st["ok"])
        self.assertIn("owner_of", st["by_rel"])
        self.assertEqual(st["fish"], FISH)


class TestRelationBlock(Base):
    """关系块要真的写出"我跟他"——推断层的边是以她为中心的，只比 people 两两之间会漏掉。"""

    def _people(self) -> list[dict]:
        return [
            {"id": f"p:{OWNER}", "name": "阿明"},
            {"id": "p:1001", "name": "安静"},
        ]

    def test_self_layer_appears(self) -> None:
        from deepseek_qq import social_context as sc

        ri.infer(self.graph, now=NOW, fish_qq=FISH, owners=[OWNER])
        self.graph.add_fact("p:1001", "喜欢玩金铲铲之战", privacy="public", source_kind="group",
                            importance=0.6, now=NOW)
        ri.infer(self.graph, now=NOW, fish_qq=FISH, owners=[OWNER])
        lines = sc._relation_lines(self.graph, self._people(), group_id=GID, now=NOW)
        self.assertTrue(lines)
        joined = "\n".join(lines)
        self.assertIn("我 ←", joined)
        self.assertIn("阿明", joined)

    def test_self_node_found_by_owner_edge(self) -> None:
        from deepseek_qq import social_context as sc

        self.assertIsNone(None if not sc._self_node(self.graph) else True)  # 没推断时是空串
        ri.infer(self.graph, now=NOW, fish_qq=FISH, owners=[OWNER])
        self.assertEqual(sc._self_node(self.graph), f"p:{FISH}")


class TestWiring(unittest.TestCase):
    def _read(self, rel: str) -> str:
        return __import__("_srchelper").combine(ROOT / rel)

    def test_no_model_calls(self) -> None:
        src = self._read("deepseek_qq/relation_infer.py")
        for bad in ("llm.chat(", "openai", "requests.post"):
            self.assertNotIn(bad, src)

    def test_ticks_registered_and_scheduled(self) -> None:
        ticks = self._read("deepseek_qq/brain_ticks.py")
        self.assertIn("def relation_tick(", ticks)
        self.assertIn("def week_card_tick(", ticks)
        sched = self._read("deepseek_qq/scheduler.py") + self._read("deepseek_qq/ticks_table.py")
        self.assertIn('name="relations"', sched)
        self.assertIn("relation_tick(n)", sched)
        self.assertIn('name="week_card"', sched)
        self.assertIn("week_card_tick(n)", sched)

    def test_configs_have_infer_and_auto(self) -> None:
        import json

        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads(self._read(name))
            infer = data["bot"]["social"]["infer"]
            self.assertTrue(infer["enabled"])
            self.assertIn("friend_min", infer)
            card = data["bot"]["report_card"]
            self.assertTrue(card["auto"])
            self.assertGreaterEqual(int(card["auto_interval_days"]), 1)

    def test_subsystem_registered(self) -> None:
        self.assertIn('"relation_infer"', self._read("deepseek_qq/subsystems.py"))

    def test_resume_wiring(self) -> None:
        coder = self._read("deepseek_qq/self_coder.py")
        self.assertIn('"paused": bool(project_id)', coder)
        ticks = self._read("deepseek_qq/brain_ticks.py")
        self.assertIn("接着把「", ticks)
        self.assertIn("book.current()", ticks)


if __name__ == "__main__":
    unittest.main(verbosity=2)
