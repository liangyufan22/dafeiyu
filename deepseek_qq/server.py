"""本地 HTTP 服务：接收 NapCat 上报 + 控制台 API + 控制台页面。"""

from __future__ import annotations

import base64
import binascii
import gzip
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .brain import Brain
from .config import Config
from .memory import Store
from .onebot import parse_event
from . import curriculum, vision, web_routes
from .console_panels import ConsolePanelsMixin
from .web_io import DOCS_DIR, WEB_DIR, _maybe_gzip, _read_static, _usage_stats, deepseek_qq_video_panel
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)


_SLOW_CACHE: dict[str, Any] = {}

# 静态文件缓存：控制台页面 / 思维导图这些"改了才变"的大文件，读一次就记住，
# 别每次点开都从磁盘读 198KB 再重新 utf-8 编码。（按 mtime 失效，改了代码下次自然刷新）


def with_deadline(fn: Any, budget: float = 6.0) -> tuple[Any, bool]:
    """跑 fn，最多等 budget 秒。超时就返回 (None, True)，别把接口拖死。"""
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(max(0.1, float(budget)))
    if th.is_alive():
        return None, True
    if "error" in box:
        raise box["error"]
    return box.get("value"), False


def cached(key: str, ttl: float, producer: Any, budget: float = 6.0) -> tuple[Any, bool]:
    """带过期的缓存：拿不到新的就先给旧的（返回 stale=True）。"""
    import time as _t

    hit = _SLOW_CACHE.get(key)
    now = _t.time()
    if hit and now - hit["at"] < ttl:
        return hit["value"], False
    try:
        value, timed_out = with_deadline(producer, budget)
        if timed_out:
            raise TimeoutError("deadline")
    except Exception:  # noqa: BLE001
        if hit:
            return hit["value"], True
        raise
    _SLOW_CACHE[key] = {"at": now, "value": value}
    return value, False


class App:
    def __init__(self, cfg: Config, brain: Brain, store: Store):
        self.cfg = cfg
        self.brain = brain
        self.store = store
        self.started_at = time.time()
        self.webhook_secret = str(cfg.get("onebot.webhook_secret", "") or "")
        self.dashboard_token = str(cfg.get("bot.dashboard_token", "") or "")
        self.executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="msg")
        self.stats = {"events": 0, "accepted": 0, "rejected": 0, "last_event_at": None}
        self.scheduler = None

    def shutdown(self) -> None:
        self.executor.shutdown(wait=False, cancel_futures=True)

    # ---------- webhook ----------
    def verify(self, body: bytes, headers: Any, query: dict[str, list[str]]) -> bool:
        secret = self.webhook_secret
        if not secret:
            return True
        signature = headers.get("X-Signature", "") or ""
        expected = "sha1=" + hmac.new(secret.encode(), body, hashlib.sha1).hexdigest()
        if signature and hmac.compare_digest(signature.strip(), expected):
            return True
        auth = (headers.get("Authorization", "") or "").strip()
        if auth and hmac.compare_digest(auth, f"Bearer {secret}"):
            return True
        token = (query.get("access_token") or [""])[0]
        return bool(token) and hmac.compare_digest(token, secret)

    def submit(self, payload: dict[str, Any]) -> None:
        self.stats["events"] += 1
        self.stats["last_event_at"] = datetime.now().isoformat(timespec="seconds")
        if payload.get("post_type") == "notice" and (
            str(payload.get("sub_type") or "") == "poke"
            or str(payload.get("notice_type") or "") == "poke"
        ):
            self.stats["accepted"] += 1
            future = self.executor.submit(self.brain.handle_poke, payload)
            future.add_done_callback(self._log_failure)
            return
        if payload.get("post_type") == "notice" and str(
            payload.get("notice_type") or ""
        ) == "group_increase":
            self.stats["accepted"] += 1
            future = self.executor.submit(self.brain.handle_notice, payload)
            future.add_done_callback(self._log_failure)
            return
        if payload.get("post_type") == "request":
            self.stats["accepted"] += 1
            future = self.executor.submit(self.brain.handle_request, payload)
            future.add_done_callback(self._log_failure)
            return
        event = parse_event(payload)
        if event is None:
            self.stats["rejected"] += 1
            return
        self.stats["accepted"] += 1
        future = self.executor.submit(self.brain.handle_message, event)
        future.add_done_callback(self._log_failure)

    @staticmethod
    def _log_failure(future: Any) -> None:
        exc = future.exception()
        if exc:
            log.error("处理消息出错：%s", exc, exc_info=exc)

    def status(self) -> dict[str, Any]:
        return {
            **self.brain.status(),
            "uptime_seconds": int(time.time() - self.started_at),
            "webhook": {
                **self.stats,
                "secret_set": bool(self.webhook_secret),
            },
            "now": datetime.now().isoformat(timespec="seconds"),
        }


class Handler(ConsolePanelsMixin, BaseHTTPRequestHandler):
    server_version = "DeepSeekQQ/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def app(self) -> App:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        log.debug("%s - %s", self.address_string(), fmt % args)

    # ---------- 基础工具 ----------
    def _body(self) -> bytes:
        transfer = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in transfer:
            chunks: list[bytes] = []
            total = 0
            while True:
                line = self.rfile.readline(65536).strip()
                if not line:
                    break
                try:
                    size = int(line.split(b";")[0], 16)
                except ValueError:
                    break
                if size == 0:
                    while True:
                        trailer = self.rfile.readline(65536)
                        if trailer in (b"\r\n", b"\n", b""):
                            break
                    break
                total += size
                if total > 4 * 1024 * 1024:
                    raise ValueError("body too large")
                chunks.append(self.rfile.read(size))
                self.rfile.read(2)
            return b"".join(chunks)

        length = int(self.headers.get("Content-Length") or 0)
        if length > 4 * 1024 * 1024:
            raise ValueError("body too large")
        return self.rfile.read(length) if length else b""

    def _schedule_quit(self, delay: float = 0.6) -> None:
        """延迟退出：让 HTTP 响应先发出去，再结束进程。"""
        import threading as _threading

        def worker() -> None:
            import time as _time
            _time.sleep(delay)
            log.info("收到退出请求，正在关闭")
            try:
                self.app.brain._save_state()
            except Exception as exc:  # noqa: BLE001
                _se.handle("server.py::Handler._schedule_quit.worker::1", exc, level="silent")
            import os as _os
            _os._exit(0)

        _threading.Thread(target=worker, name="quit", daemon=True).start()

    def _note_bad_response(self, data: Any, status: int) -> None:
        """接口失败就留一条痕：面板弹「请求失败」时能从日志里查到是哪个接口。"""
        try:
            if status < 400 and not (isinstance(data, dict) and data.get("ok") is False):
                return
            reason = ""
            if isinstance(data, dict):
                reason = str(
                    data.get("error")
                    or data.get("text")
                    or data.get("message")
                    or data.get("reply")
                    or ""
                )[:160]
            log.warning(
                "控制台接口 %s %s → %s %s",
                getattr(self, "command", "?"),
                getattr(self, "path", "?"),
                status,
                reason or "（没写原因）",
            )
        except Exception:  # noqa: BLE001
            return

    def _json(self, data: Any, status: int = 200) -> None:
        # ok 字段统一补齐：有的 handler 直接回一份业务 dict（没有 ok），
        # 前端 api() 以前用 `if (!data.ok)` 判失败，于是一打开设置就弹「请求失败」。
        if isinstance(data, dict) and "ok" not in data and status < 400:
            data = {"ok": True, **data}
        self._note_bad_response(data, status)
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        body, gz = _maybe_gzip(body, self.headers.get("Accept-Encoding", ""))
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
            _se.handle("server.py::Handler._json::1", exc, level="log")

    def _text(self, text: str, status: int = 200, content_type: str = "text/plain; charset=utf-8") -> None:
        body = text.encode("utf-8")
        body, gz = _maybe_gzip(body, self.headers.get("Accept-Encoding", ""))
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
            _se.handle("server.py::Handler._text::1", exc, level="log")

    def _bytes(self, body: bytes, content_type: str = "application/octet-stream") -> None:
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError) as exc:
            _se.handle("server.py::Handler._bytes::1", exc, level="log")

    def _authorized(self, query: dict[str, list[str]]) -> bool:
        token = self.app.dashboard_token
        if not token:
            return True
        header = self.headers.get("X-Dashboard-Token", "")
        if header and hmac.compare_digest(header, token):
            return True
        return hmac.compare_digest((query.get("token") or [""])[0], token)

    # ---------- 路由 ----------
    def _log_route_miss(self, method: str, path: str, query: dict | None = None) -> None:
        """404 诊断：只记路径/是否带 token/UA，不记 token 值。"""
        try:
            from . import web_routes
            token = bool((query or {}).get("token"))
            ua = str(self.headers.get("User-Agent", ""))[:100]
            log.warning("route_miss %s path=%s token=%s routes=%d ua=%s",
                        method, path, token, len(web_routes.ROUTES), ua)
        except Exception:  # noqa: BLE001
            log.debug("route_miss 记录失败", exc_info=True)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        path = parsed.path.rstrip("/") or "/"

        # 2026-11-17：以前只有 GET_PATHS 那一半接口查口令，`_extra_get` 分发的
        # 那一半（/api/health、/api/smoke、/api/traces …）全都裸奔——
        # 设了 dashboard_token 也只是"挡住一半"，给人假安全感。
        # 现在所有 /api/ 开头的 GET 统一先问口令（没设口令时 `_authorized` 恒真，零影响）。
        if path.startswith("/api/") and not self._authorized(query):
            self._json({"ok": False, "error": "unauthorized"}, 401)
            return

        if self._extra_get(path, query):
            return
        if path in ("/mindmap", "/mindmap.html", "/mindmap.png",
                    "/mindmap-full.png", "/mindmap.md"):
            self._doc_file(path)
            return
        if path in ("/", "/index.html"):
            self._serve_index()
            return
        if path == "/healthz":
            self._text("ok")
            return
        if path in web_routes.GET_PATHS:
            if not self._authorized(query):
                self._json({"ok": False, "error": "unauthorized"}, 401)
                return
            if web_routes.dispatch(self, path, query):
                return
            self._json({"ok": True, "persona": self.app.brain.persona})
            return
        self._log_route_miss("GET", path, query)
        self._json({"ok": False, "error": "not found"}, 404)

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path.rstrip("/") != "/api/persona":
            self._json({"ok": False, "error": "not found"}, 404)
            return
        if not self._authorized(query):
            self._json({"ok": False, "error": "unauthorized"}, 401)
            return
        try:
            data = json.loads(self._body().decode("utf-8"))
        except (ValueError, json.JSONDecodeError):
            self._json({"ok": False, "error": "bad json"}, 400)
            return
        if not isinstance(data, dict):
            self._json({"ok": False, "error": "persona must be object"}, 400)
            return
        from .persona import save_persona

        merged = {**self.app.brain.persona, **data}
        if isinstance(data.get("speech"), dict):
            merged["speech"] = {**self.app.brain.persona.get("speech", {}), **data["speech"]}
        save_persona(self.app.cfg.persona_path, merged)
        self.app.brain.persona = merged
        self._json({"ok": True, "persona": merged})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        path = parsed.path.rstrip("/") or "/"

        if path in ("/onebot", "/webhook"):
            self._webhook(query)
            return

        if not self._authorized(query):
            self._json({"ok": False, "error": "unauthorized"}, 401)
            return

        try:
            raw = self._body()
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, json.JSONDecodeError):
            self._json({"ok": False, "error": "bad json"}, 400)
            return
        if not isinstance(data, dict):
            data = {}

        if self._extra_post(path, data):
            return

        try:
            # 2026-11-15 第 14 批：56 条 POST 分支全部搬进 panels/posts.py，
            # 这里只剩兜底；新接口登记到 POST_HANDLERS，别再往这里加 elif。
            self._json({"ok": False, "error": "not found"}, 404)
        except Exception as exc:  # noqa: BLE001
            log.exception("API 出错：%s", path)
            self._json({"ok": False, "error": str(exc)}, 500)

    # ---------- 具体处理 ----------
    def _webhook(self, query: dict[str, list[str]]) -> None:
        try:
            body = self._body()
        except ValueError:
            self._json({"ok": False, "error": "too large"}, 413)
            return
        if not self.app.verify(body, self.headers, query):
            log.warning(
                "上报签名校验失败（body=%s bytes, transfer=%s, has_sig=%s）",
                len(body),
                self.headers.get("Transfer-Encoding") or "-",
                bool(self.headers.get("X-Signature")),
            )
            self._json({"ok": False, "error": "bad signature"}, 401)
            return
        try:
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, json.JSONDecodeError):
            self._json({"ok": False, "error": "bad json"}, 400)
            return
        if isinstance(payload, dict):
            self.app.submit(payload)
        self._json({"ok": True})


    # ------------------------------------------------------------------ 记忆库管理


    # ------------------------------------------------------------------ 游戏模式


    # ------------------------------------------------------------------ 声音


    # ------------------------------------------------------------------ B站 / 鱼塘


    # ------------------------------------------------------------------ 表情包
    STICKER_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp")


    # ── 回合回放 / 日记 / 账本 / 能力卡 / 日志 / 搜索 ─────────────
    # 统一入口：不再往那条 200 行的 if/elif 长链里塞分支。
    # 路由表就是唯一清单：别手抄（手抄漏一处就 404，还一声不响，2026-11-15 踩过）
    EXTRA_GET = tuple(web_routes.ROUTES)


# POST 路由全部在 panels/posts.py::POST_HANDLERS（2026-11-15）；这里不再手抄


    # ---- B站：看过的视频笔记 / 追更 ----


class BotServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows 下 SO_REUSEADDR 会让第二个进程也能绑同一端口，导致双开抢消息
    allow_reuse_address = False

    def __init__(self, address: tuple[str, int], app: App):
        super().__init__(address, Handler)
        self.app = app
