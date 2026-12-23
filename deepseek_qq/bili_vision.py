# -*- coding: utf-8 -*-
"""B 站视频的「真的看到画面」：拿视频流 → ffmpeg 抽帧 → 拼成一张图 → 视觉模型描述。

字幕只能说明「说了什么」，弹幕只能说明「别人在起哄」。阿明要的「她看不了视频内容」
指的是**画面**：谁在做什么、屏幕上写着什么、画面里在发生什么。这里补上画面这条腿。

实现要点（都是踩出来的）：
- 这台机器**没有系统 ffmpeg**，用 `imageio_ffmpeg` 自带的那份 exe；
- 视频流走 `x/player/playurl`（DASH），必须带她 B 站账号的 cookie + `Referer`，
  否则 CDN 直接 403（`Server returned 403 Forbidden`）；
- 抽帧按时间均匀取样，用 PIL 拼成一张九宫格 —— **一次视觉调用**就把整条片子扫一遍，
  比逐帧描述便宜一个量级；
- 结果缓存到 `data/bili_frames/<bvid>.jpg` + `<bvid>.json`，同一条视频不重复花钱。
"""

from __future__ import annotations

import json
import logging
import math
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from . import vision
from . import bili_dash

log = logging.getLogger(__name__)

# 2026-11-06：UA / Referer / cookie / 取流这一套原来和 bili_audio.py 逐字节重复，
# 现在只在 bili_dash.py 里留一份，这里只是给老引用留别名。
UA = bili_dash.UA
API_VIEW = bili_dash.API_VIEW
API_PLAYURL = bili_dash.API_PLAYURL
REFERER = bili_dash.REFERER

DEFAULT_PROMPT = (
    "这是一条 B 站视频按时间顺序截下来的 {n} 张画面（从左上到右下，先上后下）。"
    "你现在就是在看这条视频。请用 4~6 句话说清画面里到底在发生什么："
    "谁/什么在动、在什么场景、屏幕上有哪些字、在做什么操作、有什么变化。"
    "按时间顺序说，别评价，别猜你看不见的东西。"
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


def sample_times(minutes: float, count: int) -> list[float]:
    """在 [5%, 95%] 里均匀取 count 个时间点（秒）。"""
    total = max(float(minutes or 0), 0.0) * 60.0
    if total <= 0:
        total = 480.0
    count = max(int(count or 1), 1)
    if count == 1:
        return [round(total * 0.5, 2)]
    low, high = total * 0.05, total * 0.95
    step = (high - low) / (count - 1)
    return [round(low + step * i, 2) for i in range(count)]


def tile(paths: list[Path], cols: int, out_path: Path, tile_width: int = 400) -> Path:
    """把若干张 jpg 拼成一张网格图（不够的格子留白）。"""
    from PIL import Image

    paths = [Path(p) for p in paths if Path(p).exists()]
    if not paths:
        raise ValueError("没有可拼的帧")
    cols = max(int(cols or 3), 1)
    rows = int(math.ceil(len(paths) / cols))
    images = [Image.open(p).convert("RGB") for p in paths]
    tw = int(tile_width)
    th = max(1, int(round(tw * images[0].height / max(images[0].width, 1))))
    sheet = Image.new("RGB", (tw * cols, th * rows), (12, 12, 12))
    for index, image in enumerate(images):
        image = image.resize((tw, th), Image.LANCZOS)
        x = (index % cols) * tw
        y = (index // cols) * th
        sheet.paste(image, (x, y))
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, "JPEG", quality=88, optimize=True)
    for image in images:
        try:
            image.close()
        except Exception as exc:  # noqa: BLE001
            _se.handle("bili_vision.py::tile::1", exc, level="silent")
    return out_path


class BiliVision(bili_dash.BiliDash):
    """把一条 B 站视频变成「一张图 + 一段画面描述」。"""

    def __init__(
        self,
        cache_dir: str | Path,
        credential: str | Path | None = None,
        ffmpeg: str | None = None,
        frames: int = 9,
        cols: int = 3,
        max_side: int = 1280,
        tile_width: int = 400,
        timeout: float = 180.0,
    ) -> None:
        super().__init__(credential=credential, ffmpeg=ffmpeg, timeout=timeout)
        self.cache_dir = Path(cache_dir)
        self.frames = max(int(frames or 9), 1)
        self.cols = max(int(cols or 3), 1)
        self.max_side = int(max_side or 1280)
        self.tile_width = int(tile_width or 400)

    # ------------------------------------------------------------ 基础环境
    def available(self) -> tuple[bool, str]:
        if not self.credential.exists():
            return False, "没有 B 站登录凭据"
        if not self.ffmpeg():
            return False, "没有 ffmpeg"
        return True, ""

    # ------------------------------------------------------------ 拿流
    def meta(self, bvid: str) -> dict[str, Any]:
        """取这条视频的时长和 DASH 视频流地址。"""
        return self.meta_stream(bvid, "video")

# ------------------------------------------------------------ 抽帧
    def sheet(self, bvid: str, count: int | None = None, cols: int | None = None) -> dict[str, Any]:
        """抽 N 帧拼成一张九宫格，返回图的位置。"""
        ok, reason = self.available()
        if not ok:
            return {"ok": False, "error": reason}
        meta = self.meta(bvid)
        if not meta.get("ok"):
            return meta
        count = max(int(count or self.frames), 3)
        cols = max(int(cols or self.cols), 1)
        times = sample_times(float(meta.get("minutes") or 0), count)
        header = f"Referer: {REFERER}\r\nUser-Agent: {UA}\r\n"
        # 2026-11-10 修：不能用 tempfile.mkdtemp() —— 这个 exe 写不进
        # 临时目录（8.3 短名路径直接 I/O error），
        # 于是每一帧都"抽不到"，她会说自己看不了画面。工作目录放项目内。
        work_root = self.cache_dir.parent / "tmp" / "bili_frames"
        work_root.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix="biliframes-", dir=str(work_root)))
        shots: list[Path] = []
        try:
            for index, second in enumerate(times, 1):
                out = work / f"{index:02d}.jpg"
                cmd = [
                    self.ffmpeg(), "-y", "-loglevel", "error",
                    "-headers", header,
                    "-ss", f"{second:.2f}", "-i", str(meta["url"]),
                    "-frames:v", "1",
                    "-vf", f"scale={self.tile_width}:-2",
                    str(out),
                ]
                try:
                    subprocess.run(cmd, capture_output=True, timeout=self.timeout)
                except Exception as exc:  # noqa: BLE001
                    log.debug("抽帧失败（%s @ %.1fs）：%s", bvid, second, exc)
                if out.exists() and out.stat().st_size > 0:
                    shots.append(out)
            if len(shots) < max(3, count // 2):
                return {"ok": False, "error": "画面基本抽不到（可能要大会员/版权限制）"}
            sheet_path = self.cache_dir / f"{bvid}.jpg"
            tile(shots, cols, sheet_path, self.tile_width)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"拼图失败：{exc}"}
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return {
            "ok": True,
            "bvid": bvid,
            "path": str(sheet_path),
            "times": times[:len(shots)],
            "count": len(shots),
            "minutes": float(meta.get("minutes") or 0),
            "title": meta.get("title") or "",
        }

    # ------------------------------------------------------------ 看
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

    def watch(self, bvid: str, llm, prompt: str | None = None, count: int | None = None,
              force: bool = False) -> dict[str, Any]:
        """真的看一眼：抽帧 → 视觉模型说画面。结果落盘，同一条不重复花钱。"""
        bvid = str(bvid or "").strip()
        if not bvid:
            return {"ok": False, "error": "没有 bvid"}
        if not force:
            cached = self.cached(bvid)
            summary = str(cached.get("summary") or "").strip()
            if summary:
                return {
                    "ok": True, "cached": True, "bvid": bvid,
                    "summary": summary,
                    "path": cached.get("sheet") or "",
                    "times": cached.get("times") or [],
                    "count": int(cached.get("count") or 0),
                    "minutes": float(cached.get("minutes") or 0),
                    "title": cached.get("title") or "",
                }
        sheet = self.sheet(bvid, count=count)
        if not sheet.get("ok"):
            return sheet
        text = DEFAULT_PROMPT.format(n=sheet["count"]) if not prompt else str(prompt)
        try:
            summary = vision.describe(sheet["path"], llm, text, max_side=self.max_side).strip()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"视觉模型没看成：{exc}"}
        if not summary:
            return {"ok": False, "error": "视觉模型返回空"}
        record = {
            "bvid": bvid,
            "title": sheet.get("title") or "",
            "summary": summary,
            "sheet": sheet["path"],
            "times": sheet["times"],
            "count": sheet["count"],
            "minutes": sheet["minutes"],
            "saved_at": datetime.now().isoformat(timespec="seconds"),
        }
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self.cache_file(bvid).write_text(json.dumps(record, ensure_ascii=False, indent=2), "utf-8")
        except Exception as exc:  # noqa: BLE001
            log.debug("存画面缓存失败（%s）：%s", bvid, exc)
        log.info("真的看了画面（%s）：%s 帧，%s 字", bvid, sheet["count"], len(summary))
        return {"ok": True, "cached": False, **record}
