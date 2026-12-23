# -*- coding: utf-8 -*-
"""B 站视频的「真的听到声音」：取 DASH 音频流 → ffmpeg 转 16k 单声道 → Vosk 认字。

字幕只在她能拿到字幕时才有（很多视频没字幕、歌词视频没字幕、纯口头讲解也没字幕）。
以前阿明丢来没字幕的视频，她只有简介和弹幕，等于**没听过**。这里补上耳朵这条腿。

实现要点（都是踩出来的）：
- 音频流在 `x/player/playurl` 的 `data.dash.audio[]` 里（多条码率，`bandwidth` 最大的最清楚）；
- 下载必须带 `Referer: https://www.bilibili.com/` 和 cookie，否则 CDN 403；
- 这台机器没有系统 ffmpeg，用 `imageio_ffmpeg` 自带那份（`tools/ffmpeg/ffmpeg.exe` 有也优先）；
- Vosk 小模型在本机**跑不到实时**，整条视频认完会把聊天回合卡死，所以按
  `budget_seconds` 墙钟预算 **认到哪里停到哪里**，报告"听到了前 N 分钟"；
- 结果缓存到 `data/bili_audio/<bvid>.json`，同一条视频不重复认。
"""

from __future__ import annotations

import json
import logging
import subprocess
import time
import wave
from datetime import datetime
from pathlib import Path
from typing import Any

from . import bili_dash
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

# 2026-11-06：UA / Referer / cookie / 取流这一套原来和 bili_vision.py 逐字节重复，
# 现在只在 bili_dash.py 里留一份，这里只是给老引用留别名。
ROOT = bili_dash.ROOT
LOCAL_FFMPEG = bili_dash.LOCAL_FFMPEG
UA = bili_dash.UA
API_VIEW = bili_dash.API_VIEW
API_PLAYURL = bili_dash.API_PLAYURL
REFERER = bili_dash.REFERER
DEFAULT_MODEL = ROOT / "data" / "models" / "vosk-cn"

# Vosk 一次吃的帧数（0.125 秒 @16k）
CHUNK_FRAMES = 4000


def _seconds_to_text(seconds: float) -> str:
    seconds = max(float(seconds or 0), 0.0)
    if seconds < 60:
        return f"{int(round(seconds))} 秒"
    return f"{int(round(seconds / 60.0))} 分钟"


class BiliAudio(bili_dash.BiliDash):
    """一条 B 站视频的声音：下载 + 认字（带时间预算）。"""

    def __init__(
        self,
        cache_dir: str | Path,
        credential: str | Path | None = None,
        model_dir: str | Path | None = None,
        ffmpeg: str | None = None,
        max_minutes: float = 8.0,
        budget_seconds: float = 60.0,
        target_chars: int = 1600,
        timeout: float = 180.0,
    ) -> None:
        super().__init__(credential=credential, ffmpeg=ffmpeg, timeout=timeout)
        self.cache_dir = Path(cache_dir)
        self.model_dir = Path(model_dir) if model_dir else DEFAULT_MODEL
        self.max_minutes = float(max_minutes or 8.0)
        self.budget_seconds = float(budget_seconds or 60.0)
        self.target_chars = int(target_chars or 1600)

    # ------------------------------------------------------------ 基础环境
    def available(self) -> tuple[bool, str]:
        try:
            import vosk  # noqa: F401
        except ImportError:
            return False, "没装 vosk"
        if not self._model_ready():
            return False, "没有语音模型"
        if not self.ffmpeg():
            return False, "没有 ffmpeg"
        if not self.credential.exists():
            return False, "没有 B 站登录凭据"
        return True, ""

    def _model_ready(self) -> bool:
        path = self.model_dir
        return (path / "conf").exists() or (path / "am").exists() or (path / "final.mdl").exists()

    # ------------------------------------------------------------ 拿音频流
    def meta(self, bvid: str) -> dict[str, Any]:
        """取这条视频的标题、时长和 DASH 音频流地址（码率最高那条）。"""
        return self.meta_stream(bvid, "audio")

# ------------------------------------------------------------ 下载
    def audio_file(self, bvid: str) -> Path | None:
        """把音频下载到缓存（有就不重下）。"""
        bvid = str(bvid or "").strip()
        if not bvid:
            return None
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        dst = self.cache_dir / f"{bvid}.m4a"
        if dst.exists() and dst.stat().st_size > 20000:
            return dst
        meta = self.meta(bvid)
        if not meta.get("ok"):
            log.info("下音频失败（%s）：%s", bvid, meta.get("error"))
            return None
        try:
            session = self._session()
            with session.get(meta["url"], stream=True, timeout=(15, self.timeout)) as resp:
                resp.raise_for_status()
                tmp = dst.with_suffix(".part")
                with open(tmp, "wb") as handle:
                    for block in resp.iter_content(chunk_size=256 * 1024):
                        if block:
                            handle.write(block)
                tmp.replace(dst)
        except Exception as exc:  # noqa: BLE001
            log.info("下音频出错（%s）：%s", bvid, exc)
            return None
        if not dst.exists() or dst.stat().st_size <= 20000:
            return None
        return dst

    # ------------------------------------------------------------ 认字
    def _to_wav(self, src: Path, dst: Path, max_seconds: float) -> bool:
        ffmpeg = self.ffmpeg()
        if not ffmpeg:
            return False
        cmd = [ffmpeg, "-y", "-loglevel", "error", "-i", str(src)]
        if max_seconds > 0:
            cmd += ["-t", f"{max_seconds:.1f}"]
        cmd += ["-ar", "16000", "-ac", "1", "-f", "wav", str(dst)]
        try:
            subprocess.run(cmd, check=True, timeout=180,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        except (subprocess.SubprocessError, OSError) as exc:
            log.info("ffmpeg 转码失败：%s", exc)
            return False

    def _recognize(self, wav_path: Path, budget_seconds: float) -> dict[str, Any]:
        """按墙钟预算认字：到点就停，返回听到第几秒。"""
        import vosk  # type: ignore

        from . import asr

        key = str(self.model_dir.resolve())
        model = asr._models.get(key)  # noqa: SLF001 — 复用 asr 里的模型缓存
        if model is None:
            vosk.SetLogLevel(-1)
            model = vosk.Model(str(self.model_dir))
            asr._models[key] = model  # noqa: SLF001

        started = time.monotonic()
        pieces: list[str] = []
        chars = 0
        heard_frames = 0
        stopped = ""
        with wave.open(str(wav_path), "rb") as handle:
            rate = handle.getframerate() or 16000
            recognizer = vosk.KaldiRecognizer(model, rate)
            while True:
                data = handle.readframes(CHUNK_FRAMES)
                if not data:
                    break
                heard_frames += CHUNK_FRAMES
                if recognizer.AcceptWaveform(data):
                    text = str(json.loads(recognizer.Result() or "{}").get("text") or "")
                    text = text.replace(" ", "")
                    if text:
                        pieces.append(text)
                        chars += len(text)
                if chars >= self.target_chars:
                    stopped = "够长了"
                    break
                if (time.monotonic() - started) >= budget_seconds:
                    stopped = "时间到了"
                    break
            if not stopped:
                text = str(json.loads(recognizer.FinalResult() or "{}").get("text") or "")
                text = text.replace(" ", "")
                if text:
                    pieces.append(text)
        heard = heard_frames / float(rate)
        return {
            "text": "".join(pieces).strip(),
            "heard_seconds": round(heard, 1),
            "stopped": stopped,
            "elapsed": round(time.monotonic() - started, 1),
        }

    # ------------------------------------------------------------ 缓存 + 总入口
    def cache_file(self, bvid: str) -> Path:
        return self.cache_dir / f"{str(bvid or '').strip()}.json"

    def cached(self, bvid: str) -> dict[str, Any]:
        path = self.cache_file(bvid)
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text("utf-8"))
        except Exception:  # noqa: BLE001
            return {}
        return data if isinstance(data, dict) else {}

    def listen(self, bvid: str, budget_seconds: float | None = None) -> dict[str, Any]:
        """真听一遍：下载音频 → 认字 → 缓存。"""
        bvid = str(bvid or "").strip()
        if not bvid:
            return {"ok": False, "error": "没有 bvid"}
        hit = self.cached(bvid)
        if str(hit.get("text") or "").strip():
            hit["cached"] = True
            return hit
        ok, reason = self.available()
        if not ok:
            return {"ok": False, "error": reason}
        audio = self.audio_file(bvid)
        if audio is None:
            return {"ok": False, "error": "音频没下下来"}
        budget = float(self.budget_seconds if budget_seconds is None else budget_seconds)
        wav = audio.with_suffix(".16k.wav")
        try:
            if not self._to_wav(audio, wav, self.max_minutes * 60.0):
                return {"ok": False, "error": "音频转码失败"}
            got = self._recognize(wav, max(budget, 5.0))
        finally:
            try:
                wav.unlink()
            except OSError as exc:
                _se.handle("bili_audio.py::BiliAudio.listen::1", exc, level="log")
        text = str(got.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "这段声音里没听出字（可能是纯音乐）"}
        rec = {
            "ok": True,
            "bvid": bvid,
            "text": text,
            "heard_seconds": got.get("heard_seconds"),
            "heard": _seconds_to_text(got.get("heard_seconds") or 0),
            "stopped": got.get("stopped") or "",
            "elapsed": got.get("elapsed"),
            "at": datetime.now().isoformat(timespec="seconds"),
        }
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self.cache_file(bvid).write_text(
                json.dumps(rec, ensure_ascii=False, indent=2), "utf-8"
            )
        except OSError as exc:
            log.debug("写音频缓存失败：%s", exc)
        return rec

    def block(self, bvid: str, cap: int = 700) -> str:
        """拼进提示词的一段「你亲耳听到的」。缓存也算。"""
        rec = self.cached(bvid)
        text = str(rec.get("text") or "").strip()
        if not text:
            return ""
        if len(text) > cap:
            text = text[:cap] + "…"
        heard = str(rec.get("heard") or "").strip()
        head = "声音（你自己听的" + (f"，听到约 {heard}" if heard else "") + "）："
        return head + "\n" + text


def listen_bvid(bvid: str, cache_dir: str | Path, **kwargs: Any) -> dict[str, Any]:
    """一次性调用的小入口（给控制台/脚本用）。"""
    return BiliAudio(cache_dir, **kwargs).listen(bvid)