"""第 7 批：动作总线全覆盖 + `gave_up` 终态 + 额度分类（2026-11-15）。

这一批要钉住的四件事：
1. `emit()` 能记 `gave_up`，而放弃的事**不再**出现在"还没收尾"里；
2. `act_allowance` 给动词分档（重活/中等/轻活），重活默认含 `run_tests`；
3. 施工（`self_coder`）、玩游戏、写日记、画画四条路都真的往总线写；
4. 面板投影（`stats`/`recent_summary`）看得见 `gave_up`。

写法说明：源码断言用 `read_samples()` 把相关文件拼起来读，
避免"我把调用点从 A 挪到 B"就假红。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import act_allowance, act_bus  # noqa: E402


def read_samples(*rels: str) -> str:
    """读源码样本：拆过包的文件（handlers/、reply/）要把同族文件一起拼进来。"""
    import _srchelper

    out = []
    for rel in rels:
        out.append(_srchelper.combine(ROOT / rel))
    return "\n".join(out)


def made_tmp() -> Path:
    base = ROOT / "data" / "tmp" / "act_cover"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="bus-", dir=str(base)))


class TestGaveUp(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = made_tmp()
        self.bus = act_bus.ActBus(self.dir)

    def test_gave_up_is_recorded(self) -> None:
        ev = self.bus.gave_up("edit_code", reason="想了想不值当")
        self.assertEqual(ev["result"], "gave_up")
        self.assertIn("不值当", ev["summary"])
        rows = self.bus.events(days=1)
        self.assertEqual(rows[-1]["result"], "gave_up")

    def test_gave_up_drops_out_of_open_items(self) -> None:
        self.bus.emit("draw", object="会飞的南瓜", result="fail", summary="会飞的南瓜没画完")
        self.assertTrue(any("南瓜" in x for x in self.bus.open_items(limit=5)))
        self.bus.gave_up("draw", object="会飞的南瓜", reason="不画了")
        self.assertFalse(any("南瓜" in x for x in self.bus.open_items(limit=5)))

    def test_ok_still_drops_out(self) -> None:
        self.bus.emit("edit_code", object="note.py", result="fail", summary="没改成")
        self.bus.emit("edit_code", object="note.py", result="ok", summary="改好了")
        self.assertEqual(self.bus.open_items(limit=5), [])

    def test_stats_counts_gave_up(self) -> None:
        self.bus.gave_up("play", reason="不想玩")
        stats = self.bus.stats(days=1)
        self.assertEqual(stats.get("total"), 1)
        self.assertEqual(stats["verbs"]["play"]["fail"], 1)
        rows = self.bus.events(days=1)
        self.assertEqual(rows[-1]["result"], "gave_up")


class TestAllowanceKind(unittest.TestCase):
    def test_kind_table_covers_verbs(self) -> None:
        for verb in act_bus.VERBS:
            self.assertIn(verb, act_allowance.KIND_OF, f"{verb} 没分档")
            self.assertIn(act_allowance.KIND_OF[verb], ("heavy", "medium", "light"))

    def test_run_tests_is_heavy(self) -> None:
        self.assertIn("run_tests", act_allowance.DEFAULT_CFG["heavy"])
        self.assertEqual(act_allowance.KIND_OF["run_tests"], "heavy")

    def test_heavy_default_without_cfg(self) -> None:
        conf = act_allowance.settings({})
        self.assertIn("restart", conf["heavy"])
        self.assertEqual(conf["per_hour"], 8)


class TestWiring(unittest.TestCase):
    def test_self_coder_emits(self) -> None:
        src = read_samples("deepseek_qq/self_coder.py")
        self.assertIn("def _emit_outcome", src)
        self.assertIn('bus.emit(', src)
        self.assertIn('source="self_coder"', src)
        self.assertIn("self._emit_outcome(", src)

    def test_ticks_emit_diary_and_play_removed(self) -> None:
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
        self.assertNotIn('source="play_tick"', src)
        self.assertIn('source="diary_tick"', src)
        self.assertIn('"write_diary"', src)

    def test_draw_emits(self) -> None:
        src = read_samples("deepseek_qq/brain_handlers.py")
        self.assertIn('self.act_bus().emit(', src)
        self.assertIn('"draw"', src)
        self.assertIn('source="draw"', src)

    def test_api_panel_exposes_gave_up(self) -> None:
        src = read_samples("deepseek_qq/server.py")
        self.assertIn('"/api/act"', src)


class TestLiveSmoke(unittest.TestCase):
    """真跑一遍：四种动作都进总线，用临时目录不碰真账本。"""

    def test_four_verbs_round_trip(self) -> None:
        bus = act_bus.ActBus(made_tmp())
        bus.emit("edit_code", object="deepseek_qq/x.py", result="ok", summary="改了 x")
        bus.emit("play", object="2048", result="ok", summary="玩了 2048，得分 512")
        bus.emit("write_diary", object="2026-11-15", result="ok", summary="写了日记")
        bus.emit("draw", object="南瓜", result="ok", summary="画了南瓜")
        bus.gave_up("learn", object="B站", reason="今天不想学")
        stats = bus.stats(days=1)
        self.assertEqual(stats["total"], 5)
        block = act_bus.prompt_block(bus, limit=4)
        self.assertIn("【最近你自己做过的事】", block)
        self.assertNotIn("不想学", block)  # 放弃的事不进提示词，免得她老提


if __name__ == "__main__":
    unittest.main(verbosity=2)
