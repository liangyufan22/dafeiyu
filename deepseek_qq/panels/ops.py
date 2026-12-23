"""控制台 ops 接口（2026-11-15 第 6 批：从 console_panels.py 按域再切一刀）。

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
from ..auto_settings import AUTO_KEYS
from ..web_io import DOCS_DIR, WEB_DIR, _maybe_gzip, _read_static, _usage_stats, deepseek_qq_video_panel

log = logging.getLogger(__name__)


class PanelOps:
    def _tasks(self) -> None:
        folder = self.app.cfg.data_dir / "tasks"
        items = []
        if folder.exists():
            for path in sorted(folder.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)[:50]:
                try:
                    first = path.read_text(encoding="utf-8").splitlines()[0]
                except (OSError, IndexError) as exc:
                    safe_errors.handle("ops._tasks", exc)
                    first = path.stem
                items.append(
                    {
                        "name": path.name,
                        "title": first.lstrip("# ").strip(),
                        "size": path.stat().st_size,
                        "mtime": datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
                    }
                )
        self._json({"ok": True, "items": items})

    def _task(self, query: dict[str, list[str]]) -> None:
        name = Path((query.get("name") or [""])[0]).name
        folder = self.app.cfg.data_dir / "tasks"
        path = folder / name
        if not name or not path.exists() or path.suffix != ".md":
            self._json({"ok": False, "error": "not found"}, 404)
            return
        self._json({"ok": True, "name": name, "content": path.read_text(encoding="utf-8")})

    def _proxies(self) -> None:
        state = self.app.store.state
        proxies = state.get("proxy_chats") or {}
        target = state.get("action_target") or {}
        self._json(
            {
                "ok": True,
                "items": [
                    {"qq": qq, **item} for qq, item in proxies.items() if isinstance(item, dict)
                ],
                "target": target,
                "last_draft": state.get("last_draft") or "",
            }
        )

    def _permission_data(self) -> dict[str, Any]:
        cfg = self.app.cfg
        return {
            "allow_other_private": bool(cfg.get("bot.allow_other_private", True)),
            "friend_auto_accept": bool(cfg.get("bot.friend_auto_accept", True)),
            "group_invite_auto_accept": bool(cfg.get("bot.group_invite_auto_accept", True)),
            "group_join_auto_accept": bool(cfg.get("bot.group_join_auto_accept", False)),
            "group_reply_all": bool(cfg.get("bot.group_reply_all", True)),
            "group_reply_chance": float(cfg.get("bot.group_reply_chance", 0.15)),
            "group_mention_gate": cfg.get("bot.group_mention_gate", {}) or {},
            "group_rate": cfg.get("bot.group_rate", {}) or {},
            "group_cooldown_minutes": float(cfg.get("bot.group_cooldown_minutes", 5)),
            "group_engaged_minutes": float(cfg.get("bot.group_engaged_minutes", 5)),
            "group_humanize": bool((cfg.get("bot.group_humanize") or {}).get("enabled", True)),
            "voice_guard": cfg.get("bot.voice_guard", {}) or {},
            "memory_replay": cfg.get("bot.memory_replay", {}) or {},
            "vision_enabled": bool(cfg.get("bot.vision.enabled", True)),
            "stickers_auto_collect": bool((cfg.get("bot.stickers") or {}).get("auto_collect", True)),
            "people_learning": bool(cfg.get("bot.people_learning", True)),
            "self_edit_auto": bool(cfg.get("bot.self_edit.auto_apply", True)),
            "autonomy": cfg.get("bot.autonomy") or {},
            "group_turn": cfg.get("bot.group_turn") or {},
        }

    def _permissions(self) -> None:
        self._json({"ok": True, **self._permission_data()})

    def _systems(self) -> None:
        brain = self.app.brain
        try:
            payload = {
                "ok": True,
                "psychology": brain.psychology.status_text(),
                "cognition": brain.cognition.status_text(),
                "behavior": brain.behavior.status_text(),
                "language": brain.language.status_text(),
                "central": brain.central.status_text(),
                "central_health": (brain.central._data().get("health_issues") or []),
                "comfort": brain.comfort_status(),
                "agency": brain.agency.status(),
                "human_brain": brain.human_brain.status(),
                "catch_up": brain.catch_up.status(),
                "curriculum": {
                    "count": len(curriculum.entries()),
                    "stages": ["小学", "初中", "高中"],
                },
            }
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("ops._systems", exc)
            payload = {"ok": False, "error": str(exc)}
        self._json(payload)

    def _curriculum(self, query: dict) -> None:
        stage = (query.get("stage") or [""])[0]
        subject = (query.get("subject") or [""])[0]
        if stage or subject:
            text = curriculum.detail(stage, subject)
        else:
            text = curriculum.catalog(stage)
        self._json({
            "ok": True,
            "stage": stage,
            "subject": subject,
            "text": text,
            "subjects": {
                s: [row.get("subject") for row in curriculum.entries() if row.get("stage") == s]
                for s in curriculum.STAGES
            },
        })

    def _start_system(self) -> None:
        """控制台的一键启动：服务在跑时，负责把 NapCat/QQ 拉起来。"""
        try:
            info = self.app.brain.onebot.login_info(cache_seconds=0)
            reachable = bool(info.get("reachable") or info.get("online"))
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("ops._start_system", exc)
            reachable = False
        if reachable:
            self._json({"ok": True, "already": True, "message": "NapCat 已经在线"})
            return
        script = self.app.cfg.root / "start-napcat.bat"
        if not script.exists():
            self._json({"ok": False, "error": "找不到 start-napcat.bat"}, 404)
            return
        try:
            subprocess.Popen(
                ["cmd.exe", "/c", str(script)],
                cwd=str(self.app.cfg.root),
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            self._json({"ok": False, "error": str(exc)}, 500)
            return
        self._json({
            "ok": True,
            "already": False,
            "message": "正在启动 NapCat，大约等 15~25 秒；如果 QQ 已经开着但没注入，请先完全退出 QQ 再点一次。",
        })

    def _model(self) -> None:
        llm = self.app.brain.llm
        key = str(getattr(llm, "api_key", "") or "")
        masked = (key[:4] + "…" + key[-4:]) if len(key) > 10 else ("已设置" if key else "")
        self._json(
            {
                "ok": True,
                "provider": "OpenAI 兼容",
                "api_key_set": bool(key),
                "api_key_masked": masked,
                "base_url": str(getattr(llm, "base_url", "") or ""),
                "model": str(getattr(llm, "model", "") or ""),
                "temperature": float(getattr(llm, "temperature", 1.05)),
                "max_tokens": int(getattr(llm, "max_tokens", 700)),
                "timeout": int(getattr(llm, "timeout", 90)),
            }
        )

    def _code_health(self) -> None:
        """代码体征：主脑拆分后每个模块多大、测试套件有没有过、最近一次自检。"""
        # 拆进 panels/ 之后 __file__ 的父目录是 panels/ 不是包根，这里要往上退一层，
        # 否则"最大模块"统计的其实是面板自己（2026-11-15 修）。
        root = Path(__file__).resolve().parents[1]
        modules = []
        for path in sorted(root.glob("brain*.py")):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            modules.append({
                "name": path.name,
                "chars": len(text),
                "lines": text.count("\n") + 1,
                "methods": text.count("\n    def ") + text.count("\n    async def "),
            })
        modules.sort(key=lambda m: -m["chars"])
        dev = getattr(self.app.brain, "self_dev", None)
        cfg = self.app.cfg.get("bot.self_dev", {}) or {}
        recent = []
        if dev is not None:
            recent = [r for r in dev.audit(30) if r.get("action") in ("smoke", "tests", "patch", "write")][-6:]
        total_lines = 0
        package_files = 0
        for path in root.rglob("*.py"):
            if "__pycache__" in path.parts:
                continue
            try:
                total_lines += path.read_text(encoding="utf-8", errors="replace").count("\n")
            except OSError:
                continue
            package_files += 1
        self._json({
            "ok": True,
            "modules": modules,
            "biggest": modules[0] if modules else {},
            "write_limit": 400_000,
            "tests": list(cfg.get("tests") or []),
            "recent": recent,
            "package": {"files": package_files, "lines": total_lines},
            "budget": {"brain_max": 60_000, "module_max": 400_000},
            # 最近一次报错，方便一眼看出是代码问题还是模型通道/余额问题
            "last_error": self.app.store.state.get("last_error") or "",
            "last_error_at": self.app.store.state.get("last_error_at") or "",
        })

    def _self_dev(self) -> None:
        """她自己改自己的通道：审计记录、备份数、待验证状态。"""
        dev = getattr(self.app.brain, "self_dev", None)
        if dev is None:
            self._json({"ok": False, "error": "自修改模块未初始化"}, 500)
            return
        try:
            data = dev.snapshot()
            cfg = (self.app.cfg.get("bot.self_dev", {}) or {})
            data["max_steps"] = int(cfg.get("max_steps", 0))
            data["budget_seconds"] = float(cfg.get("budget_seconds", 1800))
            data["auto_restart"] = bool(cfg.get("auto_restart", True))
            data["progress"] = self.app.brain.build_progress.snapshot()
            data["files"] = dev.list_files("deepseek_qq/*.py")[:60]
            self._json({"ok": True, **data})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("ops._self_dev", exc)
            self._json({"ok": False, "error": str(exc)}, 500)

    def _brain_model(self) -> None:
        status = self.app.brain.brain_status()
        key = str(getattr(self.app.brain.llm, "api_key", "") or "")
        status["api_key_set"] = bool(key)
        status["api_key_masked"] = (key[:4] + "…" + key[-4:]) if len(key) > 10 else ("已设置" if key else "")
        status["note"] = "上游（apikey/接口/模型）统一用大肥鱼主配置，这里只调脑子用多少 token"
        self._json({"ok": True, **status})

    def _update_brain_model(self, data: dict) -> None:
        status = self.app.brain.configure_brain_model(data)
        self._json({"ok": True, **status})

    def _update_model(self, data: dict) -> None:
        cfg = self.app.cfg
        llm = self.app.brain.llm
        from .. import llm_factory

        if "api_key" in data:
            key = str(data.get("api_key") or "").strip()
            if key and key != "******":
                llm.api_key = key
                cfg.set("deepseek.api_key", key)
                llm_factory.apply(self.app.brain, api_key=key)
        if "base_url" in data:
            url = str(data.get("base_url") or "").strip().rstrip("/")
            if url and not url.startswith(("http://", "https://")):
                self._json({"ok": False, "error": "base_url 必须是 http/https"}, 400)
                return
            if url:
                llm.base_url = url
                cfg.set("deepseek.base_url", url)
                llm_factory.apply(self.app.brain, base_url=url)
        if "model" in data:
            model = str(data.get("model") or "").strip()
            if model:
                llm.model = model[:80]
                cfg.set("deepseek.model", llm.model)
                llm_factory.apply(self.app.brain, model=llm.model)
        for key, low, high, cast in (
            ("temperature", 0.0, 2.0, float),
            ("max_tokens", 128, 8192, int),
            ("timeout", 5, 180, int),
        ):
            if key in data:
                value = max(low, min(high, cast(data[key])))
                setattr(llm, key, value)
                cfg.set(f"deepseek.{key}", value)
        cfg.save()
        self._model()

    def _test_model(self, data: dict) -> None:
        prompt = str(data.get("prompt") or "只回一句：连接正常").strip()[:200]
        try:
            reply = self.app.brain.llm.chat(
                [
                    {"role": "system", "content": "你是连通性测试。只回一句很短的中文，不要解释。"},
                    {"role": "user", "content": prompt},
                ],
                purpose="model_test",
                temperature=0.2,
                max_tokens=80,
                # 面板上的「测试连接」必须真去连一次，不能被熔断短路成"不可用"
                force=True,
            )
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("ops._test_model", exc)
            self._json({"ok": False, "error": str(exc)})
            return
        self._json({"ok": True, "reply": str(reply).strip()[:500]})

    def _config_schema(self) -> None:
        cfg = self.app.cfg
        sections = [
            ("deepseek", "模型接入", ["base_url", "model", "temperature", "max_tokens", "timeout"]),
            ("bot.qzone", "QQ 动态", ["enabled", "interval_hours", "max_posts", "recognize_images", "max_images_per_post"]),
            ("bot.moments", "说说", ["enabled", "daily_at", "max_per_day", "image_path", "notify_owner"]),
            ("bot.vision", "视觉识别", ["enabled", "max_side"]),
            ("bot.proactive", "主动消息", ["enabled", "min_gap_minutes", "min_idle_minutes", "max_per_day"]),
            ("bot.other_chat", "对外会话", ["enabled", "reply_chance", "per_person_daily", "global_daily"]),
            ("bot.friend_daily", "好友问候", ["enabled", "daily_limit", "window_start", "window_end"]),
            ("bot.friend_chat", "好友聊天总开关", ["enabled"]),
            ("bot.group_rate", "群频率", ["max_per_hour", "max_per_day", "max_consecutive"]),
            ("bot.group_mention_gate", "群 @ 判断", ["enabled", "free_member_limit", "base_chance"]),
            ("bot.group_social", "群主动", ["enabled", "max_per_day", "min_gap_minutes", "chance"]),
            ("bot.stickers", "表情", ["enabled", "chance", "auto_collect", "collect_chance"]),
            ("bot.humanize", "拟人节奏", ["enabled", "min_delay_seconds", "max_delay_seconds", "multi_bubble_chance"]),
        ]
        out = []
        for path, label, keys in sections:
            data = cfg.get(path, {}) or {}
            fields = []
            for key in keys:
                value = data.get(key) if isinstance(data, dict) else None
                if key in ("api_key", "access_token", "webhook_secret", "dashboard_token"):
                    value = "***"
                fields.append({"key": key, "value": value})
            out.append({"path": path, "label": label, "fields": fields})
        self._json({"ok": True, "sections": out})

    def _update_config(self, data: dict) -> None:
        path = str(data.get("path") or "").strip()
        allowed = (
            "bot.qzone.", "bot.moments.", "bot.vision.", "bot.proactive.",
            "bot.other_chat.", "bot.friend_daily.", "bot.friend_chat.", "bot.group_rate.",
            "bot.group_mention_gate.", "bot.group_social.", "bot.learning.",
            "bot.stickers.", "bot.humanize.",
            "deepseek.",
        )
        if not path.startswith(allowed) or "api_key" in path or "token" in path or "secret" in path:
            self._json({"ok": False, "error": "这个配置项不允许通过通用接口修改"}, 400)
            return
        value = data.get("value")
        if isinstance(value, (dict, list)):
            self._json({"ok": False, "error": "value 必须是数字/字符串/布尔"}, 400)
            return
        # 自适应键（AUTO_KEYS）读的时候会被 adaptive 投影覆盖，直接写 data 等于白写：
        # 2026-12-17 发现「面板把说说一天最多改成 3 却不生效」就是这么来的。
        # 主人通过面板显式改的值，应当落到 bot.adaptive.overrides（优先级最高）。
        if path in AUTO_KEYS:
            cfg = self.app.cfg
            bot_node = cfg.data.setdefault("bot", {})
            adaptive_node = bot_node.setdefault("adaptive", {})
            overrides = adaptive_node.setdefault("overrides", {})
            if not isinstance(overrides, dict):
                overrides = {}
                adaptive_node["overrides"] = overrides
            overrides[path] = value
            cfg.save()
        else:
            self.app.cfg.set(path, value)
            self.app.cfg.save()
        self._json({"ok": True, "path": path, "value": value, "override": path in AUTO_KEYS})

    def _self_edits(self, query: dict[str, list[str]]) -> None:
        editor = self.app.brain.self_editor
        edit_id = (query.get("id") or [""])[0]
        if edit_id:
            proposal = editor.get(edit_id)
            if not proposal:
                self._json({"ok": False, "error": "not found"}, 404)
                return
            path = editor.dir / f"{Path(edit_id).name}.md"
            self._json(
                {
                    "ok": True,
                    "proposal": proposal,
                    "markdown": path.read_text(encoding="utf-8") if path.exists() else "",
                }
            )
            return
        self._json({"ok": True, "items": editor.list()})

    def _log_tail(self, query: dict) -> None:
        lines = int((query.get("lines") or ["200"])[0] or 200)
        lines = max(10, min(2000, lines))
        path = Path(str(self.app.cfg.get("bot.data_dir", "data"))) / "bot.log"
        if not path.exists():
            self._json({"ok": True, "lines": [], "note": "还没有日志"})
            return
        try:
            with path.open("rb") as fh:
                fh.seek(0, 2)
                size = fh.tell()
                fh.seek(max(0, size - 400 * 1024))
                raw = fh.read().decode("utf-8", "replace")
            tail = raw.splitlines()[-lines:]
        except OSError as exc:
            self._json({"ok": False, "error": str(exc)}, 500)
            return
        self._json({"ok": True, "lines": tail, "size": size})
