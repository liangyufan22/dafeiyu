"""最终版核心模块自测：态度、状态、好友频率、群主动、搜索过滤、短回复。"""

from __future__ import annotations

import sys
import tempfile
import unittest
import json
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.attitudes import Attitudes
from deepseek_qq.brain import compact_chat
from deepseek_qq.config import Config
from deepseek_qq.environment import snapshot, weather_line
from deepseek_qq.friends import FriendPlans
from deepseek_qq.group_social import GroupSocialPlans
from deepseek_qq.memory import Store
from deepseek_qq.onebot import parse_event
from deepseek_qq.persona import build_system_prompt, load_persona
from deepseek_qq import web


class FinalCoreTests(unittest.TestCase):
    def test_attitude_identity_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            att = Attitudes(Path(folder), owner_qq=1)
            att.update(2, {"warmth": 0.55, "patience": 0.55, "sharpness": 0.5, "anger": 100})
            persona = {
                "traits": {
                    "温柔": 1, "小脾气": 1, "嘴硬": 1,
                    "共情": 1, "活泼": 1, "有主见": 1,
                }
            }
            state = {
                "mood": {"valence": -1, "energy": 0},
                "human": {"energy": 0, "stress": 1, "social_battery": 0},
            }
            effective = att.effective(2, persona, state)
            self.assertLessEqual(effective["warmth"], 0.55 + 0.25 + 1e-6)
            self.assertLessEqual(effective["patience"], 0.55 + 0.30 + 1e-6)
            self.assertLessEqual(effective["sharpness"], 0.5 + 0.30 + 1e-6)
            self.assertGreaterEqual(effective["anger"], 0)
            self.assertLessEqual(effective["anger"], 100)

    def test_friend_daily_frequency(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            plans = FriendPlans(Path(folder))
            plans.update(10001, {"enabled": True, "every_days": 1, "per_day": 2, "time": "00:00"})
            self.assertTrue(plans.chat_enabled(10001))
            plans.update(10001, {"chat_enabled": False})
            self.assertFalse(plans.chat_enabled(10001))
            now = datetime(2026, 10, 24, 12, 0)
            self.assertTrue(plans.due(10001, now))
            plans.mark_sent(10001, now)
            self.assertFalse(plans.due(10001, now))
            self.assertTrue(plans.due(10001, now + timedelta(hours=3)))
            plans.mark_sent(10001, now + timedelta(hours=3))
            self.assertFalse(plans.due(10001, now + timedelta(hours=3)))
            self.assertEqual(plans.get(10001)["total"], 2)

    def test_group_social_daily_cap(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            plans = GroupSocialPlans(Path(folder))
            plans.update(20001, {"enabled": True, "max_per_day": 1, "min_gap_minutes": 10})
            now = datetime(2026, 10, 24, 12, 0)
            self.assertTrue(plans.due(20001, now))
            plans.mark_sent(20001, now)
            self.assertFalse(plans.due(20001, now + timedelta(minutes=20)))

    def test_compact_chat(self) -> None:
        text = "第一句说完了。第二句又说完了。第三句还在继续。第四句还在继续。第五句也来了。"
        short = compact_chat(text, max_chars=60)
        self.assertLessEqual(len(short), 60)
        self.assertTrue(short)

    def test_environment_semester(self) -> None:
        env = snapshot(datetime(2026, 10, 24, 21, 0), {"text": "阴", "temp": 26})
        self.assertIn("阴", weather_line(env))
        self.assertIn("26", weather_line(env))

    def test_qzone_card_gets_preview_image(self) -> None:
        card = {
            "app": "com.tencent.qzone",
            "prompt": "[QQ空间] 我发了一条说说",
            "meta": {
                "detail_1": {
                    "title": "今天的云",
                    "desc": "傍晚在江边边拍的",
                    "preview": "https://example.com/cloud.jpg",
                }
            },
        }
        event = parse_event(
            {
                "post_type": "message",
                "message_type": "private",
                "user_id": 10001,
                "message_id": "m1",
                "self_id": 10000,
                "sender": {"nickname": "阿明"},
                "message": [{"type": "json", "data": {"data": json.dumps(card, ensure_ascii=False)}}],
            }
        )
        self.assertIsNotNone(event)
        assert event is not None
        self.assertIn("今天的云", event.text)
        self.assertEqual(event.images[0]["url"], "https://example.com/cloud.jpg")

    def test_guest_prompt_hides_owner_info(self) -> None:
        cfg = Config(str((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")))
        store = Store(ROOT / "data")
        persona = load_persona(cfg.persona_path)
        text = build_system_prompt(
            persona,
            store.state,
            store.bank,
            datetime(2026, 10, 24, 21, 0),
            mode="guest",
            query="你男朋友是谁？你叫什么？",
            speaker={"name": "小夏", "id": 100020002, "is_owner": False},
        )
        for term in ("阿明", "李明", "100010001", "MX", "主人"):
            self.assertNotIn(term, text)
        # 鲸鱼娘版：人类身份词（示例大学/示例中学/示例城市）不再出现在 guest prompt 里
        for term in ("示例大学", "示例中学", "示例城市"):
            self.assertNotIn(term, text)

    def test_search_source_filter(self) -> None:
        self.assertEqual(web.source_hint("大学生实习怎么找"), "经验 攻略")
        self.assertTrue(web.is_low_value_url("https://www.hanyuguoxue.com/zidian/zi-1", "大学生实习"))
        self.assertFalse(web.is_low_value_url("https://www.hanyuguoxue.com/zidian/zi-1", "字什么意思"))
        self.assertIn("大学生", web.simplify_query("大学生实习怎么找"))

    def test_relevance_rejects_dictionary(self) -> None:
        item = {"title": "大（汉语文字）_百度百科", "description": "汉语字典", "url": "https://baike.baidu.com/item/大"}
        self.assertFalse(web.is_relevant_result(item, "大学生实习怎么找"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
