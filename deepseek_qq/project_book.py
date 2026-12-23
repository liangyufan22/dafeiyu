"""项目档案：让她把一件大事当"项目"来干，而不是每次只弄一点点。

以前的问题（2026-11-14 阿明提出）：她改代码时被四道闸卡着——
40 步、600 秒、14 步不动就收工、收尾只跑 12 个相关测试。
结果一个"便签插件"要拆成十几次施工，每次都要重新读文件、重新想上下文。

现在：一次施工 = 一个项目。
- 项目有名字、有要求、有计划清单、有日志、有改动清单、有花费。
- **默认一次做完**（2026-11-15 阿明要求）：不设软存档时间，不许干到一半停手。
  只有真卡住（连续只读不动笔）才写一条 checkpoint 存成 `paused`，下次调度接着干。
- 收尾有闸：计划没打勾不让收；测试没跑绿不让收（最多重试 `done_retries` 次）。

文件：`data/self_dev/project.json`（一份多项目的历史 + 一个当前 open 的）。
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_CFG = {
    "enabled": True,
    # 注意：施工循环实际读的是 self_dev.soft_checkpoint_seconds（默认 0=不设）。
    # 这一项保留只为历史配置兼容，且语义已改为"到点只提醒继续、不停手"。
    "soft_checkpoint_minutes": 90,
    "no_progress_steps": 14,         # 连续这么多步没动笔才算"卡住"
    "done_retries": 2,               # 收尾闸拦下后允许多少次补做
    "keep": 40,                      # 历史里留多少个项目
}

STATUSES = ("open", "paused", "done", "failed", "abandoned")


def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def _conf(cfg: dict | None) -> dict:
    out = dict(DEFAULT_CFG)
    if isinstance(cfg, dict):
        for key in DEFAULT_CFG:
            if key in cfg and cfg[key] is not None:
                out[key] = cfg[key]
    return out


class ProjectBook:
    """一个 JSON 文件装所有项目。并发只有她自己，够用。"""

    def __init__(self, data_dir: str | Path, cfg: dict | None = None):
        self.dir = Path(data_dir)
        self.path = self.dir / "self_dev" / "project.json"
        self.cfg = _conf(cfg)
        self._cache: dict[str, Any] | None = None

    # ---------- 读写 ----------
    def _load(self) -> dict[str, Any]:
        if self._cache is not None:
            return self._cache
        data: dict[str, Any] = {"projects": [], "current": ""}
        try:
            if self.path.exists():
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data.update(loaded)
        except Exception as exc:  # noqa: BLE001
            log.warning("项目档案读不了（按空的算）：%s", exc)
        if not isinstance(data.get("projects"), list):
            data["projects"] = []
        self._cache = data
        return data

    def _save(self) -> None:
        data = self._load()
        keep = int(self.cfg.get("keep") or 40)
        if len(data["projects"]) > keep:
            data["projects"] = data["projects"][-keep:]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    # ---------- 查 ----------
    def all(self) -> list[dict[str, Any]]:
        return list(self._load()["projects"])

    def get(self, pid: str) -> dict[str, Any] | None:
        for item in self._load()["projects"]:
            if item.get("id") == pid:
                return item
        return None

    def current(self) -> dict[str, Any] | None:
        """还开着的那个（open / paused）。"""
        pid = self._load().get("current") or ""
        item = self.get(pid) if pid else None
        if item and item.get("status") in ("open", "paused"):
            return item
        for item in reversed(self._load()["projects"]):
            if item.get("status") in ("open", "paused"):
                return item
        return None

    # ---------- 写 ----------
    def open(self, title: str, *, intent: str = "", plan: list[str] | None = None,
             now: datetime | None = None) -> dict[str, Any]:
        data = self._load()
        pid = f"pr-{uuid.uuid4().hex[:8]}"
        item = {
            "id": pid,
            "title": str(title or intent or "没起名字的活")[:60],
            "intent": str(intent or title or "")[:600],
            "status": "open",
            "created": _now_iso(now),
            "updated": _now_iso(now),
            "plan": [{"text": str(s)[:200], "done": False} for s in (plan or [])],
            "log": [],
            "changed": [],
            "cost": {"calls": 0, "tokens": 0},
            "checkpoints": [],
            "started_at": time.time(),
            "result": "",
        }
        data["projects"].append(item)
        data["current"] = pid
        self._save()
        return item

    def set_plan(self, pid: str, steps: list[str]) -> dict[str, Any]:
        item = self.get(pid)
        if not item:
            return {}
        item["plan"] = [{"text": str(s)[:200], "done": False} for s in steps if str(s).strip()]
        item["updated"] = _now_iso()
        self._save()
        return item

    def check(self, pid: str, index: int | None = None, *, text: str = "") -> dict[str, Any]:
        """打勾：给序号/给文字都行。"""
        item = self.get(pid)
        if not item:
            return {}
        plan = item.get("plan") or []
        for i, row in enumerate(plan):
            if index is not None and i == int(index):
                row["done"] = True
            elif text and str(text)[:20] in str(row.get("text") or ""):
                row["done"] = True
        item["updated"] = _now_iso()
        self._save()
        return item

    def tick(self, pid: str, step: int, action: str, thought: str = "",
             result: dict[str, Any] | None = None, *, changed: list[str] | None = None,
             tokens: int = 0) -> None:
        item = self.get(pid)
        if not item:
            return
        item["log"].append({
            "step": int(step), "action": str(action)[:40], "thought": str(thought)[:120],
            "ok": bool((result or {}).get("ok")) if isinstance(result, dict) else False,
            "error": str((result or {}).get("error") or "")[:160] if isinstance(result, dict) else "",
            "at": _now_iso(),
        })
        if len(item["log"]) > 400:
            item["log"] = item["log"][-400:]
        if changed:
            known = set(item.get("changed") or [])
            for rel in changed:
                if rel and rel not in known:
                    item["changed"].append(rel)
                    known.add(rel)
        if tokens:
            cost = item.setdefault("cost", {"calls": 0, "tokens": 0})
            cost["tokens"] = int(cost.get("tokens") or 0) + int(tokens)
            cost["calls"] = int(cost.get("calls") or 0) + 1
        item["updated"] = _now_iso()
        self._save()

    def checkpoint(self, pid: str, note: str = "", *, step: int = 0) -> dict[str, Any]:
        """干满一段就存档，状态变 paused（下次调度接着干）。"""
        item = self.get(pid)
        if not item:
            return {}
        item["checkpoints"].append({"at": _now_iso(), "step": int(step), "note": str(note)[:200]})
        item["status"] = "paused"
        item["updated"] = _now_iso()
        self._save()
        return item

    def close(self, pid: str, *, summary: str = "", ok: bool = True) -> dict[str, Any]:
        item = self.get(pid)
        if not item:
            return {}
        item["status"] = "done" if ok else "failed"
        item["result"] = str(summary)[:600]
        item["closed_at"] = _now_iso()
        item["updated"] = _now_iso()
        data = self._load()
        if data.get("current") == pid:
            data["current"] = ""
        self._save()
        return item

    # ---------- 给提示词/面板看的 ----------
    def brief(self, item: dict[str, Any] | None = None) -> str:
        """把项目状态压成几行，塞进施工提示词里（她才知道自己在第几步）。"""
        item = item or self.current()
        if not item:
            return ""
        plan = item.get("plan") or []
        done = sum(1 for row in plan if row.get("done"))
        lines = [f"【这个项目】{item.get('title')}（{item.get('id')}，状态 {item.get('status')}）"]
        if item.get("intent"):
            lines.append(f"他的要求：{str(item['intent'])[:200]}")
        if plan:
            lines.append(f"计划 {done}/{len(plan)}：")
            for i, row in enumerate(plan):
                lines.append(f"  {'✓' if row.get('done') else '·'} {i + 1}. {row.get('text')}")
        if item.get("changed"):
            lines.append("已经改过：" + "、".join(item["changed"][-6:]))
        if item.get("checkpoints"):
            last = item["checkpoints"][-1]
            lines.append(f"上次存档（第 {last.get('step')} 步）：{last.get('note')}")
        return "\n".join(lines)

    def gate(self, item: dict[str, Any] | None = None) -> dict[str, Any]:
        """收尾闸：计划没打勾 / 没跑测试 都不许说"做完了"。"""
        item = item or self.current()
        if not item:
            return {"ok": True, "why": ""}
        plan = item.get("plan") or []
        left = [row for row in plan if not row.get("done")]
        if left:
            return {"ok": False, "why": f"计划还剩 {len(left)} 条没做：" + "、".join(str(r.get('text'))[:24] for r in left[:3])}
        if item.get("changed") and not item.get("tests_ok"):
            return {"ok": False, "why": "改了文件但还没跑测试（先 action=test，绿了再说 done）"}
        return {"ok": True, "why": ""}

    def mark_tests(self, pid: str, ok: bool, detail: str = "") -> dict[str, Any]:
        item = self.get(pid)
        if not item:
            return {}
        item["tests_ok"] = bool(ok)
        item["tests_at"] = _now_iso()
        item["tests_detail"] = str(detail)[:300]
        item["updated"] = _now_iso()
        self._save()
        return item

    def status(self) -> dict[str, Any]:
        data = self._load()
        cur = self.current()
        recent = [{
            "id": p.get("id"), "title": p.get("title"), "status": p.get("status"),
            "updated": p.get("updated"), "changed": len(p.get("changed") or []),
            "plan": f"{sum(1 for r in (p.get('plan') or []) if r.get('done'))}/{len(p.get('plan') or [])}",
        } for p in data["projects"][-8:]]
        return {
            "ok": True,
            "enabled": bool(self.cfg.get("enabled")),
            "current": {"id": cur.get("id"), "title": cur.get("title"), "status": cur.get("status")} if cur else None,
            "brief": self.brief(cur) if cur else "",
            "recent": list(reversed(recent)),
            "count": len(data["projects"]),
            "config": self.cfg,
        }
