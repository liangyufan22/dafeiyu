"""离线语音识别：Vosk 小模型 + ffmpeg 转码。

模型放在 data/models/vosk-cn，首次使用会加载到内存。
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import wave
from pathlib import Path
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
FFMPEG = ROOT / "tools" / "ffmpeg" / "ffmpeg.exe"
_models: dict[str, object] = {}




def _to_wav(src: Path, dst: Path) -> bool:
    ffmpeg = str(FFMPEG) if FFMPEG.exists() else shutil.which("ffmpeg")
    if ffmpeg:
        try:
            subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-loglevel",
                    "error",
                    "-i",
                    str(src),
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "-f",
                    "wav",
                    str(dst),
                ],
                check=True,
                timeout=60,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except (subprocess.SubprocessError, OSError) as exc:
            log.warning("ffmpeg 转码失败：%s", exc)
            return False
    try:
        with wave.open(str(src), "rb") as handle:
            if handle.getframerate() == 16000 and handle.getnchannels() == 1:
                shutil.copyfile(src, dst)
                return True
    except (wave.Error, OSError) as exc:
        _se.handle("asr.py::_to_wav::1", exc, level="log")
    return False


def available(model_dir: str | Path) -> bool:
    path = Path(model_dir)
    return (path / "conf").exists() or (path / "am").exists() or (path / "final.mdl").exists()


def transcribe(src: str | Path, model_dir: str | Path) -> str:
    path = Path(src)
    model_path = Path(model_dir)
    if not path.exists() or not available(model_path):
        return ""
    try:
        import vosk  # type: ignore
    except ImportError:
        log.warning("未安装 vosk，语音识别不可用")
        return ""

    key = str(model_path.resolve())
    model = _models.get(key)
    if model is None:
        vosk.SetLogLevel(-1)
        model = vosk.Model(str(model_path))
        _models[key] = model

    wav_path = path.with_suffix(".16k.wav")
    if not _to_wav(path, wav_path):
        return ""
    try:
        with wave.open(str(wav_path), "rb") as handle:
            recognizer = vosk.KaldiRecognizer(model, 16000)
            while True:
                data = handle.readframes(4000)
                if not data:
                    break
                recognizer.AcceptWaveform(data)
            result = json.loads(recognizer.FinalResult() or "{}")
        return str(result.get("text") or "").replace(" ", "").strip()
    except (wave.Error, OSError, json.JSONDecodeError) as exc:
        log.warning("语音识别失败：%s", exc)
        return ""
    finally:
        try:
            wav_path.unlink()
        except OSError as exc:
            _se.handle("asr.py::transcribe::1", exc, level="log")
