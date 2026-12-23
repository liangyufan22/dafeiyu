"""静态文件与用量统计的共用件（2026-11-15 第 6 批，从 server.py 搬出）。"""
from __future__ import annotations

import gzip
import json
import logging
import mimetypes
from datetime import datetime, timedelta
from pathlib import Path
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

# 静态文件缓存：mtime -> bytes（从 server.py 搬过来的，见 2026-11-15 首页 500 事故）
_STATIC_CACHE: dict[str, tuple[float, bytes]] = {}

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
DOCS_DIR = WEB_DIR.parent / "docs"

WEB_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
}


def _maybe_gzip(body: bytes, accept_encoding: str, min_size: int = 1024) -> tuple[bytes, bool]:
    """响应压缩：客户端接受 gzip 且正文够大就压。控制台页面/大 JSON 能小到 1/6。

    只压文本类（HTML/JSON/markdown），图片走 `_bytes` 不经过这里。
    """
    if len(body) < min_size:
        return body, False
    if not accept_encoding or "gzip" not in accept_encoding.lower():
        return body, False
    try:
        return gzip.compress(body, compresslevel=5), True
    except Exception:  # noqa: BLE001
        return body, False


def _read_static(path: Path) -> bytes:
    """读一个静态文件，带 mtime 缓存（文件改了下次自动重读）。"""
    try:
        mtime = path.stat().st_mtime
        hit = _STATIC_CACHE.get(str(path))
        if hit and hit[0] == mtime:
            return hit[1]
        body = path.read_bytes()
        _STATIC_CACHE[str(path)] = (mtime, body)
        return body
    except OSError:
        return b""


def deepseek_qq_video_panel(cfg) -> dict:
    """群友发视频时她怎么"看"：六帧拼图 + 视觉模型一句话。"""
    try:
        from . import video_watch

        return {"ok": True, **video_watch.panel(cfg.get("bot.videos", {}) or {})}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _usage_stats(data_dir, days: int = 7, window_minutes: int = 10) -> dict:
    """按天、按用途统计 usage.jsonl：token 总账、缓存命中、最近窗口。"""
    from datetime import datetime, timedelta

    empty = {
        "by_day": [], "by_purpose": [], "today_total": 0, "cache_hit": 0,
        "prompt": 0, "window_tokens": 0, "window_calls": 0, "window_cache": 0,
        "cache_by_purpose": [], "cold_purposes": [],
    }
    if not data_dir:
        return empty

    now = datetime.now()
    cutoff = (now - timedelta(days=max(1, days) - 1)).date()
    today = now.date().isoformat()
    win_from = now - timedelta(minutes=max(1, window_minutes))
    # 这一小时：用来抓"谁在白发请求却没吃到缓存"（P3，2026-11-12）
    hour_from = now.replace(minute=0, second=0, microsecond=0)
    by_day: dict[str, dict] = {}
    by_purpose: dict[str, dict] = {}
    window_tokens = window_calls = window_cache = 0
    cache_hit = prompt = 0
    try:
        path = Path(data_dir) / "usage.jsonl"
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                at = str(row.get("at") or "")
                day = at[:10]
                try:
                    if datetime.fromisoformat(at).date() < cutoff:
                        continue
                except ValueError:
                    continue
                total = int(row.get("total") or 0)
                prompt_tokens = int(row.get("prompt") or 0)
                hit = int(row.get("cache_hit") or 0)
                slot = by_day.setdefault(day, {
                    "day": day, "tokens": 0, "prompt": 0, "completion": 0,
                    "calls": 0, "cache_hit": 0,
                })
                slot["tokens"] += total
                slot["prompt"] += prompt_tokens
                slot["completion"] += int(row.get("completion") or 0)
                slot["calls"] += 1
                slot["cache_hit"] += hit
                purpose = str(row.get("purpose") or "其他")
                miss = int(row.get("cache_miss") or 0)
                item = by_purpose.setdefault(purpose, {
                    "purpose": purpose, "tokens": 0, "calls": 0,
                    "prompt": 0, "cache_hit": 0, "cache_miss": 0,
                    "hour_calls": 0, "hour_cache_hit": 0,
                })
                item["tokens"] += total
                item["calls"] += 1
                item["prompt"] += prompt_tokens
                item["cache_hit"] += hit
                item["cache_miss"] += miss
                try:
                    if datetime.fromisoformat(at) >= hour_from:
                        item["hour_calls"] += 1
                        item["hour_cache_hit"] += hit
                except ValueError as exc:
                    _se.handle("web_io.py::_usage_stats::1", exc, level="log")
                if day == today:
                    cache_hit += hit
                    prompt += prompt_tokens
                try:
                    if datetime.fromisoformat(at) >= win_from:
                        window_tokens += total
                        window_calls += 1
                        window_cache += hit
                except ValueError:
                    continue
    except OSError as exc:
        _se.handle("web_io.py::_usage_stats::2", exc, level="log")
    days_list = [by_day[d] for d in sorted(by_day)]
    for item in by_purpose.values():
        seen = item["cache_hit"] + item["cache_miss"]
        item["cache_rate"] = round(item["cache_hit"] / seen * 100, 1) if seen else 0.0
        item["hour_cache_rate"] = (
            round(item["hour_cache_hit"] / item["prompt"] * 100, 1) if item["prompt"] else 0.0
        )
    # 这一小时调过模型、却一次都没命中缓存（而且次数不算偶发）的用途
    cold = [
        {
            "purpose": item["purpose"],
            "calls": item["hour_calls"],
            "prompt": item["prompt"],
            "cache_hit": item["cache_hit"],
        }
        for item in by_purpose.values()
        if item["hour_calls"] >= 2 and item["hour_cache_hit"] == 0
    ]
    cold.sort(key=lambda r: -r["calls"])
    return {
        "by_day": days_list,
        "by_purpose": sorted(by_purpose.values(), key=lambda r: -r["tokens"])[:12],
        "cache_by_purpose": sorted(
            by_purpose.values(), key=lambda r: -r["prompt"]
        )[:12],
        "cold_purposes": cold[:6],
        "today_total": by_day.get(today, {}).get("tokens", 0),
        "cache_hit": cache_hit,
        "prompt": prompt,
        "window_tokens": window_tokens,
        "window_calls": window_calls,
        "window_cache": window_cache,
    }

def build_stamp() -> dict:
    """前端静态文件的指纹：web/ 下 html/js/css 的 mtime+size。

    改了控制台不用重启（静态文件 no-store），但浏览器里那个页面还是旧的旧脚本；
    前端拿这个指纹比一下就只知道"该刷新了"。
    """
    import hashlib

    h = hashlib.sha1()
    files = sorted(
        [p for p in WEB_DIR.rglob("*") if p.suffix in {".html", ".js", ".css", ".json"} and p.is_file()]
    )
    for p in files:
        try:
            st = p.stat()
        except OSError:
            continue
        h.update(f"{p.name}:{int(st.st_mtime)}:{st.st_size};".encode())
    return {"ok": True, "build": h.hexdigest()[:16], "files": len(files)}
