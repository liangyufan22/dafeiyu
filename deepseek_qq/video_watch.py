"""群友发来的视频：抽几帧看一眼，接进事件文本。

以前是纯占位 —— 消息里只出现「[视频]」两个字，她就当没看见。
现在跟图片、文件走同一个路子：拿到本地视频 → 等间隔抽 N 帧 → 拼一张九宫格
→ 视觉模型说一句 → 塞进她自己那句话里。

⚠️ 本机魂：**ffmpeg 写不进系统 Temp**（8.3 短名路径直接 I/O error，
2026-11-10 在 B 站抽帧上踩过），所以工作目录一律放项目内 `data/tmp/`。
"""
from __future__ import annotations

import json
import logging
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULT_CFG = {
    "enabled": True,
    "frames": 6,
    "cols": 3,
    "max_mb": 60,
    "timeout": 60,
    "max_side": 900,
    # F1/F2（2026-11-15）：听声音。转写走本地 Vosk（跟 B 站那条链路同一套模型），
    # 听不清就不许瞎编 —— 只报画面。
    "audio": True,
    "audio_seconds": 90,
    "audio_min_chars": 8,
    "audio_junk_ratio": 0.35,
}

ROOT = Path(__file__).resolve().parent.parent

# 垃圾转写里最常见的口水字；占比过高就说明"没听清"（唱歌/嘈杂场景实测 118 秒只出"的的的的"）
JUNK_CHARS = "的了啊嗯哦呃呀吧呢嘛哈"

PROMPT = (
    "这是一个短视频里按时间顺序截下来的 {n} 张画面（从左上到右下，先上后下）。"
    "你现在就是在看这个视频。请用 3~5 句话说清画面里在发生什么："
    "谁/什么在动、在什么场景、屏幕上有没有字、有什么变化。"
    "按时间顺序说，别评价，别猜你看不见的东西。"
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


def settings(cfg: Any = None) -> dict:
    """合并默认值与配置。"""
    conf = dict(DEFAULT_CFG)
    raw = {}
    if isinstance(cfg, dict):
        raw = cfg
    elif cfg is not None and hasattr(cfg, "get"):
        try:
            raw = cfg.get("bot.videos", {}) or {}
        except Exception:  # noqa: BLE001
            raw = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key in conf and value is not None:
                conf[key] = value
    return conf


def ffmpeg_exe() -> str:
    """优先项目内那份（跟 bili_vision 一致），其次 imageio-ffmpeg。"""
    local = Path(__file__).resolve().parent.parent / "tools" / "ffmpeg" / "ffmpeg.exe"
    if local.exists():
        return str(local)
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return "ffmpeg"


def duration_seconds(path: Path) -> float:
    """用 ffmpeg -i 的 stderr 抠时长；抠不到返回 0（后面按默认值采样）。"""
    try:
        got = subprocess.run(
            [ffmpeg_exe(), "-hide_banner", "-i", str(path)],
            capture_output=True, timeout=30, text=True, errors="ignore",
        )
    except Exception:  # noqa: BLE001
        return 0.0
    text = (got.stderr or "") + (got.stdout or "")
    marker = "Duration:"
    if marker not in text:
        return 0.0
    piece = text.split(marker, 1)[1][:20].strip().split(",")[0].strip()
    parts = piece.split(":")
    try:
        h, m, s = (float(x) for x in parts)
    except (TypeError, ValueError):
        return 0.0
    return max(h * 3600 + m * 60 + s, 0.0)


def sample_times(seconds: float, count: int) -> list[float]:
    """在 [8%, 92%] 均匀取样 —— 开头结尾常有片头片尾，避开一点。"""
    total = max(float(seconds or 0), 0.0) or 20.0
    count = max(int(count or 1), 1)
    if count == 1:
        return [round(total * 0.5, 2)]
    low, high = total * 0.08, total * 0.92
    step = (high - low) / (count - 1)
    return [round(low + step * i, 2) for i in range(count)]


def tile(paths: list[Path], cols: int, out_path: Path, width: int = 320) -> Path:
    """拼成网格图；不够的格子留黑。"""
    from PIL import Image

    paths = [Path(p) for p in paths if Path(p).exists()]
    if not paths:
        raise ValueError("没有可拼的帧")
    cols = max(int(cols or 3), 1)
    rows = int(math.ceil(len(paths) / cols))
    images = [Image.open(p).convert("RGB") for p in paths]
    tw = int(width)
    th = max(1, int(round(tw * images[0].height / max(images[0].width, 1))))
    sheet = Image.new("RGB", (tw * cols, th * rows), (10, 10, 10))
    for index, image in enumerate(images):
        image = image.resize((tw, th), Image.LANCZOS)
        sheet.paste(image, ((index % cols) * tw, (index // cols) * th))
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, "JPEG", quality=86, optimize=True)
    for image in images:
        try:
            image.close()
        except Exception as exc:  # noqa: BLE001
            _se.handle("video_watch.py::tile::1", exc, level="silent")
    return out_path


def frames_from_video(video: Path, work_dir: Path, cfg: Any = None) -> dict:
    """抽帧拼图；返回 {ok, path, count, seconds, times}。"""
    conf = settings(cfg)
    video = Path(video)
    if not video.exists():
        return {"ok": False, "error": "视频文件不在"}
    size_mb = video.stat().st_size / (1024 * 1024)
    if size_mb > float(conf["max_mb"]):
        return {"ok": False, "error": f"视频有 {size_mb:.0f}MB，太大了"}
    count = max(int(conf["frames"]), 1)
    seconds = duration_seconds(video)
    times = sample_times(seconds, count)
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    shots: list[Path] = []
    for index, second in enumerate(times, 1):
        out = work / f"v{index:02d}.jpg"
        cmd = [
            ffmpeg_exe(), "-y", "-loglevel", "error",
            "-ss", f"{second:.2f}", "-i", str(video),
            "-frames:v", "1", "-vf", "scale=320:-2", str(out),
        ]
        try:
            subprocess.run(cmd, capture_output=True, timeout=float(conf["timeout"]))
        except Exception as exc:  # noqa: BLE001
            log.debug("视频抽帧失败 @ %.1fs：%s", second, exc)
        if out.exists() and out.stat().st_size > 0:
            shots.append(out)
    if not shots:
        return {"ok": False, "error": "一帧都没抽出来（可能不是视频，或编码不支持）"}
    sheet_path = work / "sheet.jpg"
    tile(shots, conf["cols"], sheet_path, width=320)
    return {
        "ok": True,
        "path": str(sheet_path),
        "count": len(shots),
        "seconds": round(seconds, 1),
        "times": times[: len(shots)],
    }


def transcribe_audio(video: Path, work_dir: Path, cfg: Any = None) -> dict:
    """抽音轨 → 16k 单声道 wav → 本地 Vosk 转写。听不清就如实说听不清。"""
    conf = settings(cfg)
    if not conf.get("audio"):
        return {"ok": False, "skipped": "听声音关着"}
    ffmpeg = ffmpeg_exe()
    if not ffmpeg:
        return {"ok": False, "error": "没有 ffmpeg"}
    work = Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    wav = work / "audio16k.wav"
    seconds = float(conf.get("audio_seconds") or 90)
    cmd = [
        ffmpeg, "-y", "-loglevel", "error", "-i", str(video),
        "-t", f"{seconds:.1f}", "-vn", "-ar", "16000", "-ac", "1",
        "-f", "wav", str(wav),
    ]
    try:
        subprocess.run(
            cmd, check=True, timeout=float(conf.get("timeout") or 60),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (subprocess.SubprocessError, OSError) as exc:
        log.info("视频抽音轨失败：%s", exc)
        return {"ok": False, "error": "音轨抽不出来"}
    try:
        from . import asr

        model_dir = ROOT / "data" / "models" / "vosk-cn"
        text = str(asr.transcribe(wav, model_dir) or "").strip()
    except Exception as exc:  # noqa: BLE001
        log.info("视频听音失败：%s", exc)
        return {"ok": False, "error": f"听不了：{exc}"}
    finally:
        try:
            wav.unlink()
        except OSError as exc:  # noqa: BLE001
            log.debug("临时音轨没删掉（不影响结果）：%s", exc)  # silent-ok: video_watch:L219 临时文件"""

    return judge_transcript(text, cfg=conf)


def judge_transcript(text: str, *, cfg: Any = None) -> dict:
    """听清了没有：有效字太少、或口水字占比过高，就判"听不清"。"""
    conf = settings(cfg)
    clean = "".join(ch for ch in str(text or "") if ch.strip())
    chars = len(clean)
    if chars <= 0:
        return {"ok": False, "heard": False, "chars": 0, "why": "这段声音里没听出字"}
    junk = sum(1 for ch in clean if ch in JUNK_CHARS)
    ratio = junk / float(chars)
    min_chars = int(conf.get("audio_min_chars") or 8)
    max_junk = float(conf.get("audio_junk_ratio") or 0.35)
    if chars < min_chars or ratio > max_junk:
        return {
            "ok": False, "heard": False, "chars": chars, "ratio": round(ratio, 2),
            "why": "听不清（像唱歌或者太吵）",
        }
    return {"ok": True, "heard": True, "text": clean[:600], "chars": chars, "ratio": round(ratio, 2)}


def describe_video(video: Path, llm: Any, work_dir: Path, cfg: Any = None) -> dict:
    """抽帧 + 视觉模型说一句。返回 {ok, text, frames, seconds}。"""
    conf = settings(cfg)
    got = frames_from_video(video, work_dir, cfg)
    if not got.get("ok"):
        return got
    from . import vision

    try:
        text = vision.describe(
            got["path"], llm, PROMPT.format(n=got["count"]), max_side=int(conf["max_side"])
        ).strip()
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"视觉模型没看成：{exc}"}
    heard = {}
    work = Path(work_dir)
    try:
        heard = transcribe_audio(video, work, cfg)
    except Exception as exc:  # noqa: BLE001
        heard = {"ok": False, "error": str(exc)[:80]}
    if heard.get("ok") and heard.get("text"):
        text = f"{text}\n他说/里面说的话（我听到的）：{heard['text']}"
    elif heard.get("why"):
        text = f"{text}\n（声音我没听清：{heard['why']}——所以别编对话内容）"
    return {
        "ok": True,
        "text": text,
        "frames": got["count"],
        "seconds": got.get("seconds") or 0,
        "sheet": got["path"],
        "heard": heard,
    }


def cleanup(work_dir: Path) -> None:
    shutil.rmtree(Path(work_dir), ignore_errors=True)


def panel(cfg: Any = None) -> dict:
    conf = settings(cfg)
    return {
        "enabled": bool(conf["enabled"]),
        "frames": int(conf["frames"]),
        "max_mb": float(conf["max_mb"]),
        "ffmpeg": Path(ffmpeg_exe()).name,
        "audio": bool(conf.get("audio")),
        "config": {
            k: conf[k]
            for k in ("frames", "cols", "max_mb", "timeout", "max_side", "audio", "audio_seconds")
        },
    }


def dump(obj: dict) -> str:
    """给 trace 用的紧凑 JSON。"""
    try:
        return json.dumps(obj, ensure_ascii=False)[:400]
    except Exception:  # noqa: BLE001
        return ""
