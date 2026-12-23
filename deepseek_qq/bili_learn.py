# -*- coding: utf-8 -*-
"""她去 B 站学习——用的就是鱼塘那套数据通道（同一份登录凭据、同一个 MCP）。

为什么不再单独造一个 B站 客户端：鱼塘（dsh-bili-pond）的数据目录里本来就有一个
vendor 进来的 B站 MCP 服务器（`~/.dsh/bili-duty/mcp_server.py`）和已经登录好的
`bili_credential.json`。她直接用这个，就等于**和鱼塘共用同一双眼睛**，
不是两套系统各抓各的。

职责边界：
- 这里只负责"去 B 站把东西拿回来"（搜索 / 视频信息 / 字幕）；
- 怎么想、怎么记、要不要分享、要不要改自己，是她主脑的事（brain_* 里做）。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from . import bili_url
from .mcp_client import MCPClient, MCPError
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

# 默认不给白名单：全部工具开放（用户要求"完整权限"）。
# 想收窄就把 bot.bili_learn.tools 填成逗号分隔的工具名，例如 "bili_search,bili_subtitle"。
ALL_TOOLS: tuple[str, ...] = ()

BV_RE = bili_url.BV_RE


def _json_loads(text: Any) -> Any:
    """MCP 工具大多返回 JSON 字符串，偶尔前面带一行说明。"""
    if isinstance(text, (dict, list)):
        return text
    raw = str(text or "").strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        _se.handle("bili_learn.py::_json_loads::1", exc, level="log")
    start = min([i for i in (raw.find("{"), raw.find("[")) if i >= 0], default=-1)
    if start < 0:
        return None
    try:
        return json.loads(raw[start:])
    except json.JSONDecodeError:
        return None


class BiliLearn:
    """把"去 B 站学点东西"做成一次调用。"""

    def __init__(self, root: Path, timeout: float = 120.0,
                 allow_tools: tuple[str, ...] = ALL_TOOLS,
                 audit_path: Path | str | None = None,
                 notes_dir: Path | str | None = None,
                 note_chars: int = 20000):
        self.root = Path(root).expanduser()
        self.timeout = float(timeout)
        self.allow_tools = tuple(t for t in allow_tools if t)
        self.audit_path = Path(audit_path) if audit_path else None
        # 看过的视频留一份"内容笔记"（字幕全文 + 弹幕 + 评论）：她的记忆里，
        # 「一句话要点」撑不住"他过两天问细节"。
        self.notes_dir = Path(notes_dir) if notes_dir else None
        self.note_chars = int(note_chars or 20000)
        self._client: MCPClient | None = None

    # ------------------------------------------------------------------ 环境
    @property
    def python(self) -> Path:
        return self.root / ".venv" / "Scripts" / "python.exe"

    @property
    def server(self) -> Path:
        return self.root / "mcp_server.py"

    def available(self) -> bool:
        return self.server.exists() and self.python.exists()

    def _get_client(self) -> MCPClient | None:
        if not self.available():
            return None
        if self._client is None:
            self._client = MCPClient(
                str(self.python),
                [str(self.server)],
                name="bili-learn",
                timeout=self.timeout,
                cwd=str(self.root),
                env={"BILI_MCP_TOOLS": ",".join(self.allow_tools)} if self.allow_tools else {},
            )
        return self._client

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception as exc:  # noqa: BLE001
                _se.handle("bili_learn.py::BiliLearn.close::1", exc, level="silent")
            self._client = None

    def _call(self, tool: str, args: dict[str, Any]) -> Any:
        client = self._get_client()
        if client is None:
            raise MCPError("B站通道没准备好（鱼塘目录或 venv 不在）")
        try:
            client.start()
            return _json_loads(client.call_tool(tool, args))
        except Exception as exc:  # noqa: BLE001
            # 只在**进程真的死了**时才杀掉重来；一次工具调用报错（弹幕/榜单偶尔返回空/异常）
            # 不该把整个 MCP 会话端掉 —— 否则每刷一条视频都重拉一次子进程（日志里 29 次就是这么来的）。
            running = False
            try:
                running = bool(client.running)
            except Exception:  # noqa: BLE001
                running = False
            if not running:
                self.close()
            raise

    # ------------------------------------------------------------------ 只读动作
    def search(self, keyword: str, limit: int = 6) -> list[dict[str, Any]]:
        data = self._call("bili_search", {"keyword": str(keyword)[:80], "limit": int(limit)})
        videos = []
        if isinstance(data, dict):
            videos = data.get("videos") or data.get("data") or []
        elif isinstance(data, list):
            videos = data
        out = []
        for item in videos if isinstance(videos, list) else []:
            if not isinstance(item, dict):
                continue
            bvid = str(item.get("bvid") or item.get("bv") or "")
            if not bvid:
                continue
            out.append({
                "bvid": bvid,
                "title": str(item.get("title") or "").strip(),
                "author": str(item.get("author") or item.get("owner") or "").strip(),
                "play": item.get("play") or item.get("views") or 0,
                "review": item.get("review") or item.get("comments") or 0,
                "duration": str(item.get("duration") or ""),
                "description": str(item.get("description") or item.get("desc") or "")[:400],
            })
        return out

    def subtitle(self, bvid: str, limit: int = 6000) -> str:
        data = self._call("bili_subtitle", {"bvid": bvid})
        text = ""
        if isinstance(data, dict):
            for key in ("subtitle", "content", "text", "body"):
                value = data.get(key)
                if isinstance(value, str) and value.strip():
                    text = value
                    break
            if not text and isinstance(data.get("subtitles"), list):
                parts = []
                for item in data["subtitles"]:
                    if isinstance(item, dict):
                        parts.append(str(item.get("content") or item.get("text") or ""))
                text = "\n".join(parts)
        elif isinstance(data, str):
            text = data
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        return "\n".join(lines)[:limit]

    def info(self, bvid: str) -> dict[str, Any]:
        data = self._call("bili_video_info", {"bvid": bvid})
        if isinstance(data, dict) and isinstance(data.get("video"), dict):
            data = data["video"]
        return data if isinstance(data, dict) else {}

    # ------------------------------------------------------------------ 组合动作
    @staticmethod
    def minutes_of(duration: Any) -> float:
        """时长 → 分钟。

        ⚠️ 两个来源的格式不一样：搜索/排行榜给 `"13:16"`，而 `bili_video_info`
        返回的是**纯秒数**（`duration: 360`）。以前只认 `MM:SS`，秒数一律解析成 0，
        于是观看时长永远退化成默认的 8 分钟（"整条片子她一眼就看完了"的假象）。
        """
        if isinstance(duration, (int, float)):
            return max(0.0, float(duration) / 60.0)
        text = str(duration or "").strip()
        if not text:
            return 0.0
        if text.endswith("分钟") or text.endswith("分"):
            body = text.rstrip("分钟").strip()
            try:
                return max(0.0, float(body))
            except ValueError:
                return 0.0
        if text.endswith("秒"):
            try:
                return max(0.0, float(text.rstrip("秒").strip()) / 60.0)
            except ValueError:
                return 0.0
        if text.isdigit():          # bili_video_info 的纯秒数
            return int(text) / 60.0
        parts = [p for p in text.split(":") if p.strip().isdigit()]
        try:
            if len(parts) == 2:
                return int(parts[0]) + int(parts[1]) / 60
            if len(parts) == 3:
                return int(parts[0]) * 60 + int(parts[1]) + int(parts[2]) / 60
        except ValueError:
            return 0.0
        return 0.0

    def pick(self, videos: list[dict[str, Any]], min_minutes: float = 1.5,
             max_minutes: float = 45.0) -> dict[str, Any] | None:
        """优先挑时长合适、有描述、播放不太离谱的（太短没内容、太长看不完）。"""
        scored = []
        for item in videos:
            minutes = self.minutes_of(str(item.get("duration") or ""))
            if minutes and (minutes < min_minutes or minutes > max_minutes):
                continue
            score = 0.0
            desc = str(item.get("description") or "")
            score += min(len(desc), 300) / 300.0 * 2
            play = float(item.get("play") or 0)
            if 500 <= play <= 3_000_000:
                score += 1.0
            if minutes <= 20:
                score += 0.5
            scored.append((score, item))
        if not scored:
            return videos[0] if videos else None
        scored.sort(key=lambda x: -x[0])
        return scored[0][1]

    def _audit(self, tool: str, args: dict[str, Any], result: Any) -> None:
        if not self.audit_path:
            return
        try:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            row = {
                "at": datetime.now().isoformat(timespec="seconds"),
                "tool": tool,
                "args": {k: (str(v)[:120] if not isinstance(v, (int, float)) else v)
                         for k, v in (args or {}).items()},
                "result": str(result)[:300],
            }
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as exc:
            _se.handle("bili_learn.py::BiliLearn._audit::1", exc, level="log")

    def call(self, tool: str, args: dict[str, Any] | None = None) -> Any:
        """直接调任意 B 站工具（完整权限）。每次写审计。"""
        data = self._call(str(tool), dict(args or {}))
        self._audit(str(tool), args or {}, data)
        return data

    def tools(self) -> list[str]:
        client = self._get_client()
        if client is None:
            return []
        try:
            client.start()
            return [str(t.get("name")) for t in client.list_tools()]
        except Exception:  # noqa: BLE001
            self.close()
            return []

    # ---------------- 会留下痕迹的动作（她要用就有，理由由她自己想）
    def like(self, bvid: str, reason: str = "") -> Any:
        """点赞 / 取消点赞（like=0 撤回）。理由会进审计。"""
        data = self.call("bili_like", {"bvid": bvid, "like": 1 if not reason.startswith("[撤]") else 0,
                                       "reason": reason[:120]})
        return data

    def fav(self, bvid: str, reason: str = "", add: bool = True) -> Any:
        return self.call("bili_fav", {"bvid": bvid, "fav": 1 if add else 0, "reason": reason[:120]})

    def reply(self, bvid: str, text: str, rpid: int = 0) -> Any:
        args = {"bvid": bvid, "text": text[:400]}
        if rpid:
            args["rpid"] = int(rpid)
        return self.call("bili_reply", args)

    def danmaku(self, bvid: str, text: str) -> Any:
        return self.call("bili_send_danmaku", {"bvid": bvid, "text": text[:60]})

    def dm(self, uid: int, text: str) -> Any:
        # ⚠️ MCP 工具的参数名是 receiver_uid，不是 uid —— 以前传 uid 会被
        #    Pydantic 直接拒（"Field required"），而且 _json_loads 把错误文本
        #    解析成 None，静默失败，看起来像"发了"其实什么都没发。
        return self.call("bili_send_message", {"receiver_uid": int(uid), "text": text[:400]})

    def owner_uid(self) -> int:
        """主人（阿明）的 B 站 UID——给他发私信/评论 @ 他用。"""
        try:
            return int((self.settings or {}).get("owner_uid") or 0)
        except Exception:  # noqa: BLE001
            return 0

    def dynamic(self, text: str) -> Any:
        return self.call("bili_send_dynamic", {"text": text[:400]})

    def status(self) -> dict[str, Any]:
        """B 站侧自己的状态：登录是否有效、有没有新消息。"""
        out: dict[str, Any] = {}
        for tool in ("bili_check_credential", "bili_unread_messages"):
            try:
                out[tool] = self.call(tool, {})
            except Exception as exc:  # noqa: BLE001
                out[tool] = f"{type(exc).__name__}: {exc}"
        return out

    # ------------------------------------------------- 视频笔记（真内容，不是简介）
    def note_path(self, bvid: str) -> Path | None:
        bvid = str(bvid or "").strip()
        if self.notes_dir is None or not BV_RE.fullmatch(bvid):
            return None
        return self.notes_dir / f"{bvid}.json"

    def note(self, bvid: str) -> dict[str, Any]:
        """读一条视频的笔记（没看过就是 {}）。"""
        path = self.note_path(bvid)
        if path is None or not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save_note(self, bvid: str, **fields: Any) -> dict[str, Any]:
        """把"看过的内容"落盘（字幕全文 + 弹幕 + 评论 + 时长）。

        以前看完只往记忆里留一句要点，他过两天问细节，她只能说"没存原话"。
        """
        bvid = str(bvid or "").strip()
        note = self.note(bvid)
        for key, value in fields.items():
            if value not in (None, "", [], {}):
                note[key] = value
        note["bvid"] = bvid
        note.setdefault("title", "")
        note["saved_at"] = datetime.now().isoformat(timespec="seconds")
        if note.get("subtitle"):
            note["subtitle"] = str(note["subtitle"])[: self.note_chars]
        # 有没有真字幕也一起存下来：走缓存时靠它决定"字幕节选"还是"只看到简介"
        note["from_subtitle"] = len(str(note.get("subtitle") or "")) > 200
        path = self.note_path(bvid)
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(note, ensure_ascii=False, indent=1) + "\n",
                                encoding="utf-8")
            except OSError as exc:
                log.debug("记视频笔记失败（%s）：%s", bvid, exc)
        return note

    def notes(self, limit: int = 10) -> list[dict[str, Any]]:
        """最近看过的视频（只回元信息，不吐字幕全文）。"""
        if self.notes_dir is None or not self.notes_dir.exists():
            return []
        found = sorted(self.notes_dir.glob("BV*.json"),
                       key=lambda p: p.stat().st_mtime, reverse=True)[: int(limit)]
        rows: list[dict[str, Any]] = []
        for path in found:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(raw, dict):
                rows.append({k: raw.get(k) for k in
                             ("bvid", "title", "author", "minutes", "summary", "saved_at")})
        return rows

    def look(self, bvid: str, force: bool = False, danmaku_num: int = 30,
             comment_num: int = 8) -> dict[str, Any]:
        """按需真看一条视频：字幕优先，弹幕/评论补齐，顺手落成笔记。

        返回 {ok, bvid, title, author, description, minutes, subtitle,
              from_subtitle, danmaku, comments, cached}
        """
        bvid = str(bvid or "").strip()
        if not BV_RE.fullmatch(bvid):
            return {"ok": False, "bvid": bvid, "error": "这不是一个 BV 号"}
        cached = self.note(bvid)
        if cached and not force and str(cached.get("subtitle") or "").strip():
            cached["cached"] = True
            cached["ok"] = True
            cached.setdefault("minutes", 0.0)
            cached.setdefault("danmaku", [])
            cached.setdefault("comments", [])
            cached.setdefault("description", "")
            # ⚠️ 这一行必须补：笔记里没存 from_subtitle，走缓存时它会是空值，
            # 于是提示词把有字幕的视频说成"没有能读的字幕，只看到简介"——
            # 她会真的以为自己打不开视频（阿明报的那个现象就是这么来的）。
            if "from_subtitle" not in cached:
                cached["from_subtitle"] = len(str(cached.get("subtitle") or "")) > 200
            return cached
        out: dict[str, Any] = {"ok": False, "bvid": bvid, "cached": False}
        info: dict[str, Any] = {}
        try:
            info = self.info(bvid)
        except Exception as exc:  # noqa: BLE001
            log.info("取视频详情失败（%s）：%s", bvid, exc)
        out.update({
            "title": str(info.get("title") or "").strip(),
            "author": str(info.get("author") or "").strip(),
            "description": str(info.get("description") or "")[:1200],
            "minutes": self.minutes_of(info.get("duration")),
        })
        subtitle = ""
        try:
            subtitle = self.subtitle(bvid, limit=self.note_chars)
        except Exception as exc:  # noqa: BLE001
            log.info("取字幕失败（%s）：%s", bvid, exc)
        danmaku: list[str] = []
        try:
            data = self._call("bili_danmaku", {"bvid": bvid, "num": int(danmaku_num)})
            rows = None
            if isinstance(data, dict):
                for key in ("danmakus", "danmaku", "data", "items"):
                    if isinstance(data.get(key), list):
                        rows = data[key]
                        break
            elif isinstance(data, list):
                rows = data
            for row in (rows or [])[: int(danmaku_num)]:
                text = str((row.get("text") or row.get("content") or "")
                           if isinstance(row, dict) else row or "").strip()
                if text:
                    danmaku.append(text[:60])
        except Exception as exc:  # noqa: BLE001
            log.debug("取弹幕失败（%s）：%s", bvid, exc)
        comments: list[str] = []
        try:
            data = self._call("bili_comments", {"bvid": bvid, "num": int(comment_num)})
            rows = None
            if isinstance(data, dict):
                for key in ("comments", "replies", "data"):
                    if isinstance(data.get(key), list):
                        rows = data[key]
                        break
            elif isinstance(data, list):
                rows = data
            for row in (rows or [])[: int(comment_num)]:
                text = str((row.get("content") or row.get("message") or "")
                           if isinstance(row, dict) else row or "").strip()
                if text:
                    comments.append(text[:120])
        except Exception as exc:  # noqa: BLE001
            log.debug("翻评论失败（%s）：%s", bvid, exc)
        out.update({
            "subtitle": subtitle,
            "from_subtitle": len(subtitle) > 200,
            "danmaku": danmaku,
            "comments": comments,
            "ok": bool(subtitle or out.get("description")),
        })
        try:
            self.save_note(bvid, **{k: out.get(k) for k in
                                    ("title", "author", "description", "minutes",
                                     "subtitle", "danmaku", "comments")})
        except Exception as exc:  # noqa: BLE001
            log.debug("存视频笔记失败（%s）：%s", bvid, exc)
        return out

    def learn(self, topic: str, limit: int = 6) -> dict[str, Any]:
        """去 B 站学一个话题：搜 → 挑一条 → 尽量读字幕。"""
        topic = str(topic or "").strip()[:60]
        if not topic:
            return {"ok": False, "error": "没给话题"}
        if not self.available():
            return {"ok": False, "error": "B站通道不可用（鱼塘目录或 venv 不在）"}
        try:
            videos = self.search(topic, limit=limit)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"搜索失败：{exc}"}
        if not videos:
            return {"ok": False, "error": f"没搜到「{topic}」相关的"}
        chosen = self.pick(videos)
        if chosen is None:
            return {"ok": False, "error": "搜到的东西都不太合适"}
        text = ""
        try:
            text = self.subtitle(chosen["bvid"])
        except Exception as exc:  # noqa: BLE001
            log.info("取字幕失败（%s）：%s", chosen["bvid"], exc)
        if not text:
            try:
                info = self.info(chosen["bvid"])
                picked = " ".join(
                    str(info.get(k) or "") for k in ("title", "desc", "description")
                ).strip()
                text = picked or str(chosen.get("description") or "")
            except Exception as exc:  # noqa: BLE001
                log.info("取详情失败（%s）：%s", chosen["bvid"], exc)
                text = str(chosen.get("description") or "")
        if not text:
            return {"ok": False, "error": "这条视频没字幕、也没简介，读不到内容"}
        return {
            "ok": True,
            "topic": topic,
            "video": chosen,
            "material": text[:6000],
            "from_subtitle": bool(text and len(text) > 200),
            "candidates": len(videos),
        }
