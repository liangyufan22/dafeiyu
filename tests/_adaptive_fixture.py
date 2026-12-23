# -*- coding: utf-8 -*-
"""测试用的自适应配置夹具。

config.json 里的行为键现在是 "auto"（运行时由 adaptive 投影）。旧测试如果
直接 json.loads 再 int()/float()，会拿到字符串。这里给一个统一的解析入口：
绑定一个固定的假 state，再走 Config.get，得到当前状态下的真实数值。

用法：
    from _adaptive_fixture import cfg, value
    c = cfg("config.json")
    assert value("bot.proactive.max_per_day") > 0
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


class _Store:
    """固定状态：不依赖线上 data/，让测试结果可复现。"""

    def __init__(self) -> None:
        now = datetime.now()
        self.state: dict[str, Any] = {
            "human": {
                "energy": 0.78,
                "social_battery": 0.62,
                "stress": 0.24,
                "relationship_depth": 0.72,
            },
            "mood": {"valence": 0.18, "energy": 0.78},
            "psychology": {"anxiety": 0.22},
            "drives": {
                "levels": {
                    "affiliation": 0.55,
                    "curiosity": 0.48,
                    "expression": 0.42,
                    "competence": 0.36,
                    "rest": 0.30,
                }
            },
            "soc": {
                "group_engaged": {
                    "10001": (now - timedelta(minutes=8)).isoformat(timespec="seconds"),
                    "10002": (now - timedelta(minutes=20)).isoformat(timespec="seconds"),
                }
            },
            "last_user_at": (now - timedelta(minutes=25)).isoformat(timespec="seconds"),
            "sleep": {"active": False},
            "prompt_stats": {"total": 12000},
            "unanswered_proactive": 0,
        }

    def save_state(self) -> None:
        return None


def cfg(name: str = "config.json"):
    from deepseek_qq import adaptive
    from deepseek_qq.config import Config

    path = ROOT / name
    if name == "config.json" and not path.exists():
        path = ROOT / "config.example.json"
    c = Config(path)
    adaptive.bind(_Store(), c)
    return c


def value(key: str, default: Any = None) -> Any:
    return cfg().get(key, default)
