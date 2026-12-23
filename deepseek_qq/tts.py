"""文字转语音：优先用 edge-tts 的自然女声，失败时退回 Windows 本地 SAPI。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import subprocess
import sys
from pathlib import Path
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

# 可选音色（Edge 免费、装上就能用）。名字 → (voice id, 一句话风格)
VOICES: dict[str, tuple[str, str]] = {
    "晓晓": ("zh-CN-XiaoxiaoNeural", "标准女声，亲和，最适合日常聊天"),
    "晓伊": ("zh-CN-XiaoyiNeural", "更年轻、更甜，撒娇味重"),
    "晓辰": ("zh-CN-XiaochenNeural", "偏冷静知性，念长文好听"),
    "晓涵": ("zh-CN-XiaohanNeural", "温柔细声，适合哄人"),
    "晓梦": ("zh-CN-XiaomengNeural", "活泼跳脱，像大学生"),
    "晓墨": ("zh-CN-XiaomoNeural", "偏低沉有故事感"),
    "晓秋": ("zh-CN-XiaoqiuNeural", "成熟冷静一点"),
    "晓睿": ("zh-CN-XiaoruiNeural", "稳，适合讲道理"),
    "晓双": ("zh-CN-XiaoshuangNeural", "童声，少用"),
    "晓萱": ("zh-CN-XiaoxuanNeural", "爽朗"),
    "晓颜": ("zh-CN-XiaoyanNeural", "温吞"),
    "晓悠": ("zh-CN-XiaoyouNeural", "很轻很软"),
    "云希": ("zh-CN-YunxiNeural", "男声，清亮"),
    "云扬": ("zh-CN-YunyangNeural", "男声，播音腔"),
    "云健": ("zh-CN-YunjianNeural", "男声，沉稳"),
    "辽宁小北": ("zh-CN-liaoning-XiaobeiNeural", "东北味女声，逗"),
    "陕西小妮": ("zh-CN-shaanxi-XiaoniNeural", "陕西味女声"),
}




def voice_by_id(voice_id: str) -> tuple[str, str]:
    for name, (vid, style) in VOICES.items():
        if vid == voice_id:
            return name, style
    return voice_id, ""



class TTS:
    def __init__(self, data_dir: Path, settings: dict | None = None, *, studio=None):
        self.dir = Path(data_dir) / "voice"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.settings = settings or {}
        self.studio = studio  # voice_studio.VoiceStudio：克隆音色（子进程，按需拉起）
        self.engine = str(self.settings.get("engine") or "edge").lower()
        self.voice = str(self.settings.get("voice") or "zh-CN-XiaoxiaoNeural")
        self.rate = str(self.settings.get("rate") or "-5%")
        self.pitch = str(self.settings.get("pitch") or "+3Hz")
        self.volume = str(self.settings.get("volume") or "-5%")
        self.max_chars = int(self.settings.get("max_chars") or 80)
        self.piper_model = Path(
            str(self.settings.get("piper_model") or "data/models/piper/zh_CN-huayan-medium.onnx")
        )
        self.piper_config = Path(
            str(self.settings.get("piper_config") or "data/models/piper/zh_CN-huayan-medium.onnx.json")
        )
        self.length_scale = str(self.settings.get("piper_length_scale") or "1.05")
        self.sentence_silence = str(self.settings.get("piper_sentence_silence") or "0.25")

    def _clean(self, text: str) -> str:
        text = re.sub(r"https?://\S+", "", text or "")
        text = re.sub(r"\[[^\]]*\]", "", text)
        text = re.sub(r"[（(][^）)]{0,12}[）)]", "", text)
        text = re.sub(r"[~～]+", "，", text)
        text = text.replace("……", "，").replace("...", "，")
        text = re.sub(r"\s+", " ", text).strip(" ，,")
        return text[: self.max_chars]

    def synthesize(self, text: str, *, emotion: str = "neutral") -> Path | None:
        text = self._clean(text)
        if not text:
            return None
        if self.engine in ("cosy", "clone") and self.studio is not None:
            # 克隆音色：走独立子进程（GPU），失败就当没这回事，继续往下退回 edge/sapi
            try:
                path = self.studio.synthesize(text, emotion=emotion)
                if path is not None:
                    return path
            except Exception as exc:  # noqa: BLE001
                log.warning("克隆音色合成失败，退回默认音色：%s", exc)
        key = hashlib.sha1(
            f"{self.engine}|{self.voice}|{self.rate}|{self.pitch}|{self.volume}|"
            f"{self.piper_model}|{self.length_scale}|{text}".encode("utf-8")
        ).hexdigest()[:16]
        if self.engine == "piper":
            wav = self.dir / f"tts_{key}.wav"
            if wav.exists() and wav.stat().st_size > 1000:
                return wav
            if self._piper(text, wav):
                return wav
            log.debug("Piper 不可用，回退 Edge TTS")
        cached = self.dir / f"tts_{key}.mp3"
        if cached.exists() and cached.stat().st_size > 1000:
            return cached
        if self._edge(text, cached):
            return cached
        wav = self.dir / f"tts_{key}.wav"
        if self._sapi(text, wav):
            return wav
        return None


    # ------------------------------------------------------------------ 音色
    def list_voices(self) -> list[dict[str, str]]:
        """给面板和命令用：名字、id、风格、是不是当前这个。"""
        out = []
        for name, (vid, style) in VOICES.items():
            out.append({
                "name": name,
                "id": vid,
                "style": style,
                "current": vid == self.voice,
            })
        return out

    def current_voice(self) -> dict[str, str]:
        name, style = voice_by_id(self.voice)
        return {"name": name, "id": self.voice, "style": style, "engine": self.engine}

    def set_voice(self, name_or_id: str) -> dict[str, str]:
        """按中文名或 voice id 切换，返回切换后的信息。切完立刻生效（下次合成就用它）。"""
        key = str(name_or_id or "").strip()
        vid = ""
        if key in VOICES:
            vid = VOICES[key][0]
        elif "Neural" in key:
            vid = key
        else:
            for name, (voice_id, _) in VOICES.items():
                if key and (key in name or name in key):
                    vid = voice_id
                    break
        if not vid:
            raise ValueError(f"不认识这个音色：{key}")
        self.voice = vid
        self.settings["voice"] = vid
        name, style = voice_by_id(vid)
        return {"name": name, "id": vid, "style": style, "engine": self.engine}

    def _piper(self, text: str, path: Path) -> bool:
        model, config = self.piper_model, self.piper_config
        if not model.exists():
            # 模型没装是常态（只装了 Edge 兜底），不要每句都刷 warning
            log.debug("Piper 模型不存在，改用 Edge：%s", model)
            return False
        if not config.exists():
            log.debug("Piper 配置不存在，改用 Edge：%s", config)
            return False
        tmp = self.dir / f"_piper_{hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]}.txt"
        try:
            tmp.write_text(text, encoding="utf-8")
            cmd = [
                sys.executable, "-m", "piper",
                "-m", str(model), "-c", str(config),
                "-i", str(tmp), "-f", str(path),
                "--length-scale", self.length_scale,
                "--sentence-silence", self.sentence_silence,
            ]
            proc = subprocess.run(
                cmd, capture_output=True, timeout=90,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode != 0:
                log.warning("Piper 返回 %s：%s", proc.returncode, proc.stderr.decode("utf-8", "replace")[-300:])
                return False
            return path.exists() and path.stat().st_size > 1000
        except Exception as exc:  # noqa: BLE001
            log.warning("Piper 合成失败：%s", exc)
            return False
        finally:
            try:
                tmp.unlink()
            except OSError as exc:
                _se.handle("tts.py::TTS._piper::1", exc, level="log")


    def _gsv(self, text: str, out: Path) -> bool:
        """本地 GSV-TTS（音色克隆）。没装引擎就返回 False，由上层退回 edge。

        引擎由 DSH 的 dsh-gsv-tts 提供：`python API/dsh_stream_api.py -p 9880 --models_dir models`。
        """
        base = str((self.settings.get("gsv") or {}).get("base_url") or "http://127.0.0.1:9880").rstrip("/")
        try:
            import json as _json
            import urllib.request as _req

            payload = _json.dumps({"text": text, "voice": str(self.settings.get("gsv_voice") or ""),
                                   "format": "wav"}, ensure_ascii=False).encode("utf-8")
            request = _req.Request(f"{base}/tts", data=payload, method="POST")
            request.add_header("Content-Type", "application/json")
            with _req.urlopen(request, timeout=30) as resp:
                data = resp.read()
            if len(data) < 2000:
                log.info("GSV 返回太小（%s 字节），退回 edge", len(data))
                return False
            out.write_bytes(data)
            return True
        except Exception as exc:  # noqa: BLE001
            log.info("GSV 引擎不可用（%s），退回 edge", exc)
            return False

    def _edge(self, text: str, path: Path) -> bool:
        try:
            import edge_tts

            async def run() -> None:
                communicate = edge_tts.Communicate(
                    text, self.voice, rate=self.rate, pitch=self.pitch, volume=self.volume
                )
                await communicate.save(str(path))

            asyncio.run(run())
            return path.exists() and path.stat().st_size > 1000
        except Exception as exc:  # noqa: BLE001
            log.warning("edge-tts 失败：%s", exc)
            return False

    def _sapi(self, text: str, path: Path) -> bool:
        """Windows 本地兜底，声音差一点，但没有网也能出声。"""
        if not text:
            return False
        txt = self.dir / f"_sapi_{hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]}.txt"
        try:
            txt.write_text(text, encoding="utf-8")
            script = self.dir / "_sapi.ps1"
            script.write_text(
                "Add-Type -AssemblyName System.Speech\n"
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
                "try { $s.SelectVoice('Microsoft Huihui Desktop') } catch {}\n"
                f"$s.SetOutputToWaveFile('{path.as_posix()}')\n"
                f"$s.Speak((Get-Content -Raw -Encoding UTF8 '{txt.as_posix()}'))\n"
                "$s.Dispose()\n",
                encoding="utf-8",
            )
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                check=True,
                capture_output=True,
                timeout=60,
            )
            return path.exists() and path.stat().st_size > 1000
        except Exception as exc:  # noqa: BLE001
            log.warning("SAPI 语音失败：%s", exc)
            return False
        finally:
            for item in (txt, self.dir / "_sapi.ps1"):
                try:
                    item.unlink()
                except OSError as exc:
                    _se.handle("tts.py::TTS._sapi::1", exc, level="log")
