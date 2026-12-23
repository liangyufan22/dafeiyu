"""控制台 memory 接口（2026-11-15 第 6 批：从 console_panels.py 按域再切一刀）。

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

log = logging.getLogger(__name__)


class PanelMemory:
    def _memory_search_panel(self, query=None) -> None:
        """按关键词翻记忆（老链内联 json，2026-11-15 收进表里）。"""
        query = query or {}
        q = (query.get("q") or [""])[0] if hasattr(query, "get") else ""
        self._json({
            "ok": True,
            "query": q,
            "results": self.app.store.bank.search(q, limit=30),
        })

    def _memory(self, query: dict[str, list[str]] | None = None) -> None:
        """记忆总览。**只发面板真正要渲染的条数**（以前 150 facts + 100 episodes 一次 162KB）。

        面板各列表分别只显示 30/20/12/12 条，所以默认裁剪；要全量加 `?full=1`。
        真实总数看 `stats`（面板的计数应该用它，而不是数组长度）。
        """
        store = self.app.store
        data = store.bank.export()
        # 2026-11-15：把"记忆是按多少配额注入的"一起报上来（以前只能读代码猜）
        try:
            from .. import memory_bank as _mb

            data["context"] = _mb.context_settings()
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("memory._memory", exc)
            data["context"] = {"error": "%s: %s" % (type(exc).__name__, exc)}
        with store.lock:
            data["moments"] = list(reversed(store.moments[-20:]))
        raw = str(((query or {}).get("full") or ["0"])[0]).lower()
        if raw not in ("1", "true", "yes", "all"):
            data["facts"] = list(data.get("facts") or [])[:30]
            data["episodes"] = list(data.get("episodes") or [])[:20]
            data["journal"] = list(data.get("journal") or [])[:12]
            data["knowledge"] = list(data.get("knowledge") or [])[:12]
        self._json({"ok": True, **data})

    def _people(self) -> None:
        # 以前这里固定只给前 50 个（597 个人永远看不全），现在给全量并带回 total
        payload = {"ok": True, **self.app.store.people.export(limit=0)}
        # 2026-11-14 C-2：顺手把她"随用随学"今天花了几次报上来（面板能看额度）
        try:
            from .. import person_lazy as _person_lazy

            payload["lazy"] = _person_lazy.panel(cfg=self.app.cfg, data_dir=self.app.store.dir)
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("memory._people", exc)
            payload["lazy"] = {"ok": False, "error": type(exc).__name__}
        self._json(payload)

    def _important_people(self) -> None:
        brain = self.app.brain
        items = []
        for qq_text, profile in (self.app.store.people.people or {}).items():
            try:
                qq = int(qq_text)
            except (TypeError, ValueError) as exc:
                safe_errors.handle("memory._important_people", exc)
                continue
            if not qq or qq == brain.owner_qq:
                continue
            if not brain._is_important_person(qq):
                continue
            items.append(
                {
                    "qq": qq,
                    "names": profile.get("names", []),
                    "name": str((profile.get("names") or [qq])[-1]),
                    "relation": str(profile.get("relation") or ""),
                    "important": profile.get("important"),
                    "message_count": int(profile.get("message_count") or 0),
                    "last_seen": profile.get("last_seen", ""),
                    "groups": profile.get("groups", {}),
                }
            )
        items.sort(key=lambda item: item["message_count"], reverse=True)
        self._json({"ok": True, "count": len(items), "items": items})

    def _update_important_person(self, data: dict) -> None:
        try:
            qq = int(data.get("qq") or 0)
        except (TypeError, ValueError) as exc:
            safe_errors.handle("memory._update_important_person", exc)
            qq = 0
        if not qq or qq == self.app.brain.owner_qq:
            self._json({"ok": False, "error": "无效 QQ 或不能标记主人"}, 400)
            return
        if "important" not in data:
            self._json({"ok": False, "error": "缺少 important"}, 400)
            return
        if not self.app.store.people.set_important(qq, bool(data["important"])):
            self._json({"ok": False, "error": "还没有这个人的档案"}, 404)
            return
        self._important_people()

    def _memory_timeline(self, query: dict) -> None:
        q = str((query.get("q") or ["最近"])[0])[:40]
        try:
            text = self.app.brain.store.bank.timeline_context(q, datetime.now(), limit=10)
            self._json({"ok": True, "q": q, "text": text})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("memory._memory_timeline", exc)
            self._json({"ok": False, "error": str(exc)}, 500)

    def _self_dev_action(self, data: dict) -> None:
        """手动操作她的自修改：写文件 / 回滚 / 跑测试 / 改人格 / 调情绪 / 改性格。"""
        dev = getattr(self.app.brain, "self_dev", None)
        if dev is None:
            self._json({"ok": False, "error": "自修改模块未初始化"}, 500)
            return
        action = str(data.get("action") or "").strip().lower()
        try:
            if action == "write":
                out = dev.write(str(data.get("path") or ""), str(data.get("content") or ""),
                                str(data.get("reason") or "手动修改")[:80])
                dev.mark_pending("手动修改")
            elif action == "rollback":
                out = dev.rollback(str(data.get("stamp") or "") or None)
            elif action == "tests":
                out = dev.run_tests()
            elif action == "persona":
                out = dev.update_persona(data.get("patch") or {}, str(data.get("reason") or "")[:60])
                if out.get("ok"):
                    from ..persona import load_persona as _load
                    self.app.brain.persona = _load(self.app.cfg.persona_path)
            elif action == "mood":
                out = dev.set_mood(float(data.get("valence") or 0), float(data.get("energy") or 0.6),
                                   str(data.get("label") or ""))
            elif action == "trait":
                out = dev.nudge_trait(str(data.get("name") or ""), float(data.get("delta") or 0))
            elif action == "edit":
                # 面板派活走和聊天同一条流水：进度条、口播、自检、重启都一致
                out = self.app.brain.run_self_build(str(data.get("intent") or ""))
            elif action == "smoke":
                paths = data.get("paths") or []
                out = dev.smoke([str(p) for p in paths] if isinstance(paths, list) else [])
            elif action == "restart":
                out = self.app.brain.restart_self(str(data.get("reason") or "手动重启"), delay=6.0)
            else:
                out = {"ok": False, "error": "action 只能是 write/rollback/tests/persona/mood/trait/edit/smoke/restart"}
            self._json(out)
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("memory._self_dev_action", exc)
            self._json({"ok": False, "error": str(exc)}, 500)

    def _memory_bank(self, query: dict) -> None:
        bank = getattr(self.app.store, "bank", None)
        if bank is None:
            self._json({"ok": False, "error": "记忆库没准备好"}, 500)
            return
        kind = str((query.get("kind") or ["facts"])[0]).strip()
        text = str((query.get("q") or [""])[0]).strip()
        # 记忆工作台：?view=trash 看回收站；?explain=<id> 看这条凭什么被想起来
        view = str((query.get("view") or [""])[0]).strip()
        explain_id = str((query.get("explain") or [""])[0]).strip()
        if explain_id:
            self._json(bank.explain(kind, explain_id, text))
            return
        if view == "trash":
            self._json({
                "ok": True,
                "view": "trash",
                "stats": bank.manage_stats(),
                "trash_count": bank.trash_stats(),
                "items": bank.trash(limit=200),
            })
            return
        try:
            limit = int((query.get("limit") or ["200"])[0])
        except ValueError:
            limit = 200
        try:
            items = bank.items(kind, query=text, limit=limit)
        except KeyError:
            self._json({"ok": False, "error": f"不认识的类型：{kind}"}, 400)
            return
        self._json({
            "ok": True,
            "kind": kind,
            "query": text,
            "stats": bank.manage_stats(),
            "trash_count": bank.trash_stats(),
            "items": items,
        })

    def _memory_bank_action(self, data: dict) -> None:
        """改 / 删 / 合并一条记忆。删是软删——先进回收站，能撤销、也能彻底清掉。"""
        bank = getattr(self.app.store, "bank", None)
        if bank is None:
            self._json({"ok": False, "error": "记忆库没准备好"}, 500)
            return
        action = str(data.get("action") or "").lower()
        kind = str(data.get("kind") or "").strip()
        key = str(data.get("id") or "").strip()
        if action in ("restore", "purge"):
            if action == "restore":
                out = bank.restore(str(data.get("tid") or key))
            else:
                out = bank.purge(
                    tid=str(data.get("tid") or ""),
                    days=int(data.get("days") or 0),
                )
            self._json(out)
            return
        if action == "merge":
            keys = data.get("ids") or data.get("keys") or []
            if isinstance(keys, str):
                keys = [k for k in keys.split(",") if k.strip()]
            out = bank.merge(
                kind,
                keys,
                text=str(data.get("text") or ""),
                category=str(data.get("category") or ""),
                topic=str(data.get("topic") or ""),
            )
            if out.get("ok"):
                log.info("记忆合并：%s %s 条 → 1 条", kind, len(out.get("merged_from") or []))
            self._json(out)
            return
        if not kind or (not key and action != "add"):
            self._json({"ok": False, "error": "kind 和 id 都要给"}, 400)
            return
        try:
            if action == "add":
                text = str(data.get("text") or "").strip()
                if not text:
                    self._json({"ok": False, "error": "要加什么内容？"}, 400)
                    return
                if kind == "facts":
                    ok = bank.add_fact(text, category=str(data.get("category") or "其他"), source="面板手动")
                elif kind == "core":
                    ok = bank.add_core(text, reason=str(data.get("reason") or "面板手动加"))
                elif kind == "journal":
                    ok = bank.add_journal(text)
                elif kind == "knowledge":
                    topic = str(data.get("topic") or text[:20]).strip()
                    ok = bank.add_knowledge(topic=topic, summary=text, source="面板手动")
                elif kind == "episodes":
                    ok = bank.add_episode(text, topics=["面板手动"], kind="manual")
                else:
                    self._json({"ok": False, "error": f"不认识的类型：{kind}"}, 400)
                    return
                self._json({"ok": bool(ok), "kind": kind, "text": text[:200]})
                return
            if action == "update":
                out = bank.update_item(kind, key, data.get("fields") or {})
            elif action == "delete":
                out = bank.delete_item(kind, key, reason=str(data.get("reason") or "面板手动删"))
            else:
                self._json({"ok": False, "error": "action 只能是 add / update / delete / merge / restore / purge"}, 400)
                return
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("memory._memory_bank_action", exc)
            self._json({"ok": False, "error": str(exc)}, 500)
            return
        if out.get("ok"):
            log.info("记忆库%s：%s %s", "修改" if action == "update" else "删除", kind, key)
        self._json(out)

    def _game_mode_action(self, data: dict) -> None:
        gm = getattr(self.app.brain, "game_mode", None)
        if gm is None:
            self._json({"ok": False, "error": "游戏模式没起来"}, 500)
            return
        want = str(data.get("action") or "").lower()
        if want == "on":
            self._json({"ok": True, **gm.on("面板上开的")})
        elif want == "off":
            self._json({"ok": True, **gm.off("面板上关的")})
        else:
            self._json({"ok": True, **gm.status()})

    def _voice_action(self, data: dict) -> None:
        action = str(data.get("action") or "").lower()
        tts = getattr(self.app.brain, "tts", None)
        if tts is None:
            self._json({"ok": False, "error": "语音模块没起来"}, 500)
            return
        if action == "set":
            try:
                info = tts.set_voice(str(data.get("voice") or ""))
            except ValueError as exc:
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            try:
                self.app.cfg.set("bot.voice.tts.voice", info["id"])
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("memory._voice_action", exc)
                pass
            self._json({"ok": True, **info})
            return
        if action == "say":
            text = str(data.get("text") or "我是大肥鱼，这是试听").strip()[:80]
            owner = self.app.brain.owner_qq
            try:
                path = tts.synthesize(text, emotion=str(data.get("emotion") or "neutral"))
                if not path:
                    self._json({"ok": False, "error": "合成失败"}, 500)
                    return
                if data.get("preview"):
                    self._json({"ok": True, "file": str(path), "preview": True})
                    return
                self.app.brain.onebot.send_private_voice(owner, str(path))
                self._json({"ok": True, "file": str(path)})
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("memory._voice_action", exc)
                self._json({"ok": False, "error": str(exc)}, 500)
            return
        if action == "clone_test":
            studio = getattr(self.app.brain, "voice_studio", None)
            if studio is None:
                self._json({"ok": False, "error": "克隆音色没配置"}, 500)
                return
            text = str(data.get("text") or "爸爸，我是大肥鱼，听听我现在的嗓子。").strip()[:60]
            path = studio.synthesize(text, emotion=str(data.get("emotion") or "gentle"))
            if not path:
                self._json({"ok": False, "error": "合成失败（看 clone.status 的 notes）",
                            "clone": studio.status()}, 500)
                return
            self._json({"ok": True, "file": str(path), "clone": studio.status()})
            return
        if action == "sing":
            singer = getattr(self.app.brain, "singer", None)
            if singer is None:
                self._json({"ok": False, "error": "唱歌模块没起来"}, 500)
                return
            out = singer.sing(str(data.get("lyrics") or ""), title="大肥鱼随便唱唱")
            if out.get("ok"):
                try:
                    self.app.brain.onebot.send_private_voice(self.app.brain.owner_qq, out["path"])
                except Exception as exc:  # noqa: BLE001
                    safe_errors.handle("memory._voice_action", exc)
                    self._json({"ok": False, "error": f"发不出去：{exc}"}, 500)
                    return
            self._json(out if isinstance(out, dict) else {"ok": bool(out)})
            return
        self._json({"ok": False, "error": "action 只能是 set / say / clone_test / sing"}, 400)

    def _stickers_action(self, data: dict) -> None:
        """面板上的表情库操作：从链接收图、删图、试发一张。"""
        action = str(data.get("action") or "").lower()
        root = self._sticker_root()
        category = str(data.get("category") or "collected").strip().strip("/\\") or "collected"
        if action == "add":
            url = str(data.get("url") or "").strip()
            if not url:
                self._json({"ok": False, "error": "给个图片链接"}, 400)
                return
            message = self.app.brain._collect_from_url(url)
            message = message if isinstance(message, str) else str(message)
            ok = "收进" in message
            moved = ""
            if ok and category != "collected":
                # 默认收进 collected；他要指定分类就把最新那张挪过去
                newest = sorted(
                    (p for p in (root / "collected").glob("*") if p.suffix.lower() in self.STICKER_EXT),
                    key=lambda p: p.stat().st_mtime,
                )[-1:]
                if newest:
                    target = root / category
                    target.mkdir(parents=True, exist_ok=True)
                    try:
                        newest[0].replace(target / newest[0].name)
                        moved = f"{category}/{newest[0].name}"
                    except OSError as exc:
                        message += f"（挪到 {category} 失败：{exc}）"
            self._json({"ok": ok, "message": message, "moved": moved})
            return
        if action == "delete":
            name = str(data.get("name") or "").strip()
            if not name or "/" in name or "\\" in name:
                self._json({"ok": False, "error": "文件名不合法"}, 400)
                return
            src = root / category / name
            if not src.exists():
                self._json({"ok": False, "error": "这个文件不存在"}, 404)
                return
            trash = root / "_trash"
            trash.mkdir(parents=True, exist_ok=True)
            try:
                src.replace(trash / f"{category}_{name}")
                self._json({"ok": True, "moved_to": str(trash / f'{category}_{name}')})
            except OSError as exc:
                self._json({"ok": False, "error": str(exc)}, 500)
            return
        if action == "send":
            owner = self.app.brain.owner_qq
            if not owner:
                self._json({"ok": False, "error": "还不知道主人 QQ"}, 400)
                return
            path = self.app.brain._pick_sticker(str(data.get("hint") or ""))
            if path is None:
                self._json({"ok": False, "error": "没有可发的表情"}, 400)
                return
            try:
                self.app.brain.onebot.send_private_image(owner, str(path))
                self._json({"ok": True, "sent": path.name, "category": path.parent.name})
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("memory._stickers_action", exc)
                self._json({"ok": False, "error": str(exc)}, 500)
            return
        self._json({"ok": False, "error": "action 只能是 add / delete / send"}, 400)

    def _memory_hub(self, query: dict) -> None:
        """分层记忆总览：各层条目数、范围、链接图状态。"""
        hub = getattr(self.app.brain, "memory_hub", None)
        if hub is None:
            self._json({"ok": False, "error": "记忆中枢未初始化"}, 500)
            return
        try:
            # 先确保主人范围已注册（重启后只有主人存在，其余按需创建）
            hub.owner_scope()
            data = hub.stats()
            q = str((query.get("q") or [""])[0])[:60]
            if q:
                hits = hub.recall(hub.owner_scope(), q, limit=8, reinforce=False)
                data["hits"] = [
                    {"tier": h.tier, "text": h.text[:120], "ts": h.ts,
                     "score": h.score, "source": h.source}
                    for h in hits
                ]
            data["last_tick"] = self.app.brain.store.state.get("memory_hub") or {}
            self._json({"ok": True, **data})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("memory._memory_hub", exc)
            self._json({"ok": False, "error": str(exc)}, 500)

    def _group_social(self) -> None:
        brain = self.app.brain
        items = []
        for group in brain._cached_groups():
            try:
                gid = int(group.get("group_id") or 0)
            except (TypeError, ValueError) as exc:
                safe_errors.handle("memory._group_social", exc)
                continue
            if not gid:
                continue
            plan = brain.group_social.get(gid)
            plan["group_name"] = str(group.get("group_name") or plan.get("group_name") or gid)
            items.append({
                "group_id": gid,
                "name": plan["group_name"],
                "member_count": int(group.get("member_count") or 0),
                "plan": plan,
            })
        items.sort(key=lambda item: item["name"])
        self._json({
            "ok": True,
            "settings": self.app.cfg.get("bot.group_social", {}) or {},
            "items": items,
            "today": (self.app.store.state.get("daily") or {}).get("group_social", 0),
        })

    def _update_group_social(self, data: dict) -> None:
        brain = self.app.brain
        cfg = self.app.cfg
        current = dict(cfg.get("bot.group_social") or {})
        if isinstance(data.get("global"), dict):
            g = data["global"]
            for key in ("enabled",):
                if key in g:
                    current[key] = bool(g[key])
            for key, low, high in (
                ("max_per_day", 0, 100),
                ("min_gap_minutes", 1, 1440),
            ):
                if key in g:
                    current[key] = max(low, min(high, int(g[key])))
            if "chance" in g:
                current["chance"] = max(0.0, min(1.0, float(g["chance"])))
        cfg.set("bot.group_social", current)
        cfg.save()
        plans = data.get("plans") if isinstance(data.get("plans"), dict) else {}
        for gid_text, patch in plans.items():
            try:
                gid = int(gid_text)
            except (TypeError, ValueError) as exc:
                safe_errors.handle("memory._update_group_social", exc)
                continue
            if gid and isinstance(patch, dict):
                brain.group_social.update(gid, patch)
        self._group_social()

    def _knowledge(self, query: dict[str, list[str]]) -> None:
        q = (query.get("q") or [""])[0].strip()
        category = (query.get("category") or [""])[0].strip()
        kb = self.app.brain.knowledge
        items = kb.search(q, 60) if q else kb.all(category, 200)
        # 顺带给常识层（P2 的本地 FTS5 库）的状态，控制台一张卡看全
        common = {}
        try:
            from .. import knowledge_router

            common = knowledge_router.panel(cfg=self.app.cfg.get("bot.knowledge", {}) or {})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("memory._knowledge", exc)
            common = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        self._json(
            {
                "ok": True,
                "stats": kb.stats(),
                "items": items,
                "common": common,
            }
        )

    def _group_trace(self, query: dict) -> None:
        """表驱动的门面：`_group_trace_panel` 只算不写，这里负责回话。"""
        self._json(self._group_trace_panel(query))

    def _group_trace_panel(self, query):
        """GET /api/group-trace —— 她最近在群里像不像机器（零 token，读群记录算）。"""
        try:
            from tools.group_trace_check import check

            conf = self.app.cfg.get("bot.social.trace", {}) or {}
            raw_days = (query.get("days") or [""])[0]
            try:
                days = int(raw_days) if str(raw_days).strip() else int(conf.get("days", 7))
            except (TypeError, ValueError) as exc:
                safe_errors.handle("memory._group_trace_panel", exc)
                days = int(conf.get("days", 7))
            group = str((query.get("group") or [""])[0] or "")
            return check(days=days, group=group, data_dir=self.app.cfg.data_dir)
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("memory._group_trace_panel", exc)
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def _social_panel(self, query: dict) -> None:
        """共享人物图：多少个人/群/话题、边有多少、某个人的卡和关系。

        2026-11-14 阶段一：把"每人一个小柜子"换成"一张网"。
        参数：`?qq=` 看某人档案卡与邻居，`?q=` 关键词找事实，`?audience=` 私聊/群里视角。
        """
        from .. import social_graph as sg

        data: dict = {"ok": True}
        graph = None
        try:
            graph = sg.shared(self.app.store.dir)
            data["stats"] = graph.stats()
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("memory._social_panel", exc)
            data["ok"] = False
            data["error"] = "%s: %s" % (type(exc).__name__, exc)
            self._json(data)
            return

        def _one(name: str) -> str:
            raw = query.get(name) or []
            if isinstance(raw, list):
                raw = raw[0] if raw else ""
            return str(raw or "").strip()

        try:
            from .. import social_extract as _sx
            data["extract"] = _sx.status(self.app.store, graph, self.app.store.state,
                                        cfg=self.app.cfg.get("bot.social.extract", {}) or {})
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("memory._social_panel", exc)
            data["extract"] = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
        audience = _one("audience") or "private"
        qq = _one("qq")
        word = _one("q")
        # 默认视图：这张图里谁最活跃、刚写进了什么、关系都是些什么
        try:
            data["top_people"] = graph.top_people(8)
            data["recent_facts"] = graph.recent_facts(8, audience=audience)
            data["edges_by_rel"] = graph.edges_by_rel()
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("memory._social_panel", exc)
            data["graph_error"] = "%s: %s" % (type(exc).__name__, exc)
        if qq:
            try:
                data["card"] = graph.card(qq, audience=audience)
                data["neighbors"] = graph.neighbors(qq, limit=12)
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("memory._social_panel", exc)
                data["card_error"] = "%s: %s" % (type(exc).__name__, exc)
        if word:
            try:
                data["search"] = graph.search(word, audience=audience, limit=8)
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("memory._social_panel", exc)
                data["search_error"] = "%s: %s" % (type(exc).__name__, exc)
        data["audience"] = audience
        data["config"] = self.app.cfg.get("bot.social", {}) or {}
        self._json(data)

    def _diary(self, query: dict) -> None:
        diary = getattr(self.app.brain, "diary", None)
        if diary is None:
            self._json({"ok": False, "error": "日记模块没接上"}, 503)
            return
        limit = int((query.get("limit") or ["30"])[0] or 30)
        rows = diary.entries(limit=max(1, min(200, limit)))
        day = (query.get("date") or [""])[0]
        if not day and rows:
            day = str(rows[0].get("date") or "")   # 不指定就给她最近那一篇，面板一打开就有内容
        entry = diary.get(day) if day else None
        if entry and not entry.get("chars"):
            entry = dict(entry)
            entry["chars"] = len(str(entry.get("text") or ""))
        self._json({
            "ok": True,
            "rows": rows,
            "entry": entry,
            "should_write": diary.should_write(),
        })

    def _ledger(self) -> None:
        ledger = getattr(self.app.brain, "ledger", None)
        if ledger is None:
            self._json({"ok": False, "error": "账本模块没接上"}, 503)
            return
        self._json({
            "ok": True,
            "items": ledger.items(),
            "upcoming": ledger.upcoming(days=7),
            "today": ledger.today(),
            "overdue": ledger.overdue(),
            "stats": ledger.stats(),
        })

    def _capabilities(self) -> None:
        from .. import skillkit

        kit = skillkit.default_kit()
        forge = self._forge(kit)
        info: dict = {"max_cards": 12, "mine": 0, "enabled": False, "attempts": []}
        try:
            info = {
                "max_cards": forge.max_cards(),
                "mine": len(forge.mine()),
                "enabled": forge.enabled(),
                "attempts": forge.attempts(limit=12),
            }
        except Exception as exc:  # noqa: BLE001  造卡记录坏了不影响列表
            log.warning("读造卡记录失败：%s", exc)
        self._json({"ok": True, "skills": kit.index(), "selftest": kit.selftest(), "forge": info})

    def _message_search(self, query: dict) -> None:
        keyword = (query.get("q") or [""])[0].strip()
        if not keyword:
            self._json({"ok": True, "results": [], "note": "给个关键词"})
            return
        limit = int((query.get("limit") or ["40"])[0] or 40)
        base = Path(str(self.app.cfg.get("bot.data_dir", "data"))) / "history"
        try:
            files = sorted(base.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:12]
        except OSError:
            files = []
        hits: list = []
        for path in files:
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-4000:]
            except OSError:
                continue
            for line in reversed(lines):
                if keyword not in line:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if keyword not in str(row.get("text") or ""):
                    continue
                hits.append({
                    "user_id": path.stem,
                    "ts": row.get("ts"),
                    "role": row.get("role"),
                    "text": row.get("text"),
                    "name": row.get("name"),
                })
                if len(hits) >= limit:
                    break
            if len(hits) >= limit:
                break
        self._json({"ok": True, "query": keyword, "results": hits})

    def _trace_rerun(self, data: dict) -> None:
        """拿某一轮的原话重跑一遍（不落历史、不发 QQ），试着换个温度。"""
        from .. import turn_trace

        tid = str(data.get("tid") or "")
        row = turn_trace.get(tid)
        if not row:
            self._json({"ok": False, "error": "没有这一轮"}, 404)
            return
        text = str(data.get("text") or row.get("user") or "").strip()
        if not text:
            self._json({"ok": False, "error": "这一轮没有可重跑的原话"}, 400)
            return
        raw = data.get("temperature")
        try:
            temperature = float(raw) if raw not in (None, "") else None
        except (TypeError, ValueError) as exc:
            safe_errors.handle("memory._trace_rerun", exc)
            temperature = None
        if temperature is not None:
            temperature = max(0.0, min(1.6, temperature))
        result = self.app.brain.preview_reply(text, temperature=temperature)
        self._json({"ok": True, "source_tid": tid, "temperature": temperature, "result": result})

    def _diary_write(self, data: dict) -> None:
        diary = getattr(self.app.brain, "diary", None)
        if diary is None:
            self._json({"ok": False, "error": "日记模块没接上"}, 503)
            return
        text = str(data.get("text") or "").strip()
        if not text:
            self._json({"ok": False, "error": "正文是空的"}, 400)
            return
        day = str(data.get("date") or "").strip() or None
        entry = diary.write_entry(text, date=day, mood=str(data.get("mood") or ""), tags=["手写"])
        self._json({"ok": True, "entry": entry})

    def _ledger_action(self, data: dict) -> None:
        ledger = getattr(self.app.brain, "ledger", None)
        if ledger is None:
            self._json({"ok": False, "error": "账本模块没接上"}, 503)
            return
        action = str(data.get("action") or "").strip()
        try:
            if action == "add":
                item = ledger.add(
                    str(data.get("kind") or "promise"),
                    str(data.get("text") or ""),
                    due=data.get("due") or None,
                    who=str(data.get("who") or "阿明"),
                    notes=str(data.get("notes") or "控制台添加"),
                    source="console",
                )
                self._json({"ok": True, "item": item})
            elif action in ("done", "dropped", "open"):
                item = ledger.mark(str(data.get("id") or ""), action)
                self._json({"ok": bool(item), "item": item})
            elif action == "update":
                fields = {k: data[k] for k in ("text", "due", "notes", "who") if k in data}
                item = ledger.update(str(data.get("id") or ""), **fields)
                self._json({"ok": bool(item), "item": item})
            elif action == "expire":
                removed = ledger.expire_stale(days=int(data.get("days") or 60))
                self._json({"ok": True, "removed": removed})
            else:
                self._json({"ok": False, "error": "action 只能是 add/done/dropped/open/update/expire"}, 400)
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, 400)

    def _capability_action(self, data: dict) -> None:
        from .. import skillkit

        kit = skillkit.default_kit()
        action = str(data.get("action") or "").strip()
        sid = str(data.get("id") or "").strip()
        try:
            if action == "toggle":
                skill = kit.set_enabled(sid, bool(data.get("enabled")))
                skillkit.default_kit(reload=True)
                self._json({"ok": True, "skill": skill.brief()})
            elif action == "create":
                # 手写卡也走"草稿 → 自检 → 挂载"：写歪了当场退回来，不挂半成品
                forge = self._forge(kit)
                spec = dict(data.get("spec") or {})
                spec.setdefault("id", sid)
                spec.setdefault("config", {})
                if isinstance(spec["config"], dict):
                    spec["config"].setdefault("source", "manual")
                made = forge.draft(spec, source="manual")
                if not made.get("ok"):
                    self._json({"ok": False, "error": made.get("error", "没写出来")}, 400)
                    return
                pub = forge.publish(str(made["id"]))
                if not pub.get("ok"):
                    failed = forge.failed({"checks": pub.get("checks") or []})
                    forge.rollback(str(made["id"]), why="自检没过")
                    self._json(
                        {"ok": False, "error": "自检没过：" + "、".join(failed),
                         "checks": pub.get("checks") or []},
                        400,
                    )
                    return
                skill = kit.get(str(made["id"]))
                self._json({"ok": True, "skill": skill.brief() if skill else None})
            elif action == "forge":
                description = str(data.get("text") or data.get("desc") or "").strip()
                if not description:
                    self._json({"ok": False, "error": "先说清楚想要个什么本事"}, 400)
                    return
                forge = self._forge(kit)
                out = forge.forge(self.app.brain.llm, description)
                self._json(out, 200 if out.get("ok") else 400)
            elif action == "rollback":
                forge = self._forge(kit)
                out = forge.rollback(sid, why=str(data.get("why") or "面板手动撤"))
                self._json(out, 200 if out.get("ok") else 400)
            elif action == "selftest":
                forge = self._forge(kit)
                if sid and forge.kit.get(sid) is not None:
                    self._json({"ok": True, "result": forge.selftest(sid)})
                else:
                    self._json({"ok": True, "result": kit.selftest(sid or None)})
            else:
                self._json(
                    {"ok": False, "error": "action 只能是 toggle/create/forge/rollback/selftest"}, 400
                )
        except (ValueError, OSError) as exc:
            safe_errors.handle("memory._capability_action", exc)
            self._json({"ok": False, "error": str(exc)}, 400)

    def _bili_note_action(self, data: dict) -> None:
        learn = self._bili_learn()
        if learn is None:
            self._json({"ok": False, "error": "B站模块没接上"}, 503)
            return
        action = str(data.get("action") or "").strip()
        bvid = str(data.get("bvid") or "").strip()
        path = learn.note_path(bvid)
        if path is None:
            self._json({"ok": False, "error": "BV 号不对"}, 400)
            return
        if action == "delete":
            try:
                path.unlink()
            except FileNotFoundError:
                self._json({"ok": False, "error": "这条已经没了"}, 404)
                return
            except OSError as exc:
                self._json({"ok": False, "error": str(exc)}, 500)
                return
            self._json({"ok": True, "deleted": bvid})
        elif action == "follow":
            follow = getattr(self.app.brain, "bili_follow", None)
            if follow is None:
                self._json({"ok": False, "error": "追更模块没接上"}, 503)
                return
            try:
                row = follow.follow_bvid(bvid, note=str(data.get("note") or ""))
            except (ValueError, OSError) as exc:
                safe_errors.handle("memory._bili_note_action", exc)
                self._json({"ok": False, "error": str(exc)}, 400)
                return
            self._json({"ok": True, "follow": row})
        elif action == "check":
            follow = getattr(self.app.brain, "bili_follow", None)
            if follow is None:
                self._json({"ok": False, "error": "追更模块没接上"}, 503)
                return
            self._json({"ok": True, "result": follow.check(data.get("mid"),
                                                          force=bool(data.get("force")))})
        else:
            self._json({"ok": False, "error": "action 只能是 delete/follow/check"}, 400)

    def _bili_follow_action(self, data: dict) -> None:
        follow = getattr(self.app.brain, "bili_follow", None)
        if follow is None:
            self._json({"ok": False, "error": "追更模块没接上"}, 503)
            return
        action = str(data.get("action") or "").strip()
        try:
            if action == "add":
                row = follow.add(data.get("mid"), name=str(data.get("name") or ""),
                                 note=str(data.get("note") or ""))
                self._json({"ok": True, "follow": row})
            elif action == "remove":
                self._json({"ok": follow.remove(data.get("mid"))})
            elif action == "check":
                self._json({"ok": True, "result": follow.check(data.get("mid"),
                                                              force=bool(data.get("force")))})
            else:
                self._json({"ok": False, "error": "action 只能是 add/remove/check"}, 400)
        except (ValueError, OSError) as exc:
            safe_errors.handle("memory._bili_follow_action", exc)
            self._json({"ok": False, "error": str(exc)}, 400)
