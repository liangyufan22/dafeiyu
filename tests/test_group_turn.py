"""群聊台阶制（group_turn）的守护测试。

阿明 2026-11-06 的两句话：
  1.「有时候我@别人讲话，她也会插一句进来，以为我是在跟她聊天」
  2.「群里有人聊天的时候也会硬插」

做法：先判「现在是不是两个人在聊」，再看她处在第几档（旁听/轻搭腔/补一句/正式聊），
有人接才往上走，没人接就退回来。
"""

from __future__ import annotations

import random
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import group_turn  # noqa: E402

NOW = datetime(2026, 11, 6, 21, 0, 0)
SELF = 100000000
OWNER = 100010001
A, B = 111111, 222222


class FakeCfg(dict):
    """支持点号路径：cfg.get("bot.group_turn") 要能一层层下钻。"""

    def get(self, key, default=None):
        cur = self
        for part in str(key).split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


def cfg_with(**over):
    data = dict(group_turn.DEFAULTS)
    data.update(over)
    return FakeCfg({"bot": {"group_turn": data}})


def row(text, user_id=A, *, name="小明", minutes_ago=1.0, role="user", ats=None):
    return {
        "ts": (NOW - timedelta(minutes=minutes_ago)).isoformat(timespec="seconds"),
        "role": role,
        "text": text,
        "name": name,
        "user_id": user_id,
        "at_targets": ats or [],
    }


def circle_rows(speakers=(A, B)):
    """两个人在聊同一件事：够 min_turns、够 anchor 词。"""
    out = []
    msgs = ["今天新出的那个游戏你们玩了吗", "玩了，第二关卡了半小时",
            "第二关那个boss有点难", "我觉得还行，多试几次"]
    for i, text in enumerate(msgs):
        out.append(row(text, speakers[i % len(speakers)], name=f"群友{i % 2}", minutes_ago=10 - i))
    return out


class TestCircle(unittest.TestCase):
    def test_two_people_chatting_is_a_circle(self):
        info = group_turn.circle(circle_rows(), None, SELF, now=NOW)
        self.assertTrue(info["active"])
        self.assertEqual(len(info["speakers"]), 2)
        self.assertGreaterEqual(info["turns"], 3)
        self.assertIn("第二关", " ".join(info["anchor"]) + info["topic"])

    def test_single_person_talking_is_not_a_circle(self):
        rows = [row("在吗", A, minutes_ago=5), row("在吗在吗", A, minutes_ago=3),
                row("算了", A, minutes_ago=1)]
        info = group_turn.circle(rows, None, SELF, now=NOW)
        self.assertFalse(info["active"])

    def test_called_her_means_not_a_circle(self):
        rows = circle_rows()
        rows[-1]["at_targets"] = [SELF]
        info = group_turn.circle(rows, None, SELF, now=NOW)
        self.assertFalse(info["active"])
        self.assertTrue(info["called_her"])

    def test_her_own_lines_do_not_count(self):
        rows = circle_rows()
        rows.append(row("我也玩过", SELF, name="大肥鱼", role="assistant", minutes_ago=0.5))
        info = group_turn.circle(rows, None, SELF, now=NOW)
        self.assertNotIn(SELF, info["speakers"])

    def test_gap_measured_from_last_message(self):
        rows = [row("聊点别的", A, minutes_ago=30), row("好呀", B, minutes_ago=0.2)]
        info = group_turn.circle(rows, None, SELF, now=NOW)
        self.assertIsNotNone(info["gap"])
        self.assertLess(info["gap"], 60)


class TestDecide(unittest.TestCase):
    def setUp(self):
        self.state = {}
        self.info = group_turn.circle(circle_rows(), None, SELF, now=NOW)

    def decide(self, **kw):
        kw.setdefault("cfg", cfg_with())
        return group_turn.decide(self.info, None, state=self.state, gid=9, now=NOW, **kw)

    def test_no_circle_no_talk(self):
        out = group_turn.decide({"active": False}, None, state=self.state, gid=9, cfg=cfg_with(), now=NOW)
        self.assertFalse(out["speak"])
        self.assertIn("没有在聊", out["why"])

    def test_waits_when_they_are_still_talking(self):
        info = group_turn.circle(
            [row("这句话刚发出来", A, minutes_ago=0.05), row("嗯", B, minutes_ago=0.02)],
            None, SELF, now=NOW)
        info["active"] = True
        out = group_turn.decide(info, None, state=self.state, gid=9, cfg=cfg_with(), now=NOW)
        self.assertFalse(out["speak"])
        self.assertIn("等他们停手", out["why"])

    def test_speaks_when_there_is_a_gap(self):
        info = group_turn.circle(circle_rows(), None, SELF, now=NOW)
        info["gap"] = 40.0
        out = group_turn.decide(info, None, state=self.state, gid=9, cfg=cfg_with(step1_chance=1.0),
                                warmth=1.0, now=NOW)
        self.assertTrue(out["speak"])
        self.assertEqual(out["step"], 1)

    def test_known_fact_goes_to_step_two(self):
        info = dict(self.info, gap=0.5)
        out = group_turn.decide(info, None, state=self.state, gid=9, cfg=cfg_with(step2_chance=1.0),
                                known_hit=True, warmth=1.0, now=NOW)
        self.assertTrue(out["speak"])
        self.assertEqual(out["step"], 2)

    def test_stranger_needs_known_when_configured(self):
        info = dict(self.info, gap=40.0)
        out = group_turn.decide(info, None, state=self.state, gid=9,
                                cfg=cfg_with(step1_chance=1.0, stranger_need_known=True),
                                warmth=0.2, now=NOW)
        self.assertFalse(out["speak"])
        self.assertIn("不熟", out["why"])

    def test_stranger_allowed_after_owner_relaxed(self):
        # 概率 = step1_chance × (0.7 + 0.6×warmth)，warmth 0.2 时是 0.82，
        # 不是必然开口；这里要守的是"没有被『不熟』那道闸拦下"，所以固定随机数。
        info = dict(self.info, gap=40.0)
        out = group_turn.decide(info, None, state=self.state, gid=9,
                                cfg=cfg_with(step1_chance=1.0, stranger_need_known=False),
                                warmth=0.2, now=NOW, rng=random.Random(1))
        self.assertNotIn("不熟", out["why"])
        self.assertTrue(out["speak"])

    def test_low_battery_keeps_quiet(self):
        info = dict(self.info, gap=40.0)
        out = group_turn.decide(info, None, state=self.state, gid=9, cfg=cfg_with(step1_chance=1.0),
                                warmth=1.0, battery=0.1, now=NOW)
        self.assertFalse(out["speak"])
        self.assertIn("电量", out["why"])

    def test_hourly_cap(self):
        for _ in range(4):
            group_turn.note_spoke(self.state, 9, {"step": 1, "why": "x", "anchor": ["a"]},
                                  self.info, NOW)
        out = group_turn.decide(dict(self.info, gap=40.0), None, state=self.state, gid=9,
                                cfg=cfg_with(step1_chance=1.0, insert_per_hour=4), warmth=1.0, now=NOW)
        self.assertFalse(out["speak"])
        self.assertIn("够多", out["why"])

    def test_per_circle_cap(self):
        for _ in range(2):
            group_turn.note_spoke(self.state, 9, {"step": 1, "why": "x", "anchor": ["a"]},
                                  self.info, NOW)
        out = group_turn.decide(dict(self.info, gap=40.0), None, state=self.state, gid=9,
                                cfg=cfg_with(step1_chance=1.0, insert_per_hour=10), warmth=1.0, now=NOW)
        self.assertFalse(out["speak"])
        self.assertIn("插过话", out["why"])

    def test_disabled_never_speaks(self):
        out = group_turn.decide(dict(self.info, gap=40.0), None, state=self.state, gid=9,
                                cfg=cfg_with(enabled=False, step1_chance=1.0), warmth=1.0, now=NOW)
        self.assertFalse(out["speak"])


class TestSteps(unittest.TestCase):
    def setUp(self):
        self.state = {}

    def test_taken_goes_up_and_clears_cooldown(self):
        group_turn.note_ignored(self.state, 9, NOW, cfg_with())
        group_turn.note_ignored(self.state, 9, NOW, cfg_with())  # 两次 → 退场
        self.assertGreater(group_turn.cooling(self.state, 9, NOW), 0)
        step = group_turn.note_taken(self.state, 9, NOW)
        self.assertEqual(step, 1)
        self.assertEqual(group_turn.cooling(self.state, 9, NOW), 0.0)

    def test_ignored_steps_down_then_backs_off(self):
        self.state["group_turn"] = {"9": {"step": 2}}
        group_turn.note_ignored(self.state, 9, NOW, cfg_with())
        self.assertEqual(group_turn.step_of(self.state, 9), 1)
        self.assertGreater(group_turn.cooling(self.state, 9, NOW), 0)
        group_turn.note_ignored(self.state, 9, NOW, cfg_with())
        self.assertEqual(group_turn.step_of(self.state, 9), 0)
        # 两次没人接之后退场 30 分钟
        self.assertGreater(group_turn.cooling(self.state, 9, NOW), 25 * 60)

    def test_max_step_is_three(self):
        self.state["group_turn"] = {"9": {"step": 3}}
        self.assertEqual(group_turn.note_taken(self.state, 9, NOW), 3)

    def test_reset_circle_keeps_cooldown(self):
        self.state["group_turn"] = {"9": {"step": 2, "circle_inserts": 2}}
        group_turn.note_ignored(self.state, 9, NOW, cfg_with())
        before = group_turn.cooling(self.state, 9, NOW)
        group_turn.reset_circle(self.state, 9)
        self.assertEqual(group_turn.step_of(self.state, 9), 0)
        self.assertAlmostEqual(group_turn.cooling(self.state, 9, NOW), before)

    def test_cooling_gives_reason(self):
        group_turn.note_ignored(self.state, 9, NOW, cfg_with())
        info = group_turn.circle(circle_rows(), None, SELF, now=NOW)
        info["gap"] = 60.0
        out = group_turn.decide(info, None, state=self.state, gid=9,
                                cfg=cfg_with(step1_chance=1.0), warmth=1.0, now=NOW)
        self.assertFalse(out["speak"])
        self.assertIn("没人接", out["why"])


class TestAnchor(unittest.TestCase):
    def test_anchor_hit(self):
        self.assertTrue(group_turn.anchor_ok("第二关我也卡了半天", ["第二关", "boss"], need=1))
        self.assertFalse(group_turn.anchor_ok("我今天吃了两碗饭", ["第二关", "boss"], need=1))

    def test_no_anchor_passes(self):
        self.assertTrue(group_turn.anchor_ok("随便说说", [], need=2))


class TestHint(unittest.TestCase):
    def test_hint_says_they_are_talking(self):
        info = group_turn.circle(circle_rows(), None, SELF, now=NOW)
        text = group_turn.hint(info, {"step": 1, "speak": True, "why": "", "anchor": ["第二关"]},
                               owner_name="阿明")
        self.assertIn("不是对你说的", text)
        self.assertIn("不许提问", text)
        self.assertIn("第二关", text)

    def test_step_two_hint_mentions_supplement(self):
        info = group_turn.circle(circle_rows(), None, SELF, now=NOW)
        text = group_turn.hint(info, {"step": 2, "speak": True, "why": "", "anchor": ["第二关"]})
        self.assertIn("补一句", text)

    def test_step_zero_no_hint(self):
        self.assertEqual(group_turn.hint({}, {"step": 0}), "")


class TestSnapshot(unittest.TestCase):
    def test_snapshot_has_what_console_needs(self):
        state = {"group_turn": {"9": {"step": 1, "spoke_at": NOW.isoformat(timespec="seconds")}}}
        snap = group_turn.snapshot(state, 9, circle_rows(), self_id=SELF, cfg=cfg_with(), now=NOW)
        for key in ("step", "step_label", "active", "topic", "why", "inserts_hour",
                    "inserts_circle", "cooling_seconds", "anchor"):
            self.assertIn(key, snap)
        self.assertEqual(snap["step_label"], "轻搭腔")

    def test_settings_bad_values_do_not_crash(self):
        cfg = FakeCfg({"bot": {"group_turn": {"gap_seconds": "很多", "step1_chance": "x",
                                              "window": None, "enabled": "yes"}}})
        got = group_turn.settings(cfg)
        self.assertIsInstance(got["gap_seconds"], float)
        self.assertIsInstance(got["step1_chance"], float)
        self.assertGreaterEqual(got["window"], 2)


class TestWiring(unittest.TestCase):
    """接线层面的硬检查：漏接一处，第二天就会复发。"""

    def read(self, rel):
        return __import__("_srchelper").combine(ROOT / rel)

    def test_handlers_use_group_turn(self):
        text = self.read("deepseek_qq/brain_handlers.py")
        self.assertIn("group_turn.decide(", text)
        self.assertIn("group_turn.note_spoke(", text)
        self.assertIn("group_turn.note_taken(", text)
        self.assertIn("_group_turn_allow(", text)
        # 老的"每条消息掷骰子"必须已经没了
        self.assertNotIn('chance = float(self.cfg.get("bot.group_reply_chance", 0.15))', text)

    def test_owner_at_others_is_not_addressed(self):
        text = self.read("deepseek_qq/brain_handlers.py")
        self.assertIn("order_hit = bool(self.GROUP_ORDER.search(event.text or \"\"))", text)
        self.assertIn("event.mentioned = True\n                    addressed = True", text)

    def test_no_is_owner_exemption_left_in_reply(self):
        text = self.read("deepseek_qq/brain_reply.py")
        self.assertNotIn('and not event.mentioned and not is_owner', text)
        self.assertIn("_group_turn_pending", text)

    def test_console_has_panel_and_api(self):
        server = self.read("deepseek_qq/server.py")
        self.assertIn('"/api/group-turn"', server)
        self.assertIn("def _group_turn_panel", server)
        web = self.read("web/index.html")
        self.assertIn("view-groupturn", web)
        self.assertIn("loadGroupTurn", web)
        self.assertIn("groupturn: \"social\"", web)

    def test_config_has_block(self):
        import json
        import _adaptive_fixture

        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads(self.read(name))
            block = (data.get("bot") or {}).get("group_turn") or {}
            self.assertIn("enabled", block, name)
            self.assertIsInstance(block.get("enabled"), bool, name)
            self.assertIn("window", block, name)
            self.assertIn(block.get("window"), (8, "auto"), name)
            live = _adaptive_fixture.cfg(name)
            self.assertGreaterEqual(int(live.get("bot.group_turn.window")), 2, name)
            self.assertIn("gap_seconds", block, name)


if __name__ == "__main__":
    unittest.main(verbosity=2)