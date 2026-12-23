"""影子观察器（v2.0 S1）：只判不拦，绝不改变运行时行为。

守三件事：
1. 开关关着就什么都不做；
2. 开着也只往 shadow/ 追加，served 恒为 old，不写 state、不发消息；
3. 任何异常都不许抛给调用方（她说话不能因为影子观察挂掉）。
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
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import memory_gate as mg  # noqa: E402


class TestMemoryGate(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        self.flags = d / "flags.json"
        self.shadow = d / "shadow"
        self._write_flags({"flags": {"memory_gate_v2": {"enabled": True, "shadow_only": True}}})
        self._p1 = mock.patch.object(mg, "FLAGS_PATH", self.flags)
        self._p2 = mock.patch.object(mg, "SHADOW_DIR", self.shadow)
        self._p1.start()
        self._p2.start()
        mg._cache = {"mtime": -1.0, "data": {}}
        mg._gate = None

    def tearDown(self) -> None:
        self._p1.stop()
        self._p2.stop()
        self.tmp.cleanup()

    def _write_flags(self, data: dict) -> None:
        self.flags.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        mg._cache = {"mtime": -1.0, "data": {}}

    def test_disabled_does_nothing(self) -> None:
        self._write_flags({"flags": {"memory_gate_v2": {"enabled": False}}})
        self.assertFalse(mg.enabled())
        self.assertIsNone(mg.observe("我在改东西"))
        self.assertFalse(self.shadow.exists())

    def test_emergency_switch_wins(self) -> None:
        self._write_flags({"emergency_disable_all_experiments": True,
                           "flags": {"memory_gate_v2": {"enabled": True}}})
        self.assertFalse(mg.enabled())

    def test_observe_writes_shadow_only(self) -> None:
        rec = mg.observe("我在改个东西，等会儿再说", turn_id="m1", reply="好呀")
        self.assertIsNotNone(rec)
        self.assertEqual(rec["served"], "old")
        self.assertFalse(rec["write"])
        self.assertEqual(rec["level"], "L1")
        files = list(self.shadow.glob("*.jsonl"))
        self.assertEqual(len(files), 1)
        row = json.loads(files[0].read_text(encoding="utf-8").splitlines()[0])
        self.assertEqual(row["turn_id"], "m1")
        self.assertNotIn("user", row)

    def test_shadow_never_blocks_even_for_explicit(self) -> None:
        # 明确交代在闸门里 write=True，但影子期也不许真的写任何东西
        rec = mg.observe("帮我记一下明天交作业")
        self.assertIsNotNone(rec)
        self.assertTrue(rec["write"])
        self.assertEqual(rec["served"], "old")
        self.assertEqual(mg.stats()["total"], 1)

    def test_never_raises(self) -> None:
        for bad in (None, "", 123, "正常一句话"):
            try:
                mg.observe(bad)  # type: ignore[arg-type]
            except Exception as exc:  # noqa: BLE001
                self.fail(f"observe 不该抛异常：{exc}")

    def test_stats(self) -> None:
        mg.observe("嗯")
        mg.observe("我在改东西")
        s = mg.stats()
        self.assertEqual(s["total"], 2)
        self.assertGreaterEqual(s["by_level"].get("L0", 0), 1)
        self.assertGreaterEqual(s["by_level"].get("L1", 0), 1)
        self.assertEqual(s["errors"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
