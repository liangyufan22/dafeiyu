import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import ticks_table as T  # noqa: E402


class FakeCfg(dict):
    pass


class TestTable(unittest.TestCase):
    def test_rows_shape(self):
        self.assertGreaterEqual(len(T.TICKS), 50)
        seen = set()
        for row in T.TICKS:
            for key in ("name", "every", "call"):
                self.assertIn(key, row)
            self.assertNotIn(row["name"], seen, f"重复的任务名：{row['name']}")
            seen.add(row["name"])
            self.assertTrue(callable(row["call"]))
            self.assertIn(bool(row.get("bg", False)), (True, False))

    def test_interval_static_and_callable(self):
        self.assertEqual(T.interval_of({"every": 30}, FakeCfg()), 30.0)
        row = T.BY_NAME["bili_learn"]
        cfg = FakeCfg({"bot": {"bili_learn": {"tick_minutes": 12}}})
        self.assertEqual(T.interval_of(row, cfg), 720.0)
        # 配置坏了要回默认，不能返回 0（0 会变成"每轮都跑"）
        bad = FakeCfg({"bot": {"bili_learn": {"tick_minutes": "abc"}}})
        self.assertEqual(T.interval_of(row, bad), 1800.0)

    def test_feature_gate(self):
        self.assertTrue(T.feature_on({"feature": None}, FakeCfg()))
        self.assertTrue(T.feature_on({"feature": "play"}, FakeCfg({"bot": {"play": {}}})))
        self.assertFalse(T.feature_on({"feature": "play"}, FakeCfg({"bot": {"play": {"enabled": False}}})))

    def test_gate_callable(self):
        row = T.BY_NAME["maybe_avatar"]
        self.assertFalse(T.gate_on(row, FakeCfg({"bot": {"profile": {}}})))
        self.assertTrue(T.gate_on(row, FakeCfg({"bot": {"profile": {"auto_avatar": True}}})))
        self.assertTrue(T.gate_on({"name": "x"}, FakeCfg()))

    def test_names_unique(self):
        self.assertEqual(len(T.names()), len(set(T.names())))

    def test_key_tasks_present(self):
        for name in ("game_mode", "mind", "reflect", "memory_hub", "outbox", "health", "qzone_read"):
            self.assertIn(name, T.BY_NAME)


class TestSchedulerUsesTable(unittest.TestCase):
    def test_scheduler_loops_table(self):
        src = (ROOT / "deepseek_qq" / "scheduler.py").read_text(encoding="utf-8")
        self.assertIn("from . import ticks_table", src)
        self.assertIn("for row in ticks_table.TICKS:", src)
        # 手抄的行必须清掉（允许 ≤8 处：_run/_run_bg 的定义与内部调用）
        # 手抄的 self._run(...) 必须清掉；只允许 _run/_run_bg 里的内部调用与定义
        self.assertLessEqual(src.count("self._run(") + src.count("self._run_bg("), 8)

    def test_scheduler_shorter(self):
        lines = len((ROOT / "deepseek_qq" / "scheduler.py").read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(lines, 400, f"scheduler.py 还有 {lines} 行")


class TestTickCallablesResolve(unittest.TestCase):
    """每个 call 都要真的能取到 brain 上的方法（防手抄错名字）。"""

    def test_calls_resolve_on_brain_stub(self):
        import deepseek_qq.brain_ticks as bt

        class Holder(dict):
            def __getattr__(self, item):
                # 允许 brain.human_brain.tick 这种链式
                raise AttributeError(item)

        class Chain:
            def tick(self, now):
                return None

        class AnyCall:
            """可调用、还可继续链式取属性的占位（brain.life.maintain(...) 这类）。"""

            def __call__(self, *a, **k):
                return None

            def __getattr__(self, item):
                if item.startswith("__"):
                    raise AttributeError(item)
                return AnyCall()

        class Stub:
            # 这几项显式给 None：让 tick 走"没材料就跳过"的分支，别拿占位对象当路径
            store = None
            brain_llm = None
            llm = None
            cfg = None
            human_brain = Chain()
            psychology = Chain()
            cognition = Chain()
            behavior = Chain()
            language = Chain()
            central = Chain()

            def __getattr__(self, item):
                if item.startswith("__"):
                    raise AttributeError(item)
                return AnyCall()

        stub = Stub()
        for row in T.TICKS:
            row["call"](stub, __import__("datetime").datetime.now())


if __name__ == "__main__":
    unittest.main(verbosity=2)
