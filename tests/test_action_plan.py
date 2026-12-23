# -*- coding: utf-8 -*-
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from deepseek_qq import action_plan


def main():
    text = "夏天种杨桃最赚钱。必须先浇水否则旱死。可选：顺便钓钓鱼。记得升级浇水壶。"
    tasks = action_plan.split_tasks(text)
    assert tasks, "no tasks"
    prios = [t["priority"] for t in tasks]
    assert min(prios) == 0, prios
    assert max(prios) == 2, prios
    plan = action_plan.build_plan(text, "夏天赚钱")
    assert "目标：夏天赚钱" in plan
    assert "P0" in plan and "P2" in plan
    assert action_plan.split_tasks("") == []
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
