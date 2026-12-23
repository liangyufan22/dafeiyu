"""机器味自检（C-3）测试。"""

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
sys.path.insert(0, str(ROOT))

sys.path.insert(0, str(ROOT / "tools"))
import group_trace_check as gtc  # noqa: E402

NOW = datetime(2026, 11, 14, 21, 0, 0)


def _row(at: datetime, text: str, *, role: str = "assistant", uid: int = 100000000) -> dict:
    return {"ts": at.isoformat(timespec="seconds"), "role": role, "text": text,
            "user_id": uid, "name": "大肥鱼" if role == "assistant" else "群友"}


def _write_group(root: Path, gid: str, rows: list[dict]) -> Path:
    folder = root / "groups"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{gid}.jsonl"
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


class TestMetrics(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(gtc.metrics([])["count"], 0)

    def test_fast_reply(self):
        rows = [
            _row(NOW, "嗯"),
            _row(NOW + timedelta(seconds=2), "在的"),
            _row(NOW + timedelta(seconds=600), "后来呢"),
        ]
        got = gtc.metrics(rows)
        self.assertAlmostEqual(got["fast"], 1 / 3, places=3)

    def test_long_needs_two_sentences(self):
        rows = [_row(NOW, "一" * 80), _row(NOW + timedelta(minutes=5), "好。" * 40)]
        got = gtc.metrics(rows)
        self.assertAlmostEqual(got["long"], 0.5, places=3)

    def test_marks_count_kaomoji_and_bang(self):
        rows = [_row(NOW, "好耶! (๑>؂<๑)"), _row(NOW + timedelta(minutes=5), "嗯")]
        got = gtc.metrics(rows)
        self.assertGreaterEqual(got["marks"], 0.5)

    def test_clock_rate(self):
        rows = [_row(datetime(2026, 11, 14, 21, 0), "整点"), _row(datetime(2026, 11, 14, 21, 7), "不整点")]
        got = gtc.metrics(rows)
        self.assertAlmostEqual(got["clock"], 0.5, places=3)

    def test_burst_is_per_person(self):
        """连发必须按人算：群里三个人各说一句不算连发（以前会算成 100%）。"""
        rows = [
            _row(NOW, "甲", role="user", uid=1),
            _row(NOW + timedelta(seconds=3), "乙", role="user", uid=2),
            _row(NOW + timedelta(seconds=6), "丙", role="user", uid=3),
        ]
        self.assertEqual(gtc.metrics(rows)["burst"], 0)

    def test_burst_same_person(self):
        rows = [_row(NOW + timedelta(seconds=i * 5), f"第{i}句") for i in range(3)]
        self.assertGreater(gtc.metrics(rows)["burst"], 0)


class TestVerdict(unittest.TestCase):
    def test_relative_to_human(self):
        """比活人高 1.5 倍以上才算偏机器；只超绝对门槛、活人一样高的不算。"""
        mine = {"count": 10, "fast": 0.30, "long": 0.0, "marks": 0.02, "clock": 0.01, "burst": 0.30}
        human = {"count": 10, "fast": 0.25, "long": 0.0, "marks": 0.05, "clock": 0.01, "burst": 0.25}
        rows = gtc._verdict(mine, human)
        flags = [r["key"] for r in rows if r["over"]]
        self.assertEqual(flags, [])

    def test_marks_way_over(self):
        mine = {"count": 10, "fast": 0.0, "long": 0.0, "marks": 0.60, "clock": 0.0, "burst": 0.0}
        human = {"count": 10, "fast": 0.0, "long": 0.0, "marks": 0.04, "clock": 0.0, "burst": 0.0}
        rows = {r["key"]: r for r in gtc._verdict(mine, human)}
        self.assertTrue(rows["marks"]["over"])
        self.assertTrue(rows["marks"]["worse_than_human"])


class TestCheck(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fish-trace-", dir=str(ROOT / "data" / "tmp")))

    def test_her_vs_them(self):
        rows = []
        for i in range(5):
            rows.append(_row(NOW + timedelta(minutes=i * 10), "好耶! (๑>؂<๑) 今天也在"))
            rows.append(_row(NOW + timedelta(minutes=i * 10, seconds=30), "嗯", role="user", uid=9))
        _write_group(self.tmp, "123456", rows)
        got = gtc.check(days=7, data_dir=self.tmp, now=NOW)
        self.assertTrue(got["ok"])
        self.assertEqual(got["groups"], 1)
        self.assertEqual(got["mine"]["count"], 5)
        self.assertEqual(got["human"]["count"], 5)
        self.assertGreater(got["mine"]["marks"], got["human"]["marks"])
        self.assertTrue(got["rows"])

    def test_group_filter_and_empty(self):
        _write_group(self.tmp, "111", [_row(NOW, "嗯")])
        got = gtc.check(days=7, group="222", data_dir=self.tmp, now=NOW)
        self.assertEqual(got["mine"]["count"], 0)
        self.assertEqual(got["rows"], [])
        self.assertIn("像人", got["verdict"])

    def test_window_excludes_old(self):
        _write_group(self.tmp, "111", [_row(NOW - timedelta(days=30), "老消息")])
        got = gtc.check(days=7, data_dir=self.tmp, now=NOW)
        self.assertEqual(got["mine"]["count"], 0)

    def test_report_text(self):
        _write_group(self.tmp, "111", [_row(NOW, "好耶!")])
        got = gtc.check(days=7, data_dir=self.tmp, now=NOW)
        text = gtc.report_text(got)
        self.assertIn("机器味自检", text)
        self.assertIn("符号率", text)
        self.assertIn("| 指标 |", text)


class TestWiring(unittest.TestCase):
    def test_scheduler_registers_tick(self):
        src = (ROOT / "deepseek_qq" / "scheduler.py").read_text(encoding="utf-8") + (
            ROOT / "deepseek_qq" / "ticks_table.py").read_text(encoding="utf-8")
        self.assertIn('name="group_trace"', src)
        self.assertIn("group_trace_tick", src)

    def test_tick_exists_and_zero_token(self):
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
        self.assertIn("def group_trace_tick", src)
        self.assertIn('turn_trace.note("group_trace"', src)
        body = src[src.index("def group_trace_tick"):src.index("def group_trace_tick") + 2400]
        self.assertIn('bot.social.trace', body)
        self.assertNotIn("llm.chat(", body)

    def test_server_route(self):
        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        self.assertIn('"/api/group-trace",', src)
        self.assertIn("def _group_trace_panel", src)

    def test_subsystems_registered(self):
        """自检工具在 `tools/`，不算 `deepseek_qq` 模块；这里只要求体检不因此报错。"""
        from deepseek_qq import subsystems

        cov = subsystems.coverage()
        self.assertTrue(cov["ok"], cov)
        self.assertEqual(cov["missing"], [])

    def test_config_keys(self):
        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            trace = (data["bot"].get("social") or {}).get("trace") or {}
            self.assertTrue(trace.get("enabled"))
            self.assertGreaterEqual(int(trace.get("days", 0)), 1)

    def test_guard_kaomoji_less_in_group(self):
        src = (ROOT / "deepseek_qq" / "voice_guard.py").read_text(encoding="utf-8")
        self.assertIn("max_kaomoji_group", src)
        self.assertIn('where == "group"', src)
        reply = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
        # 第 5 批之后 _maybe_kaomoji 搬进 reply_bubbles.py，两边一起看
        bubbles = (ROOT / "deepseek_qq" / "reply_bubbles.py").read_text(encoding="utf-8")
        self.assertIn("kaomoji_group_factor", reply + bubbles)


if __name__ == "__main__":
    unittest.main(verbosity=2)
