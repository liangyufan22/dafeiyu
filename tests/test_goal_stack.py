# -*- coding: utf-8 -*-
"""任务状态机测试（P0，2026-11-19）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.goal_stack import (  # noqa: E402
    Budget, GoalTask, MacroStep, TaskStateError, new_task,
)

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


def main() -> int:
    print("== 任务创建与状态")
    task = new_task(
        "复制图片并核对数量",
        owner=123,
        steps=[{"id": "s1", "title": "复制", "cap": "file.copy",
                "verify": {"type": "file_count", "path": "out", "min": 1}}],
        success_criteria=[{"type": "manual", "detail": "主人确认"}],
    )
    check("默认 planned", task.status == "planned", task.status)
    check("初始游标 0", task.cursor == 0)
    check("有验收标准", len(task.success_criteria) == 1)
    task.transition("running")
    check("planned → running", task.status == "running")
    task.mark_step("s1", "running")
    task.mark_step("s1", "ok", evidence={"copied": 1})
    check("步骤 ok 带证据", task.steps[0].status == "ok" and task.steps[0].evidence.get("copied") == 1)
    task.transition("verifying")
    task.transition("done")
    check("running → verifying → done", task.status == "done")

    print("== 非法状态不静默")
    try:
        new_task("x").transition("done")
    except TaskStateError:
        check("planned 不能直跳 done", True)
    else:
        check("planned 不能直跳 done", False)
    try:
        GoalTask(status="done").transition("running")
    except TaskStateError:
        check("终态不能再跳", True)
    else:
        check("终态不能再跳", False)

    print("== 预算与存档")
    small = new_task("x", budget=Budget(max_macro_steps=1))
    small.add_step(MacroStep(id="s1", title="a"))
    small.add_step(MacroStep(id="s2", title="b"))
    check("宏步骤超预算能报", "宏步骤" in small.budget_error())
    running = new_task("y")
    running.transition("running")
    running.checkpoint("做到一半", pause=True)
    check("checkpoint 转 paused", running.status == "paused" and running.checkpoints)
    running.transition("running")
    check("paused 能续跑", running.status == "running")

    print("== 序列化")
    raw = task.to_dict()
    restored = GoalTask.from_dict(raw)
    check("task_id 保留", restored.task_id == task.task_id)
    check("步骤保留", len(restored.steps) == 1 and restored.steps[0].id == "s1")
    check("预算保留", restored.budget.max_actions == task.budget.max_actions)
    check("验收保留", restored.success_criteria == task.success_criteria)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
