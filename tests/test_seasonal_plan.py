# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from deepseek_qq.action_plan import build_seasonal_plan, format_seasonal_plan, next_actions

GUIDE = """
第一年夏天种什么最赚钱：
- 夏天优先种啤酒花，收益最高
- 必须先有洒水器，至少准备20个
- 夏天记得每天收啤酒花
- 秋天转做蓝莓和陈酿，收益翻倍
- 春天提前攒钱买种子
- 别忘了升级背包
"""


def main():
    plan = build_seasonal_plan(GUIDE, goal="第一年夏天最赚钱", current_season="夏")
    assert plan["plans"], "no plans"
    seasons = [p["season"] for p in plan["plans"]]
    assert seasons[0] == "夏", "current season should be first: %s" % seasons
    # 季节顺序必须按春夏秋冬
    order_idx = [{"春":1,"夏":2,"秋":3,"冬":4}[s] for s in seasons]
    assert order_idx[1:] == sorted(order_idx[1:]), "rest should be seasonal order: %s" % seasons
    assert plan["unseasoned"], "should have unseasoned items"

    txt = format_seasonal_plan(plan)
    assert "目标" in txt and "夏" in txt
    assert "全年通用" in txt
    print(txt)
    print("----")

    nxt = next_actions(GUIDE, current_season="夏", limit=3)
    assert nxt and len(nxt) <= 3
    for t in nxt:
        assert "text" in t and "priority" in t
    print("next:", [t["text"] for t in nxt])

    # 空输入不应崩
    empty = build_seasonal_plan("", current_season="")
    assert empty["plans"] == []
    assert format_seasonal_plan(None)
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
