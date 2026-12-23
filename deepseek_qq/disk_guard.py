# -*- coding: utf-8 -*-
"""磁盘急救：写不进去的时候先自己腾地方，别把状态丢了。

2026-11-10 20:58 起 C 盘满过一次：`state.json` 连写 15 次失败，`language/mood/machine/
psychology/cognition/behavior` 六个调度任务连锁报错，日志里只有 traceback，控制台全绿，
阿明什么都不知道。2026-11-12 21:05 又来了一次（`memory.py:68 _atomic_write`）。

这里的规矩：
- **只删能再生成的**：`data/tmp`、`data/traces`、B 站音视频缓存、周报图、`self_dev` 旧备份。
- **记忆/人格/配置一个字节都不碰**（`data/memory*`、`state.json`、`persona.json`、`config.json` 全在保护名单里）。
- 正在用的文件不删（`tmp` 里 30 分钟内动过的一律跳过）。
"""
from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

GB = 1024.0 ** 3
MB = 1024.0 * 1024.0

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "min_free_gb": 1.0,      # 低于这个数就自动清
    "keep_days": 3,          # 缓存/日志类保留几天
    "keep_newest_backups": 6,
    "max_remove": 600,       # 一次最多删多少个文件，防手滑
    "note": "写盘失败或剩余空间低于 min_free_gb 时，自动清理 tmp/traces/B站缓存/旧备份；记忆与配置不碰",
}

# 绝不进清理范围的东西（哪怕在 tmp 里也不行）
PROTECTED_NAMES = {
    "state.json", "persona.json", "config.json", "config.example.json",
}
PROTECTED_DIRS = {"memory", "memory_shared", "memory_owners", "self_dev/backups"}


def _cfg(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    out = dict(DEFAULT_CFG)
    for key, value in (cfg or {}).items():
        if key in out and key != "note":
            out[key] = value
    return out


def free_bytes(path: str | Path | None = None) -> int:
    """剩余空间（字节）。取不到就返回一个很大的数，别因为查不到就乱清文件。"""
    target = Path(path) if path else Path.cwd()
    try:
        return int(shutil.disk_usage(str(target)).free)
    except OSError:
        return 1 << 62


def _is_protected(path: Path) -> bool:
    if path.name in PROTECTED_NAMES:
        return True
    parts = {"/".join(path.parts[max(0, i - 1): i + 1]) for i in range(len(path.parts))}
    return any(any(p.endswith(d) for p in parts) for d in PROTECTED_DIRS)


def _remove_file(path: Path) -> int:
    try:
        size = path.stat().st_size
    except OSError:
        return 0
    try:
        path.unlink()
        return size
    except OSError:
        return 0


def _sweep_dir(
    folder: Path, *, older_than: float, max_remove: int, stop_after: int = 0
) -> tuple[int, int]:
    """删掉 folder 里 mtime 早于 older_than 秒的文件，返回 (字节数, 个数)。

    `stop_after > 0` 表示"凑够这么多字节就停"，别一个目录删干净。
    """
    freed = removed = 0
    if not folder.is_dir():
        return 0, 0
    cutoff = time.time() - older_than
    try:
        entries = sorted(folder.rglob("*"), key=lambda p: p.stat().st_mtime if p.exists() else 0)
    except OSError:
        return 0, 0
    for path in entries:
        if removed >= max_remove:
            break
        if stop_after and freed >= stop_after:
            break
        if not path.is_file() or _is_protected(path):
            continue
        try:
            if path.stat().st_mtime > cutoff:
                continue
        except OSError:
            continue
        size = _remove_file(path)
        if size:
            freed += size
            removed += 1
    return freed, removed


def _sweep_backups(folder: Path, *, keep_newest: int) -> tuple[int, int]:
    """self_dev 的备份只留最近 keep_newest 个（含目录里的文件）。"""
    freed = removed = 0
    if not folder.is_dir():
        return 0, 0
    try:
        stamps = sorted(
            (p for p in folder.iterdir()), key=lambda p: p.stat().st_mtime, reverse=True
        )
    except OSError:
        return 0, 0
    for entry in stamps[keep_newest:]:
        if entry.name in PROTECTED_NAMES:
            continue
        try:
            if entry.is_dir():
                size = sum(f.stat().st_size for f in entry.rglob("*") if f.is_file())
                shutil.rmtree(entry, ignore_errors=True)
                freed += size
            else:
                freed += _remove_file(entry)
            removed += 1
        except OSError:
            continue
    return freed, removed


def clean(
    data_dir: str | Path,
    *,
    need_bytes: int = 0,
    keep_days: float = 3,
    max_remove: int = 600,
    keep_newest_backups: int = 6,
    now: float | None = None,
) -> dict[str, Any]:
    """按"最没用 → 最有用"的顺序腾地方，凑够 need_bytes 就停。"""
    root = Path(data_dir)
    now = time.time() if now is None else now
    keep_seconds = max(1.0, float(keep_days) * 86400)
    plan = [
        # (目录, 多久以前的可以删)
        (root / "tmp", 1800.0),          # tmp 里半小时内动过的可能正在用
        (root / "traces", keep_seconds),
        (root / "bili_audio", keep_seconds),
        (root / "bili_frames", keep_seconds),
        (root / "report_cards", keep_seconds),
    ]
    freed = removed = 0
    touched: list[str] = []
    for folder, age in plan:
        if need_bytes and freed >= need_bytes:
            break
        got, count = _sweep_dir(
            folder,
            older_than=age,
            max_remove=max_remove - removed,
            stop_after=max(0, need_bytes - freed) if need_bytes else 0,
        )
        if got:
            freed += got
            removed += count
            touched.append(f"{folder.name}({count})")
    if not need_bytes or freed < need_bytes:
        got, count = _sweep_backups(
            root / "self_dev" / "backups", keep_newest=keep_newest_backups
        )
        if got:
            freed += got
            removed += count
            touched.append(f"self_dev/backups({count})")
    if freed:
        log.warning(
            "腾出 %.1f MB（清了 %s 个文件：%s）", freed / MB, removed, "、".join(touched)
        )
    return {
        "freed": freed,
        "removed": removed,
        "touched": touched,
        "free": free_bytes(root),
    }


def sweep_if_low(
    data_dir: str | Path, cfg: dict[str, Any] | None = None
) -> dict[str, Any]:
    """剩余空间低于阈值才清；够用就什么都不做。"""
    conf = _cfg(cfg)
    if not conf.get("enabled", True):
        return {"freed": 0, "removed": 0, "skipped": "已关闭"}
    free = free_bytes(data_dir)
    floor = int(float(conf["min_free_gb"]) * GB)
    if free >= floor:
        return {"freed": 0, "removed": 0, "free": free, "skipped": "空间够用"}
    out = clean(
        data_dir,
        need_bytes=floor - free,
        keep_days=float(conf["keep_days"]),
        max_remove=int(conf["max_remove"]),
        keep_newest_backups=int(conf["keep_newest_backups"]),
    )
    out["skipped"] = ""
    return out


def status(data_dir: str | Path, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    conf = _cfg(cfg)
    free = free_bytes(data_dir)
    return {
        "free_gb": round(free / GB, 2),
        "min_free_gb": float(conf["min_free_gb"]),
        "low": free < int(float(conf["min_free_gb"]) * GB),
        "keep_days": float(conf["keep_days"]),
    }
