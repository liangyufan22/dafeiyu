# -*- coding: utf-8 -*-
"""工程层（P0，2026-11-19）。

一个“工程”= 一件多步骤的电脑工作。它只负责：
- 把工程目标拆成任务图（P0 先用领域模板，不硬编 LLM）；
- 记录任务的依赖、预算、验收标准、产物和检查点；
- 把计划渲染成一张可读的预览卡。

它**不执行**：不碰文件、不点鼠标、不调模型。执行留给后续 `pc_bridge`。

存储：`data/pc/projects/<project_id>.json`，一个工程一个文件；
不塞进 `state.json`，避免长任务把聊天状态撑坏。
"""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .goal_stack import Budget, GoalTask, new_task

PROJECT_STATES = (
    "draft", "planned", "running", "paused", "waiting_user",
    "done", "failed", "cancelled",
)


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _new_project_id() -> str:
    return f"proj-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"


def _title(text: str, limit: int = 60) -> str:
    raw = " ".join(str(text or "").split())
    return raw[:limit] or "未命名工程"


# 领域模板：只给任务图，不给假的原子动作。宏步骤由下一层规划器展开。
_TEMPLATES: dict[str, list[tuple[str, str]]] = {
    "file": [
        ("清点与建清单", "盘点输入文件、数量和可访问范围"),
        ("分类与筛选", "按规则分类，标出跳过和冲突项"),
        ("执行处理", "复制/移动/压缩/改名，保留 manifest"),
        ("核对清单", "核对目标数量、哈希、源文件状态"),
        ("打包交付", "生成产物清单和交付说明"),
    ],
    "doc": [
        ("收集资料", "收集输入材料，记录来源和缺口"),
        ("梳理大纲", "整理结构、关键结论和待确认项"),
        ("生成初稿", "按大纲生成文档或幻灯片初稿"),
        ("质量检查", "检查结构、数据、格式和占位符"),
        ("交付产物", "落盘、预览并给出产物路径"),
    ],
    "code": [
        ("读取与复现", "读代码、定位入口、复现问题"),
        ("制定改法", "写清改动范围和风险"),
        ("执行修改", "改代码/配置，保留可回滚记录"),
        ("跑测试", "跑相关测试和构建，记录输出"),
        ("交付审阅", "生成 diff/说明，等主人审阅"),
    ],
    "web": [
        ("打开并登录", "打开目标页面，登录由主人完成"),
        ("定位目标", "进入课程/表单/任务页面并确认对象"),
        ("提取内容", "读取题目/字段/附件并生成结构化清单"),
        ("填写或处理", "逐项填写/下载/提交草稿"),
        ("自检", "检查漏项、格式、未保存状态"),
        ("人工确认提交", "外部提交前暂停，等主人确认"),
    ],
    "generic": [
        ("明确范围", "确认目标、边界、交付物和不做什么"),
        ("准备输入", "收集文件、链接、账号和必要材料"),
        ("执行主体", "按任务图执行，逐步记录证据"),
        ("验收", "按 success_criteria 核对产物"),
        ("交付", "整理产物、日志和未完成项"),
    ],
}


def infer_domain(goal: str) -> str:
    raw = str(goal or "").lower()
    # PPT/演示优先：即使句子里有“整理”，它仍是文档型工程。
    if any(word in raw for word in ("ppt", "幻灯片", "演示", "汇报")):
        return "doc"
    if any(word in raw for word in ("代码", "bug", "程序", "测试", "仓库", "修复", "部署")):
        return "code"
    if any(word in raw for word in ("作业", "课程", "学习", "考试", "题目", "答题")):
        return "web"
    # 明确的对象型文件词优先于“报告”这种交付词。
    if any(word in raw for word in ("图片", "照片", "下载", "压缩", "归档", "文件")):
        return "file"
    if any(word in raw for word in ("报告", "文档", "资料", "整理", "分类")):
        return "doc"
    return "generic"


def _task_criteria(domain: str, title: str) -> list[dict[str, Any]]:
    """P0 的验收标准只写“要验什么”，不伪造具体产物路径。"""
    if domain == "file":
        return [{"type": "manual", "detail": f"核对「{title}」的文件清单和落点"}]
    if domain == "code":
        return [{"type": "manual", "detail": f"核对「{title}」的测试输出或 diff"}]
    if domain == "web":
        return [{"type": "manual", "detail": f"核对「{title}」的页面状态或保存结果"}]
    return [{"type": "manual", "detail": f"核对「{title}」的产物或阶段结论"}]


def default_tasks(goal: str, *, project_id: str = "", owner: int = 0) -> list[GoalTask]:
    """按领域模板生成任务图；依赖只连前一条，保持简单可读。"""
    domain = infer_domain(goal)
    rows = _TEMPLATES.get(domain) or _TEMPLATES["generic"]
    tasks: list[GoalTask] = []
    previous = ""
    for index, (title, task_goal) in enumerate(rows, start=1):
        task = new_task(
            f"{goal}｜{task_goal}",
            owner=owner,
            project_id=project_id,
            title=title,
            depends_on=[previous] if previous else [],
            success_criteria=_task_criteria(domain, title),
            budget=Budget(),
        )
        # 用固定 t1/t2 编号，预览和依赖都稳定；GoalTask 内部 task_id 仍唯一。
        task.task_id = f"t{index}"
        tasks.append(task)
        previous = task.task_id
    return tasks


class ProjectStack:
    """一个工程一个 JSON 文件；读写只在本地，线程内加锁。"""

    def __init__(self, data_dir: str | Path, cfg: dict[str, Any] | None = None):
        self.dir = Path(data_dir) / "pc" / "projects"
        self.cfg = cfg if isinstance(cfg, dict) else {}
        self._lock = threading.Lock()
        self.dir.mkdir(parents=True, exist_ok=True)

    # ---------- 持久化 ----------
    def _path(self, project_id: str) -> Path:
        safe = "".join(ch for ch in str(project_id) if ch.isalnum() or ch in "-_")
        return self.dir / f"{safe}.json"

    def _save(self, project: dict[str, Any]) -> Path:
        path = self._path(str(project.get("project_id") or "project"))
        payload = json.dumps(project, ensure_ascii=False, indent=2)
        tmp = path.with_suffix(".json.tmp")
        with self._lock:
            tmp.write_text(payload, encoding="utf-8")
            last: OSError | None = None
            for wait in (0.0, 0.05, 0.2):
                try:
                    if wait:
                        import time
                        time.sleep(wait)
                    tmp.replace(path)
                    return path
                except PermissionError as exc:
                    last = exc
            if last:
                raise last
        return path

    def _read(self, path: Path) -> dict[str, Any] | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and data.get("project_id"):
                return data
        except (OSError, ValueError):
            return None
        return None

    def get(self, project_id: str) -> dict[str, Any] | None:
        return self._read(self._path(project_id))

    def all(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for path in sorted(self.dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            item = self._read(path)
            if item:
                rows.append(item)
        return rows

    def current(self) -> dict[str, Any] | None:
        for item in self.all():
            if item.get("status") in ("planned", "running", "paused", "waiting_user"):
                return item
        return None

    def find(self, target: str = "") -> dict[str, Any] | None:
        raw = str(target or "").strip().strip("<>【】[]").strip()
        compact = raw.lower().replace("_", "").replace("-", "").replace(" ", "")
        # 用户从文档/示例里复制了占位符时，直接落到当前工程，不要报“没找到”。
        if not raw or compact in (
            "last", "最近", "当前", "current", "工程id", "工程编号",
            "projectid", "id", "project", "工程",
        ):
            return self.current()
        exact = self.get(raw)
        if exact:
            return exact
        for item in self.all():
            if str(item.get("project_id") or "").startswith(raw):
                return item
        return None

    # ---------- 创建 ----------
    def create(self, goal: str, *, owner: int = 0, title: str = "",
               tasks: list[GoalTask | dict[str, Any]] | None = None) -> dict[str, Any]:
        goal = str(goal or "").strip()
        if not goal:
            raise ValueError("工程目标不能为空")
        project_id = _new_project_id()
        now = _now_iso()
        if tasks:
            task_rows = [
                item.to_dict() if isinstance(item, GoalTask)
                else GoalTask.from_dict(item).to_dict()
                for item in tasks
            ]
        else:
            task_rows = [task.to_dict() for task in default_tasks(goal, project_id=project_id, owner=owner)]
        for task in task_rows:
            task["project_id"] = project_id
            task.setdefault("status", "planned")
        project = {
            "project_id": project_id,
            "kind": "work",
            "title": _title(title or goal),
            "goal": goal,
            "owner": int(owner or 0),
            "status": "planned",
            "created_at": now,
            "updated_at": now,
            "plan_version": 1,
            "milestones": [
                {"id": "m1", "title": "计划确认", "status": "pending"},
                {"id": "m2", "title": "执行与验收", "status": "pending"},
                {"id": "m3", "title": "交付", "status": "pending"},
            ],
            "tasks": task_rows,
            "artifacts": [],
            "approvals": [],
            "checkpoints": [],
            "last_error": "",
        }
        self._save(project)
        return project

    # ---------- 视图 ----------
    def render(self, project: dict[str, Any]) -> str:
        tasks = project.get("tasks") or []
        lines = [
            f"【工程预览】{project.get('title') or '未命名工程'}（{project.get('project_id')}）",
            "只出计划，未执行。",
            f"状态：{project.get('status')}｜任务：{len(tasks)} 个｜计划版本：{project.get('plan_version', 1)}",
            f"目标：{project.get('goal')}",
            "",
            "任务图：",
        ]
        if not tasks:
            lines.append("- 还没有任务；需要重新生成计划。")
        for index, task in enumerate(tasks, start=1):
            deps = task.get("depends_on") or []
            dep_text = (" ← " + "、".join(deps)) if deps else ""
            steps = task.get("steps") or []
            step_text = f"｜宏步骤 {len(steps)}" if steps else "｜宏步骤待规划器展开"
            lines.append(f"{index}. {task.get('title') or task.get('task_id')}{dep_text}{step_text}")
            criteria = task.get("success_criteria") or []
            if criteria:
                lines.append(f"   验收：{criteria[0].get('detail') or criteria[0].get('type')}")
        lines.extend([
            "",
            "预算：20 个宏步骤 / 300 个原子动作 / 30 分钟；每 5 个宏步骤存档。",
            f"下一步：/工程 执行 {project.get('project_id')} 先看宏步骤；确认后发 /工程 确认 <id>。",
            "执行会走原 PcPolicy/PcJournal；每个动作都要过验收，没有宏步骤的任务不会猜着跑。",
        ])
        return "\n".join(lines)

    def list_text(self, limit: int = 8) -> str:
        rows = self.all()[:max(1, int(limit))]
        if not rows:
            return "还没有工程。发 `/工程 计划 <目标>` 先建一个。"
        lines = ["最近的工程："]
        for item in rows:
            tasks = item.get("tasks") or []
            lines.append(
                f"· [{item.get('status')}] {item.get('title')}（{item.get('project_id')}，{len(tasks)} 个任务）"
            )
        lines.append("查看详情：/工程 状态 <id>")
        return "\n".join(lines)

    def status_text(self, target: str = "") -> str:
        project = self.find(target)
        if not project:
            return "没找到这个工程。发 `/工程 列表` 看最近的。"
        return self.render(project)

    def checkpoint(self, project_id: str, note: str = "") -> dict[str, Any] | None:
        project = self.get(project_id)
        if not project:
            return None
        project.setdefault("checkpoints", []).append({
            "at": _now_iso(), "note": str(note)[:200],
        })
        project["updated_at"] = _now_iso()
        self._save(project)
        return project

    # ---------- 执行层写回 ----------
    def save(self, project: dict[str, Any]) -> dict[str, Any]:
        """公开保存入口；执行器只写工程 JSON，不碰别的东西。"""
        if not isinstance(project, dict) or not project.get("project_id"):
            raise ValueError("工程缺少 project_id")
        project["updated_at"] = _now_iso()
        self._save(project)
        return project

    def set_status(self, project_id: str, status: str) -> dict[str, Any] | None:
        status = str(status or "").strip()
        if status not in PROJECT_STATES:
            raise ValueError(f"未知工程状态：{status}")
        project = self.get(project_id)
        if not project:
            return None
        project["status"] = status
        self._save(project)
        return project

    def update_task(self, project_id: str, task: GoalTask | dict[str, Any]) -> dict[str, Any] | None:
        """按 task_id 写回一个任务；找不到工程或任务返回 None。"""
        project = self.get(project_id)
        if not project:
            return None
        row = task.to_dict() if isinstance(task, GoalTask) else dict(task)
        task_id = str(row.get("task_id") or "")
        for index, old in enumerate(project.get("tasks") or []):
            if str(old.get("task_id") or "") == task_id:
                project["tasks"][index] = row
                self._save(project)
                return project
        return None

    def append_event(self, project_id: str, event: dict[str, Any]) -> dict[str, Any] | None:
        project = self.get(project_id)
        if not project:
            return None
        project.setdefault("events", []).append({
            "at": _now_iso(),
            "kind": str(event.get("kind") or "event")[:40],
            "text": str(event.get("text") or "")[:300],
            "task_id": str(event.get("task_id") or ""),
            "step_id": str(event.get("step_id") or ""),
            "evidence": dict(event.get("evidence") or {}),
        })
        # 只留最近 200 条，避免工程文件无限膨胀。
        project["events"] = project["events"][-200:]
        self._save(project)
        return project
