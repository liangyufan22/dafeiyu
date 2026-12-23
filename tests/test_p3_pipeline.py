# -*- coding: utf-8 -*-
"""P3 的守护测试：群聊规则层先判、失败退避、成本面板分用途缓存、提示词拆分。

这一轮没加新模块，改的都是老模块的"怎么判、怎么退、怎么算账、怎么拼提示词"，
所以这份测试盯的是**结构**：这几条路必须还在、参数必须在这个范围里。
"""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PKG = ROOT / "deepseek_qq"


def _read(name: str) -> str:
    return __import__("_srchelper").combine(PKG / name)


class TestGroupRuleFirst(unittest.TestCase):
    """群聊判定：规则能判的别花模型（今天 107 次判断 / 41k token / 命中 0.6%）。"""

    def setUp(self) -> None:
        from deepseek_qq import brain_reply

        self.mod = brain_reply

    def _rule(self, *, mentioned=False, refs=None, is_owner=False):
        calls = []
        stub = SimpleNamespace(
            store=SimpleNamespace(state={}),
            _note_group_rule=lambda why: calls.append(why),
        )
        event = SimpleNamespace(text="哈哈", mentioned=mentioned)
        out = self.mod.BrainReplyMixin._group_rule_verdict(
            stub, event, refs or {}, is_owner=is_owner, now=datetime.now()
        )
        return out, calls

    def test_mentioned_goes_to_model(self) -> None:
        out, calls = self._rule(mentioned=True, refs={"addressed": "group"})
        self.assertIsNone(out, "被 @ 只代表可以听见，接不接交给模型看语境")
        self.assertEqual(calls, [])

    def test_addressed_to_bot_goes_to_model(self) -> None:
        out, _ = self._rule(refs={"addressed": "bot", "mentioned": True})
        self.assertIsNone(out, "被点名不强制必答，由她自己判断")

    def test_mentioned_and_someone_else_not_quiet(self) -> None:
        out, _ = self._rule(mentioned=True, refs={"addressed": "someone", "target_name": "阿三"})
        self.assertIsNone(out, "这轮也点了她，不能按‘在回别人’直接闭嘴")

    def test_someone_else_means_quiet(self) -> None:
        out, calls = self._rule(refs={"addressed": "someone", "target_name": "阿三"})
        self.assertFalse(out["speak"])
        self.assertIn("阿三", out["why"])
        self.assertEqual(calls, ["在回别人"])

    def test_stop_talking_means_quiet(self) -> None:
        out, calls = self._rule(refs={"stop_talking": True, "addressed": "group"})
        self.assertFalse(out["speak"])
        self.assertEqual(calls, ["让她别插话"])

    def test_owner_exempt_from_stop_talking(self) -> None:
        out, _ = self._rule(refs={"stop_talking": True}, is_owner=True)
        self.assertIsNone(out, "主人说话不受'别插话'限制，交给模型判")

    def test_plain_group_chatter_goes_to_model(self) -> None:
        out, calls = self._rule(refs={"addressed": "group"})
        self.assertIsNone(out, "没人点名也没指向谁的闲聊才该问模型")
        self.assertEqual(calls, [])

    def test_reply_calls_rule_first(self) -> None:
        src = _read("brain_reply.py")
        self.assertIn("self._group_rule_verdict(", src)
        body = src[src.index("self._group_rule_verdict("):]
        self.assertLess(
            body.index("self._group_rule_verdict("),
            body.index("verdict = self._group_verdict(event, history, now)")
            if "verdict = self._group_verdict(event, history, now)" in body
            else len(body),
            "规则层必须在模型之前",
        )


class TestBackoff(unittest.TestCase):
    """失败退避：1→2→4→8→16→32→60 分钟，成功清零。"""

    def setUp(self) -> None:
        from deepseek_qq.scheduler import Scheduler

        self.cls = Scheduler

    def _sched(self):
        # 用真的 Scheduler 实例（不走 __init__：那会开线程池），
        # 这样才能调到 _backoff_wait / _note_failure 这些方法本身
        obj = self.cls.__new__(self.cls)
        obj._fails = {}
        obj._retry_at = {}
        obj._backoff_skips = {}
        obj._errors = {}
        return obj

    def test_steps_are_the_agreed_ones(self) -> None:
        self.assertEqual(
            tuple(int(x) // 60 for x in self.cls.BACKOFF_STEPS),
            (1, 2, 4, 8, 16, 32, 60),
        )

    def test_wait_grows_and_caps(self) -> None:
        stub = self._sched()
        self.assertEqual(self.cls._backoff_wait(stub, 1), 60)
        self.assertEqual(self.cls._backoff_wait(stub, 3), 240)
        self.assertEqual(self.cls._backoff_wait(stub, 99), 3600, "封顶一小时")
        self.assertEqual(self.cls._backoff_wait(stub, 0), 0)

    def test_failure_sets_retry_and_success_clears(self) -> None:
        stub = self._sched()
        self.cls._note_failure(stub, "bili", RuntimeError("502"))
        self.assertEqual(stub._fails["bili"], 1)
        self.assertTrue(stub._retry_at["bili"] > datetime.now())
        self.cls._note_success(stub, "bili")
        self.assertEqual(stub._fails["bili"], 0)
        self.assertNotIn("bili", stub._retry_at)

    def test_blocked_inside_window_only(self) -> None:
        stub = self._sched()
        now = datetime.now()
        stub._retry_at["x"] = now + timedelta(seconds=30)
        self.assertTrue(self.cls._backoff_blocked(stub, "x", now))
        self.assertFalse(self.cls._backoff_blocked(stub, "x", now + timedelta(seconds=60)))
        self.assertFalse(self.cls._backoff_blocked(stub, "y", now))

    def test_status_exposes_backoff(self) -> None:
        src = _read("scheduler.py")
        for key in ('"fails"', '"retry_at"', '"backoff_skips"'):
            self.assertIn(key, src, f"面板要能看到 {key}")

    def test_run_paths_check_backoff(self) -> None:
        src = _read("scheduler.py")
        # _run 与 _run_bg 都要先看退避（用 getattr 兜住测试里的 Stub）
        self.assertGreaterEqual(src.count('getattr(self, "_backoff_blocked"'), 2,
                                "_run 和 _run_bg 都要挡")
        self.assertGreaterEqual(src.count('getattr(self, "_note_success"'), 2,
                                "两处成功都要清账")


class TestCostByPurpose(unittest.TestCase):
    """成本面板：分用途缓存命中 + 本小时一次都没命中的用途。"""

    def setUp(self) -> None:
        from deepseek_qq import server

        self.mod = server

    def test_purpose_rows_carry_cache(self) -> None:
        src = _read("server.py")
        for key in ('"cache_hit"', '"cache_miss"', '"cache_rate"', '"hour_cache_hit"'):
            self.assertIn(key, src)
        self.assertIn('"cold_purposes"', src)
        self.assertIn('"cache_by_purpose"', src)

    def test_stats_shape(self) -> None:
        data = self.mod._usage_stats(ROOT / "data", 3, 10)
        for key in ("by_purpose", "cache_by_purpose", "cold_purposes", "cache_hit", "prompt"):
            self.assertIn(key, data)
        self.assertIsInstance(data["cold_purposes"], list)
        self.assertIsInstance(data["cache_by_purpose"], list)

    def test_cold_needs_more_than_one_call(self) -> None:
        src = _read("server.py")
        self.assertIn('item["hour_calls"] >= 2', src, "偶然一次不算冷")


class TestPromptSplit(unittest.TestCase):
    """提示词拆分：易变块进用户那一句，system 只剩稳定段。"""

    def test_volatile_prefixes_cover_state_blocks(self) -> None:
        from deepseek_qq.persona import VOLATILE_PREFIXES

        for prefix in ("【记忆】", "【最近】", "【刚说过的】"[:0] or "【你刚说过的】"):
            self.assertIn(prefix, VOLATILE_PREFIXES)
        # 【此刻】故意留在 system 最末尾（人设里那句带分钟的时间），不能收进 vol，
        # 否则同一轮里会出现两个时间、还可能互相打架。
        self.assertNotIn("【此刻】", VOLATILE_PREFIXES)

    def test_split_moves_blocks_out(self) -> None:
        from datetime import datetime as dt

        from deepseek_qq.memory import Store
        from deepseek_qq.persona import build_system_prompt, load_persona

        cfg = SimpleNamespace(persona_path=(ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json"))
        persona = load_persona(cfg.persona_path)
        state = dict(Store(ROOT / "data", "阿明").state)
        now = dt.now()
        whole = build_system_prompt(persona, state, None, now, mode="chat", query="在干嘛")
        vol: list[str] = []
        split = build_system_prompt(
            persona, state, None, now, mode="chat", query="在干嘛", volatile=vol
        )
        self.assertTrue(vol, "应该至少收走一块")
        self.assertLess(len(split), len(whole), "拆完 system 必须变小")
        joined = "\n".join(vol)
        self.assertTrue(
            any(head in joined for head in ("【记忆】", "【你刚说过的】", "【你最近")),
            "动态块（记忆/刚说过的/最近在看的）要跟着用户那一句走",
        )
        # 那个带分钟的时间块必须还在 system 里，而且只此一份
        self.assertEqual(split.count("【此刻】"), 1, "时间块只留一份，别和 vol 里打架")

    def test_reply_appends_volatile_to_user(self) -> None:
        src = _read("brain_reply.py")
        self.assertIn("volatile=volatile_lines", src)
        self.assertIn("volatile_note = ", src)
        # 收进来的块必须挂在那条真正的用户消息上（seen + gap_note + query + …）
        mark = src.index('"content": seen + gap_note + query')
        tail = src[mark:mark + 700]
        self.assertIn("volatile_note", tail)

    def test_config_switch_exists(self) -> None:
        src = _read("brain_reply.py")
        self.assertIn('"volatile_to_user"', src, "要能一键关回去")


if __name__ == "__main__":
    unittest.main(verbosity=2)
