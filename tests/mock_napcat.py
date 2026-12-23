"""假 NapCat：实现最小的 OneBot HTTP API，供离线端到端测试用。"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def _text_of(message: Any) -> str:
    if isinstance(message, str):
        return message
    parts = []
    for seg in message or []:
        if isinstance(seg, dict) and seg.get("type") == "text":
            parts.append(str((seg.get("data") or {}).get("text", "")))
    return "".join(parts)


class MockState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.private_messages: list[dict[str, Any]] = []
        self.group_messages: list[dict[str, Any]] = []
        self.qzone_posts: list[dict[str, Any]] = []
        self.calls: list[str] = []

    def reset(self) -> None:
        with self.lock:
            self.private_messages.clear()
            self.group_messages.clear()
            self.qzone_posts.clear()
            self.calls.clear()


class _Handler(BaseHTTPRequestHandler):
    state: MockState

    def log_message(self, fmt: str, *args: Any) -> None:
        pass

    def _reply(self, data: dict[str, Any]) -> None:
        body = json.dumps({"status": "ok", "retcode": 0, "data": data}, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        action = self.path.strip("/")
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        with self.state.lock:
            self.state.calls.append(action)

        if action == "get_login_info":
            self._reply({"user_id": 10000, "nickname": "测试鱼"})
        elif action == "send_private_msg":
            with self.state.lock:
                self.state.private_messages.append(
                    {"user_id": payload.get("user_id"), "text": _text_of(payload.get("message"))}
                )
            self._reply({"message_id": 1})
        elif action == "send_group_msg":
            with self.state.lock:
                self.state.group_messages.append(
                    {"group_id": payload.get("group_id"), "text": _text_of(payload.get("message"))}
                )
            self._reply({"message_id": 2})
        elif action == "send_qzone_msg":
            with self.state.lock:
                self.state.qzone_posts.append(
                    {
                        "content": payload.get("content"),
                        "images": payload.get("images") or [],
                        "ugc_right": payload.get("ugc_right"),
                    }
                )
            self._reply({"tid": "mock-tid-001"})
        else:
            self._reply({})


class MockNapCat:
    def __init__(self, port: int = 0):
        self.state = MockState()
        handler = type("Handler", (_Handler,), {"state": self.state})
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> "MockNapCat":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
