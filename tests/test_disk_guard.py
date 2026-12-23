# -*- coding: utf-8 -*-
"""A4 守护：写盘失败要能自救，清理范围必须钉死（记忆和配置一个字节都不许碰）。

2026-11-10 20:58 与 11-12 21:05 两次 `OSError: [Errno 28] No space left on device`：
`state.json` 写不进去 → 只打 traceback → 六个调度任务连锁报错 → 什么都没存下来。
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import disk_guard


def touch(path: Path, size: int = 1024, age_seconds: float = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if age_seconds:
        stamp = time.time() - age_seconds
        os.utime(path, (stamp, stamp))
    return path


class TestClean(unittest.TestCase):
    def setUp(self):
        self.tmp = ROOT / "data" / "tmp" / f"dg-{os.getpid()}-{time.time_ns()}"
        self.data = self.tmp / "data"
        self.data.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        import shutil

        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_old_tmp_files_removed(self):
        old = touch(self.data / "tmp" / "old.png", 4096, age_seconds=7200)
        fresh = touch(self.data / "tmp" / "fresh.png", 4096, age_seconds=10)
        out = disk_guard.clean(self.data, need_bytes=1)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists(), "半小时内动过的可能是正在用的，不能删")
        self.assertGreaterEqual(out["freed"], 4096)

    def test_memory_and_config_protected(self):
        keep = [
            touch(self.data / "state.json", 2048, age_seconds=86400 * 30),
            touch(self.data / "memory" / "core.json", 2048, age_seconds=86400 * 30),
            touch(self.data / "memory_shared" / "memory" / "facts.json", 2048, age_seconds=86400 * 30),
            touch(self.data / "tmp" / "state.json", 2048, age_seconds=86400),
        ]
        disk_guard.clean(self.data, need_bytes=1)
        for path in keep:
            self.assertTrue(path.exists(), f"{path} 不该被清")

    def test_old_traces_removed(self):
        old = touch(self.data / "traces" / "2026-11-01.jsonl", 8192, age_seconds=86400 * 5)
        fresh = touch(self.data / "traces" / "2026-11-12.jsonl", 8192, age_seconds=60)
        disk_guard.clean(self.data, need_bytes=1, keep_days=3)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())

    def test_bili_cache_removed(self):
        old = touch(self.data / "bili_audio" / "BV1.m4a", 16384, age_seconds=86400 * 9)
        disk_guard.clean(self.data, need_bytes=1, keep_days=3)
        self.assertFalse(old.exists())

    def test_backups_keep_newest(self):
        folder = self.data / "self_dev" / "backups"
        for i in range(9):
            touch(folder / f"old-{i}.py", 512, age_seconds=86400 * (i + 10))
        newest = [touch(folder / f"new-{i}.py", 512, age_seconds=60 - i) for i in range(2)]
        disk_guard.clean(self.data, need_bytes=100 * 1024 * 1024, keep_newest_backups=6)
        for path in newest:
            self.assertTrue(path.exists())
        left = list(folder.glob("old-*.py"))
        # 老的 9 个里，只允许留下"最新 6 个"中的那几个
        self.assertLessEqual(len(left), 4)

    def test_stops_when_enough(self):
        for i in range(30):
            touch(self.data / "tmp" / f"f{i}.png", 1024, age_seconds=7200 + i)
        out = disk_guard.clean(self.data, need_bytes=2048)
        self.assertGreaterEqual(out["freed"], 2048)
        self.assertLess(out["removed"], 30, "凑够了就该停，不要一次清空")

    def test_missing_dirs_are_safe(self):
        empty = self.tmp / "nope"
        empty.mkdir(parents=True, exist_ok=True)
        out = disk_guard.clean(empty, need_bytes=1)
        self.assertEqual(out["removed"], 0)


class TestSweepIfLow(unittest.TestCase):
    def test_skips_when_plenty(self):
        out = disk_guard.sweep_if_low(ROOT / "data", {"min_free_gb": 0.0001})
        self.assertEqual(out["freed"], 0)
        self.assertTrue(out.get("skipped"))

    def test_disabled_does_nothing(self):
        out = disk_guard.sweep_if_low(ROOT / "data", {"enabled": False})
        self.assertEqual(out["freed"], 0)

    def test_status_shape(self):
        st = disk_guard.status(ROOT / "data", {})
        for key in ("free_gb", "min_free_gb", "low", "keep_days"):
            self.assertIn(key, st)
        self.assertIsInstance(st["low"], bool)


class TestWiring(unittest.TestCase):
    def test_memory_retries_after_cleaning(self):
        src = (ROOT / "deepseek_qq" / "memory.py").read_text(encoding="utf-8")
        self.assertIn("_make_room", src)
        self.assertIn("disk_guard.clean", src)
        self.assertIn("save_cleanups", src)

    def test_health_watch_sweeps_before_reporting(self):
        src = (ROOT / "deepseek_qq" / "health_watch.py").read_text(encoding="utf-8")
        self.assertIn("_sweep_disk", src)
        self.assertIn("sweep_if_low", src)
        # 阈值必须复用已有的 disk_min_gb，别再新造一个键
        self.assertIn("disk_min_gb", src)

    def test_protected_list_covers_memory_and_config(self):
        for name in ("state.json", "persona.json", "config.json"):
            self.assertIn(name, disk_guard.PROTECTED_NAMES)
        for name in ("memory", "memory_shared", "memory_owners"):
            self.assertTrue(any(d.endswith(name) for d in disk_guard.PROTECTED_DIRS))


class TestAtomicWriteRetry(unittest.TestCase):
    """2026-11-12 实况：`[WinError 5] 拒绝访问：state.json.tmp -> state.json`。

    Windows 上"别人短暂占着文件"很常见（杀毒、资源管理器预览、控制台），
    以前一次失败就丢一整份 state，现在要重试几轮。
    """

    def setUp(self):
        from deepseek_qq import memory

        self.memory = memory
        self.path = ROOT / "data" / "tmp" / "atomic_retry.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.real = Path.replace
        self.addCleanup(lambda: setattr(Path, "replace", self.real))
        self.addCleanup(lambda: self.path.unlink(missing_ok=True))

    def test_retries_on_permission_error(self):
        calls = {"n": 0}
        real = self.real

        def flaky(self_, target):
            if self_.suffix == ".tmp":
                calls["n"] += 1
                if calls["n"] == 1:
                    raise PermissionError(13, "拒绝访问")
            return real(self_, target)

        Path.replace = flaky
        self.memory._atomic_write(self.path, '{"a": 2}')
        self.assertIn("2", self.path.read_text(encoding="utf-8"))
        self.assertEqual(calls["n"], 2, "第一次被拒之后应该再试一次")

    def test_no_space_error_is_not_retried(self):
        calls = {"n": 0}

        def full(self_, target):
            calls["n"] += 1
            raise OSError(28, "No space left on device")

        Path.replace = full
        with self.assertRaises(OSError):
            self.memory._atomic_write(self.path, "{}")
        self.assertEqual(calls["n"], 1, "没空间重试也没用，直接抛给上层去清盘")

    def test_gives_up_after_retries(self):
        calls = {"n": 0}

        def always(self_, target):
            calls["n"] += 1
            raise PermissionError(13, "拒绝访问")

        Path.replace = always
        with self.assertRaises(PermissionError):
            self.memory._atomic_write(self.path, "{}")
        self.assertGreaterEqual(calls["n"], 3, "总得试几轮再认命")


if __name__ == "__main__":
    unittest.main(verbosity=2)
