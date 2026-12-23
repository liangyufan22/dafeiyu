"""控制台 brain 接口（2026-11-15 第 6 批：从 console_panels.py 按域再切一刀）。

由 `console_panels.ConsolePanelsMixin` 组合，`Handler` 只认那一个名字。
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import mimetypes
import subprocess
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import safe_errors
from .. import curriculum, vision, web_routes
from ..web_io import DOCS_DIR, WEB_DIR, _maybe_gzip, _read_static, _usage_stats, deepseek_qq_video_panel
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)


class PanelBrain:
    def _group_turn_panel(self, query: dict | None = None) -> None:
        """群聊旁听面板：现在在聊什么、她在第几档、刚才为什么没说话。"""
        try:
            from .. import group_turn
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("brain._group_turn_panel", exc)
            self._json({"ok": False, "error": f"读不到群聊台阶模块：{exc}"}, 500)
            return
        brain = getattr(getattr(self, "app", None), "brain", None)
        if brain is None:
            self._json({"ok": False, "error": "脑还没起来"}, 500)
            return
        cfg = self.app.cfg
        state = brain.store.state
        names: dict[int, str] = {}
        try:
            for g in brain.onebot.get_group_list() or []:
                names[int(g.get("group_id") or 0)] = str(g.get("group_name") or "")
        except Exception as exc:  # noqa: BLE001
            log.debug("取群名失败：%s", exc)
        book = state.get("group_turn") or {}
        gids = []
        for key in book.keys():
            try:
                gids.append(int(key))
            except (TypeError, ValueError) as exc:
                safe_errors.handle("brain._group_turn_panel", exc)
                continue
        for path in sorted((cfg.data_dir / "groups").glob("*.jsonl"))[-8:]:
            try:
                gid = int(path.stem)
            except ValueError:
                continue
            if gid not in gids:
                gids.append(gid)
        gids = gids[-8:]
        self_id = int(state.get("self_id") or 0)
        items = []
        for gid in gids:
            try:
                rows = brain.store.group_history(gid, 12)
                snap = group_turn.snapshot(
                    state, gid, rows, self_id=self_id, cfg=cfg)
                snap["name"] = names.get(gid) or f"群 {gid}"
                items.append(snap)
            except Exception as exc:  # noqa: BLE001
                log.debug("群 %s 台阶快照失败：%s", gid, exc)
        self._json({
            "ok": True,
            "settings": group_turn.settings(cfg),
            "labels": group_turn.STEP_LABEL,
            "groups": items,
            "recent": list(state.get("group_turn_why") or [])[-20:],
        })

    def _eq_panel(self, query: dict) -> None:
        """她这一轮怎么想的：读空气 → 选策略 → 出口闸改了什么。

        数据全来自 data/traces（social_read / eq_strategy / eq_guard 三个 note），
        按天回收，默认 7 天——和阿明 2026-11-10 拍板的一致。
        """
        from .. import turn_trace
        import re

        def _one(name: str, default: int, lo: int, hi: int) -> int:
            raw = query.get(name) or []
            if isinstance(raw, list):
                raw = raw[0] if raw else default
            try:
                got = int(raw)
            except (TypeError, ValueError) as exc:
                safe_errors.handle("brain._one", exc)
                return default
            return max(lo, min(hi, got))

        days = _one("days", 7, 1, 14)
        limit = _one("limit", 60, 1, 300)
        rows: list[dict] = []
        for back in range(days):
            day = f"{(datetime.now() - timedelta(days=back)):%Y-%m-%d}"
            try:
                got = turn_trace.recent(limit=400, day=day)
            except Exception as exc:  # noqa: BLE001
                log.warning("读回合记录失败（%s）：%s", day, exc)
                continue
            for row in got:
                if not (row.get("social_read") or row.get("eq_strategy") or row.get("eq_guard")):
                    continue
                raw_read = row.get("social_read") or ""
                read: dict = {}
                if isinstance(raw_read, str) and raw_read.startswith("{"):
                    try:
                        read = json.loads(raw_read)
                    except Exception as exc:  # noqa: BLE001
                        safe_errors.handle("brain._eq_panel", exc)
                        read = {}
                guard = str(row.get("eq_guard") or "")
                acts = [part for part in re.split(r"[；;]", guard) if part.strip()]
                reply = str(row.get("reply") or "")
                rows.append({
                    "at": row.get("at"),
                    "seq": row.get("seq"),
                    "kind": row.get("kind"),
                    "user": str(row.get("user") or "")[:120],
                    "reply": reply[:200],
                    "reply_chars": len(reply),
                    "questions": reply.count("？") + reply.count("?"),
                    "read": read,
                    "strategy": str(row.get("eq_strategy") or ""),
                    "guard": acts,
                    "changed": bool(acts),
                })
        rows.sort(key=lambda r: (str(r.get("at") or ""), int(r.get("seq") or 0)), reverse=True)
        total = len(rows)
        rows = rows[:limit]
        # 统计：命中率、问句密度、情绪分布——验收就看这几个数
        asked = sum(1 for row in rows if row["questions"])
        changed = sum(1 for row in rows if row["changed"])
        emos: dict[str, int] = {}
        for row in rows:
            key = str((row["read"] or {}).get("emotion") or "—")
            emos[key] = emos.get(key, 0) + 1
        self._json({
            "ok": True,
            "days": days,
            "count": len(rows),
            "total": total,
            "stat": {
                "asked": asked,
                "asked_rate": round(asked / len(rows) * 100, 1) if rows else 0.0,
                "changed": changed,
                "changed_rate": round(changed / len(rows) * 100, 1) if rows else 0.0,
                "avg_chars": round(sum(r["reply_chars"] for r in rows) / len(rows), 1) if rows else 0.0,
                "emotions": dict(sorted(emos.items(), key=lambda kv: -kv[1])),
            },
            "rows": rows,
        })

    def _talk_material_panel(self, query: dict) -> None:
        """她主动开口拿什么当由头：现在手里有什么、上次说了什么、哪类他爱接。"""
        from datetime import datetime

        from .. import talk_material

        brain = getattr(self.app, "brain", None)
        state = getattr(getattr(brain, "store", None), "state", {}) or {}
        cfg = getattr(brain, "cfg", None)
        now = datetime.now()
        cards: list = []
        picked: list = []
        try:
            cards = talk_material.collect(
                now,
                store=brain.store,
                cfg=cfg,
                hub=getattr(brain, "memory_hub", None),
                persona=getattr(brain, "persona", None),
            )
            picked = talk_material.pick(cards, now, state=state, cfg=cfg)
        except Exception as exc:  # noqa: BLE001
            log.warning("算她手上的由头失败：%s", exc)
        # parse_qs 给的是 {key: [value]}，直接 int() 会 TypeError（?limit=5 就会 500）
        raw_limit = query.get("limit")
        if isinstance(raw_limit, (list, tuple)):
            raw_limit = raw_limit[0] if raw_limit else None
        try:
            limit = max(1, min(50, int(raw_limit))) if raw_limit is not None else 10
        except (TypeError, ValueError) as exc:
            safe_errors.handle("brain._talk_material_panel", exc)
            limit = 10
        payload = talk_material.stats(state, now, limit=limit)
        payload.update(
            {
                "ok": True,
                "candidates": len(cards),
                "picked": [
                    {
                        "anchor": c.anchor,
                        "kind": c.kind,
                        "label": talk_material.KIND_LABEL.get(c.kind, c.kind),
                        "text": c.text,
                        "line": c.line(now),
                    }
                    for c in picked
                ],
                "available": [
                    {
                        "kind": c.kind,
                        "label": talk_material.KIND_LABEL.get(c.kind, c.kind),
                        "text": c.text[:90],
                    }
                    for c in cards[:20]
                ],
                "kinds_all": [
                    {"kind": k, "label": v} for k, v in talk_material.KIND_LABEL.items()
                ],
            }
        )
        self._json(payload)

    def _friend_initiative_panel(self, query: dict) -> None:
        """她自己决定找谁聊：现在想找谁、为什么、最近找过谁。"""
        initiative = getattr(self.app.brain, "friend_initiative", None)
        if initiative is None:
            self._json({"ok": False, "error": "还没装上这个功能"}, 404)
            return
        from datetime import datetime

        now = datetime.now()
        drives: dict = {}
        try:
            drives = self.app.brain.drives.snapshot()
        except Exception as exc:  # noqa: BLE001
            log.debug("读内驱力失败：%s", exc)
        attitude: dict = {}
        try:
            attitude = self.app.brain.attitudes.effective(
                int(self.app.brain.store.state.get("owner_qq") or 0),
                self.app.brain.persona,
                self.app.brain.store.state,
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("读态度失败：%s", exc)
        friends: dict = {}
        try:
            friends = self.app.brain._friend_map()
        except Exception as exc:  # noqa: BLE001
            log.debug("读好友列表失败：%s", exc)
        cands = initiative.candidates(now, friends=friends, drives=drives, attitude=attitude)
        self._json(
            {
                "ok": True,
                "settings": initiative.settings(),
                "blocked": initiative.blocked_reason(now),
                "sent_today": initiative.sent_today(now),
                "candidates": cands,
                "recent": initiative.recent(20),
                # 她手边能拿去聊的东西（刷到的、玩到的、心里冒出来的）
                "share": initiative._share_box(now),  # noqa: SLF001
            }
        )

    def _subsystems_panel(self, query: dict) -> None:
        """子系统总览：十个格子谁管什么、装了什么、健不健康。

        带 `?key=memory` 就只回那一格的模块明细（模块名 + 行数 + 首行说明），
        面板点开一格才去拉明细，省得一次吐 112 个模块。
        """
        from .. import subsystems as subsys

        key = str((query.get("key") or [""])[0] if isinstance(query.get("key"), list)
                  else (query.get("key") or "")).strip()
        if key:
            one = subsys.get(key)
            if not one:
                self._json({"ok": False, "error": f"没有这个子系统：{key}"}, 404)
                return
            mods: list[dict] = []
            for name in one.get("modules") or []:
                path = Path(__file__).resolve().parent / f"{name}.py"
                info = {"name": name, "lines": 0, "doc": "", "exists": path.exists()}
                try:
                    text = path.read_text("utf-8")
                    info["lines"] = text.count("\n") + 1
                    for line in text.splitlines()[:40]:
                        s = line.strip()
                        if s and not s.startswith(("\"\"\"", "\'\'\"", "import ", "from ", "#")):
                            info["doc"] = s.strip('"').strip("'")[:60]
                            break
                except OSError as exc:
                    _se.handle("panels/brain.py::PanelBrain._subsystems_panel::1", exc, level="log")
                mods.append(info)
            self._json({"ok": True, "item": one, "modules": mods})
            return

        brain = getattr(self, "app", None)
        brain = getattr(brain, "brain", None)
        cfg = getattr(brain, "cfg", None)
        data_dir = Path(getattr(cfg, "data_dir", "data")) if cfg else Path("data")
        health = {}
        try:
            health = subsys.health(cfg, data_dir) or {}
        except Exception as exc:  # noqa: BLE001
            log.warning("子系统体检失败：%s", exc)
        status_of = {str(i.get("key")): i for i in (health.get("items") or [])}
        overview = subsys.overview()
        for item in overview.get("items") or []:
            st = status_of.get(str(item.get("key"))) or {}
            item["status"] = st.get("status") or ""
            item["problems"] = st.get("problems") or []
            item["notes"] = st.get("notes") or []
            item["module_count"] = len(item.get("modules") or [])
        self._json({"ok": True, **overview})

    def _scheduler_panel(self) -> None:
        """调度面板：每个任务上次什么时候跑、该多久跑一次、跳过几次、最近报的错。"""
        sched = getattr(self.app, "scheduler", None) or getattr(self.app.brain, "scheduler", None)
        if sched is None or not hasattr(sched, "status"):
            self._json({"ok": True, "enabled": False, "tasks": [], "task_count": 0})
            return
        st = sched.status()
        st["ok"] = True
        st["enabled"] = True
        self._json(st)

    def _traces(self, query: dict) -> None:
        from .. import turn_trace

        limit = int((query.get("limit") or ["60"])[0] or 60)
        keyword = (query.get("q") or [""])[0]
        rows = turn_trace.recent(limit=max(1, min(500, limit)), q=keyword)
        self._json({
            "ok": True,
            "count": len(rows),
            "rows": rows,
            "stats": turn_trace.stats(days=7),
        })

    def _trace(self, query: dict) -> None:
        from .. import turn_trace

        tid = (query.get("tid") or [""])[0]
        row = turn_trace.get(tid)
        if not row:
            self._json({"ok": False, "error": "没有这一轮"}, 404)
            return
        ref = str(row.get("sys_ref") or "")
        self._json({
            "ok": True,
            "row": row,
            "system_prompt": turn_trace.system_prompt(ref) if ref else "",
        })

    def _voice_scene(self) -> None:
        from .. import voice_scene

        self._json({"ok": True, "scene": voice_scene.status(self.app.store.state, self.app.cfg)})
