"""好友档案三条小修（2026-11-14 自主推进）的守护测试。

1. **门槛不再一刀切 25 条**：现场 597 人里 91% 从没被学过，因为 `since_learn` 最大才 24。
   现在按"值不值得学"缩放（重要的 3 条、跨群的六折）。
2. **入库前打码**：`data/memory/people/<qq>.jsonl` 是明文，手机号/邮箱/长数字不该原样躺着。
3. **导出让看全**：`export()` 以前固定 `items[:50]`，597 个人永远看不全。
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import people as pp  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="people-fix-", dir=str(ROOT / "data" / "tmp")))
        self.mem = pp.PeopleMemory(self.tmp)
        self.now = datetime(2026, 11, 14, 18, 0, 0)

    def _say(self, qq: int, text: str, *, gid: int = 1, times: int = 1, is_owner: bool = False) -> None:
        for _ in range(times):
            self.mem.observe(qq, "某人", gid, text, is_owner=is_owner, now=self.now)

    # ---------- 打码 ----------
    def test_phone_masked(self) -> None:
        out = pp.mask_sensitive("我手机 13812345678 你记一下")
        self.assertNotIn("13812345678", out)
        self.assertIn("1**********", out)

    def test_email_masked(self) -> None:
        out = pp.mask_sensitive("发到 tester@example.com 就行")
        self.assertNotIn("tester@example.com", out)
        self.assertIn("***@***", out)

    def test_normal_text_untouched(self) -> None:
        text = "今天在群里聊金铲铲，顺便说 3 点开会"
        self.assertEqual(pp.mask_sensitive(text), text)

    def test_logs_written_masked(self) -> None:
        self._say(1001, "我电话 13812345678", times=3)
        logs = self.mem._logs(1001, 10)
        joined = " ".join(str(x.get("text")) for x in logs)
        self.assertNotIn("13812345678", joined)

    # ---------- 门槛 ----------
    def test_threshold_default(self) -> None:
        # 第 9 批（F3）：默认门槛 25 → 12 —— 现场 602 人里够格的是 0 个，
        # 最高才攒到 24 条，等于"永远学不到"。
        pp.configure(None)
        self.assertEqual(self.mem._learn_threshold({}), 12)

    def test_threshold_important_and_multi_group(self) -> None:
        pp.configure(None)
        self.assertEqual(self.mem._learn_threshold({"important": True}), 3)
        self.assertEqual(self.mem._learn_threshold({"groups": {"1": {}, "2": {}}}), 7)
        self.assertEqual(self.mem._learn_threshold({"groups": {"1": {}}}), 12)

    def test_threshold_configurable(self) -> None:
        pp.configure({"bot": {"people": {"learn_threshold": 10}}})
        self.assertEqual(self.mem._learn_threshold({}), 10)
        self.assertEqual(self.mem._learn_threshold({"groups": {"1": {}, "2": {}}}), 6)
        pp.configure(None)

    def test_due_uses_threshold(self) -> None:
        pp.configure(None)
        # 5 条新发言 + 标了重要 ⇒ 3 条门槛就该轮到他
        self._say(2002, "在吗", times=5)
        with self.mem.lock:
            self.mem.people["2002"]["important"] = True
        picked = self.mem.due(self.now)
        self.assertEqual(picked, 2002)

    def test_owner_never_queued(self) -> None:
        self._say(3003, "我回来了", times=40, is_owner=True)
        self.assertIsNone(self.mem.due(self.now))

    # ---------- 导出 ----------
    def test_export_full(self) -> None:
        for i in range(60):
            self._say(90000 + i, "路过", times=4)
        full = self.mem.export(limit=0)
        self.assertEqual(full["count"], 60)
        self.assertEqual(full["shown"], 60)
        page = self.mem.export()          # 默认仍然前 50
        self.assertEqual(page["count"], 60)
        self.assertEqual(page["shown"], 50)


class TestWiring(unittest.TestCase):
    def test_run_configures_people(self) -> None:
        src = (ROOT / "run.py").read_text(encoding="utf-8")
        self.assertIn("_people.configure(cfg)", src)

    def test_server_gives_full_list(self) -> None:
        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        self.assertIn("export(limit=0)", src)

    def test_configs_have_threshold(self) -> None:
        import json
        import _adaptive_fixture

        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            node = data["bot"]["people"]
            live = _adaptive_fixture.cfg(name)
            self.assertGreaterEqual(int(live.get("bot.people.learn_threshold")), 3, name)
            self.assertGreaterEqual(int(live.get("bot.people.learn_per_day")), 3, name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
