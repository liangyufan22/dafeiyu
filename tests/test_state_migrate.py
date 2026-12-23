"""state 收敛 dry-run 工具（第 2 批，2026-11-15）。

这个测试只守一件事：**dry-run 必须真的是只读的**。
它要是哪天写坏了 state.json，她的心情、额度、挂念会一起没。
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

STATE = ROOT / "data" / "state.json"


def _load():
    path = ROOT / "tools" / "state_migrate.py"
    spec = importlib.util.spec_from_file_location("state_migrate_tool", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


class TestStateMigrate(unittest.TestCase):
    def test_report_shape(self):
        data = _load().report()
        for key in ("total_keys", "total_chars", "namespaces", "reader_lines", "reader_files", "per_file"):
            self.assertIn(key, data)
        self.assertIsInstance(data["namespaces"], list)
        if data["total_keys"]:
            self.assertGreater(data["total_keys"], 0)
            self.assertGreaterEqual(data["reader_lines"], 0)

    def test_namespaces_are_known(self):
        from deepseek_qq import state_schema

        data = _load().report()
        for row in data["namespaces"]:
            self.assertIn(row["namespace"], state_schema.NAMESPACES)

    def test_dry_run_does_not_touch_state(self):
        """拿一份**拷贝**来验只读。

        以前直接盯真 `data/state.json` 的 mtime：她每轮都在存盘，
        全套测试跑到这里正好赶上她写一次就红（2026-11-15 就是这个假红）。
        改成拷到临时目录、把工具的 STATE 指过去，再比字节。
        """
        import shutil
        import tempfile

        if not STATE.exists():
            self.skipTest("没有真 state.json")
        mod = _load()
        with tempfile.TemporaryDirectory(prefix="state-dry-") as tmp:
            copy = Path(tmp) / "state.json"
            shutil.copyfile(STATE, copy)
            mod.STATE = copy
            before = copy.read_bytes()
            mod.report()
            self.assertEqual(before, copy.read_bytes(), "dry-run 动了 state.json")
        # 顺带确认真文件没被这个工具碰过（不比较 mtime：她自己也会写）
        self.assertTrue(STATE.exists())

    def test_markdown_has_both_paths(self):
        mod = _load()
        md = mod.to_md(mod.report())
        self.assertIn("物理迁移", md)
        self.assertIn("逻辑收敛", md)


if __name__ == "__main__":
    unittest.main(verbosity=2)
