# -*- coding: utf-8 -*-
"""从根上改的三件事，用测试钉住（2026-11-10 第二轮）。

第一轮只是把键名改对、把阈值调高——阿明的原话是「全部从根源修改，不要治标不治本」。
所以这一轮改的是「为什么会漂移」本身：

1. 子系统体检不再手抄配置键/数据路径（手抄那份必然漂移，上一轮就错了 15 处）；
   配置键改成从代码里扫出来，数据目录彻底不参与判定。
2. 发私聊前先拿好友名单比对，而不是发失败了再记账；失败分类看结构化 result 码，
   不再靠文案里有没有「请先添加对方为好友」。
3. 调度"慢"改成相对自己的间隔，而不是一个写死的秒数。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ panels/ 一起拼进来
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import friend_initiative, onebot, scheduler, subsystems  # noqa: E402

CFG_PATH = (ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")
EXAMPLE = ROOT / "config.example.json"


def _dig(cfg, path: str):
    cur = cfg
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
        if cur is None:
            return None
    return cur


class TestSubsystemRegistry(unittest.TestCase):
    """体检的真相源只能有一个：代码。"""

    def setUp(self) -> None:
        self.cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))

    def test_no_handwritten_config_lists(self) -> None:
        """登记表里不许再手写配置键——那就是会漂移的第二份真相。"""
        rows = [item["key"] for item in subsystems.all() if "config" in item]
        self.assertEqual(rows, [], f"这些子系统还手写着配置键：{rows}")

    def test_keys_are_scanned_from_code(self) -> None:
        keys = subsystems.config_keys()
        self.assertGreater(len(keys), 50, "扫出来的键太少了，正则大概没命中")
        self.assertIn("deepseek.model", keys)
        self.assertIn("bot.eq_guard", keys)
        for key, info in keys.items():
            with self.subTest(key=key):
                self.assertTrue(info["modules"], "每个键都得知道是谁在读")
                self.assertNotIn("subsystems", info["modules"], "别把体检模块自己的文档字符串算进去")

    def test_required_keys_are_all_configured(self) -> None:
        report = subsystems.config_report(self.cfg)
        self.assertEqual(report["missing"], [], "代码必需读、配置里却没有的键")
        self.assertTrue(report["ok"])

    def test_example_config_covers_required_keys(self) -> None:
        cfg = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        missing = [k for k in subsystems.config_report(cfg)["missing"]]
        self.assertEqual(missing, [], "config.example.json 要能直接拿去跑")

    def test_missing_data_dir_is_note_not_warning(self) -> None:
        """数据是"用过才有"的，没建过只算提示，整格不该变黄。"""
        with tempfile.TemporaryDirectory() as tmp:
            health = subsystems.health(self.cfg, pathlib.Path(tmp))
        for item in health["items"]:
            with self.subTest(key=item["key"]):
                self.assertEqual(item["status"], "ok", item["problems"])
                self.assertEqual(item["problems"], [])
                self.assertTrue(item["notes"], "该留一条提示")

    def test_real_data_dir_is_clean(self) -> None:
        health = subsystems.health(self.cfg, ROOT / "data")
        for item in health["items"]:
            with self.subTest(key=item["key"]):
                self.assertEqual(item["status"], "ok", item["problems"])

    def test_missing_required_key_is_a_problem(self) -> None:
        """真缺了必需键，还是要报出来（不是一味说好话）。"""
        broken = json.loads(json.dumps(self.cfg))
        broken["deepseek"].pop("model", None)
        health = subsystems.health(broken, ROOT / "data")
        kernel = next(i for i in health["items"] if i["key"] == "kernel")
        self.assertEqual(kernel["status"], "warn")
        self.assertTrue(any("deepseek.model" in p for p in kernel["problems"]), kernel["problems"])

    def test_data_dirs_do_not_affect_status(self) -> None:
        """health() 的判定里不许再读 item["data"]。"""
        src = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        body = src[src.index("def health("): src.index("def overview(")]
        self.assertNotIn('item.get("data", [])', body.split("notes.append")[0])
        self.assertNotIn("target.exists()", body)


class TestNotFriend(unittest.TestCase):
    def test_marker_list(self) -> None:
        joined = " ".join(onebot.NOT_FRIEND_MARKERS)
        self.assertIn("请先添加对方为好友", joined)

    def test_failure_code_parsing(self) -> None:
        self.assertEqual(onebot.failure_code('{"result": 16, "errMsg": "发送失败，请先添加对方为好友"}'), 16)
        self.assertEqual(onebot.failure_code('EventRet: retcode: 1200'), 1200)
        self.assertIsNone(onebot.failure_code("EventChecker Failed: NTEvent timeout"))

    def test_code_beats_wording(self) -> None:
        """文案换一种说法也认得出：只看 result 码。"""
        calls = {"n": 0}

        class Fake(onebot.OneBotClient):
            def __init__(self) -> None:
                self._offline_until = 0.0

            def call(self, action, params):  # noqa: ANN001
                calls["n"] += 1
                raise onebot.OneBotError('发送失败（文案变了也没关系）", "result": 16')

        with self.assertRaises(onebot.OneBotNotFriend):
            Fake()._call_retry("send_private_msg", {"user_id": 1, "message": []})
        self.assertEqual(calls["n"], 1, "非好友不该重试")

    def test_raises_without_retry(self) -> None:
        calls = {"n": 0}

        class Fake(onebot.OneBotClient):
            def __init__(self) -> None:
                self._offline_until = 0.0

            def call(self, action, params):  # noqa: ANN001
                calls["n"] += 1
                raise onebot.OneBotError('发送失败，请先添加对方为好友", "result": 16')

        with self.assertRaises(onebot.OneBotNotFriend):
            Fake()._call_retry("send_private_msg", {"user_id": 1, "message": []})
        self.assertEqual(calls["n"], 1, "非好友不该重试")

    def test_normal_error_still_retries(self) -> None:
        calls = {"n": 0}

        class Fake(onebot.OneBotClient):
            def __init__(self) -> None:
                self._offline_until = 0.0

            def call(self, action, params):  # noqa: ANN001
                calls["n"] += 1
                raise onebot.OneBotError("EventChecker Failed: NTEvent timeout")

        fake = Fake()
        real_sleep = onebot.time.sleep
        onebot.time.sleep = lambda *_a, **_k: None
        self.addCleanup(setattr, onebot.time, "sleep", real_sleep)
        with self.assertRaises(onebot.OneBotError):
            onebot.OneBotClient._call_retry(fake, "send_private_msg", {"user_id": 1, "message": []}, retries=1)
        self.assertEqual(calls["n"], 2, "普通失败还是要重试一次")

    def test_ticks_marks_unreachable(self) -> None:
        text = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
        self.assertIn("OneBotNotFriend", text)
        self.assertIn("mark_unreachable", text)


class TestFriendList(unittest.TestCase):
    """发之前就该知道对方加没加她。"""

    def test_is_friend_true_false_unknown(self) -> None:
        class Fake(onebot.OneBotClient):
            def __init__(self, rows=None, boom: bool = False) -> None:
                self._offline_until = 0.0
                self._rows, self._boom, self.calls = rows or [], boom, 0

            def call(self, action, params, timeout=None):  # noqa: ANN001
                self.calls += 1
                if self._boom:
                    raise onebot.OneBotError("连不上")
                return self._rows

        fake = Fake([{"user_id": 11}, {"user_id": 22}])
        self.assertTrue(fake.is_friend(11))
        self.assertFalse(fake.is_friend(33))
        self.assertIsNone(Fake(boom=True).is_friend(11), "名单取不到时说不知道，别当成不是好友")

    def test_cache_avoids_repeat_calls(self) -> None:
        class Fake(onebot.OneBotClient):
            def __init__(self) -> None:
                self._offline_until = 0.0
                self.calls = 0

            def call(self, action, params, timeout=None):  # noqa: ANN001
                self.calls += 1
                return [{"user_id": 11}]

        fake = Fake()
        fake.get_friend_list()
        fake.get_friend_list()
        self.assertEqual(fake.calls, 1, "10 分钟内不该反复打接口")
        fake.get_friend_list(cache_seconds=0)
        self.assertEqual(fake.calls, 2, "cache_seconds=0 要能强制刷新")


class _Store:
    def __init__(self) -> None:
        self.state: dict = {}


class TestUnreachableBook(unittest.TestCase):
    def test_mark_and_filter(self) -> None:
        store = _Store()
        rows = friend_initiative.FriendInitiative(pathlib.Path("data"), store=store)
        rows.mark_unreachable(900100006, why="请先添加对方为好友")
        book = rows.unreachable()
        self.assertIn(900100006, book)
        self.assertEqual(book[900100006]["tries"], 1)
        rows.mark_unreachable(900100006, why="还是不行")
        self.assertEqual(rows.unreachable()[900100006]["tries"], 2)

    def test_expires_after_two_weeks(self) -> None:
        from datetime import datetime, timedelta

        store = _Store()
        rows = friend_initiative.FriendInitiative(pathlib.Path("data"), store=store)
        old = datetime.now() - timedelta(days=20)
        rows.mark_unreachable(123, why="x", now=old)
        self.assertNotIn(123, rows.unreachable(), "隔两周要再试一次")

    def test_candidates_skip_blocked(self) -> None:
        store = _Store()
        rows = friend_initiative.FriendInitiative(pathlib.Path("data"), store=store)
        rows.mark_unreachable(222)
        friends = {222: {"name": "被删的人", "nickname": "被删的人", "last_seen": "2026-10-01T00:00:00"}}
        got = rows.candidates(friends=friends, top=8)
        self.assertNotIn(222, [c["qq"] for c in got], "发不出去的人不该再被挑中")


class TestPoolByFriendList(unittest.TestCase):
    """候选池 = 聊过的人 ∩ 好友名单：不在名单里的根本不开口。"""

    def _pool(self, friends):
        with tempfile.TemporaryDirectory() as tmp:
            base = pathlib.Path(tmp)
            hist = base / "history"
            hist.mkdir(parents=True, exist_ok=True)
            (hist / "999.jsonl").write_text(
                json.dumps({"role": "user", "text": "在吗", "ts": "2026-11-01T10:00:00"}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            rows = friend_initiative.FriendInitiative(base, store=_Store())
            return rows._pool(friends)

    def test_history_qq_dropped_when_not_in_friend_list(self) -> None:
        pool = self._pool({111: {"name": "真好友"}})
        self.assertEqual(pool, [111], "999 只在聊天记录里、不是好友，不该进候选池")

    def test_falls_back_to_history_when_list_unavailable(self) -> None:
        pool = self._pool({})
        self.assertIn(999, pool, "名单拿不到时只能退化成旧行为")


class TestSchedulerThreshold(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg_data = json.loads(CFG_PATH.read_text(encoding="utf-8"))

    def test_relative_to_own_interval(self) -> None:
        """每 5 分钟跑一次的任务，跑 20 秒不算慢；门槛应该跟着自己的间隔走。"""
        sched = scheduler.Scheduler(brain=None, store=None, cfg=_DictCfg(self.cfg_data))
        self.addCleanup(lambda: sched._pool.shutdown(wait=False))
        sched._intervals["friend_initiative"] = 300.0
        sched._intervals["mind"] = 30.0
        self.assertAlmostEqual(sched._limit_for("friend_initiative"), 240.0)
        self.assertAlmostEqual(sched._limit_for("mind"), 24.0)
        self.assertAlmostEqual(sched._limit_for("从没跑过的任务"), 8.0)

    def test_override_still_wins(self) -> None:
        data = json.loads(json.dumps(self.cfg_data))
        data["bot"]["scheduler"]["slow_overrides"] = {"bili_learn": 999}
        sched = scheduler.Scheduler(brain=None, store=None, cfg=_DictCfg(data))
        self.addCleanup(lambda: sched._pool.shutdown(wait=False))
        sched._intervals["bili_learn"] = 60.0
        self.assertAlmostEqual(sched._limit_for("bili_learn"), 999.0)

    def test_config_has_ratio(self) -> None:
        self.assertEqual(self.cfg_data["bot"]["scheduler"].get("slow_ratio"), 0.8)
        example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.assertEqual(example["bot"]["scheduler"].get("slow_ratio"), 0.8)


class _DictCfg:
    def __init__(self, data: dict) -> None:
        self.data = data

    def get(self, path: str, default=None):  # noqa: ANN001
        cur = self.data
        for part in path.split("."):
            if not isinstance(cur, dict):
                return default
            cur = cur.get(part, default)
        return cur


if __name__ == "__main__":
    unittest.main(verbosity=2)