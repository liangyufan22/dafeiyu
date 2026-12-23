"""桌面上的手：只保留打开网页和常用软件。"""

from __future__ import annotations

import subprocess
import webbrowser
from typing import Any

SAFE_APPS = {
    "记事本": "notepad.exe",
    "计算器": "calc.exe",
    "画图": "mspaint.exe",
    "资源管理器": "explorer.exe",
    "浏览器": None,
}


class Hands:
    def _ok(self, message: str, **extra: Any) -> dict[str, Any]:
        return {"ok": True, "message": message, **extra}

    def _err(self, message: str) -> dict[str, Any]:
        return {"ok": False, "message": message}

    def open_url(self, url: str) -> dict[str, Any]:
        if not str(url).startswith(("http://", "https://")):
            return self._err("只能打开 http/https 网页")
        try:
            webbrowser.open(str(url))
            return self._ok("开了")
        except Exception as exc:  # noqa: BLE001
            return self._err(f"打不开：{exc}")

    def open_app(self, name: str) -> dict[str, Any]:
        exe = SAFE_APPS.get(name)
        if name in SAFE_APPS and exe is None:
            return self.open_url("https://www.bing.com")
        if not exe:
            return self._err("这个软件不在白名单里")
        try:
            subprocess.Popen(
                [exe],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return self._ok(f"开了{name}")
        except OSError as exc:
            return self._err(f"打不开：{exc}")
