# -*- coding: utf-8 -*-
"""任务状态机（P0，2026-11-19）。

这一层的职责只有一个：把“一个任务现在到哪了”记住、校验住、存下来。
它不执行点击、不碰鼠标、不调用模型；真正的执行留给后面的 `pc_bridge`。

为什么先做它：
- 现在 `pc_desktop` / `pc_fileops` 已经能单步动作和单次整理；
- 但没有一个地方记住“这次任务做到第几步、下一步是什么、失败了怎么续”；
- 没有任务状态，长流程只能靠聊天上下文，重启就断。

边界：
- `GoalTask` 只是数据 + 状态流转，不读配置、不连 QQ；
- 状态流转必须走 `ALLOWED_TRANSITIONS`，不能想跳就跳；
- 预算只记录/判断，不在这里执行超时；
- 每步必须有 `verify` 的约定由上层规划器校验，这里只存。

这一版借了 `project_book` 的“项目有状态、计划、日志、存档”口径；
状态机本身只保留一张显式转移表，不引入第三方依赖。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
import uuid

TASK_STATES = (
    "draft", "planned", "running", "paused", "waiting_user",
    "blocked", "verifying", "done", "failed", "cancelled",
)
TERMINAL_STATES = frozenset({"done", "failed", "cancelled"})
STEP_STATES = ("pending", "running", "ok", "failed", "skipped", "needs_user")

# 只允许这些转移；不要用字符串随便改状态。
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "draft": frozenset({"planned", "cancelled"}),
    "planned": frozenset({"running", "waiting_user", "cancelled"}),
    "running": frozenset({"paused", "waiting_user", "blocked", "verifying", "failed", "cancelled"}),
    "paused": frozenset({"running", "cancelled", "failed"}),
    "waiting_user": frozenset({"running", "cancelled", "failed"}),
    "blocked": frozenset({"running", "waiting_user", "failed", "cancelled"}),
    "verifying": frozenset({"done", "failed", "waiting_user"}),
    "done": frozenset(),
    "failed": frozenset(),
    "cancelled": frozenset(),
}


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_task_id(prefix: str = "task") -> str:
    return f"{prefix}-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"


class TaskStateError(ValueError):
    """非法的任务状态转移。"""


@dataclass
class Budget:
    """任务预算。宏步骤和原子动作分开计数，避免把 12 当项目上限。"""

    max_macro_steps: int = 20
    max_actions: int = 300
    max_seconds: int = 1800
    max_llm_calls: int = 60
    checkpoint_every_macro_steps: int = 5
    max_replans: int = 3

    def to_dict(self) -> dict[str, int]:
        return {
            "max_macro_steps": int(self.max_macro_steps),
            "max_actions": int(self.max_actions),
            "max_seconds": int(self.max_seconds),
            "max_llm_calls": int(self.max_llm_calls),
            "checkpoint_every_macro_steps": int(self.checkpoint_every_macro_steps),
            "max_replans": int(self.max_replans),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "Budget":
        if not isinstance(raw, dict):
            return cls()
        values: dict[str, int] = {}
        for name in cls.__dataclass_fields__:
            try:
                values[name] = max(0, int(raw.get(name, getattr(cls(), name))))
            except (TypeError, ValueError):
                values[name] = int(getattr(cls(), name))
        return cls(**values)

    def exceeded(self, *, macro_steps: int = 0, actions: int = 0,
                 seconds: int = 0, llm_calls: int = 0) -> str:
        """返回第一条超预算原因；没超返回空串。"""
        if macro_steps > self.max_macro_steps:
            return "宏步骤超预算"
        if actions > self.max_actions:
            return "原子动作超预算"
        if seconds > self.max_seconds:
            return "时间超预算"
        if llm_calls > self.max_llm_calls:
            return "模型调用超预算"
        return ""


@dataclass
class MacroStep:
    """一个宏步骤。P0 只存结构，不执行；children 留给过程编译器。"""

    id: str
    title: str
    kind: str = "action"              # action / procedure / human_gate / verify
    cap: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    level: str = "L0"
    verify: dict[str, Any] = field(default_factory=dict)
    children: list[dict[str, Any]] = field(default_factory=list)
    status: str = "pending"
    attempts: int = 0
    evidence: dict[str, Any] = field(default_factory=dict)
    on_fail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "title": str(self.title),
            "kind": str(self.kind),
            "cap": str(self.cap),
            "args": dict(self.args or {}),
            "level": str(self.level).upper(),
            "verify": dict(self.verify or {}),
            "children": list(self.children or []),
            "status": str(self.status),
            "attempts": int(self.attempts),
            "evidence": dict(self.evidence or {}),
            "on_fail": dict(self.on_fail or {}),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "MacroStep":
        if not isinstance(raw, dict):
            return cls(id="", title="")
        return cls(
            id=str(raw.get("id") or ""),
            title=str(raw.get("title") or ""),
            kind=str(raw.get("kind") or "action"),
            cap=str(raw.get("cap") or ""),
            args=dict(raw.get("args") or {}),
            level=str(raw.get("level") or "L0").upper(),
            verify=dict(raw.get("verify") or {}),
            children=list(raw.get("children") or []),
            status=str(raw.get("status") or "pending"),
            attempts=int(raw.get("attempts") or 0),
            evidence=dict(raw.get("evidence") or {}),
            on_fail=dict(raw.get("on_fail") or {}),
        )


@dataclass
class GoalTask:
    """一个可验收任务。状态转移必须走 `transition()`。"""

    task_id: str = field(default_factory=new_task_id)
    project_id: str = ""
    title: str = ""
    goal: str = ""
    owner: int = 0
    depends_on: list[str] = field(default_factory=list)
    status: str = "planned"
    steps: list[MacroStep] = field(default_factory=list)
    cursor: int = 0
    micro_cursor: int = 0
    budget: Budget = field(default_factory=Budget)
    success_criteria: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    last_error: str = ""
    plan_version: int = 1
    replan_count: int = 0
    checkpoints: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = field(default_factory=now_iso)
    updated_at: str = field(default_factory=now_iso)

    def __post_init__(self) -> None:
        self.status = str(self.status or "planned")
        ensure_state(self.status)

    def transition(self, new_state: str, reason: str = "") -> "GoalTask":
        """状态转移；非法转移抛 TaskStateError，不静默改。"""
        new_state = str(new_state or "").strip()
        ensure_state(new_state)
        if new_state == self.status:
            return self
        allowed = ALLOWED_TRANSITIONS.get(self.status, frozenset())
        if new_state not in allowed:
            raise TaskStateError(f"不能从 {self.status} 跳到 {new_state}")
        self.status = new_state
        self.updated_at = now_iso()
        if reason:
            self.last_error = str(reason)[:300] if new_state in ("failed", "blocked") else ""
        return self

    def add_step(self, step: MacroStep | dict[str, Any]) -> MacroStep:
        item = step if isinstance(step, MacroStep) else MacroStep.from_dict(step)
        if not item.id:
            item.id = f"s{len(self.steps) + 1}"
        self.steps.append(item)
        self.updated_at = now_iso()
        return item

    def mark_step(self, step_id: str, status: str, *, evidence: dict[str, Any] | None = None,
                  error: str = "") -> MacroStep | None:
        status = str(status or "").strip()
        if status not in STEP_STATES:
            raise ValueError(f"未知步骤状态：{status}")
        for step in self.steps:
            if step.id != step_id:
                continue
            step.status = status
            step.attempts = int(step.attempts) + (1 if status == "failed" else 0)
            if evidence:
                step.evidence.update(dict(evidence))
            if error:
                self.last_error = str(error)[:300]
            self.updated_at = now_iso()
            return step
        return None

    def checkpoint(self, note: str = "", *, pause: bool = False) -> dict[str, Any]:
        row = {
            "at": now_iso(),
            "cursor": int(self.cursor),
            "micro_cursor": int(self.micro_cursor),
            "note": str(note)[:200],
        }
        self.checkpoints.append(row)
        if pause and self.status == "running":
            self.transition("paused", note)
        self.updated_at = now_iso()
        return row

    def budget_error(self, *, actions: int = 0, seconds: int = 0, llm_calls: int = 0) -> str:
        return self.budget.exceeded(
            macro_steps=len(self.steps), actions=actions,
            seconds=seconds, llm_calls=llm_calls,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "project_id": self.project_id,
            "title": self.title,
            "goal": self.goal,
            "owner": int(self.owner or 0),
            "depends_on": list(self.depends_on),
            "status": self.status,
            "steps": [step.to_dict() for step in self.steps],
            "cursor": int(self.cursor),
            "micro_cursor": int(self.micro_cursor),
            "budget": self.budget.to_dict(),
            "success_criteria": list(self.success_criteria),
            "evidence": list(self.evidence),
            "last_error": self.last_error,
            "plan_version": int(self.plan_version),
            "replan_count": int(self.replan_count),
            "checkpoints": list(self.checkpoints),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "GoalTask":
        if not isinstance(raw, dict):
            return cls()
        task = cls(
            task_id=str(raw.get("task_id") or new_task_id()),
            project_id=str(raw.get("project_id") or ""),
            title=str(raw.get("title") or ""),
            goal=str(raw.get("goal") or ""),
            owner=int(raw.get("owner") or 0),
            depends_on=[str(x) for x in (raw.get("depends_on") or [])],
            status=str(raw.get("status") or "planned"),
            steps=[MacroStep.from_dict(x) for x in (raw.get("steps") or [])],
            cursor=int(raw.get("cursor") or 0),
            micro_cursor=int(raw.get("micro_cursor") or 0),
            budget=Budget.from_dict(raw.get("budget")),
            success_criteria=list(raw.get("success_criteria") or []),
            evidence=list(raw.get("evidence") or []),
            last_error=str(raw.get("last_error") or ""),
            plan_version=int(raw.get("plan_version") or 1),
            replan_count=int(raw.get("replan_count") or 0),
            checkpoints=list(raw.get("checkpoints") or []),
            created_at=str(raw.get("created_at") or now_iso()),
            updated_at=str(raw.get("updated_at") or now_iso()),
        )
        return task


def ensure_state(state: str) -> None:
    if state not in TASK_STATES:
        raise TaskStateError(f"未知任务状态：{state}")


def new_task(goal: str, *, owner: int = 0, project_id: str = "",
             title: str = "", steps: list[dict[str, Any]] | None = None,
             success_criteria: list[dict[str, Any]] | None = None,
             depends_on: list[str] | None = None,
             budget: Budget | dict[str, Any] | None = None) -> GoalTask:
    """建一个 planned 任务；不执行、不调模型。"""
    return GoalTask(
        project_id=str(project_id or ""),
        title=str(title or goal or "未命名任务")[:80],
        goal=str(goal or ""),
        owner=int(owner or 0),
        depends_on=[str(x) for x in (depends_on or [])],
        steps=[MacroStep.from_dict(x) for x in (steps or [])],
        success_criteria=list(success_criteria or []),
        budget=budget if isinstance(budget, Budget) else Budget.from_dict(budget),
    )


def preview_task(task: GoalTask) -> str:
    """任务短预览，给 `ProjectStack` 拼工程卡用。"""
    lines = [
        f"{task.title}（{task.task_id}）",
        f"- 状态：{task.status}｜宏步骤：{len(task.steps)}｜游标：{task.cursor}",
        f"- 目标：{task.goal}",
    ]
    if task.success_criteria:
        lines.append("- 验收：" + "；".join(str(x) for x in task.success_criteria[:3]))
    return "\n".join(lines)
