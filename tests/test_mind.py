# -*- coding: utf-8 -*-
"""意识循环（mind）的离线单测：念头、目标、行动边界。

    python tests/test_mind.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.memory import Store  # noqa: E402
from deepseek_qq.mind import Mind  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


class FakeCfg:
    def __init__(self, mind: dict | None = None, quiet: list[str] | None = None):
        self.mind = mind if mind is not None else {
            "enabled": True, "interval_minutes": 12, "max_acts_per_day": 2, "min_gap_minutes": 45
        }
        self.quiet = quiet or []

    def get(self, dotted: str, default=None):
        if dotted == "bot.mind":
            return self.mind
        if dotted == "bot.proactive.quiet_hours":
            return self.quiet
        return default


class FakeLLM:
    def __init__(self, payload: dict):
        self.payload = payload
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        return json.dumps(self.payload, ensure_ascii=False)


def make(tmp: Path, payload: dict, mind_cfg: dict | None = None, quiet: list[str] | None = None):
    store = Store(tmp)
    store.state["owner_qq"] = 10001
    store.state["last_user_at"] = (datetime.now() - timedelta(minutes=30)).isoformat(timespec="seconds")
    llm = FakeLLM(payload)
    mind = Mind(store, llm, FakeCfg(mind_cfg, quiet), log_path=tmp / "mind.jsonl")
    return store, llm, mind


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="mind-"))
    try:
        payload = {
            "thoughts": ["他今天怎么这么晚还没消息", "有点想问他吃饭没"],
            "mood": "有点闷",
            "goals": [{"text": "问问他为什么这么晚", "urge": 0.8, "why": "担心", "kind": "care"}],
            "act": {"do": "none", "reason": "现在问太像查岗"},
        }
        store, llm, mind = make(tmp, payload)

        # 1. 想法流与情绪
        result = mind.tick(force=True)
        check("意识循环跑通", result.get("ok") is True, str(result)[:80])
        check("产生了念头", len(mind.thoughts()) == 2, str(mind.thoughts()))
        check("记下了情绪", mind.state().get("mood") == "有点闷")
        check("目标被收下", len(mind.goals()) == 1 and mind.goals()[0]["urge"] == 0.8)

        # 2. 决定 none 就不做
        check("她说不做就不做", (result.get("decision") or {}).get("do") == "none")
        check("没发消息", "sent" not in result)

        # 3. 注入对话的提示块
        block = mind.prompt_block()
        check("想法能注入对话",
              "有点闷" in block and "想着" in block and "惦记" in block, block[:80])

        # 4. 目标去重 + 上限
        again = {
            "thoughts": ["再想一遍"],
            "goals": [
                {"text": "问问他为什么这么晚", "urge": 0.9},
                {"text": "把上次没看完的书看完", "urge": 0.6},
                {"text": "查一下明天的课", "urge": 0.4},
                {"text": "买牙膏", "urge": 0.1},
            ],
            "act": {"do": "none"},
        }
        mind.llm.payload = again
        mind.tick(force=True)
        texts = [g["text"] for g in mind.goals()]
        check("重复目标不重复添加", len(texts) == len(set(texts)), str(texts))
        check("目标有上限", len(texts) <= 6, str(len(texts)))

        # 4b. 游戏目标换说法也要归到同一话题，不能把 2048 拆成四五条
        store, llm, mind = make(tmp / "g", payload)
        st = mind.state()
        st["goals"] = [
            {"text": "把2048的蛇形阵摆法真学会，别再到128就乱", "urge": 0.85, "kind": "curiosity"},
            {"text": "把2048蛇形阵的摆底练到不靠运气", "urge": 0.85, "kind": "curiosity"},
            {"text": "把 128 之后阵型乱的补救练成手上的肌肉记忆", "urge": 0.75, "kind": "competence"},
            {"text": "把老林那条线和结局弄明白", "urge": 0.85, "kind": "curiosity"},
        ]
        mind._merge_goals([], datetime.now())
        game_goals = [g for g in mind.goals() if "2048" in g["text"] or "128" in g["text"]]
        check("2048目标换说法也只留一条", len(game_goals) == 1,
              str([g["text"] for g in mind.goals()]))
        check("其它目标没被游戏挤掉", any("老林" in g["text"] for g in mind.goals()),
              str([g["text"] for g in mind.goals()]))

        st["thoughts"] = [
            "又开一局还是卡在128",
            "搜蛇形阵搜出个讲主板电路的",
            "憋着火更烦，说出来又能怎样",
            "看完了《三英战吕布》",
        ]
        block = mind.prompt_block()
        check("提示词里的游戏目标最多一条", block.count("2048") <= 1, block[:300])
        check("有别的目标时提示词不主动提游戏",
              "2048" not in block and "蛇形阵" not in block and "128" not in block, block[:300])
        check("提示词念头不只游戏", "三英战吕布" in block, block[:300])
        block2 = mind.prompt_block()
        check("同一话题不会连续霸屏", "2048" not in block2, block2[:300])
        # 只有游戏时仍允许留一条，别把她压成没想法；但不能把同一局拆成几条。
        st["goals"] = [{"text": "把2048蛇形阵练明白", "urge": 0.9, "kind": "curiosity"}]
        st["thoughts"] = ["又卡在128了", "蛇形阵一摆就乱"]
        only_game = mind.prompt_block()
        check("只剩游戏时最多留一条", only_game.count("2048") <= 1, only_game[:300])

        # 5. 静默时段不发
        store, llm, mind = make(tmp / "q", payload, quiet=[str(datetime.now().hour)])
        mind.llm.payload = {
            "thoughts": ["想说点啥"],
            "act": {"do": "message", "message": "你在干嘛呀，理我一下", "reason": "想他"},
        }
        res = mind.tick(force=True)
        check("静默时段压住不发", (res.get("decision") or {}).get("do") == "none",
              str(res.get("decision"))[:80])

        # 6. 允许时就放行，且受每日上限
        store, llm, mind = make(tmp / "a", payload, mind_cfg={
            "enabled": True, "interval_minutes": 0, "max_acts_per_day": 1, "min_gap_minutes": 0
        })
        mind.llm.payload = {
            "thoughts": ["想问问他膝盖好点没"],
            "act": {"do": "message", "message": "你膝盖好点没，别硬撑着", "reason": "记着他膝盖疼"},
        }
        first = mind.tick(force=True)
        check("允许时放行", (first.get("decision") or {}).get("do") == "message",
              str(first.get("decision"))[:80])
        second = mind.tick(force=True)
        check("到日上限就压住", (second.get("decision") or {}).get("do") == "none",
              str(second.get("decision"))[:80])

        # 7. 睡觉时不发
        store, llm, mind = make(tmp / "s", payload, mind_cfg={
            "enabled": True, "interval_minutes": 0, "max_acts_per_day": 3, "min_gap_minutes": 0
        })
        store.state["sleep"] = {"active": True}
        mind.llm.payload = {"thoughts": ["睡不着"], "act": {"do": "message", "message": "睡了吗"}}
        res = mind.tick(force=True)
        check("睡觉时压住不发", (res.get("decision") or {}).get("do") == "none", str(res.get("decision"))[:60])

        # 8. 观测接口
        snap = mind.snapshot()
        check("快照字段齐全",
              {"enabled", "thoughts", "goals", "last_decision", "act_limit"} <= set(snap),
              str(list(snap)[:6]))
        check("日志有落盘", (tmp / "mind.jsonl").exists())
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"意识循环测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
