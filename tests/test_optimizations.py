# -*- coding: utf-8 -*-
"""优化项回归：补接预筛、深想节流。

（原来还测"学习缓存"，但那套旧学习通道已经删掉了，这里只留还活着的两项。）

跑法：
    python tests/test_optimizations.py
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain_ticks import BrainTicksMixin  # noqa: E402
from deepseek_qq.mind import Mind  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakeStore:
    def __init__(self) -> None:
        self.state = {"mood": {"valence": 0.2, "energy": 0.7}, "drives": {}, "daily": {}}


class FakeCfg:
    def __init__(self, mapping: dict) -> None:
        self.mapping = mapping

    def get(self, key: str, default=None):
        cur = self.mapping
        for part in key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


def main() -> int:
    print("== 补接预筛：别为每句群聊都花一次模型 ==")
    stub = SimpleNamespace(owner_qq=10001)
    worth = lambda group: BrainTicksMixin._catch_up_worth(stub, group)  # noqa: E731
    check("主人私聊 → 值得", worth({"kind": "private", "user_id": 10001, "messages": []}) is True)
    check("陌生人私聊但@了她 → 值得",
          worth({"kind": "private", "user_id": 2, "mentioned": True,
                 "messages": [{"text": "在吗"}]}) is True)
    check("陌生人私聊普通唠嗑 → 交给模型判断（2026-10-31 起）",
          worth({"kind": "private", "user_id": 2,
                 "messages": [{"text": "今天下雨了"}]}) is True)
    check("陌生人私聊只有表情 → 放过",
          worth({"kind": "private", "user_id": 2,
                 "messages": [{"text": "[图片]"}]}) is False)
    check("群里没人叫她 → 放过",
          worth({"kind": "group", "group_id": 9, "messages": [{"text": "哈哈哈哈"}]}) is False)
    check("群里 @ 了她 → 值得",
          worth({"kind": "group", "mentioned": True, "messages": [{"text": "@大肥鱼 来"}]}) is True)

    print("== 深想节流：不会每轮都深想 ==")
    store = FakeStore()
    cfg = FakeCfg({"bot": {"mind": {"deep_drive_threshold": 0.7,
                                    "deep_min_interval_minutes": 40,
                                    "deep_goal_urge": 0.7}}})
    mind = Mind(store, llm=None, cfg=cfg)

    def set_goal(urge: float) -> None:
        store.state["mind"] = {"goals": [{"text": "把 MBTI 测完", "urge": urge}], "thoughts": []}

    def set_last_deep(minutes_ago: float | None) -> None:
        store.state.setdefault("mind", {})["last_deep_at"] = (
            "" if minutes_ago is None
            else (datetime.now() - timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")
        )

    set_goal(0.2)
    set_last_deep(None)
    check("没有高冲动目标 → 不深想", mind._should_think_deep() is False)
    set_goal(0.9)
    check("目标很上头 → 深想", mind._should_think_deep() is True)
    set_last_deep(1)
    check("刚深想过 → 冷却中", mind._should_think_deep() is False)
    set_last_deep(41)
    check("冷却过了 → 又能深想", mind._should_think_deep() is True)

    # 驱力那条路：单独给一个 drives 桩
    drives = SimpleNamespace(levels=lambda: {"好奇": 0.95})
    mind2 = Mind(store, llm=None, cfg=cfg, drives=drives)
    set_goal(0.0)
    set_last_deep(41)
    check("驱力绷得紧 → 深想", mind2._should_think_deep() is True)
    drives_low = SimpleNamespace(levels=lambda: {"好奇": 0.1})
    mind3 = Mind(store, llm=None, cfg=cfg, drives=drives_low)
    check("驱力松 → 不深想", mind3._should_think_deep() is False)

    print("== 提示词长度兜底（踩过 11.8 万字符）==")
    from deepseek_qq.llm import DeepSeekLLM

    llm_fit = DeepSeekLLM("x", max_prompt_chars=32000)
    huge = "上下文" * 60000
    fitted = llm_fit._fit_messages([
        {"role": "system", "content": "设定" * 3000},
        {"role": "user", "content": huge},
        {"role": "user", "content": "在干嘛"},
    ])
    total = sum(len(m["content"]) for m in fitted)
    check("超长历史被压到上限内", total <= 32000, str(total))
    check("最后一句（他的话）还在", fitted[-1]["content"].endswith("在干嘛"))

    merged = llm_fit._fit_messages([
        {"role": "user", "content": llm_fit.MERGE_HEADER + "人设" * 2000 + huge},
    ])
    merged_total = sum(len(m["content"]) for m in merged)
    check("merge 模式单条也压得住", merged_total <= 32000, str(merged_total))
    check("中间砍掉时有省略标记", "中间省略" in merged[0]["content"])

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"优化项测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
