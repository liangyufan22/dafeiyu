# -*- coding: utf-8 -*-
"""P1 工程执行器（2026-11-19）。

职责：
- 按工程里的任务依赖顺序推进；
- 每个宏步骤先执行、再用确定性验收核对；
- 失败就停在具体步骤，不把“做了”说成“成了”；
- 每 N 个宏步骤存档，支持 `max_steps` 主动暂停；
- 同一时间只跑一个工程（文件锁）。

边界：
- 默认只预览；只有 `confirmed=True` 才真正调 `PcBridge`；
- 不绕过 `PcPolicy` / `PcJournal`，所有动作仍走原层；
- 没有宏步骤的任务不会被猜着执行，会停在 `waiting_user`；
- 没有验收的 action 不算通过，fail closed。
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .goal_stack import Budget, GoalTask, MacroStep, TaskStateError
from .pc_verify import VerifyResult, render_text, verify
from .project_stack import ProjectStack

log = logging.getLogger(__name__)

LOCK_STALE_SECONDS = 1800


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


class ProjectLock:
    """跨进程文件锁；只用标准库，不依赖 filelock。"""

    def __init__(self, path: str | Path, stale_seconds: int = LOCK_STALE_SECONDS):
        self.path = Path(path)
        self.stale_seconds = max(60, int(stale_seconds or LOCK_STALE_SECONDS))
        self.fd: int | None = None

    def acquire(self) -> tuple[bool, str]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            if self.path.exists():
                age = time.time() - self.path.stat().st_mtime
                if age > self.stale_seconds:
                    self.path.unlink(missing_ok=True)
                else:
                    return False, f"已有工程在跑（锁文件 {self.path.name}）"
            self.fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(self.fd, json.dumps({"pid": os.getpid(), "at": _now_iso()},
                                         ensure_ascii=False).encode("utf-8"))
            return True, ""
        except FileExistsError:
            return False, "已有工程在跑"
        except OSError as exc:
            return False, f"锁文件打不开：{exc}"

    def release(self) -> None:
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError as exc:
                log.debug("关闭工程锁文件句柄失败：%s", exc)  # noqa: E501
            self.fd = None
        try:
            self.path.unlink(missing_ok=True)
        except OSError:
            log.debug("释放工程锁失败", exc_info=True)

    def __enter__(self) -> "ProjectLock":
        ok, why = self.acquire()
        if not ok:
            raise RuntimeError(why)
        return self

    def __exit__(self, *exc: Any) -> None:
        self.release()


class ProjectRunner:
    """一个工程执行器。`bridge` 可注入，测试时用假桥。"""

    def __init__(self, stack: ProjectStack, bridge: Any, *,
                 base_dir: str | Path | None = None,
                 verifier: Callable[..., VerifyResult] = verify,
                 max_seconds: int = 1800):
        self.stack = stack
        self.bridge = bridge
        self.base_dir = Path(base_dir) if base_dir else Path.cwd()
        self.verifier = verifier
        self.max_seconds = max(1, int(max_seconds or 1800))
        self.budget = Budget(max_seconds=self.max_seconds)

    # ---------- 预览 ----------
    def preview(self, project_id: str = "") -> str:
        project = self.stack.find(project_id)
        if not project:
            return "没找到这个工程。"
        tasks = project.get("tasks") or []
        lines = [
            f"【工程执行预览】{project.get('title') or '未命名工程'}（{project.get('project_id')}）",
            "只出计划，未执行。要动真格，发 /工程 确认 <id>。",
            f"状态：{project.get('status')}｜任务：{len(tasks)} 个",
        ]
        for task in tasks:
            steps = task.get("steps") or []
            lines.append(
                f"- {task.get('task_id')} {task.get('title') or ''}"
                f"｜{task.get('status')}｜宏步骤 {len(steps)}"
            )
            for index, step in enumerate(steps, start=1):
                cap = step.get("cap") or step.get("kind") or "?"
                verify_spec = step.get("verify") or {}
                lines.append(
                    f"    {index}. {step.get('title') or step.get('id')}"
                    f"（{cap} / {step.get('level') or 'L0'} / "
                    f"{verify_spec.get('type') or '无验收'}）"
                )
        if not any((task.get("steps") or []) for task in tasks):
            lines.append("")
            lines.append("这批任务还没有宏步骤；执行器不会猜着动手，先补规划。")
        return "\n".join(lines)

    # ---------- 执行 ----------
    def run(self, project_id: str = "", *, confirmed: bool = False,
            max_steps: int = 0, resume: bool = False) -> dict[str, Any]:
        project = self.stack.find(project_id)
        if not project:
            return {"ok": False, "status": "not_found", "message": "没找到这个工程。",
                    "project_id": project_id}
        if not confirmed:
            return {
                "ok": False, "status": "preview", "project_id": project.get("project_id"),
                "message": self.preview(project.get("project_id")),
            }
        lock = ProjectLock(self.stack.dir / ".run.lock")
        ok, why = lock.acquire()
        if not ok:
            return {"ok": False, "status": "busy", "project_id": project.get("project_id"),
                    "message": why}
        try:
            return self._run_locked(project, max_steps=max_steps, resume=resume)
        finally:
            lock.release()

    def _mark_project(self, project: dict[str, Any], status: str) -> None:
        """只改工程状态，不把内存里的旧任务快照写回去。"""
        project["status"] = status
        project_id = str(project.get("project_id") or "")
        if project_id:
            self.stack.set_status(project_id, status)

    def _run_locked(self, project: dict[str, Any], *, max_steps: int = 0,
                    resume: bool = False) -> dict[str, Any]:
        project_id = str(project.get("project_id") or "")
        project["status"] = "running"
        self.stack.set_status(project_id, "running")
        started = time.monotonic()
        actions = 0
        ran: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        max_steps = max(0, int(max_steps or 0))

        def elapse() -> str:
            if time.monotonic() - started > self.budget.max_seconds:
                return "工程超时"
            return ""

        def set_status(status: str) -> None:
            project["status"] = status
            self.stack.set_status(project_id, status)

        tasks = project.get("tasks") or []
        for row in tasks:
            task = GoalTask.from_dict(row)
            if task.status in ("done", "cancelled"):
                continue
            if task.status == "failed":
                set_status("failed")
                return self._report(project, False, "failed", ran, skipped,
                                    f"任务 {task.task_id} 之前已经失败，先处理它。")
            # 依赖必须先完成。
            for dep in task.depends_on:
                dep_row = next((x for x in tasks if str(x.get("task_id")) == str(dep)), None)
                if not dep_row:
                    task.transition("waiting_user", f"依赖任务 {dep} 不存在")
                    self.stack.update_task(project_id, task)
                    set_status("waiting_user")
                    return self._report(project, False, "waiting_user", ran, skipped,
                                        f"任务 {task.task_id} 缺依赖 {dep}。")
                if dep_row.get("status") == "failed":
                    set_status("failed")
                    return self._report(project, False, "failed", ran, skipped,
                                        f"依赖 {dep} 已失败，任务 {task.task_id} 不跑。")
                if dep_row.get("status") != "done":
                    task.transition("waiting_user", f"等依赖 {dep} 完成")
                    self.stack.update_task(project_id, task)
                    set_status("waiting_user")
                    return self._report(project, False, "waiting_user", ran, skipped,
                                        f"任务 {task.task_id} 在等 {dep}。")

            # waiting_user 只有显式 resume 才继续；不硬闯人工门。
            if task.status == "waiting_user" and not resume:
                set_status("waiting_user")
                return self._report(project, False, "waiting_user", ran, skipped,
                                    f"任务 {task.task_id} 在等主人；要续跑发 /工程 继续。")
            if task.status in ("planned", "waiting_user", "blocked"):
                task.transition("running", "执行器开跑")
            elif task.status not in ("running",):
                task.transition("running", "执行器接续")

            row = task.to_dict()
            # 把更新后的任务先写回，避免后面保存时被旧 row 覆盖。
            for index, old in enumerate(tasks):
                if str(old.get("task_id")) == task.task_id:
                    tasks[index] = row
                    break
            self.stack.update_task(project_id, task)

            if not task.steps:
                task.transition("waiting_user", "任务还没有宏步骤，规划器未展开")
                self.stack.update_task(project_id, task)
                set_status("waiting_user")
                return self._report(project, False, "waiting_user", ran, skipped,
                                    f"任务 {task.task_id} 没有宏步骤，执行器不猜。")

            outcome = self._run_task(project, task, tasks, ran,
                                     max_steps=max_steps, actions=actions,
                                     elapsed=elapse, resume=resume)
            actions = outcome["actions"]
            # `_run_task` 会通过 ProjectStack 写回任务；内存里的 project 可能还是旧快照，
            # 这里必须重载，否则最后 status=done 会把任务的 done 覆盖回 running。
            refreshed = self.stack.get(project_id)
            if refreshed:
                project = refreshed
                tasks = project.get("tasks") or []
            if outcome["status"] != "continue":
                return self._report(project, False, outcome["status"], ran, skipped,
                                    outcome["message"], task_id=task.task_id)
            ran.append({"task_id": task.task_id, "status": "done",
                        "steps": len(task.steps)})

        set_status("done")
        return self._report(project, True, "done", ran, skipped, "工程完成，所有任务都已验收。")

    def _run_task(self, project: dict[str, Any], task: GoalTask,
                  tasks: list[dict[str, Any]], ran: list[dict[str, Any]], *,
                  max_steps: int, actions: int,
                  elapsed: Callable[[], str], resume: bool = False) -> dict[str, Any]:
        project_id = str(project.get("project_id") or "")
        while task.cursor < len(task.steps):
            if max_steps and actions >= max_steps:
                task.checkpoint("达到本次动作上限", pause=True)
                self.stack.update_task(project_id, task)
                project["status"] = "paused"
                self._mark_project(project, str(project.get("status") or "running"))
                return {"status": "paused", "actions": actions,
                        "message": f"到本次 {max_steps} 步上限，已停在 {task.task_id}/{task.cursor}。"}
            reason = elapsed()
            if reason:
                task.transition("paused", reason)
                self.stack.update_task(project_id, task)
                project["status"] = "paused"
                self._mark_project(project, str(project.get("status") or "running"))
                return {"status": "paused", "actions": actions, "message": reason}

            step = task.steps[task.cursor]
            if step.status == "ok":
                task.cursor += 1
                continue
            if step.status == "needs_user":
                evidence = step.evidence or {}
                if step.kind == "human_gate":
                    if resume:
                        task.mark_step(step.id, "ok", evidence={
                            "human_gate": step.title, "approved": "resume",
                        })
                        task.cursor += 1
                        self.stack.update_task(project_id, task)
                        continue
                    task.transition("waiting_user", f"人工门：{step.title}")
                    self.stack.update_task(project_id, task)
                    self._mark_project(project, "waiting_user")
                    return {"status": "waiting_user", "actions": actions,
                            "message": f"停在人工门：{step.title}。处理完后发 /工程 继续。"}
                if evidence.get("verify") and not evidence.get("action"):
                    check = self.verifier(step.verify, base_dir=self.base_dir)
                    if check.ok or (resume and check.needs_user):
                        task.mark_step(step.id, "ok", evidence={
                            "verify": check.to_dict(),
                            "approved": "resume" if check.needs_user else "auto",
                        })
                        task.cursor += 1
                        self.stack.update_task(project_id, task)
                        continue
                    if check.needs_user:
                        task.transition("waiting_user", check.detail or "需要人工验收")
                        self.stack.update_task(project_id, task)
                        self._mark_project(project, "waiting_user")
                        return {"status": "waiting_user", "actions": actions,
                                "message": f"步骤 {step.id} 需要人工验收：{check.detail}"}
                    task.mark_step(step.id, "failed", evidence=check.to_dict(),
                                   error=check.detail or "验收没通过")
                    task.transition("failed", check.detail or "验收没通过")
                    self.stack.update_task(project_id, task)
                    self._mark_project(project, "failed")
                    return {"status": "failed", "actions": actions,
                            "message": f"步骤 {step.id} 验收没通过：{check.detail}"}
                if evidence.get("action") and evidence.get("verify"):
                    # 动作已经跑过，当时验收要人工；续跑只重验，绝不重做动作。
                    if not resume:
                        task.transition("waiting_user", "等人工验收")
                        self.stack.update_task(project_id, task)
                        self._mark_project(project, "waiting_user")
                        return {"status": "waiting_user", "actions": actions,
                                "message": f"步骤 {step.id} 等人工验收；发 /工程 继续 表示认可。"}
                    task.mark_step(step.id, "ok", evidence={
                        "verify": evidence.get("verify"), "approved": "resume",
                    })
                    task.cursor += 1
                    self.stack.update_task(project_id, task)
                    continue
                if evidence.get("confirm"):
                    # 动作没真正执行；只有显式续跑才重新尝试，保留确认证据。
                    task.mark_step(step.id, "pending", evidence={"confirmed": "resume"})
                    self.stack.update_task(project_id, task)
            if step.kind == "human_gate":
                task.mark_step(step.id, "needs_user", evidence={"gate": step.title})
                task.transition("waiting_user", f"人工门：{step.title}")
                self.stack.update_task(project_id, task)
                project["status"] = "waiting_user"
                self._mark_project(project, str(project.get("status") or "running"))
                return {"status": "waiting_user", "actions": actions,
                        "message": f"停在人工门：{step.title}。处理完后发 /工程 继续。"}

            if not step.verify:
                task.mark_step(step.id, "failed", error="宏步骤没有验收，按失败处理")
                task.transition("failed", "宏步骤没有验收")
                self.stack.update_task(project_id, task)
                project["status"] = "failed"
                self._mark_project(project, str(project.get("status") or "running"))
                return {"status": "failed", "actions": actions,
                        "message": f"步骤 {step.id} 没有验收，执行器不认成功。"}

            task.mark_step(step.id, "running")
            self.stack.update_task(project_id, task)
            result: dict[str, Any]
            if step.kind == "verify":
                result = {"ok": True, "message": "直接验收"}
            else:
                try:
                    result = self.bridge.call(step.cap, step.args)
                except Exception as exc:  # noqa: BLE001
                    result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
                actions += 1
            if result.get("need_confirm") or result.get("need_confirm") is True:
                task.mark_step(step.id, "needs_user",
                               evidence={"confirm": result.get("desc") or result.get("error")})
                task.transition("waiting_user", "动作需要确认")
                self.stack.update_task(project_id, task)
                project["status"] = "waiting_user"
                self._mark_project(project, str(project.get("status") or "running"))
                return {"status": "waiting_user", "actions": actions,
                        "message": f"步骤 {step.id} 需要确认：{result.get('error') or '等你点头'}"}
            if not result.get("ok"):
                task.mark_step(step.id, "failed",
                               evidence={"error": str(result.get("error") or "")})
                task.transition("failed", str(result.get("error") or "动作失败")[:300])
                self.stack.update_task(project_id, task)
                project["status"] = "failed"
                self._mark_project(project, str(project.get("status") or "running"))
                return {"status": "failed", "actions": actions,
                        "message": f"步骤 {step.id} 失败：{result.get('error') or '没有返回原因'}"}

            # 动作成功不算完，必须过验收。
            check = self.verifier(step.verify, base_dir=self.base_dir)
            if check.needs_user:
                task.mark_step(step.id, "needs_user",
                               evidence={"action": result, "verify": check.to_dict()})
                task.transition("waiting_user", check.detail or "需要人工验收")
                self.stack.update_task(project_id, task)
                project["status"] = "waiting_user"
                self._mark_project(project, str(project.get("status") or "running"))
                return {"status": "waiting_user", "actions": actions,
                        "message": f"步骤 {step.id} 需要人工验收：{check.detail}"}
            if not check.ok:
                task.mark_step(step.id, "failed", evidence=check.to_dict(),
                               error=check.detail or "验收没通过")
                task.transition("failed", check.detail or "验收没通过")
                self.stack.update_task(project_id, task)
                project["status"] = "failed"
                self._mark_project(project, str(project.get("status") or "running"))
                return {"status": "failed", "actions": actions,
                        "message": f"步骤 {step.id} 验收没通过：{check.detail}"}

            task.mark_step(step.id, "ok", evidence={
                "action": result, "verify": check.to_dict(),
            })
            task.cursor += 1
            self.stack.update_task(project_id, task)
            self.stack.append_event(project_id, {
                "kind": "step", "task_id": task.task_id, "step_id": step.id,
                "text": f"{step.title}：{check.detail or '通过'}",
                "evidence": {"verify": check.to_dict()},
            })
            if (task.cursor % max(1, int(task.budget.checkpoint_every_macro_steps))) == 0:
                task.checkpoint(f"已过 {task.cursor} 个宏步骤")
                self.stack.update_task(project_id, task)
                self.stack.checkpoint(project_id, f"{task.task_id} 存档")

        # 任务级验收：没有标准就是失败，不能“步骤都跑完就算成”。
        criteria = task.success_criteria or []
        check = (self.verifier({"type": "all", "checks": criteria}, base_dir=self.base_dir)
                 if criteria else VerifyResult(
                     ok=False, kind="none", detail="任务没有 success_criteria，按失败处理"
                 ))
        if check.needs_user:
            if resume:
                task.transition("verifying", "主人续跑，视为认可人工验收")
                task.transition("done", "人工验收已由主人续跑确认")
                self.stack.update_task(project_id, task)
                self.stack.append_event(project_id, {
                    "kind": "task", "task_id": task.task_id,
                    "text": f"任务完成：{check.detail or '主人续跑确认'}",
                    "evidence": {"verify": check.to_dict(), "approved": "resume"},
                })
                return {"status": "continue", "actions": actions,
                        "message": "人工验收已由主人续跑确认"}
            task.transition("waiting_user", check.detail or "需要人工验收")
            self.stack.update_task(project_id, task)
            project["status"] = "waiting_user"
            self._mark_project(project, "waiting_user")
            return {"status": "waiting_user", "actions": actions,
                    "message": f"任务 {task.task_id} 需要人工验收：{check.detail}"}
        if not check.ok:
            task.transition("failed", check.detail or "任务验收没通过")
            self.stack.update_task(project_id, task)
            project["status"] = "failed"
            self._mark_project(project, "failed")
            return {"status": "failed", "actions": actions,
                    "message": f"任务 {task.task_id} 验收没通过：{check.detail}"}
        task.transition("verifying", "步骤完成，进入任务验收")
        task.transition("done", "任务验收通过")
        self.stack.update_task(project_id, task)
        self.stack.append_event(project_id, {
            "kind": "task", "task_id": task.task_id,
            "text": f"任务完成：{check.detail or '通过'}",
            "evidence": {"verify": check.to_dict()},
        })
        return {"status": "continue", "actions": actions, "message": ""}

    def _report(self, project: dict[str, Any], ok: bool, status: str,
                ran: list[dict[str, Any]], skipped: list[dict[str, Any]],
                message: str, *, task_id: str = "") -> dict[str, Any]:
        return {
            "ok": bool(ok), "status": status, "project_id": project.get("project_id"),
            "task_id": task_id, "ran": ran, "skipped": skipped,
            "message": message, "at": _now_iso(),
        }


def render_report(report: dict[str, Any]) -> str:
    status = str(report.get("status") or "")
    lines = [f"【工程执行】{status}"]
    if report.get("message"):
        lines.append(str(report["message"]))
    ran = report.get("ran") or []
    if ran:
        lines.append("已完成：" + "、".join(str(x.get("task_id")) for x in ran))
    return "\n".join(lines)
