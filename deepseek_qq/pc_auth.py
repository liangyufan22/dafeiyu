# -*- coding: utf-8 -*-
"""主人授权文件（P0，2026-11-19）。

本机 `config.json` 可以为了使用体验打开 L3/L4，但打开本身不等于任何账号
都能用。启用 `bot.pc.require_owner_auth` 后，L3/L4 还必须有：

    data/owner_authorization.json

文件里记录主人 QQ、允许层级、签发时间、过期时间和用途。文件放在 data/
（项目自保命门）下，不随配置示例分发，也不进 Git。

这不是加密签名，防的是“配置抄错/误开”和“别人拿到机器人账号后直接发命令”，
不防已经能改本机文件的人——那种攻击面属于整机安全，不在本模块承诺范围。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

AUTH_NAME = "owner_authorization.json"
VALID_LEVELS = ("L3", "L4")


def _path(data_dir: str | Path) -> Path:
    return Path(data_dir) / AUTH_NAME


def _fingerprint(owner_qq: str, levels: list[str], issued_at: str,
                 expires_at: str, reason: str) -> str:
    body = json.dumps(
        {"owner_qq": owner_qq, "levels": levels, "issued_at": issued_at,
         "expires_at": expires_at, "reason": reason},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def load(data_dir: str | Path) -> dict[str, Any]:
    """读授权文件；缺失/损坏/过期都返回 valid=False，不抛异常。"""
    path = _path(data_dir)
    if not path.exists():
        return {"present": False, "valid": False, "path": str(path),
                "reason": "没有主人授权文件"}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"present": True, "valid": False, "path": str(path),
                "reason": f"授权文件读不了：{type(exc).__name__}"}
    if not isinstance(raw, dict):
        return {"present": True, "valid": False, "path": str(path),
                "reason": "授权文件不是对象"}
    owner = str(raw.get("owner_qq") or "").strip()
    levels = [str(x).upper() for x in (raw.get("levels") or []) if str(x).strip()]
    issued = str(raw.get("issued_at") or "")
    expires = str(raw.get("expires_at") or "")
    reason = str(raw.get("reason") or "")[:200]
    try:
        issued_dt = datetime.fromisoformat(issued)
        expires_dt = datetime.fromisoformat(expires)
    except ValueError:
        return {"present": True, "valid": False, "path": str(path),
                "reason": "授权时间格式不对"}
    if not owner:
        return {"present": True, "valid": False, "path": str(path),
                "reason": "授权文件没写主人 QQ"}
    if not levels or any(level not in VALID_LEVELS for level in levels):
        return {"present": True, "valid": False, "path": str(path),
                "reason": "授权层级只支持 L3/L4"}
    if datetime.now() > expires_dt:
        return {"present": True, "valid": False, "path": str(path),
                "owner_qq": owner, "levels": levels, "issued_at": issued,
                "expires_at": expires, "reason": "授权已过期"}
    want = _fingerprint(owner, levels, issued, expires, reason)
    if str(raw.get("fingerprint") or "") != want:
        return {"present": True, "valid": False, "path": str(path),
                "reason": "授权文件指纹不匹配"}
    return {
        "present": True,
        "valid": True,
        "path": str(path),
        "owner_qq": owner,
        "levels": levels,
        "issued_at": issued,
        "expires_at": expires,
        "reason": reason,
    }


def write(data_dir: str | Path, owner_qq: str | int, days: int = 30,
          levels: list[str] | None = None, reason: str = "主人显式授权") -> dict[str, Any]:
    """签发授权文件；默认 30 天、L3/L4。只写 data/，不碰 config。"""
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    owner = str(owner_qq or "").strip()
    if not owner:
        raise ValueError("owner_qq 不能为空")
    want_levels = [str(x).upper() for x in (levels or list(VALID_LEVELS))]
    if any(level not in VALID_LEVELS for level in want_levels):
        raise ValueError("levels 只支持 L3/L4")
    now = datetime.now().isoformat(timespec="seconds")
    expires = (datetime.now() + timedelta(days=max(1, int(days)))).isoformat(timespec="seconds")
    body = {
        "version": 1,
        "owner_qq": owner,
        "levels": want_levels,
        "issued_at": now,
        "expires_at": expires,
        "reason": str(reason or "")[:200],
        "fingerprint": _fingerprint(owner, want_levels, now, expires, str(reason or "")[:200]),
    }
    path = _path(data_dir)
    path.write_text(json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"path": str(path), **body}


def masked_owner(owner_qq: Any) -> str:
    """只露后三位，避免权限卡把完整 QQ 打进聊天记录。"""
    text = str(owner_qq or "").strip()
    if not text:
        return "(未写)"
    return "*" * max(0, len(text) - 3) + text[-3:]
