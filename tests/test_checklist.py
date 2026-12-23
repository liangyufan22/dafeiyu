# -*- coding: utf-8 -*-
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from deepseek_qq import action_plan

text = (
    "先要有至少5000金币本金，并且耕作等级达到6级。"
    "如果解锁了温室，可以提前种杨桃。"
    "种蓝莓并每天浇水施肥。"
    "收获后卖掉换钱。"
    "别忘了解锁洒水器省时间。"
)

out = action_plan.build_checklist(text, "星露谷夏天种什么")
print(out)

assert "前置条件" in out, "缺少前置条件段"
assert "执行步骤" in out, "缺少执行步骤段"
assert "- [ ]" in out, "缺少勾选框"
assert "金币" in out or "5" in out, "条件没识别"
assert "蓝莓" in out, "步骤没识别"

empty = action_plan.build_checklist("")
assert "没拆出" in empty

print("OK checklist")
