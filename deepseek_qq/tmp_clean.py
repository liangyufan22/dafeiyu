"""清掉 data/tmp 里攒下来的临时文件（收到的语音/图片/文件下载、测试残留）。

为什么要有它：`data/tmp` 从来没人扫，收到的每段语音、每张图、每个附件下载都在那儿落地，
再加我自己跑测试留下的图，一天能长十几兆。C 盘本来就紧，慢慢就把盘吃没了。

规则（都很保守）：
- 只看 `data/tmp` 里面，别的地方一个都不碰；
- 只删**够老**的（默认 2 天前），正在用的临时文件动不到；
- 顺手扫子目录（`voice_test`、`draw_test` 这类测试残留）；
- 一次最多删 `max_files` 个，删完把总量/删掉多少报回去。
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

DEFAULTS = {
    "enabled": True,
    "days": 2,
    "max_files": 400,
    "keep_dirs": ["voice_test"],   # 语音发送测试要用的固定目录，留着
}


def _conf(cfg: Any) -> dict[str, Any]:
    raw: Any = cfg
    if callable(cfg):
        try:
            raw = cfg()
        except Exception:  # noqa: BLE001
            raw = {}
    elif isinstance(cfg, str):
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    conf = dict(DEFAULTS)
    conf.update({k: v for k, v in raw.items() if k in DEFAULTS})
    # 配置里的人手写错了也不许把清理整挂：数不对就用默认值
    for key, floor in (("days", 0.0), ("max_files", 1)):
        try:
            value = float(conf[key])
        except (TypeError, ValueError):
            conf[key] = DEFAULTS[key]
            continue
        if value < floor:
            conf[key] = DEFAULTS[key]
        else:
            conf[key] = int(value) if key == "max_files" else value
    if not isinstance(conf.get("keep_dirs"), (list, tuple)):
        conf["keep_dirs"] = list(DEFAULTS["keep_dirs"])
    conf["enabled"] = bool(conf.get("enabled", True))
    return conf


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def stats(tmp_dir: str | Path) -> dict[str, Any]:
    """看看现在攒了多少（面板和测试用）。"""
    root = Path(tmp_dir)
    files = 0
    total = 0
    if not root.exists():
        return {"exists": False, "files": 0, "bytes": 0, "mb": 0.0}
    for path in root.rglob("*"):
        if path.is_file():
            files += 1
            total += _size(path)
    return {"exists": True, "files": files, "bytes": total, "mb": round(total / 1048576, 2)}


def clean(
    tmp_dir: str | Path,
    *,
    now: float | None = None,
    cfg: Any = None,
) -> dict[str, Any]:
    """删掉够老的临时文件，返回 `{ok, removed, freed, bytes, mb, kept, skipped}`。"""
    conf = _conf(cfg)
    root = Path(tmp_dir)
    before = stats(root)
    if not conf["enabled"]:
        return {"ok": True, "skipped": "临时文件清理是关着的", **before}
    if not root.exists():
        return {"ok": True, "removed": 0, "freed": 0, **before}

    cutoff = (now if now is not None else time.time()) - float(conf["days"]) * 86400
    keep = {str(name) for name in (conf.get("keep_dirs") or [])}
    removed = 0
    freed = 0
    kept = 0
    try:
        for path in sorted(root.rglob("*"), key=lambda p: _size(p), reverse=True):
            if removed >= int(conf["max_files"]):
                break
            if path.is_dir():
                # 空目录顺手收掉；重点保护 keep_dirs
                if path.name in keep:
                    continue
                try:
                    # 空目录直接收掉：刚删完文件的目录 mtime 是"现在"，不能拿它判断老不老，
                    # 而且空目录本来就不占地方，只是看着乱。
                    if not any(path.iterdir()):
                        path.rmdir()
                except OSError as exc:
                    _se.handle("tmp_clean.py::clean::1", exc, level="log")
                continue
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            if mtime >= cutoff:
                kept += 1
                continue
            if any(part in keep for part in path.relative_to(root).parts[:-1]):
                kept += 1
                continue
            size = _size(path)
            try:
                path.unlink()
            except OSError as exc:
                log.debug("临时文件删不掉：%s（%s）", path, exc)
                kept += 1
                continue
            removed += 1
            freed += size
    except OSError as exc:  # noqa: BLE001
        return {"ok": False, "error": f"扫临时目录时出错：{exc}", **before}

    after = stats(root)
    if removed:
        log.info("清临时文件：删了 %d 个，腾出 %.1f MB", removed, freed / 1048576)
    return {
        "ok": True,
        "removed": removed,
        "freed": freed,
        "kept": kept,
        **after,
    }