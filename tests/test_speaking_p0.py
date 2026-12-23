# -*- coding: utf-8 -*-
"""P0 + P1：上游错误分类 / 熔断不广播 / 日志按类别合并 / 坏了有人知道（2026-11-11）。

阿明的原话：「查一下日志，怎么全是http，大检查一下整个说话系统，不要治标不治本」
+ 「余额不用管，让大肥鱼通知我没钱了就好了」。

日志实数（11,630 行样本）：HTTP 2,883 条里 2,796 条是 403 INSUFFICIENT_BALANCE；
「熔断中」2,486 条是同一条旧错误被复制；记忆整理连续 13 小时全失败、state.json
写盘失败 15 次，控制台全绿、他没收到任何消息。这个文件钉住四件事：

1. 失败要按"再试有没有用"分类（余额不足不是抖动，停 1 小时，不是 180 秒）；
2. 熔断只报"还要停多久"，不再把旧错误原文当新错误念；
3. 同一次上游故障，不管几个模块报，日志里只留一条；
4. 坏了要说出来：余额/key/链路一直失败/磁盘/存盘，同一件事 6 小时只提一次。
"""

from __future__ import annotations

import json
import logging
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import health_watch, llm, memory, subsystems  # noqa: E402


class _ListHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.rows.append(record)


class TestClassify(unittest.TestCase):
    def test_balance_is_billing_not_transient(self):
        self.assertEqual(llm.classify_failure("HTTP 403: insufficient balance"), "billing")
        self.assertEqual(llm.classify_failure('HTTP 403: {"code":"INSUFFICIENT_BALANCE"}'), "billing")
        self.assertEqual(llm.classify_failure("余额不足，请充值"), "billing")

    def test_forbidden_without_balance_is_auth(self):
        self.assertEqual(llm.classify_failure("HTTP 403: 用户已被封禁"), "auth")
        self.assertEqual(llm.classify_failure("HTTP 401: invalid_api_key"), "auth")

    def test_request_and_rate_and_transient(self):
        self.assertEqual(llm.classify_failure("HTTP 400: bad request"), "request")
        self.assertEqual(llm.classify_failure("HTTP 422: unprocessable"), "request")
        self.assertEqual(llm.classify_failure("HTTP 429: too many requests"), "rate")
        self.assertEqual(llm.classify_failure("HTTP 502: upstream error"), "transient")
        self.assertEqual(llm.classify_failure("连接超时"), "transient")

    def test_status_argument_wins(self):
        self.assertEqual(llm.classify_failure("whatever", 403), "auth")
        self.assertEqual(llm.classify_failure("insufficient balance", 403), "billing")


class TestBreaker(unittest.TestCase):
    def setUp(self) -> None:
        llm.reset_health()

    def tearDown(self) -> None:
        llm.reset_health()

    def _fail(self, msg: str, times: int = 3) -> None:
        for _ in range(times):
            llm.note_fail(msg)

    def test_billing_cooldown_is_one_hour(self):
        self._fail("HTTP 403: insufficient balance")
        h = llm.health()
        self.assertTrue(h["breaker_open"], "余额不足连撞 3 次应该直接停")
        self.assertEqual(h["kind"], "billing")
        self.assertTrue(h["permanent"])
        self.assertGreaterEqual(h["breaker_seconds_left"], 3500, "余额不足不是 180 秒的抖动")

    def test_transient_cooldown_is_still_short(self):
        self._fail("HTTP 502: upstream service temporarily unavailable")
        h = llm.health()
        self.assertTrue(h["breaker_open"])
        self.assertEqual(h["kind"], "transient")
        self.assertLessEqual(h["breaker_seconds_left"], 180)

    def test_breaker_message_does_not_echo_old_error(self):
        self._fail("HTTP 400: this model's maximum context length is 8192 tokens")
        self.assertTrue(llm.breaker_open())
        llm._HEALTH["skip_count"] = 0
        client = _bare_client()
        with self.assertRaises(llm.LLMError) as ctx:
            client.chat([{"role": "user", "content": "hi"}], purpose="test")
        text = str(ctx.exception)
        self.assertIn("熔断", text)
        self.assertIn("分钟", text)
        self.assertNotIn("maximum context length", text, "熔断消息里不许再粘旧错误原文")
        self.assertGreaterEqual(llm.health()["skip_count"], 1)

    def test_only_one_error_line_per_class(self):
        handler = _ListHandler()
        llm.log.addHandler(handler)
        llm.log.setLevel(logging.DEBUG)
        old_level = logging.getLogger().level
        try:
            for i in range(12):
                llm.note_fail(f"HTTP 403: insufficient balance #{i}")
        finally:
            llm.log.removeHandler(handler)
            logging.getLogger().setLevel(old_level)
        errors = [r for r in handler.rows if r.levelno >= logging.ERROR]
        self.assertEqual(len(errors), 1, "同类失败只该报一条 ERROR")
        warns = [r for r in handler.rows if "连撞" in r.getMessage()]
        self.assertEqual(len(warns), 1, "第 10 次给一条汇总 WARNING")

    def test_ok_resets_and_counts_per_purpose(self):
        llm.note_fail("HTTP 502: x", purpose="mind")
        llm.note_fail("HTTP 502: x", purpose="mind")
        llm.note_fail("HTTP 502: x", purpose="reflect")
        h = llm.health()
        self.assertEqual(h["by_purpose"]["mind"]["fails"], 2)
        self.assertEqual(h["by_purpose"]["reflect"]["fails"], 1)
        llm.note_ok("mind")
        h = llm.health()
        self.assertEqual(h["fails"], 0)
        self.assertFalse(h["breaker_open"])
        self.assertEqual(h["by_purpose"]["mind"]["fails"], 0)
        self.assertTrue(h["by_purpose"]["mind"].get("last_ok_at"))


def _bare_client():
    """不联网、不读配置的假客户端：只具备 chat() 真会碰到的那些字段。

    2026-11-11 踩过的坑：`DeepSeekLLM.__new__` 出来的实例没有 `monitor`，
    `chat()` 第一行就 AttributeError；补上这几个字段才是"只测重试链"。
    """
    client = llm.DeepSeekLLM.__new__(llm.DeepSeekLLM)
    client._no_think_purposes = set()
    client.model = "deepseek-chat"
    client.api_key = "test-key"
    client.base_url = "http://127.0.0.1:1"
    client.max_tokens = 64
    client.max_prompt_chars = 24000
    client.monitor = None
    client.daily_token_budget = 0
    client.budget_bypass = False
    client.system_mode = "system"
    client.thinking = "off"
    client.reasoning_effort = "off"
    # 这三个纯函数跟"重试链"无关，直接钉住，免得为了它们还要摆更多配置
    client._merge_system = lambda messages: messages
    client._fit_messages = lambda messages: messages
    client._effort = lambda override=None: "off"
    return client


class TestJsonModeFallback(unittest.TestCase):
    """中转站不认 response_format 时，去掉它再要一次，而不是整夜 400。"""

    def setUp(self) -> None:
        llm.reset_health()

    def tearDown(self) -> None:
        llm.reset_health()

    def test_400_json_falls_back_without_response_format(self):
        client = _bare_client()
        calls: list[bool] = []

        def fake_request(messages, *, purpose="chat", json_mode=False, temperature=None,
                         max_tokens=None, effort="auto", timeout=None, prompt_chars=0,
                         json_hint=False):
            calls.append(bool(json_mode))
            if json_mode:
                raise llm.LLMError(
                    'HTTP 400: {"error":{"message":"messages must contain the word json"}}'
                )
            return '{"ok": true}'

        client._request = fake_request  # type: ignore[assignment]
        got = client.chat([{"role": "user", "content": "hi"}], purpose="reflect", json_mode=True)
        self.assertEqual(calls, [True, False], "先带 response_format 试，再不带重来")
        self.assertEqual(json.loads(got), {"ok": True})
        self.assertEqual(llm.health()["fails"], 0, "兜底成功就不该记失败")

    def test_other_400_still_fails(self):
        client = _bare_client()

        def fake_request(messages, **kwargs):
            raise llm.LLMError("HTTP 400: this model's maximum context length is 8192 tokens")

        client._request = fake_request  # type: ignore[assignment]
        with self.assertRaises(llm.LLMError):
            client.chat([{"role": "user", "content": "hi"}], purpose="reflect", json_mode=True)
        self.assertGreaterEqual(llm.health()["fails"], 1)


class TestLogThrottle(unittest.TestCase):
    """同一次上游故障，4~6 个模块各报一条 → 日志里只该留一条。"""

    def _filter(self):
        sys.path.insert(0, str(ROOT))
        from run import ThrottleFilter

        return ThrottleFilter()

    def _rec(self, name: str, msg: str, level: int = logging.WARNING) -> logging.LogRecord:
        return logging.LogRecord(name, level, __file__, 1, msg, None, None)

    def test_same_upstream_failure_merges_across_modules(self):
        flt = self._filter()
        first = flt.filter(self._rec("qqbot.brain_mind", "记忆整理失败：HTTP 502: upstream down"))
        second = flt.filter(self._rec("qqbot.memory_hub", "收拾旧记忆失败：HTTP 502: upstream down"))
        third = flt.filter(self._rec("qqbot.bili_learn", "学B站失败：HTTP 502: upstream down"))
        self.assertTrue(first)
        self.assertFalse(second, "同一类上游故障，换个模块也不该再刷一条")
        self.assertFalse(third)

    def test_different_code_is_a_different_class(self):
        flt = self._filter()
        self.assertTrue(flt.filter(self._rec("a", "HTTP 502: bad gateway")))
        self.assertTrue(flt.filter(self._rec("b", "HTTP 403: insufficient balance")))

    def test_breaker_skips_merge_into_one(self):
        flt = self._filter()
        self.assertTrue(flt.filter(self._rec("a", "记忆整理失败：上游熔断中（余额不足），还有 60 分钟才重试")))
        self.assertFalse(flt.filter(self._rec("b", "人物学习失败：上游熔断中（余额不足），还有 59 分钟才重试")))

    def test_normal_warnings_still_per_module(self):
        flt = self._filter()
        self.assertTrue(flt.filter(self._rec("mod.a", "好友列表读取失败")))
        self.assertTrue(flt.filter(self._rec("mod.b", "好友列表读取失败")),
                        "不是上游故障的告警不该被跨模块合并")

    def test_window_is_longer_than_retry_gap(self):
        flt = self._filter()
        self.assertGreaterEqual(flt.window, 300, "窗口必须大于重试间隔（约 150 秒），否则一条都合并不上")


class _FakeStore:
    def __init__(self, tmp: Path) -> None:
        self.dir = tmp
        self.state: dict = {}
        self.saves = 0

    def save_state(self) -> bool:
        self.saves += 1
        return True


class TestHealthWatch(unittest.TestCase):
    def setUp(self) -> None:
        llm.reset_health()
        self.tmp = Path(tempfile.mkdtemp(prefix="hw-"))
        self.store = _FakeStore(self.tmp)
        self.watch = health_watch.HealthWatch(
            {"disk_min_gb": 0, "repeat_hours": 6}, self.store, llm_module=llm, data_dir=self.tmp,
        )

    def tearDown(self) -> None:
        llm.reset_health()

    def test_billing_issue_and_one_notice_per_window(self):
        for _ in range(3):
            llm.note_fail("HTTP 403: insufficient balance")
        issues = self.watch.issues()
        keys = {i["key"] for i in issues}
        self.assertIn("upstream:billing", keys)
        self.assertIn("余额", [i for i in issues if i["key"] == "upstream:billing"][0]["text"])

        sent: list[str] = []
        first = self.watch.run(lambda t: sent.append(t) or True)
        self.assertEqual(first, ["upstream:billing"])
        self.assertIn("余额", sent[0])
        second = self.watch.run(lambda t: sent.append(t) or True)
        self.assertEqual(second, [], "6 小时内同一件事不许再提")

    def test_notice_can_fire_again_after_window(self):
        for _ in range(3):
            llm.note_fail("HTTP 403: insufficient balance")
        self.watch.run(lambda t: True)
        later = time.time() + 7 * 3600
        again = self.watch.run(lambda t: sent.append(t) if False else True, later)
        self.assertEqual(again, ["upstream:billing"])

    def test_recovery_is_announced_once(self):
        for _ in range(3):
            llm.note_fail("HTTP 403: insufficient balance")
        self.watch.run(lambda t: True)
        llm.reset_health()
        sent: list[str] = []
        got = self.watch.run(lambda t: sent.append(t) or True)
        self.assertIn("recovered:upstream:billing", got)
        self.assertIn("好了", sent[0])
        self.assertEqual(self.watch.run(lambda t: sent.append(t) or True), [], "好了只说一次")

    def test_stale_area_only_after_threshold(self):
        for _ in range(2):
            self.watch.report("memory_consolidate", False, "返回的不是可解析 JSON")
        self.assertEqual([i for i in self.watch.issues() if i["key"] == "area:memory_consolidate"], [])
        self.watch.report("memory_consolidate", False, "返回的不是可解析 JSON")
        hits = [i for i in self.watch.issues() if i["key"] == "area:memory_consolidate"]
        self.assertEqual(len(hits), 1)
        self.assertIn("整理记忆", hits[0]["text"])
        self.assertIn("3 次", hits[0]["text"])

    def test_recent_success_clears_stale(self):
        for _ in range(4):
            self.watch.report("people", False, "boom")
        self.watch.report("people", True)
        self.assertEqual([i for i in self.watch.issues() if i["key"] == "area:people"], [])

    def test_save_failures_and_disk_are_reported(self):
        self.store.state["save_failures"] = 3
        keys = {i["key"] for i in self.watch.issues()}
        self.assertIn("save", keys)
        self.watch.cfg["disk_min_gb"] = 10 ** 9
        keys = {i["key"] for i in self.watch.issues()}
        self.assertIn("disk", keys)

    def test_disabled_says_nothing(self):
        self.watch.cfg["enabled"] = False
        self.assertEqual(self.watch.issues(), [])
        self.assertEqual(self.watch.run(lambda t: True), [])

    def test_send_failure_does_not_mark_notified(self):
        for _ in range(3):
            llm.note_fail("HTTP 403: insufficient balance")
        self.assertEqual(self.watch.run(lambda t: False), [], "没发出去就不该记账")
        self.assertIn("upstream:billing", {i["key"] for i in self.watch.issues()})
        self.assertEqual(self.watch.run(lambda t: True), ["upstream:billing"], "下次还得再试")

    def test_shared_instance_per_store(self):
        a = health_watch.shared({"repeat_hours": 6}, self.store, llm_module=llm)
        b = health_watch.shared({"repeat_hours": 9}, self.store, llm_module=llm)
        self.assertIs(a, b, "各模块必须共用一份，否则失败计数会被算散")
        self.assertEqual(b.cfg["repeat_hours"], 9, "配置热更新要生效")


class TestSaveStateNotSilent(unittest.TestCase):
    def test_oserror_is_counted_and_cleared(self):
        tmp = Path(tempfile.mkdtemp(prefix="save-"))
        store = memory.Store(tmp, "阿明")
        real = memory._atomic_write
        calls = {"n": 0}

        def boom(path, payload):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError(28, "No space left on device")
            return real(path, payload)

        memory._atomic_write = boom  # type: ignore[assignment]
        try:
            ok = store.save_state()
            self.assertFalse(ok)
            self.assertEqual(store.state["save_failures"], 1, "写盘失败必须留下痕迹")
            ok = store.save_state()
            self.assertTrue(ok)
            self.assertEqual(store.state["save_failures"], 0, "恢复后要清零")
        finally:
            memory._atomic_write = real  # type: ignore[assignment]


class TestWiring(unittest.TestCase):
    def test_config_has_health_watch(self):
        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            block = data["bot"].get("health_watch")
            self.assertIsInstance(block, dict, f"{name} 缺 bot.health_watch")
            self.assertTrue(block.get("enabled"))
            self.assertGreaterEqual(float(block.get("repeat_hours") or 0), 1)

    def test_config_key_is_scanned_from_code(self):
        cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
        self.assertIn("bot.health_watch", subsystems.config_keys())
        report = subsystems.config_report(cfg)
        self.assertNotIn("bot.health_watch", report["missing"])

    def test_module_registered_and_scheduled(self):
        dialog = [s for s in subsystems.overview()["items"] if s.get("key") == "dialog"]
        self.assertTrue(dialog, "总览里应该有 dialog 这一格")
        self.assertIn("health_watch", dialog[0]["modules"])
        src = (ROOT / "deepseek_qq" / "scheduler.py").read_text(encoding="utf-8") + (
            ROOT / "deepseek_qq" / "ticks_table.py").read_text(encoding="utf-8")
        self.assertIn('name="health"', src)
        self.assertIn("health_tick", src)

    def test_api_route_registered(self):
        src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        self.assertIn('"/api/health"', src)
        # 2026-11-15：EXTRA_GET 改成从路由表派生的，不再手抄路径（手抄必漏）
        self.assertIn("EXTRA_GET = tuple(web_routes.ROUTES)", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
