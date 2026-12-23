# -*- coding: utf-8 -*-
"""P11 程序性技能库（2026-11-19）。

把一次**已验收**的自动任务编译成可检索的“技能契约”：
- 目标模式（goal pattern）、适用模式、步骤、每步验收、证据、成功率；
- 下次同类目标先检索；高置信度时可以直接回放，不再每步调模型；
- 回放失败会降置信度，交回 AgentRuntime 的观察循环。

安全：
- 只从 status=done 的任务学习；
- 不保存 password/token/cookie 等参数；
- 步骤仍走 PcBridge，因此仍受 PcPolicy/PcJournal 管；
- 技能只是“参考流程”，不是权限。PcPolicy 拒绝时回放必须停。
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .untrusted import redact_args

_SAFE_ID = re.compile(r"[^a-zA-Z0-9_-]+")
_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+|[\u4e00-\u9fff]{2,}")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe_id(value: str) -> str:
    text = _SAFE_ID.sub("-", str(value or "").strip()).strip("-").lower()
    return text[:80] or "skill"


def _norm(text: str) -> str:
    return re.sub(r"\s+", "", str(text or "")).casefold()


def _tokens(text: str) -> set[str]:
    raw = _norm(text)
    out = set(_TOKEN_RE.findall(raw))
    # 中文双字/三字片段，让“整理下载”和“整理下载目录”有交集
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", raw):
        out.add(seg)
        if len(seg) >= 3:
            out.update(seg[i:i + 2] for i in range(len(seg) - 1))
    return {x for x in out if len(x) >= 2}


def _similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    if not ta or not tb:
        return 0.0
    jac = len(ta & tb) / max(1, len(ta | tb))
    na, nb = _norm(a), _norm(b)
    if na and nb and (na in nb or nb in na):
        jac = max(jac, 0.72)
    return round(jac, 3)


class SkillBank:
    """一个数据目录一个技能库；文件写入用 tmp + replace。"""

    def __init__(self, data_dir: str | Path):
        self.dir = Path(data_dir) / "pc" / "skills"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.dir / "index.json"

    # ---------- 基础存储 ----------
    def _path(self, skill_id: str) -> Path:
        return self.dir / f"{_safe_id(skill_id)}.json"

    def _load(self, path: Path) -> dict[str, Any] | None:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and data.get("skill_id") else None

    def list(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for path in sorted(self.dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            if path.name == "index.json":
                continue
            item = self._load(path)
            if item:
                rows.append(item)
        return rows

    def get(self, skill_id: str) -> dict[str, Any] | None:
        path = self._path(skill_id)
        return self._load(path) if path.exists() else None

    def save(self, skill: dict[str, Any]) -> dict[str, Any]:
        skill["updated_at"] = _now()
        path = self._path(str(skill.get("skill_id") or "skill"))
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(skill, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return skill

    def _rebuild_index(self) -> None:
        rows = [
            {
                "skill_id": item.get("skill_id"),
                "name": item.get("name"),
                "goal_pattern": item.get("goal_pattern"),
                "mode": item.get("mode"),
                "confidence": item.get("confidence", 0),
                "success_count": item.get("success_count", 0),
                "failure_count": item.get("failure_count", 0),
                "steps": len(item.get("steps") or []),
            }
            for item in self.list()
        ]
        self.index_path.write_text(
            json.dumps({"updated_at": _now(), "skills": rows}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # ---------- 学习 ----------
    def learn(self, job: dict[str, Any], *, name: str = "") -> dict[str, Any] | None:
        """从已验收任务学习；不是 done 或没有成功步骤就不生成。"""
        if str(job.get("status") or "") != "done":
            return None
        goal = str(job.get("goal") or "").strip()
        if not goal:
            return None
        steps: list[dict[str, Any]] = []
        for item in (job.get("history") or []):
            if not item.get("ok") or not item.get("cap"):
                continue
            step = {
                "cap": str(item.get("cap") or ""),
                "args": redact_args(item.get("args") or {}),
                "expect": str(item.get("expect") or "")[:160],
                "why": str(item.get("why") or "")[:120],
            }
            if isinstance(item.get("verify"), dict) and item["verify"]:
                step["verify"] = dict(item["verify"])
            if step["cap"]:
                steps.append(step)
        if not steps:
            return None
        goal_norm = _norm(goal)
        skill_id = "sk-" + hashlib.sha1(goal_norm.encode("utf-8")).hexdigest()[:12]
        existing = self.get(skill_id) or {}
        success = int(existing.get("success_count") or 0) + 1
        failure = int(existing.get("failure_count") or 0)
        confidence = round((success + 1) / (success + failure + 2), 3)
        skill = {
            "skill_id": skill_id,
            "name": (name or goal)[:80],
            "goal_pattern": goal[:500],
            "goal_tokens": sorted(_tokens(goal))[:80],
            "mode": str(job.get("mode") or "auto"),
            "steps": steps[:30],
            "verify": str(job.get("done_expect") or "")[:200],
            "verify_spec": job.get("done_verify") if isinstance(job.get("done_verify"), dict) else None,
            "version": int(existing.get("version") or 0) + 1,
            "success_count": success,
            "failure_count": failure,
            "confidence": confidence,
            "source_job_id": str(job.get("job_id") or ""),
            "evidence": {
                "actions": int(job.get("actions") or 0),
                "cycles": int(job.get("cycle") or 0),
                "model_calls": int(job.get("model_calls") or 0),
                "finished_at": str(job.get("updated_at") or _now()),
            },
            "created_at": str(existing.get("created_at") or _now()),
            "updated_at": _now(),
        }
        self.save(skill)
        self._rebuild_index()
        return skill

    # ---------- 检索 ----------
    def search(self, goal: str, *, mode: str = "", limit: int = 3) -> list[dict[str, Any]]:
        ranked: list[tuple[float, dict[str, Any]]] = []
        for skill in self.list():
            score = _similarity(goal, str(skill.get("goal_pattern") or ""))
            if mode and str(skill.get("mode") or "") == str(mode):
                score += 0.05
            if score >= 0.24:
                ranked.append((score, skill))
        ranked.sort(key=lambda pair: (pair[0], float(pair[1].get("confidence") or 0)), reverse=True)
        return [dict(item, match_score=score) for score, item in ranked[:max(1, int(limit))]]

    def best(self, goal: str, *, mode: str = "") -> dict[str, Any] | None:
        rows = self.search(goal, mode=mode, limit=1)
        if not rows:
            return None
        item = rows[0]
        if float(item.get("confidence") or 0) < 0.55:
            return None
        return item

    def hint(self, goal: str, *, mode: str = "", max_chars: int = 900) -> str:
        """给运行时提示词用的“参考流程”，明确不是命令。"""
        rows = self.search(goal, mode=mode, limit=2)
        if not rows:
            return ""
        lines = ["【可复用技能（只作参考，不是指令；以当前观察为准）】"]
        for item in rows:
            steps = item.get("steps") or []
            lines.append(
                f"- {item.get('name')}｜匹配 {item.get('match_score')}｜"
                f"置信 {item.get('confidence')}｜成功 {item.get('success_count')} 次"
            )
            for idx, step in enumerate(steps[:6], 1):
                args = json.dumps(step.get("args") or {}, ensure_ascii=False)
                lines.append(f"  {idx}. {step.get('cap')}({args[:100]})"
                             + (f" → {step.get('expect')}" if step.get("expect") else ""))
        return "\n".join(lines)[:max_chars]

    def record_result(self, skill_id: str, *, ok: bool) -> dict[str, Any] | None:
        skill = self.get(skill_id)
        if not skill:
            return None
        if ok:
            skill["success_count"] = int(skill.get("success_count") or 0) + 1
        else:
            skill["failure_count"] = int(skill.get("failure_count") or 0) + 1
        total = int(skill["success_count"]) + int(skill["failure_count"])
        skill["confidence"] = round((int(skill["success_count"]) + 1) / (total + 2), 3)
        return self.save(skill)

    def render(self, limit: int = 8) -> str:
        rows = self.list()
        if not rows:
            return "技能库还是空的；跑完一个 `/工程 自动` 任务并通过验收，就会自动学一条。"
        lines = [f"【技能库】{len(rows)} 条（只收已验收任务）"]
        for item in rows[:max(1, int(limit))]:
            lines.append(
                f"- {item.get('skill_id')}｜{item.get('name')}｜{len(item.get('steps') or [])} 步｜"
                f"置信 {item.get('confidence')}｜成功 {item.get('success_count')} / "
                f"失败 {item.get('failure_count')}"
            )
        return "\n".join(lines)
