# -*- coding: utf-8 -*-
"""唱歌：MiniMax 音乐生成（真唱）+ 本地兜底（用她自己的嗓音"清唱"念歌词）。

社区里的 `dsh-mmx-bridge`（DSH 插件）就是把 MiniMax 的 speech/music/cover 包成一个工具，
所以这里按 MiniMax 官方接口直连——两头用的是同一家能力，不用非得经 DSH。

需要 `bot.sing.minimax_api_key`（也可以复用 `bot.sing.api_key`）。没 key 就老实说，
并给一个"清唱版"（TTS 念歌词，发语音），绝不假装唱了。
"""

from __future__ import annotations

import json
import logging
import urllib.request
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_BASE = "https://api.minimax.chat/v1"
DEFAULT_MODEL = "music-1.5"


class Singer:
    def __init__(self, data_dir: Path, settings: dict[str, Any] | None = None):
        self.settings = settings or {}
        self.dir = Path(data_dir) / "voice"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.base_url = str(self.settings.get("base_url") or DEFAULT_BASE).rstrip("/")
        self.api_key = str(self.settings.get("minimax_api_key") or self.settings.get("api_key") or "")
        self.group_id = str(self.settings.get("group_id") or "")
        self.model = str(self.settings.get("model") or DEFAULT_MODEL)

    def ready(self) -> bool:
        return bool(self.api_key)

    def status(self) -> dict[str, Any]:
        return {
            "ready": self.ready(),
            "model": self.model,
            "base_url": self.base_url,
            "has_group_id": bool(self.group_id),
            "hint": "" if self.ready() else "还没配 MiniMax key（bot.sing.minimax_api_key）",
        }

    # ------------------------------------------------------------------ 真唱
    def sing(self, lyrics: str, title: str = "", out_name: str = "") -> dict[str, Any]:
        """让 MiniMax 按歌词唱一段，返回音频文件路径。"""
        lyrics = str(lyrics or "").strip()
        if not lyrics:
            return {"ok": False, "error": "歌词呢？给我一两句"}
        if not self.ready():
            return {"ok": False, "error": "还没配 MiniMax key，我唱不了（先用清唱版吧）"}
        url = f"{self.base_url}/music_generation"
        if self.group_id:
            url += f"?GroupId={self.group_id}"
        payload: dict[str, Any] = {
            "model": self.model,
            "lyrics": lyrics[:1200],
            "audio_setting": {"sample_rate": 32000, "bitrate": 128000, "format": "mp3"},
        }
        if title:
            payload["title"] = str(title)[:60]
        request = urllib.request.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST"
        )
        request.add_header("Content-Type", "application/json")
        request.add_header("Authorization", f"Bearer {self.api_key}")
        try:
            with urllib.request.urlopen(request, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as exc:  # noqa: BLE001
            log.warning("MiniMax 唱歌失败：%s", exc)
            return {"ok": False, "error": f"唱歌接口没通：{exc}"}

        audio_hex = ""
        audio_url = ""
        inner = data.get("data") if isinstance(data, dict) else None
        if isinstance(inner, dict):
            audio_hex = str(inner.get("audio") or "")
            audio_url = str(inner.get("audio_url") or inner.get("url") or "")
        if not audio_hex and not audio_url:
            msg = str((data or {}).get("base_resp", {}).get("status_msg") or data)[:120]
            return {"ok": False, "error": f"没拿到音频：{msg}"}

        name = out_name or f"sing_{abs(hash(lyrics)) % 100000}"
        target = self.dir / f"{name}.mp3"
        try:
            if audio_hex:
                target.write_bytes(bytes.fromhex(audio_hex))
            else:
                with urllib.request.urlopen(audio_url, timeout=120) as resp:
                    target.write_bytes(resp.read())
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"音频存不下来：{exc}"}
        if target.stat().st_size < 3000:
            return {"ok": False, "error": "音频太小，可能没生成成功"}
        return {"ok": True, "path": str(target), "bytes": target.stat().st_size, "model": self.model}
