# -*- coding: utf-8 -*-
"""B 站兴趣词袋守护：知识库主题必须真的进词袋，不能静默报 AttributeError。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from deepseek_qq.brain_ticks import BrainTicksMixin  # noqa: E402
from deepseek_qq.knowledge import KnowledgeBase  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


class FakeCfg:
    def get(self, path, default=None):
        return default


class FakeStore:
    def __init__(self):
        self.state = {"learned_interests": ["原神"], "interest_boost": {"星穹铁道": {"score": 1}}}


class FakeBrain:
    def __init__(self, knowledge):
        self.persona = {}
        self.store = FakeStore()
        self.knowledge = knowledge
        self.cfg = FakeCfg()


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="feed-interests-") as td:
        kb = KnowledgeBase(Path(td))
        kb.add("兴趣", "三角洲", "FPS 游戏")
        kb.add("学习", "Python 装饰器", "装饰器语法")
        check("知识库主题可读", set(kb.knowledge_topics(limit=2)) == {"三角洲", "Python 装饰器"},
              str(kb.knowledge_topics(limit=2)))

        brain = FakeBrain(kb)
        words = BrainTicksMixin._feed_interests(brain)
        check("学到主题进了词袋", "三角洲" in words, str(words))
        check("学习主题也进了词袋", "Python 装饰器" in words, str(words))
        check("原神仍在词袋", "原神" in words, str(words))
        check("interest_boost 仍在词袋", "星穹铁道" in words, str(words))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
