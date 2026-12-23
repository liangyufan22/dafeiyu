# -*- coding: utf-8 -*-
"""控制台 PC 任务时间线（2026-11-19）。"""
from __future__ import annotations

from pathlib import Path
from typing import Any


class PanelPc:
    def _pc_data_dir(self) -> Path:
        brain = getattr(self.app, "brain", None)
        cfg = getattr(self.app, "cfg", None)
        data = getattr(brain, "data_dir", None) or getattr(cfg, "data_dir", None)
        if data is None and cfg is not None and hasattr(cfg, "get"):
            data = cfg.get("bot.data_dir", "data")
        return Path(data or "data")

    def _pc_jobs_panel(self, query: dict[str, list[str]] | None = None) -> None:
        query = query or {}
        try:
            limit = min(50, max(1, int((query.get("limit") or ["12"])[0])))
        except (TypeError, ValueError):
            limit = 12
        from ..agent_runtime import JobStore, render_job
        store = JobStore(self._pc_data_dir())
        rows = store.all()[:limit]
        items: list[dict[str, Any]] = []
        for job in rows:
            items.append({
                "job_id": job.get("job_id"),
                "goal": job.get("goal"),
                "mode": job.get("mode"),
                "status": job.get("status"),
                "cycle": job.get("cycle"),
                "actions": job.get("actions"),
                "gate": job.get("gate") or {},
                "skill_id": job.get("skill_id"),
                "replay": bool(job.get("replay")),
                "injection": job.get("injection") or {},
                "updated_at": job.get("updated_at"),
                "timeline": [
                    {
                        "cycle": h.get("cycle"),
                        "cap": h.get("cap"),
                        "ok": h.get("ok"),
                        "error": (h.get("result") or {}).get("error"),
                        "at": h.get("at"),
                    }
                    for h in (job.get("history") or [])[-20:]
                ],
                "text": render_job(job, limit=3),
            })
        self._json({"ok": True, "items": items, "count": len(items)})

    def _pc_skills_panel(self, query: dict[str, list[str]] | None = None) -> None:
        from ..skill_bank import SkillBank
        bank = SkillBank(self._pc_data_dir())
        self._json({"ok": True, "items": bank.list(), "text": bank.render()})

    def _pc_eval_panel(self, query: dict[str, list[str]] | None = None) -> None:
        query = query or {}
        if str((query.get("run") or ["0"])[0]).lower() in ("1", "true", "yes"):
            from ..eval_suite import run_suite, render_suite
            result = run_suite()
            self._json({"ok": bool(result.get("ok")), "result": result,
                        "text": render_suite(result)})
            return
        self._json({"ok": True, "hint": "加 ?run=1 跑 10 个端到端门禁用例"})

    def _tools_panel(self, query: dict[str, list[str]] | None = None) -> None:
        """控制台只读：当前真实工具链注册了哪些、哪些可用。"""
        try:
            from ..toolkit import ToolKit
            brain = getattr(self.app, "brain", None)
            if brain is None:
                self._json({"ok": False, "error": "大脑还没起来"})
                return
            tk = getattr(brain, "_toolkit_cache", None)
            if tk is None:
                tk = ToolKit.for_brain(brain)
                brain._toolkit_cache = tk
            items = tk.catalog()
            self._json({
                "ok": True,
                "count": len(items),
                "available": sum(1 for x in items if x.get("available")),
                "items": items,
                "text": tk.catalog_text(full=False),
            })
        except Exception as exc:  # silent-ok: 面板只读，错误已回给调用方
            self._json({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
