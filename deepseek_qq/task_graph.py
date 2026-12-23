# -*- coding: utf-8 -*-
"""P11 任务图、幂等台账与检查点（2026-11-19）。

解决三件长任务里最容易出的事：
1. 任务不是一条直线：节点有依赖，只有 ready 的节点能跑；
2. 崩溃后续跑不能把已经成功的写动作再做一遍：每个非幂等动作有 fingerprint，
   成功写进 JSONL 台账，重放时先查台账；
3. 进程重启后要知道“做到哪了”：checkpoint 原子落盘，恢复时从最后一个完成节点继续。

它不执行动作；执行仍由 AgentRuntime/PcBridge 做，权限仍由 PcPolicy 管。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# 这些动作重复做会产生第二份结果，必须走台账。
NON_IDEMPOTENT_CAPS = frozenset({
    "file.copy", "file.move", "file.trash", "file.archive", "file.organize_execute",
    "ui.type", "ui.page_type", "ui.click", "ui.page_click", "ui.act",
    "browser.flow", "browser.cdp", "sys.shell", "sys.power", "app.close",
})


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _hash(value: Any) -> str:
    body = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def fingerprint(job_id: str, cap: str, args: dict[str, Any] | None = None,
                node_id: str = "") -> str:
    """动作指纹：同一任务、同一能力、同一参数只算一次。"""
    return _hash({"job": str(job_id), "node": str(node_id), "cap": str(cap),
                  "args": args or {}})


@dataclass
class TaskNode:
    node_id: str
    cap: str
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    expect: str = ""
    idempotent: bool = False
    verify: str = ""
    status: str = "pending"          # pending / running / done / failed / skipped
    result: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id, "cap": self.cap, "args": self.args,
            "depends_on": self.depends_on, "expect": self.expect,
            "idempotent": bool(self.idempotent), "verify": self.verify,
            "status": self.status, "result": self.result,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskNode":
        return cls(
            node_id=str(data.get("node_id") or data.get("id") or "node"),
            cap=str(data.get("cap") or ""),
            args=dict(data.get("args") or {}),
            depends_on=[str(x) for x in (data.get("depends_on") or [])],
            expect=str(data.get("expect") or ""),
            idempotent=bool(data.get("idempotent")),
            verify=str(data.get("verify") or ""),
            status=str(data.get("status") or "pending"),
            result=dict(data.get("result") or {}),
        )


class TaskGraph:
    """节点 + 依赖 + 状态；不执行动作。"""

    def __init__(self, nodes: list[TaskNode] | None = None):
        self.nodes: dict[str, TaskNode] = {}
        for node in nodes or []:
            self.add(node)

    def add(self, node: TaskNode) -> TaskNode:
        if not node.node_id:
            node.node_id = f"n{len(self.nodes) + 1}"
        self.nodes[node.node_id] = node
        return node

    @classmethod
    def from_steps(cls, steps: list[dict[str, Any]], *, prefix: str = "n") -> "TaskGraph":
        graph = cls()
        for idx, step in enumerate(steps, 1):
            node = TaskNode(
                node_id=f"{prefix}{idx}",
                cap=str(step.get("cap") or ""),
                args=dict(step.get("args") or {}),
                depends_on=[f"{prefix}{idx - 1}"] if idx > 1 else [],
                expect=str(step.get("expect") or ""),
                idempotent=str(step.get("cap") or "") not in NON_IDEMPOTENT_CAPS,
            )
            graph.add(node)
        return graph

    def get(self, node_id: str) -> TaskNode | None:
        return self.nodes.get(str(node_id))

    def ready(self) -> list[TaskNode]:
        out = []
        for node in self.nodes.values():
            if node.status != "pending":
                continue
            if all((self.nodes.get(dep) and self.nodes[dep].status in ("done", "skipped"))
                   for dep in node.depends_on):
                out.append(node)
        return out

    def mark(self, node_id: str, status: str, result: dict[str, Any] | None = None) -> TaskNode | None:
        node = self.get(node_id)
        if not node:
            return None
        node.status = str(status or node.status)
        if result is not None:
            node.result = dict(result)
        return node

    def to_dict(self) -> dict[str, Any]:
        return {
            "updated_at": _now(),
            "nodes": [node.to_dict() for node in self.nodes.values()],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskGraph":
        return cls([TaskNode.from_dict(x) for x in (data.get("nodes") or [])])


class IdempotencyLedger:
    """JSONL 台账：只记已经成功的非幂等动作。"""

    def __init__(self, data_dir: str | Path):
        self.path = Path(data_dir) / "pc" / "idempotency.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _read(self, limit: int = 800) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        rows: list[dict[str, Any]] = []
        try:
            for line in self.path.read_text(encoding="utf-8-sig").splitlines()[-limit:]:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict):
                    rows.append(item)
        except OSError:
            return []
        return rows

    def seen(self, key: str) -> dict[str, Any] | None:
        for item in self._read():
            if item.get("key") == key and item.get("ok"):
                return item
        return None

    def begin(self, key: str, *, job_id: str, cap: str, node_id: str = "") -> None:
        self._append({"key": key, "ok": False, "status": "begin",
                      "job_id": job_id, "cap": cap, "node_id": node_id, "at": _now()})

    def commit(self, key: str, *, job_id: str, cap: str, result: dict[str, Any] | None = None,
               node_id: str = "") -> None:
        self._append({"key": key, "ok": True, "status": "done",
                      "job_id": job_id, "cap": cap, "node_id": node_id,
                      "at": _now(), "result": _small(result)})

    def abort(self, key: str, *, job_id: str, cap: str, error: str = "") -> None:
        self._append({"key": key, "ok": False, "status": "failed",
                      "job_id": job_id, "cap": cap, "at": _now(), "error": str(error)[:300]})

    def _append(self, item: dict[str, Any]) -> None:
        # 单行追加；一行一次 write，崩溃最多丢最后一行，不会重放整份台账。
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError as exc:
                log.debug("台账 fsync 跳过：%s", exc)


class CheckpointStore:
    """任务检查点；每个 job 一个 JSON，原子替换。"""

    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir) / "pc" / "checkpoints"
        self.dir.mkdir(parents=True, exist_ok=True)

    def path(self, job_id: str) -> Path:
        safe = "".join(ch for ch in str(job_id) if ch.isalnum() or ch in "-_") or "job"
        return self.dir / f"{safe}.json"

    def save(self, job_id: str, state: dict[str, Any]) -> dict[str, Any]:
        state = dict(state)
        state["updated_at"] = _now()
        tmp = self.path(job_id).with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path(job_id))
        return state

    def load(self, job_id: str) -> dict[str, Any] | None:
        path = self.path(job_id)
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None


def _small(result: dict[str, Any] | None) -> dict[str, Any]:
    """台账里只留验收需要的字段，不存整页正文。"""
    if not isinstance(result, dict):
        return {}
    return {k: result.get(k) for k in ("ok", "path", "url", "title", "message", "error")
            if k in result}
