"""控制台 media 接口（2026-11-15 第 6 批：从 console_panels.py 按域再切一刀）。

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


def _cached(key: str, ttl: float, producer, budget: float = 6.0):
    """面板侧的短缓存。`cached` 住在 server.py，拆包后 media.py 拿不到它
    （`_pond` 的探针因此静默失效过一阵），这里延迟导入避开循环依赖。"""
    from ..server import cached as _c

    return _c(key, ttl, producer, budget=budget)


class PanelMedia:
    def _sticker_file(self, query: dict[str, list[str]]) -> None:
        name = (query.get("name") or [""])[0]
        root = self.app.cfg.data_dir.resolve()
        target = (root / name).resolve()
        if not name or root not in target.parents or not target.is_file():
            self._json({"ok": False, "error": "not found"}, 404)
            return
        mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        self._bytes(target.read_bytes(), mime)

    def _sticker_categories(self) -> set[str]:
        base = set(getattr(self.app.brain, "STICKER_CATEGORIES", set()) or set())
        base.update({"comfort", "collected", "generated", "angry"})
        return base

    def _sticker_target(self, data: dict) -> tuple[Path, str] | None:
        category = str(data.get("category") or "comfort").strip()
        if category not in self._sticker_categories():
            return None
        name = Path(str(data.get("name") or "")).name
        if not name or name.startswith("."):
            name = f"upload_{int(time.time() * 1000)}.png"
        suffix = Path(name).suffix.lower()
        if suffix not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
            name += ".png"
        root = Path(self.app.cfg.data_dir) / "stickers" / category
        root.mkdir(parents=True, exist_ok=True)
        return root / name, category

    def _stickers_upload(self, data: dict) -> None:
        target = self._sticker_target(data)
        if not target:
            self._json({"ok": False, "error": "分类不对"}, 400)
            return
        path, category = target
        raw = data.get("image")
        if not isinstance(raw, str) or not raw:
            self._json({"ok": False, "error": "没有图片"}, 400)
            return
        payload = raw.split(",", 1)[1] if raw.startswith("data:image/") and "," in raw else raw
        try:
            blob = base64.b64decode(payload, validate=False)
        except (binascii.Error, ValueError) as exc:
            safe_errors.handle("media._stickers_upload", exc)
            self._json({"ok": False, "error": "图片编码不对"}, 400)
            return
        if not blob or len(blob) > 3 * 1024 * 1024:
            self._json({"ok": False, "error": "图片太大"}, 400)
            return
        path.write_bytes(blob)
        self._json({"ok": True, "category": category, "name": path.name})

    def _stickers_delete(self, data: dict) -> None:
        target = self._sticker_target(data)
        if not target:
            self._json({"ok": False, "error": "分类不对"}, 400)
            return
        path, category = target
        if path.exists() and path.is_file():
            path.unlink()
        self._json({"ok": True, "category": category, "name": path.name})

    def _stickers_toggle(self, data: dict) -> None:
        value = bool(data.get("enabled"))
        self.app.cfg.set("bot.stickers.enabled", value)
        self.app.cfg.save()
        self._json({"ok": True, "enabled": value})

    def _comfort(self) -> None:
        brain = self.app.brain
        active = []
        for qq_text, item in (self.app.store.state.get("comfort_targets") or {}).items():
            if not isinstance(item, dict):
                continue
            until = item.get("until")
            active.append({
                "qq": int(qq_text),
                "name": item.get("name") or qq_text,
                "until": until,
                "pain": (item.get("analysis") or {}).get("pain", ""),
                "plan": item.get("plan"),
                "feedback": ((self.app.store.state.get("comfort_feedback") or {}).get(qq_text) or [])[-1:],
            })
        materials = list(self.app.store.state.get("comfort_materials") or [])[-5:]
        friends = []
        try:
            for qq, friend in (brain._friend_map() or {}).items():
                friends.append({
                    "qq": qq,
                    "name": str(friend.get("remark") or friend.get("nickname") or qq),
                })
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("media._comfort", exc)
            for qq_text, profile in (self.app.store.people.people or {}).items():
                names = profile.get("names") or [qq_text]
                friends.append({"qq": int(qq_text), "name": str(names[-1])})
        friends.sort(key=lambda item: item["name"])
        emotions = []
        names = {item["qq"]: item["name"] for item in friends}
        for qq_text, rows in (self.app.store.state.get("emotion_assessments") or {}).items():
            if not isinstance(rows, list) or not rows:
                continue
            latest = rows[-1]
            emotions.append({
                "qq": int(qq_text),
                "name": names.get(int(qq_text), qq_text),
                "at": latest.get("at"),
                "summary": latest.get("summary"),
                "distress": latest.get("distress", 0),
                "self_blame": latest.get("self_blame", 0),
                "isolation": latest.get("isolation", 0),
                "anxiety": latest.get("anxiety", 0),
                "risk": bool(latest.get("risk")),
                "stage": latest.get("stage"),
                "trend": latest.get("trend"),
                "history": [
                    {"at": row.get("at"), "distress": row.get("distress", 0), "trend": row.get("trend")}
                    for row in rows[-8:]
                ],
            })
        emotions.sort(key=lambda item: item.get("at") or "", reverse=True)
        self._json({
            "ok": True, "active": active, "materials": materials, "friends": friends,
            "emotions": emotions,
            "guard_log": (self.app.store.state.get("comfort_guard_log") or [])[-5:],
        })

    def _comfort_analyze(self, data: dict) -> None:
        images = data.get("images")
        if not isinstance(images, list) or not images:
            self._json({"ok": False, "error": "没有收到截图"}, 400)
            return
        tmp_dir = Path(self.app.cfg.data_dir) / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        parts: list[str] = []
        for index, raw in enumerate(images[:6], 1):
            if not isinstance(raw, str) or len(raw) > 4 * 1024 * 1024:
                continue
            payload = raw.split(",", 1)[1] if raw.startswith("data:image/") and "," in raw else raw
            try:
                blob = base64.b64decode(payload, validate=False)
            except (binascii.Error, ValueError) as exc:
                safe_errors.handle("media._comfort_analyze", exc)
                continue
            if not blob or len(blob) > 4 * 1024 * 1024:
                continue
            target = tmp_dir / f"comfort_upload_{int(time.time() * 1000)}_{index}.img"
            target.write_bytes(blob)
            try:
                description = vision.describe(
                    target,
                    self.app.brain.llm,
                    "这是用户发来的聊天截图或情绪材料。请提取：1）谁说的；2）发生了什么；"
                    "3）对方原话或关键词；4）对方的情绪。用 3~6 句中文客观描述，保留关键短句，"
                    "不要评价、不要编，看不清就说看不清。",
                    max_side=int(self.app.cfg.get("bot.vision.max_side", 1024)),
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("安慰截图识别失败：%s", exc)
                description = ""
            finally:
                try:
                    target.unlink()
                except OSError as exc:
                    _se.handle("panels/media.py::PanelMedia._comfort_analyze::1", exc, level="log")
            if description:
                parts.append(f"第{index}张：{description}")
        if not parts:
            self._json({"ok": False, "error": "截图没识别出来"}, 400)
            return
        material = "\n".join(parts)[:5000]
        self._json({"ok": True, "material": material, "count": len(parts)})

    def _comfort_send(self, data: dict) -> None:
        try:
            qq = int(data.get("qq") or 0)
        except (TypeError, ValueError) as exc:
            safe_errors.handle("media._comfort_send", exc)
            qq = 0
        result = self.app.brain.comfort_from_console(
            qq,
            str(data.get("material") or ""),
            str(data.get("name") or ""),
        )
        self._json(result)

    def _comfort_clear(self, data: dict) -> None:
        kind = str(data.get("kind") or "").strip()
        if kind == "emotions":
            self.app.store.state.pop("emotion_assessments", None)
        elif kind == "materials":
            self.app.store.state.pop("comfort_materials", None)
        else:
            self._json({"ok": False, "error": "kind 必须是 emotions 或 materials"}, 400)
            return
        self.app.store.save_state()
        self._json({"ok": True, "kind": kind})

    def _comfort_stop(self, data: dict) -> None:
        try:
            qq = str(int(data.get("qq") or 0))
        except (TypeError, ValueError) as exc:
            safe_errors.handle("media._comfort_stop", exc)
            qq = ""
        targets = self.app.store.state.setdefault("comfort_targets", {})
        targets.pop(qq, None)
        if not targets:
            self.app.brain._set_comfort_budget(False)
        target = self.app.store.state.get("action_target") or {}
        if str(target.get("qq") or "") == qq:
            self.app.store.state.pop("action_target", None)
        self.app.store.save_state()
        self._json({"ok": True})

    def _qzone(self) -> None:
        brain = self.app.brain
        qzone_state = self.app.store.state.get("qzone") or {}
        payload = {
            "ok": True,
            "settings": self.app.cfg.get("bot.qzone", {}) or {},
            "posts": brain.qzone_posts(),
            "state": qzone_state,
        }
        # 只读通道（2026-11-12）：她"看见"了什么。写接口全不通，所以这里没有发布按钮。
        try:
            channel = brain.qzone_read_channel()
            payload["read"] = channel.status()
            # 2026-11-15：评论以前只能靠 her 自己念，现在面板直接把最新一条的评论读出来
            posts = payload.get("posts") or []
            first = (posts[0] or {}) if posts else {}
            tid = str(first.get("tid") or first.get("id") or "")
            if not posts:
                payload["comments"] = {"tid": "", "items": []}
            if tid:
                def _comments() -> list[dict]:
                    items = channel.client().fetch_comments(tid, num=5)
                    return [
                        {"name": c.name, "content": c.content, "uin": c.uin} for c in items
                    ]

                rows, _stale = _cached("qzone_comments_%s" % tid, 120.0, _comments, budget=8.0)
                payload["comments"] = {"tid": tid, "items": rows}
            try:
                payload["recent"] = [
                    {"tid": p.tid, "when": p.when, "text": p.content[:200], "comments": p.comments}
                    for p in channel.client().my_posts(pages=1)[:10]
                ]
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("media._qzone", exc)
                payload["recent"] = []
                payload["read_error"] = "%s: %s" % (type(exc).__name__, exc)
        except Exception as exc:  # noqa: BLE001
            log.warning("空间只读面板出错：%s", exc)
            payload["read"] = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
        self._json(payload)

    def _update_qzone(self, data: dict) -> None:
        cfg = self.app.cfg
        current = dict(cfg.get("bot.qzone") or {})
        if "enabled" in data:
            current["enabled"] = bool(data["enabled"])
        if "recognize_images" in data:
            current["recognize_images"] = bool(data["recognize_images"])
        if "interval_hours" in data:
            current["interval_hours"] = max(0.5, min(24.0, float(data["interval_hours"])))
        if "max_posts" in data:
            current["max_posts"] = max(1, min(30, int(data["max_posts"])))
        if "max_images_per_post" in data:
            current["max_images_per_post"] = max(1, min(4, int(data["max_images_per_post"])))
        if "read_friends" in data:
            current["read_friends"] = max(0, min(10, int(data["read_friends"])))
        if "hint_max" in data:
            current["hint_max"] = max(0, min(6, int(data["hint_max"])))
        cfg.set("bot.qzone", current)
        cfg.save()
        self._qzone()

    def _voice(self) -> None:
        tts = getattr(self.app.brain, "tts", None)
        singer = getattr(self.app.brain, "singer", None)
        studio = getattr(self.app.brain, "voice_studio", None)
        cur = {}
        voices = []
        try:
            if tts is not None:
                cur = tts.current_voice()
                voices = tts.list_voices()
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("media._voice", exc)
            voices = []
        clone = {}
        try:
            if studio is not None:
                clone = studio.status()
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("media._voice", exc)
            clone = {"error": f"{type(exc).__name__}: {exc}"}
        self._json({
            "ok": True,
            "current": cur,
            "voices": voices,
            "sing": singer.status() if singer is not None else {"ready": False},
            "clone": clone,
        })

    def _pond(self) -> None:
        """B 站与鱼塘的现状：登录、工具数、今天学了几轮/刷了几次、最近动作。"""
        brain = self.app.brain
        learn = getattr(brain, "bili_learn", None)
        pond = getattr(brain, "bili_pond", None)
        daily = self.app.store.state.get("daily") or {}
        tools = []
        logged_in = False
        stale = False
        try:
            if learn is not None and learn.available():
                def _probe() -> tuple[list, bool]:
                    names = learn.tools()
                    st = learn.status() or {}
                    cred = st.get("bili_check_credential") or {}
                    ok = bool(cred.get("logged_in")) if isinstance(cred, dict) else False
                    return names, ok

                out, stale = _cached("bili_probe", 30.0, _probe, budget=6.0)
                tools, logged_in = out
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("media._pond", exc)
            tools = []
        progress = {}
        report_day = ""
        recent = []
        actions = []
        try:
            if pond is not None and pond.available():
                progress = pond.run_progress() or {}
                report_day = str((pond.latest("out", 1) or ("", ""))[0] or "")
                log_rows = list(self.app.store.state.get("bili_learn_log") or [])[-3:]
                recent = [str(r.get("topic") or "")[:18] for r in log_rows if r.get("topic")]
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("media._pond", exc)
            progress = {}
        try:
            audit = Path(self.app.cfg.data_dir).parent / "data" / "bili_actions.jsonl"
            if audit.exists():
                import json as _json
                for line in audit.read_text(encoding="utf-8").splitlines()[-8:]:
                    try:
                        actions.append(_json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            actions = []
        # 2026-11-15：凭据文件本身在不在，和"能不能登录"是两件事（过期时前者 true 后者 false）
        try:
            from ..bili_dash import BiliDash

            feed = self.app.cfg.get("bot.bili_feed", {}) or {}
            credential = bool(BiliDash(credential=feed.get("credential") or None).has_credential())
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("media._pond", exc)
            credential = False
        self._json({
            "ok": True,
            "logged_in": logged_in,
            "credential": credential,
            "tools": len(tools),
            "learn_today": int(daily.get("bili_learn", 0)),
            "run_today": int(daily.get("pond_run", 0)),
            "progress": progress,
            "report_day": report_day,
            "recent": recent,
            "actions": actions,
            "stale": stale,
            "voice_last": self.app.store.state.get("bili_voice_last") or {},
            "voice_limit": int((self.app.cfg.get("bot.bili_voice", {}) or {}).get("share_max_chars", 60)),
        })

    def _bili_feed(self, data: dict | None = None) -> None:
        """她"自己刷B站"的现状：刷到过什么、看过几条、上次从哪个源刷的。

        POST {"action":"run"} = 现在就去刷一轮（后台跑，别把面板卡住）。
        """
        brain = self.app.brain
        feed = getattr(brain, "bili_feed", None)
        conf = dict(self.app.cfg.get("bot.bili_learn", {}) or {})
        if feed is None:
            self._json({"ok": False, "error": "刷B站的通道没起来"})
            return
        action = str((data or {}).get("action") or "") if data is not None else ""
        if data is not None and action in ("drop", "finish"):
            watch = getattr(brain, "bili_watch", None)
            if watch is None:
                self._json({"ok": False, "error": "观看会话没起来"})
                return
            try:
                if action == "drop":
                    gone = watch.drop("控制台让她别看了")
                    self._json({"ok": True, "dropped": gone, "watch": watch.status()})
                else:
                    fin = watch.finish()
                    self._json({"ok": True, "finished": {k: fin.get(k) for k in
                                 ("video", "total_minutes", "rounds")}, "watch": watch.status()})
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("media._bili_feed", exc)
                self._json({"ok": False, "error": str(exc)}, 500)
            return
        if data is not None and action == "run":
            import threading

            def _go() -> None:
                try:
                    out = brain.bili_learn_tick(force=True)
                    log.info("面板让她去刷一轮：%s", str(out)[:120])
                except Exception as exc:  # noqa: BLE001
                    log.warning("面板刷B站失败：%s", exc)

            threading.Thread(target=_go, name="bili-feed-run", daemon=True).start()
            self._json({"ok": True, "started": True})
            return
        try:
            st = feed.status()
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("media._bili_feed", exc)
            self._json({"ok": False, "error": str(exc)}, 500)
            return
        log_rows = list(brain.store.state.get("bili_feed_log") or [])[-10:]
        self._json({
            "ok": True,
            "enabled": bool(conf.get("enabled", True)),
            "seen": st.get("seen", 0),
            "watched": st.get("watched", 0),
            "recent": list(reversed(log_rows)),
            "learn_log": list(reversed(list(brain.store.state.get("bili_learn_log") or [])[-6:])),
            "tick_minutes": conf.get("tick_minutes", 20),
            # 她"正在看什么、看到多少"（bili_watch 的观看会话）
            "watch": (brain.bili_watch.status() if getattr(brain, "bili_watch", None) else {}),
        })

    def _bili_voice(self, data: dict | None = None) -> None:
        """她的 B 站口径：GET 看设置与最近一句，POST 拿材料试一句。"""
        brain = self.app.brain
        conf = dict(self.app.cfg.get("bot.bili_voice", {}) or {})
        if not data:
            self._json({
                "ok": True,
                "config": conf,
                "last": self.app.store.state.get("bili_voice_last") or {},
                "samples": [
                    "刚刷到一条，里面有个细节挺离谱的，我记下了",
                    "这段看得我尾巴都摆起来了，你忙完我讲给你听",
                ],
            })
            return
        title = str(data.get("title") or "").strip()
        summary = str(data.get("summary") or "").strip()
        if not title and not summary:
            self._json({"ok": False, "error": "给个标题或者一段内容，我才能试说一句"}, 400)
            return
        from .. import bili_voice as bv

        limit = int(conf.get("share_max_chars", 60))
        ctx = {}
        try:
            ctx = brain._bili_voice_ctx(str(data.get("topic") or "")[:40])
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("media._bili_voice", exc)
            ctx = {}
        out = bv.make_share(
            brain._learn_llm(), ctx,
            {"title": title, "bvid": str(data.get("bvid") or "")},
            {"summary": summary, "insight": str(data.get("insight") or "")},
            limit=limit,
        )
        self._json({"ok": True, "limit": limit, "text": out.get("text"),
                    "link": out.get("link"), "passed": out.get("ok"),
                    "problems": out.get("problems") or []})

    def _pond_report(self) -> None:
        pond = getattr(self.app.brain, "bili_pond", None)
        if pond is None or not pond.available():
            self._json({"ok": False, "text": "鱼塘没接上"}, 200)
            return
        self._json({"ok": True, "text": pond.latest_report(4000)})

    def _pond_tools(self) -> None:
        learn = getattr(self.app.brain, "bili_learn", None)
        tools: list[str] = []
        try:
            if learn is not None and learn.available():
                tools = learn.tools()
        except Exception as exc:  # noqa: BLE001
            safe_errors.handle("media._pond_tools", exc)
            tools = []
        self._json({"ok": True, "tools": tools})

    def _pond_run(self, data: dict) -> None:
        brain = self.app.brain
        out = brain.pond_run("面板上让她刷一轮", force=True, wait=False)
        self._json(out if isinstance(out, dict) else {"ok": bool(out)})

    def _sticker_root(self) -> Path:
        cfg = self.app.cfg.get("bot.stickers", {}) or {}
        folder = Path(str(cfg.get("dir") or "data/stickers"))
        if not folder.is_absolute():
            folder = Path(self.app.cfg.root) / folder
        return folder

    def _stickers(self) -> None:
        """表情库一览：每个分类多少张、哪些还空着、最近发过什么。"""
        root = self._sticker_root()
        categories = []
        total = 0
        for folder in sorted(root.iterdir()) if root.exists() else []:
            if not folder.is_dir() or folder.name.startswith("_"):
                continue
            files = [p for p in folder.glob("*") if p.suffix.lower() in self.STICKER_EXT]
            total += len(files)
            categories.append({
                "name": folder.name,
                "count": len(files),
                # 面板要列全部文件名才能删单张；samples 只是概览用的前 6 个
                "files": [p.name for p in files],
                "samples": [p.name for p in files[:6]],
                "auto": any("_text_" in p.name for p in files),
            })
        state = self.app.store.state
        recent = state.get("last_sticker") or {}
        sticker_cfg = self.app.cfg.get("bot.stickers", {}) or {}
        self._json({
            "ok": True,
            "root": str(root),
            "total": total,
            # 面板的开关读的是顶层 enabled；只给 config.enabled 时它会显示"已关闭"（假的）
            "enabled": bool(sticker_cfg.get("enabled")),
            "categories": categories,
            "empty_hint": [c["name"] for c in categories if not c["count"]],
            "recent": [{"chat": k, **v} for k, v in list(recent.items())[-6:]],
            "recent_files": list(state.get("sticker_recent") or [])[-6:],
            "config": self.app.cfg.get("bot.stickers", {}) or {},
            "known_categories": sorted(getattr(self.app.brain, "STICKER_CATEGORIES", []) or []),
        })

    def _video_panel(self, query: str = "") -> None:
        self._json(deepseek_qq_video_panel(self.app.cfg))

    def _drawings(self, query: dict) -> None:
        from .. import draw

        limit = int((query.get("limit") or ["12"])[0] or 12)
        data_dir = Path(self.app.cfg.data_dir)
        rows = draw.recent(data_dir / "drawings", limit=limit)
        for row in rows:
            try:
                row["rel"] = Path(str(row.get("path") or "")).resolve().relative_to(data_dir.resolve()).as_posix()
            except (OSError, ValueError) as exc:
                safe_errors.handle("media._drawings", exc)
                row["rel"] = ""
        self._json({"ok": True, "count": len(rows), "rows": rows})

    def _draw_api(self, query: dict) -> None:
        """GET /api/draw?text=…&mood=…&send=1 —— 让她画一张，可选当场发给我。"""
        from .. import draw

        text = str((query.get("text") or query.get("q") or [""])[0] or "").strip()
        mood = str((query.get("mood") or [""])[0] or "").strip()
        want_send = str((query.get("send") or [""])[0] or "").lower() in ("1", "true", "yes")
        out_dir = Path(self.app.cfg.data_dir) / "drawings"
        result = draw.draw_picture(self.app.brain.llm, text, out_dir, mood=mood)
        payload = dict(result)
        rel = ""
        if result.get("ok"):
            try:
                rel = (
                    Path(str(result["path"])).resolve()
                    .relative_to(Path(self.app.cfg.data_dir).resolve()).as_posix()
                )
            except ValueError:
                rel = Path(str(result["path"])).name
        payload["rel"] = rel
        if result.get("ok") and want_send:
            owner = self.app.brain.owner_qq
            try:
                if owner:
                    self.app.brain.onebot.send_private_image(int(owner), str(result["path"]))
                    payload["sent"] = True
                    self.app.brain.store.append_history(
                        int(owner),
                        "assistant",
                        f"[画] {result.get('caption')}",
                        name=self.app.brain.persona.get("name"),
                        image=rel,
                    )
                else:
                    payload["sent"] = False
                    payload["send_error"] = "还没有主人 QQ"
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("media._draw_api", exc)
                payload["sent"] = False
                payload["send_error"] = str(exc)
        self._json(payload)

    def _play_panel(self, query: dict) -> None:
        """GET /api/play —— 她自己玩游戏的账本（她玩的，不花 token）。"""
        from .. import play

        book = play.PlayBook(self.app.cfg.data_dir, self.app.cfg)
        payload = book.stats()
        play_now = str((query.get("play") or [""])[0] or "").lower() in ("1", "true", "yes")
        if play_now and not book.enabled():
            payload["just_played"] = {"ok": False, "error": "玩游戏这个已经删了。"}
        elif play_now:
            got = book.play_one()
            payload["just_played"] = got
            payload = dict(payload, **book.stats())
        self._json(dict(payload, ok=True))

    def _report_cards(self, query: dict) -> None:
        """GET /api/report-cards —— 已经画过的周报图，最新在前。"""
        folder = Path(self.app.cfg.data_dir) / "report_cards"
        rows = []
        try:
            for path in sorted(folder.glob("weekcard_*.png"), key=lambda p: p.stat().st_mtime, reverse=True):
                rows.append(
                    {
                        "name": path.name,
                        "bytes": path.stat().st_size,
                        "at": path.stat().st_mtime,
                        "rel": f"report_cards/{path.name}",
                    }
                )
        except OSError:
            rows = []
        self._json({"ok": True, "count": len(rows), "rows": rows[:24]})

    def _report_card_api(self, query: dict) -> None:
        """GET /api/report-card?days=7&send=1 —— 现画一张群聊周报图。"""
        from .. import report_card

        raw_days = str((query.get("days") or ["7"])[0] or "7")
        try:
            days = max(1, min(60, int(raw_days)))
        except (TypeError, ValueError) as exc:
            safe_errors.handle("media._report_card_api", exc)
            days = 7
        want_send = str((query.get("send") or [""])[0] or "").lower() in ("1", "true", "yes")
        title = str((query.get("title") or [""])[0] or "").strip()
        result = report_card.build(
            getattr(self.app.brain, "store", None),
            self.app.cfg.data_dir,
            days=days,
            cfg=self.app.cfg,
            out_dir=Path(self.app.cfg.data_dir) / "report_cards",
            title=title,
        )
        payload: dict = {"ok": bool(result.get("ok")), "days": days}
        if result.get("error"):
            payload["error"] = result["error"]
        if result.get("ok"):
            path = Path(str(result["path"]))
            payload["name"] = path.name
            payload["rel"] = f"report_cards/{path.name}"
            data = result.get("data") or {}
            payload["data"] = {
                key: (str(data.get(key)) if key in ("start", "end") else data.get(key))
                for key in (
                    "start", "end", "days", "total", "mine", "theirs",
                    "events", "memories", "known_days", "topics",
                    "top_speakers", "top_group", "per_day",
                )
            }
            if want_send:
                owner = getattr(self.app.brain, "owner_qq", 0)
                try:
                    if owner:
                        self.app.brain.onebot.send_private(int(owner), "喏，这一周的。")
                        self.app.brain.onebot.send_private_image(int(owner), str(path))
                        payload["sent"] = True
                    else:
                        payload["sent"] = False
                        payload["send_error"] = "还没有主人 QQ"
                except Exception as exc:  # noqa: BLE001
                    safe_errors.handle("media._report_card_api", exc)
                    payload["sent"] = False
                    payload["send_error"] = str(exc)
        self._json(payload)

    def _bili_learn(self):
        return getattr(self.app.brain, "bili_learn", None)

    def _bili_notes(self, query: dict) -> None:
        learn = self._bili_learn()
        if learn is None:
            self._json({"ok": False, "error": "B站模块没接上"}, 503)
            return
        limit = int((query.get("limit") or ["24"])[0] or 24)
        rows = learn.notes(limit=max(1, min(200, limit)))
        follow = getattr(self.app.brain, "bili_follow", None)
        self._json({
            "ok": True,
            "rows": rows,
            "follows": follow.status() if follow is not None else {"count": 0, "items": []},
        })

    def _bili_note(self, query: dict) -> None:
        learn = self._bili_learn()
        if learn is None:
            self._json({"ok": False, "error": "B站模块没接上"}, 503)
            return
        bvid = (query.get("bvid") or [""])[0].strip()
        note = learn.note(bvid) if bvid else {}
        if not note:
            self._json({"ok": False, "error": "这条还没记下来"}, 404)
            return
        subtitle = str(note.get("subtitle") or "")
        note = dict(note)
        note["subtitle"] = subtitle[:12000]
        note["subtitle_chars"] = len(subtitle)
        self._json({"ok": True, "note": note})

    def _bili_follows(self) -> None:
        follow = getattr(self.app.brain, "bili_follow", None)
        if follow is None:
            self._json({"ok": False, "error": "追更模块没接上"}, 503)
            return
        self._json({"ok": True, "follows": follow.status()})

    def _bili_audio(self, query: dict) -> None:
        """B 站「听到的声音」：列出听过的，或现场听一条（本地 Vosk，带预算）。"""
        from ..bili_audio import BiliAudio

        feed = (self.app.brain.cfg.get("bot.bili_feed", {}) or {})
        aconf = feed.get("audio", {}) or {}
        obj = BiliAudio(
            cache_dir=Path(self.app.brain.cfg.data_dir) / "bili_audio",
            credential=feed.get("credential") or None,
            model_dir=(aconf.get("model_dir") or None),
            max_minutes=float(aconf.get("max_minutes", 5) or 5),
            budget_seconds=float(aconf.get("budget_seconds", 35) or 35),
            target_chars=int(aconf.get("target_chars", 1200) or 1200),
        )
        bvid = str((query.get("bvid") or [""])[0]).strip()
        if bvid:
            rec = obj.listen(bvid, budget_seconds=float(
                (query.get("budget") or [aconf.get("budget_seconds", 35)])[0] or 35))
            self._json(rec)
            return
        rows = []
        folder = Path(self.app.brain.cfg.data_dir) / "bili_audio"
        for item in sorted(folder.glob("*.json"), reverse=True)[:60]:
            try:
                import json as _json

                data = _json.loads(item.read_text("utf-8"))
            except Exception as exc:  # noqa: BLE001
                safe_errors.handle("media._bili_audio", exc)
                continue
            rows.append({
                "bvid": data.get("bvid") or item.stem,
                "heard": data.get("heard") or "",
                "chars": len(str(data.get("text") or "")),
                "at": data.get("at") or "",
                "text": str(data.get("text") or "")[:200],
            })
        ok, reason = obj.available()
        self._json({"ok": True, "available": ok, "reason": reason, "rows": rows})
