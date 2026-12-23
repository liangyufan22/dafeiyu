"""「她去哪儿找话头」的守护测试（talk_material）。

阿明 2026-11-07：
  「我其实不太喜欢她现在的说话方式……经常提一个东西」
  「她老是说她现在的状态，还有天气这些」

实测（近 7 天私聊）：主动开口 144 条里 32 条（22%）在讲天气/心情/精力，
回话 309 条只有 2.6%。病根是 `mind._build_context()` 只给时间/天气/状态，
她手上没有具体的东西可讲。这个测试守的就是"她手上得有料 + 不许拿状态当开场"。
"""

from __future__ import annotations

import json
import random
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import talk_material as tm  # noqa: E402
from deepseek_qq import variety, voice_topics  # noqa: E402

NOW = datetime(2026, 11, 7, 21, 0, 0)


class FakeStore:
    def __init__(self, data_dir: Path, state: dict):
        self.data_dir = data_dir
        self.state = state


def _mk_store(states: dict, files: dict[str, str] | None = None) -> FakeStore:
    tmp = Path(tempfile.mkdtemp(prefix="talk-mat-"))
    for rel, body in (files or {}).items():
        path = tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    return FakeStore(tmp, states)


def _cfg(**over) -> dict:
    conf = json.loads(json.dumps(tm.DEFAULT_CFG))
    conf.update(over)
    return {"bot": {"talk_material": conf}}


class TestCollectors(unittest.TestCase):
    def test_bili_card(self):
        store = _mk_store(
            {"bili_learn_log": [
                {"at": "2026-11-07T18:00:00", "bvid": "BV1ugxq6HEfH",
                 "title": "猫猫空调房", "summary": "UP主给猫做了个小空调房"},
            ]}
        )
        cards = tm.collect(NOW, store=store, cfg=_cfg())
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0].kind, "bili")
        self.assertEqual(cards[0].anchor, "BV1ugxq6HEfH")
        self.assertIn("猫猫空调房", cards[0].text)
        self.assertTrue(cards[0].topics)

    def test_old_bili_dropped(self):
        store = _mk_store(
            {"bili_learn_log": [
                {"at": "2026-10-01T18:00:00", "bvid": "BV1ugxq6HEfH", "title": "很旧的"},
            ]}
        )
        self.assertEqual(tm.collect(NOW, store=store, cfg=_cfg()), [])

    def test_game_card(self):
        row = {"at": "2026-11-07T20:00:00", "game": "2048", "score": 772,
               "detail": "合成到 512", "record": True}
        store = _mk_store({}, {"play.jsonl": json.dumps(row, ensure_ascii=False) + "\n"})
        cards = tm.collect(NOW, store=store, cfg=_cfg())
        self.assertEqual([c.kind for c in cards], ["game"])
        self.assertIn("2048", cards[0].text)

    def test_diary_card(self):
        store = _mk_store({}, {"diary/2026-11-07.md": "# 今天\n\n今天把那个短片看完了，最后一段有点想哭。\n"})
        cards = tm.collect(NOW, store=store, cfg=_cfg())
        self.assertEqual([c.kind for c in cards], ["diary"])
        self.assertTrue(cards[0].private)
        self.assertIn("想哭", cards[0].text)

    def test_code_card_skips_tests_and_failed(self):
        rows = [
            {"at": "2026-11-07T10:00:00", "action": "tests", "reason": "3 个脚本"},
            {"at": "2026-11-07T11:00:00", "action": "write_failed",
             "reason": "加了个台阶制", "extra": "traceback..."},
        ]
        body = "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n"
        store = _mk_store({}, {"self_dev/audit.jsonl": body})
        cards = tm.collect(NOW, store=store, cfg=_cfg())
        self.assertEqual(cards, [])

    def test_code_card_from_real_write(self):
        row = {"at": "2026-11-07T11:00:00", "action": "write",
               "reason": "加了个台阶制", "extra": "1200 字符"}
        store = _mk_store({}, {"self_dev/audit.jsonl": json.dumps(row, ensure_ascii=False) + "\n"})
        cards = tm.collect(NOW, store=store, cfg=_cfg())
        self.assertEqual([c.kind for c in cards], ["code"])
        self.assertIn("台阶制", cards[0].text)

    def test_book_card_requires_real_file(self):
        # 2026-11-27：主人核实没装《龙族》电子版。
        # 只有 persona 写“正在读”不算，书库里必须真有 current + parsed 文件。
        store = _mk_store({})
        cards = tm.collect(NOW, store=store, cfg=_cfg(), persona={"reading": {"current": "《龙族》"}})
        self.assertEqual(cards, [])

    def test_book_card_from_library(self):
        index = {
            "current_id": "b1",
            "books": [{
                "id": "b1", "title": "龙族",
                "chapters_path": "parsed/b1.json",
                "last_read_at": "2026-11-07T19:30:00",
            }],
        }
        store = _mk_store({}, {
            "books/index.json": json.dumps(index, ensure_ascii=False),
            "books/parsed/b1.json": '{"chapters": []}',
        })
        cards = tm.collect(NOW, store=store, cfg=_cfg())
        self.assertEqual([c.kind for c in cards], ["book"])
        self.assertIn("龙族", cards[0].text)
        self.assertNotIn("重读", cards[0].text)

    def test_group_card(self):
        line = {"ts": "2026-11-07T20:30:00", "role": "user", "name": "阿赖",
                "text": "我今天把车修好了，花了一千二"}
        body = json.dumps(line, ensure_ascii=False) + "\n"
        store = _mk_store({}, {"groups/123.jsonl": body})
        cards = tm.collect(NOW, store=store, cfg=_cfg())
        self.assertEqual([c.kind for c in cards], ["group"])
        self.assertIn("修好了", cards[0].text)

    def test_group_card_ignores_noise(self):
        line = {"ts": "2026-11-07T20:30:00", "role": "user", "name": "阿赖",
                "text": "哈哈哈哈哈"}
        body = json.dumps(line, ensure_ascii=False) + "\n"
        store = _mk_store({}, {"groups/123.jsonl": body})
        self.assertEqual(tm.collect(NOW, store=store, cfg=_cfg()), [])

    def test_promise_card(self):
        store = _mk_store({"reminders": [{"text": "周日陪他看那部电影", "at": "2026-11-07T09:00:00"}]})
        cards = tm.collect(NOW, store=store, cfg=_cfg())
        self.assertEqual([c.kind for c in cards], ["promise"])
        self.assertIn("电影", cards[0].text)

    def test_sources_switch_off(self):
        store = _mk_store({"bili_learn_log": [
            {"at": "2026-11-07T18:00:00", "bvid": "BV1", "title": "x", "summary": "y"},
        ]})
        conf = _cfg()
        conf["bot"]["talk_material"]["sources"]["bili"] = False
        self.assertEqual(tm.collect(NOW, store=store, cfg=conf), [])

    def test_disabled_returns_nothing(self):
        store = _mk_store({"bili_learn_log": [
            {"at": "2026-11-07T18:00:00", "bvid": "BV1", "title": "x", "summary": "y"},
        ]})
        self.assertEqual(tm.collect(NOW, store=store, cfg=_cfg(enabled=False)), [])

    def test_broken_source_does_not_kill_others(self):
        store = _mk_store({}, {"play.jsonl": "{不是 json}\n"})
        store.state["bili_learn_log"] = [
            {"at": "2026-11-07T18:00:00", "bvid": "BV1", "title": "留着", "summary": "这条得留下"},
        ]
        cards = tm.collect(NOW, store=store, cfg=_cfg())
        self.assertEqual([c.kind for c in cards], ["bili"])

    def test_dedupe_same_anchor(self):
        row = {"at": "2026-11-07T18:00:00", "bvid": "BV1", "title": "同一个", "summary": "两遍"}
        store = _mk_store({"bili_learn_log": [row, dict(row)]})
        self.assertEqual(len(tm.collect(NOW, store=store, cfg=_cfg())), 1)


class TestPick(unittest.TestCase):
    def _cards(self) -> list[tm.Material]:
        return [
            tm.Material("b1", "bili", "《猫猫空调房》给猫做了个小空调房", ts="2026-11-07T18:00:00"),
            tm.Material("b2", "bili", "《猫猫空调房》UP主讲猫怎么避暑", ts="2026-11-07T18:10:00"),
            tm.Material("d1", "diary", "我在日记里写了今天看完短片想哭", ts="2026-11-07T12:00:00", private=True),
            tm.Material("g1", "game", "刚才自己玩了局 2048，合成到 512", ts="2026-11-07T20:00:00"),
        ]

    def test_picks_k(self):
        picked = tm.pick(self._cards(), NOW, state={}, cfg=_cfg(), rng=random.Random(0))
        self.assertEqual(len(picked), 3)

    def test_mmr_avoids_two_same_topic(self):
        for seed in range(8):
            picked = tm.pick(self._cards(), NOW, state={}, cfg=_cfg(k=2), rng=random.Random(seed))
            kinds = [c.kind for c in picked]
            self.assertNotEqual(kinds.count("bili"), 2, "两个 B 站同题不该同时进前两条")

    def test_anchor_cooldown(self):
        state: dict = {}
        cards = self._cards()
        tm.mark_used(state, [cards[0]], NOW)
        picked = tm.pick(cards, NOW + timedelta(hours=2), state=state, cfg=_cfg(), rng=random.Random(0))
        self.assertNotIn("b1", [c.anchor for c in picked])

    def test_anchor_returns_after_cooldown(self):
        state: dict = {}
        cards = self._cards()
        tm.mark_used(state, [cards[0]], NOW)
        self.assertIn("b1", tm.used_anchors(state, NOW + timedelta(minutes=30)))
        self.assertNotIn("b1", tm.used_anchors(state, NOW + timedelta(hours=30)))

    def test_explore_can_pick_new_kind(self):
        state: dict = {}
        cards = self._cards()
        # dii/game 都刚用过 → 冷却种类靠后，但 ε 探索仍可能挑到
        tm.mark_used(state, [cards[2], cards[3]], NOW)
        picked = tm.pick(cards, NOW, state=state, cfg=_cfg(explore_eps=1.0), k=1,
                         rng=random.Random(1))
        self.assertEqual(len(picked), 1)

    def test_empty_pool(self):
        self.assertEqual(tm.pick([], NOW, state={}, cfg=_cfg()), [])

    def test_prompt_block_mentions_concrete(self):
        cards = [tm.Material("b1", "bili", "《猫猫空调房》给猫做了个小空调房", ts="2026-11-07T18:00:00")]
        block = tm.prompt_block(cards, NOW)
        self.assertIn("【你今天真的接触过这些】", block)
        self.assertIn("猫猫空调房", block)
        self.assertIn("别报天气", block)
        self.assertEqual(tm.prompt_block([], NOW), "")

    def test_line_has_kind_and_ago(self):
        card = tm.Material("b1", "bili", "《猫猫空调房》", ts="2026-11-07T18:00:00")
        line = card.line(NOW)
        self.assertIn("B站", line)
        self.assertIn("3 小时前", line)


class TestStats(unittest.TestCase):
    def test_note_sent_creates_pending(self):
        state: dict = {}
        cards = [tm.Material("b1", "bili", "《猫猫空调房》", ts="2026-11-07T18:00:00")]
        tm.note_sent(state, "看完那个猫猫空调房我笑死", cards, NOW)
        self.assertEqual(state[tm.STAT_KEY]["pending"]["kinds"], ["bili"])
        self.assertIn("b1", tm.used_anchors(state, NOW))

    def test_reply_marks_answered(self):
        state: dict = {}
        cards = [tm.Material("b1", "bili", "《猫猫空调房》", ts="2026-11-07T18:00:00")]
        tm.note_sent(state, "猫猫空调房笑死", cards, NOW)
        self.assertTrue(tm.note_owner_reply(state, NOW + timedelta(minutes=5)))
        self.assertTrue(state[tm.STAT_KEY]["items"][-1]["replied"])
        self.assertEqual(tm.stats(state, NOW)["replied"], 1)

    def test_late_reply_is_not_counted(self):
        state: dict = {}
        tm.note_sent(state, "猫猫空调房笑死", [], NOW)
        self.assertFalse(tm.note_owner_reply(state, NOW + timedelta(hours=3)))
        self.assertNotIn("pending", state[tm.STAT_KEY])

    def test_reply_without_pending(self):
        self.assertFalse(tm.note_owner_reply({}, NOW))

    def test_kind_rates_use_prior_until_enough(self):
        state: dict = {}
        tm.note_sent(state, "a", [tm.Material("b1", "bili", "x", ts="")], NOW)
        rates = tm.kind_rates(state, NOW)
        self.assertAlmostEqual(rates["bili"]["rate"], tm.KIND_PRIOR["bili"])

    def test_stats_payload(self):
        state: dict = {}
        tm.note_sent(state, "猫猫空调房", [tm.Material("b1", "bili", "x", ts="")], NOW)
        tm.note_owner_reply(state, NOW + timedelta(minutes=2))
        payload = tm.stats(state, NOW)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["reply_rate"], 100.0)
        self.assertEqual(payload["recent"][0]["kind"], "bili")

    def test_used_log_is_capped(self):
        state: dict = {}
        for i in range(tm.MAX_USED + 30):
            tm.mark_used(state, [tm.Material(f"a{i}", "bili", "x", ts="")], NOW)
        self.assertEqual(len(state[tm.USED_KEY]), tm.MAX_USED)


class TestVarietyGuards(unittest.TestCase):
    def test_anchor_used_within_24h(self):
        state: dict = {}
        variety.note("猫猫空调房那个视频好可爱", state, NOW, anchor="BV1", kind="bili")
        self.assertTrue(variety.anchor_used("BV1", state, NOW + timedelta(hours=3)))
        self.assertFalse(variety.anchor_used("BV1", state, NOW + timedelta(hours=30)))

    def test_topic_conflict_catches_same_thing_new_words(self):
        state: dict = {}
        variety.note("外面下毛毛雨了，湿漉漉的怪烦人", state, NOW)
        hit = variety.topic_conflict("又下毛毛雨了，地上全是水", state, NOW + timedelta(hours=6))
        self.assertTrue(hit)

    def test_topic_conflict_allows_different_topic(self):
        state: dict = {}
        variety.note("外面下毛毛雨了，湿漉漉的怪烦人", state, NOW)
        self.assertEqual(
            variety.topic_conflict("我把那个猫猫空调房看完了，笑死", state, NOW + timedelta(hours=6)),
            "",
        )

    def test_topic_conflict_ignores_short(self):
        state: dict = {}
        variety.note("下毛毛雨了湿漉漉的怪烦人", state, NOW)
        self.assertEqual(variety.topic_conflict("下雨", state, NOW), "")


class TestStateOpener(unittest.TestCase):
    def test_weather_opener_flagged(self):
        self.assertTrue(voice_topics.is_state_opener("下毛毛雨了诶，这个点你那边吃上没"))

    def test_status_opener_flagged(self):
        self.assertTrue(voice_topics.is_state_opener("我困得鱼鳍都软了，你在干嘛"))
        self.assertTrue(voice_topics.is_state_opener("几点了呀，你还不睡"))

    def test_concrete_opener_ok(self):
        self.assertFalse(voice_topics.is_state_opener("我把那个猫猫空调房看完了，笑死"))

    def test_weather_later_in_sentence_ok(self):
        """天气出现在后半句不算"拿天气当开场"。"""
        self.assertFalse(
            voice_topics.is_state_opener("那个猫猫空调房真有用，外面这么热猫肯定舒服")
        )

    def test_weather_only(self):
        self.assertTrue(voice_topics.is_weather_only("今天晴，25度"))
        self.assertFalse(voice_topics.is_weather_only("今天晴，我把空调房那个视频看完了"))

    def test_topics_extract_title_and_ascii(self):
        tags = voice_topics.topics_of("《猫猫空调房》里提到 BV1ugxq6HEfH 和 2048")
        self.assertIn("猫猫空调房", tags)
        self.assertTrue(any("2048" in t for t in tags))

    def test_overlap(self):
        a = "外面下毛毛雨了，湿漉漉的"
        b = "又下毛毛雨了，地上湿漉漉"
        self.assertGreater(voice_topics.overlap(a, b), 0.3)
        self.assertLess(voice_topics.overlap(a, "猫猫空调房看完笑死"), 0.2)


if __name__ == "__main__":
    unittest.main(verbosity=2)