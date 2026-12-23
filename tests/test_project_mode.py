"""阶段三：项目制——一件大事当项目干，不再一次只弄一点点。

阿明 2026-11-14 的要求："不要限制她的 token，让她能独立完成一个完整项目"。
改法不是"调大数字"，而是把四道闸换成两个机制：
    干满一段 → 存档（paused），下次调度接着干
    说做完了 → 收尾闸（计划打勾 + 测试绿），最多补 2 次

跑法：PYTHONUTF8=1 python -X utf8 tests/test_project_mode.py
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ panels/ 一起拼进来
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import project_book  # noqa: E402
from deepseek_qq.self_coder import SelfCoder  # noqa: E402


class FakeCfg:
    def __init__(self, mapping: dict) -> None:
        self.mapping = mapping

    def get(self, key: str, default=None):
        cur = self.mapping
        for part in key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


class ScriptedLLM:
    def __init__(self, steps: list[dict]) -> None:
        self.steps = steps
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        index = min(self.calls - 1, len(self.steps) - 1)
        return json.dumps(self.steps[index], ensure_ascii=False)


class MiniDev:
    """够 SelfCoder 用的最小 SelfDev 替身。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.writes: list[str] = []
        self.tests_ok = True

    def allow_code(self):
        return True

    def unrestricted(self):
        return True

    def list_files(self, pattern="deepseek_qq/*.py"):
        return ["deepseek_qq/demo.py"]

    def read(self, path, max_chars=100000):
        return "print('hi')\n"

    def write(self, path, content, reason=""):
        self.writes.append(path)
        return {"ok": True, "file": path}

    def patch(self, path, find, replace, reason=""):
        self.writes.append(path)
        return {"ok": True, "file": path}

    def mark_pending(self, note=""):
        return None

    def read_lines(self, path, start=1, end=0):
        return "print('hi')"

    def run_tests(self, scripts=None, changed=None):
        return {"ok": self.tests_ok, "results": [], "scripts": scripts or changed or []}

    def run_tests_full(self):
        return self.run_tests()

    def smoke(self, changed=None):
        return {"ok": True}

    def request_restart(self, reason=""):
        return {"ok": True, "reason": reason}


class TestProjectBook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.book = project_book.ProjectBook(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_open_sets_current_and_status(self):
        item = self.book.open("便签插件", intent="我要一个能贴桌面的便签", plan=["读代码", "写模块"])
        self.assertEqual(item["status"], "open")
        self.assertEqual(self.book.current()["id"], item["id"])
        st = self.book.status()
        self.assertEqual(st["current"]["title"], "便签插件")
        self.assertIn("计划", st["brief"])

    def test_brief_lists_plan_and_changes(self):
        item = self.book.open("便签插件", plan=["读代码", "写模块"])
        self.book.check(item["id"], 0)
        self.book.tick(item["id"], 1, "write", changed=["deepseek_qq/note.py"])
        brief = self.book.brief(self.book.get(item["id"]))
        self.assertIn("✓ 1. 读代码", brief)
        self.assertIn("note.py", brief)

    def test_gate_blocks_unfinished_plan(self):
        item = self.book.open("便签插件", plan=["读代码", "写模块"])
        gate = self.book.gate(self.book.get(item["id"]))
        self.assertFalse(gate["ok"])
        self.assertIn("计划还剩 2 条", gate["why"])

    def test_gate_blocks_done_without_tests(self):
        item = self.book.open("便签插件", plan=["写模块"])
        self.book.check(item["id"], 0)
        self.book.tick(item["id"], 1, "write", changed=["deepseek_qq/note.py"])
        gate = self.book.gate(self.book.get(item["id"]))
        self.assertFalse(gate["ok"])
        self.assertIn("测试", gate["why"])
        self.book.mark_tests(item["id"], True)
        self.assertTrue(self.book.gate(self.book.get(item["id"]))["ok"])

    def test_checkpoint_pauses_and_resumes(self):
        item = self.book.open("便签插件", plan=["写模块"])
        self.book.checkpoint(item["id"], "干了一小时", step=60)
        self.assertEqual(self.book.get(item["id"])["status"], "paused")
        self.assertEqual(self.book.current()["id"], item["id"])   # 还能接着干
        self.book.close(item["id"], summary="做完了", ok=True)
        self.assertEqual(self.book.get(item["id"])["status"], "done")
        self.assertIsNone(self.book.current())

    def test_tick_counts_tokens_and_keeps_log_bounded(self):
        item = self.book.open("便签插件")
        for i in range(410):
            self.book.tick(item["id"], i, "read", result={"ok": True}, tokens=100)
        row = self.book.get(item["id"])
        self.assertLessEqual(len(row["log"]), 400)
        self.assertEqual(row["cost"]["tokens"], 410 * 100)


class TestCoderProjectMode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "data").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _coder(self, steps, cfg=None):
        conf = {"bot": {"self_dev": {"max_steps": 0, "budget_seconds": 0,
                                     "soft_checkpoint_seconds": 3600, "done_retries": 2,
                                     "project": True, "tests": []}}}
        if cfg:
            conf["bot"]["self_dev"].update(cfg)
        dev = MiniDev(self.root)
        return SelfCoder(dev, ScriptedLLM(steps), FakeCfg(conf)), dev

    def test_zero_steps_does_not_stop_at_step_forty(self):
        # 每步内容不同：证明的是"40 步不是天花板"，不是"允许原地重复"
        steps = [{"action": "write", "path": "deepseek_qq/demo.py", "content": f"x={i}",
                  "reason": "写"} for i in range(60)]
        steps.append({"action": "done", "summary": "好了"})
        coder, dev = self._coder(steps)
        out = coder.run("把日记插件做完")
        self.assertGreaterEqual(len(dev.writes), 40)     # 40 步不是天花板
        self.assertIn("project", out)
        self.assertTrue(out["project"].startswith("pr-"))

    def test_soft_checkpoint_does_not_park_the_project(self):
        """2026-11-15 阿明：一次做完，不许做一半停一半。

        软检查点到点只提醒"继续"，**不再存档停手**。以前这个测试断言的是
        `paused=True`，而脚本里只有 5 个 write、没有 done —— 行为改掉之后它就会
        一直空转到 step_limit（实测卡了 13 分钟），这次一并修正。
        """
        steps = [{"action": "write", "path": "deepseek_qq/demo.py", "content": "x=1", "reason": "写"}] * 5
        steps.append({"action": "done", "summary": "接着做完了"})
        coder, dev = self._coder(steps, {"soft_checkpoint_seconds": 0.0001})
        out = coder.run("把日记插件做完")
        self.assertFalse(out.get("paused"))          # 不再"做一半停一半"
        self.assertEqual(out["summary"], "接着做完了")
        self.assertEqual(len(dev.writes), 5)         # 提醒之后照样把活干完了

    def test_repeat_guard_stops_spinning(self):
        """模型连着吐同一个动作 = 卡住了，别让它空转到 step_limit。"""
        steps = [{"action": "write", "path": "deepseek_qq/demo.py", "content": "x=1", "reason": "写"}]
        coder, dev = self._coder(steps, {"repeat_abort_after": 5})
        out = coder.run("把日记插件做完")
        self.assertTrue(out.get("paused"))
        self.assertIn("重复", out["summary"])
        self.assertLessEqual(len(dev.writes), 6)     # 没把 10 万步跑满

    def test_done_gate_forces_tests_then_accepts(self):
        steps = [
            {"action": "plan", "steps": ["写模块", "跑测试"]},
            {"action": "write", "path": "deepseek_qq/demo.py", "content": "x=1", "reason": "写"},
            {"action": "done", "summary": "做完了"},      # 会被闸拦下（计划没勾、没测试）
            {"action": "test"},
            {"action": "done", "summary": "真的做完了"},
        ]
        coder, _ = self._coder(steps)
        out = coder.run("把日记插件做完")
        self.assertIn("真的做完了", out["summary"])
        self.assertGreaterEqual(out.get("gate") is not None, True)

    def test_project_kept_in_state_file(self):
        steps = [{"action": "done", "summary": "好了"}]
        coder, _ = self._coder(steps)
        out = coder.run("把日记插件做完")
        path = self.root / "data" / "self_dev" / "project.json"
        self.assertTrue(path.exists())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(any(p["id"] == out["project"] for p in data["projects"]))


class TestWiring(unittest.TestCase):
    def test_configs_are_project_mode(self):
        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            conf = json.loads((ROOT / name).read_text(encoding="utf-8"))
            sd = conf["bot"]["self_dev"]
            self.assertGreater(int(sd["max_steps"]), 0, name)
            self.assertGreater(int(sd["budget_seconds"]), 0, name)
            self.assertGreater(sd["soft_checkpoint_seconds"], 0, name)
            self.assertTrue(sd["project"], name)

    def test_goals_are_project_sized(self):
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
        self.assertNotIn("只做一处低风险改进", src)
        self.assertNotIn("不要大改", src)
        self.assertIn("当一整个项目做完", src)

    def test_server_exposes_project(self):
        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        self.assertIn('"/api/project"', src)
        self.assertIn("def _project_panel", src)

    def test_command_exists(self):
        import _srchelper
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_commands.py")
        self.assertIn('("项目", "project")', src)
        self.assertIn("def _cmd_project", src)

    def test_module_registered(self):
        from deepseek_qq import subsystems

        cov = subsystems.coverage()
        self.assertEqual(cov["unregistered"], [])
        self.assertTrue(cov["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
