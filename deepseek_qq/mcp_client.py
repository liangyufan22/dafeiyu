# -*- coding: utf-8 -*-
"""极简 MCP 客户端（stdio 传输）。

DSH 里的插件大多跑在 node 上，其中 context7 是一个本地 stdio MCP 服务器：
    node <...>/@upstash/context7-mcp/dist/index.js
协议是换行分隔的 JSON-RPC 2.0：initialize → notifications/initialized → tools/list → tools/call。

这里只实现够用的一小部分：起进程、握手、列工具、调工具、超时、失败重启。
"""

from __future__ import annotations

import json
import logging
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

PROTOCOL_VERSION = "2024-11-05"


class MCPError(RuntimeError):
    pass


class MCPClient:
    """一个 stdio MCP 服务器 = 一个子进程 + 一条 JSON-RPC 管道。"""

    def __init__(
        self,
        command: str,
        args: list[str],
        *,
        name: str = "mcp",
        timeout: float = 60.0,
        cwd: str | Path | None = None,
        env: dict[str, str] | None = None,
    ):
        self.command = str(command)
        self.args = [str(a) for a in args]
        self.name = name
        self.timeout = float(timeout)
        self.cwd = str(cwd) if cwd else None
        # 有些 MCP 服务器要凭据（例如 B站要 cookie），用环境变量传进去
        self.env = dict(env or {})
        self._proc: subprocess.Popen | None = None
        self._queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._lock = threading.Lock()
        self._next_id = 0
        self._tools: list[dict[str, Any]] = []

    # ---------------- 生命周期 ----------------
    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        with self._lock:
            if self.running:
                return
            self._spawn()
        self._handshake()

    def _spawn(self) -> None:
        player = [self.command] + self.args
        creation = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            creation = subprocess.CREATE_NO_WINDOW  # type: ignore[attr-defined]
        try:
            child_env = None
            if self.env:
                import os as _os
                child_env = dict(_os.environ)
                child_env.update(self.env)
            self._proc = subprocess.Popen(
                player,
                env=child_env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=self.cwd,
                creationflags=creation,
                bufsize=1,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError as exc:
            raise MCPError(f"启动 MCP 服务器失败：{exc}") from exc
        self._queue = queue.Queue()
        threading.Thread(target=self._reader, name=f"mcp-{self.name}-out", daemon=True).start()
        log.info("MCP[%s] 已启动：%s", self.name, Path(self.args[-1]).name if self.args else self.command)

    def _reader(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        for line in proc.stdout:
            line = line.strip()
            if not line or not line.startswith("{"):
                continue
            try:
                self._queue.put(json.loads(line))
            except json.JSONDecodeError:
                continue

    def _handshake(self) -> None:
        result = self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": "dafiyu", "version": "1.0"},
            },
        )
        self._notify("notifications/initialized", {})
        log.info("MCP[%s] 握手完成：%s", self.name, (result.get("serverInfo") or {}).get("name", "?"))

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception as exc:  # noqa: BLE001
                _se.handle("mcp_client.py::MCPClient.close::1", exc, level="silent")

    # ---------------- JSON-RPC ----------------
    def _send(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None:
            raise MCPError("MCP 服务器没起来")
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise MCPError(f"写入 MCP 失败：{exc}") from exc

    def _notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: dict[str, Any], timeout: float | None = None) -> dict[str, Any]:
        if self._proc is None:
            raise MCPError("MCP 服务器没起来")
        self._next_id += 1
        req_id = self._next_id
        self._send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        deadline = time.time() + float(timeout or self.timeout)
        while True:
            remain = deadline - time.time()
            if remain <= 0:
                raise MCPError(f"MCP 调用超时：{method}")
            try:
                message = self._queue.get(timeout=remain)
            except queue.Empty:
                raise MCPError(f"MCP 调用超时：{method}") from None
            if message.get("id") != req_id:
                continue
            if "error" in message:
                raise MCPError(f"MCP 错误：{(message.get('error') or {}).get('message')}")
            result = message.get("result")
            return result if isinstance(result, dict) else {"result": result}

    # ---------------- 工具 ----------------
    def list_tools(self) -> list[dict[str, Any]]:
        if not self.running:
            self.start()
        result = self._request("tools/list", {})
        tools = result.get("tools") or []
        self._tools = [t for t in tools if isinstance(t, dict)]
        return self._tools

    def call_tool(self, name: str, arguments: dict[str, Any] | None = None, timeout: float | None = None) -> str:
        if not self.running:
            self.start()
        result = self._request(
            "tools/call",
            {"name": name, "arguments": arguments or {}},
            timeout=timeout,
        )
        return self._flatten(result)

    @staticmethod
    def _flatten(result: dict[str, Any]) -> str:
        """把 MCP 的 content 数组拼成纯文本。"""
        chunks: list[str] = []
        for item in result.get("content") or []:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "text":
                chunks.append(str(item.get("text") or ""))
            elif item.get("type") == "resource":
                resource = item.get("resource") or {}
                chunks.append(str(resource.get("text") or ""))
        if not chunks and result.get("result") is not None:
            chunks.append(json.dumps(result["result"], ensure_ascii=False)[:2000])
        return "\n".join(c for c in chunks if c).strip()
