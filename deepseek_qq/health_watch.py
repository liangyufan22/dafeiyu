"""她坏了得有人知道（2026-11-11 P1）。

日志体检（`docs/plan-speaking-audit-1111.md`）暴露的真问题不是"报错多"，
而是**报错了没人知道**：记忆整理连续 13 小时全失败、`state.json` 写盘失败 15 次，
控制台全绿，阿明一条消息都没收到。

这个模块把"坏了"变成一句她能说出口的话：
余额不足 / key 失效 / 某条后台链路一直失败 / 磁盘快满 / 状态存不上。
同一件事 `repeat_hours`（默认 6 小时）内只提一次，好了补一句，绝不刷屏。
"""

from __future__ import annotations

import logging
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

GB = 1024 ** 3

DEFAULT_CFG = {
    "enabled": True,
    "stale_minutes": 30,
    "stale_fails": 3,
    "disk_min_gb": 2.0,
    "repeat_hours": 6.0,
}

# 各条后台链路坏了怎么说人话（没登记的就报内部名）
AREA_LABEL = {
    "memory_consolidate": "整理记忆",
    "memory_prune": "收拾旧记忆",
    "people": "记群友的事",
    "bili": "学B站",
    "skill": "练本事",
    "diary": "写日记",
    "voice": "练嗓子",
}

KIND_TEXT = {
    "billing": "阿明，鱼这边余额空了，充一点嘛——不然我只能瞪着屏幕，一句话都说不出来。",
    "auth": "阿明，我的 key 好像不认了，被拦在外面进不来，你看一眼。",
    "request": "阿明，我这边有个请求老是写错，怎么看都不对，你抽空看看日志嘛。",
}


def _ts(now: datetime | float | None) -> float:
    if now is None:
        return time.time()
    if isinstance(now, datetime):
        return now.timestamp()
    return float(now)


def safe_panel() -> dict:
    """safe_errors 记的"最近哪些地方在悄悄出错"，巡检时顺手带上。"""
    try:  # silent-ok: health_watch 自己就是兜底，读不到错误账不影响巡检
        from . import safe_errors

        return safe_errors.panel()
    except Exception:  # noqa: BLE001
        return {}


class HealthWatch:
    """把"坏了"记下来、说出来。纯本地判断，不花 token。"""

    def __init__(self, cfg: dict[str, Any] | None, store, *, llm_module=None,
                 data_dir: Path | None = None) -> None:
        merged = dict(DEFAULT_CFG)
        for key, value in (cfg or {}).items():
            if key in DEFAULT_CFG:
                merged[key] = value
        self.cfg = merged
        self.store = store
        self.llm = llm_module
        self.data_dir = Path(data_dir) if data_dir else Path(getattr(store, "dir", "."))

    # ---------------- 记一笔（各模块自己报） ----------------
    def report(self, area: str, ok: bool, note: str = "") -> None:
        """某条后台链路成功/失败了。成功会清掉失败计数。"""
        now = time.time()
        book = self._book()
        row = dict(book["areas"].get(area) or {})
        try:
            if ok:
                changed = bool(int(row.get("fails") or 0))
                row.update({"ok_at": now, "fails": 0, "note": ""})
            else:
                row["fail_at"] = now
                row["fails"] = int(row.get("fails") or 0) + 1
                row["note"] = str(note)[:200]
                changed = row["fails"] in (1, int(self.cfg.get("stale_fails") or 3))
        except Exception as exc:  # noqa: BLE001
            log.debug("健康上报出错：%s", exc)
            return
        book["areas"][area] = row
        if changed:
            try:
                self.store.save_state()
            except Exception:  # noqa: BLE001
                log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: health_watch:L96 副路径，失败不影响本轮结果
        if not ok:
            log.debug("链路 %s 又失败一次（共 %d）：%s", area,
                      int(row.get("fails") or 0), str(note)[:120])

    def _book(self) -> dict[str, Any]:
        state = self.store.state
        book = state.get("health")
        if not isinstance(book, dict):
            book = {}
            state["health"] = book
        if not isinstance(book.get("areas"), dict):
            book["areas"] = {}
        if not isinstance(book.get("notified"), dict):
            book["notified"] = {}
        if not isinstance(book.get("open"), list):
            book["open"] = []
        return book

    # ---------------- 判断 ----------------
    def issues(self, now: datetime | float | None = None) -> list[dict[str, Any]]:
        """现在有哪些事值得跟他说一句。"""
        if not self.cfg.get("enabled", True):
            return []
        now_ts = _ts(now)
        out: list[dict[str, Any]] = []

        # 1) 上游本身坏了（余额/key/参数错 —— 再试也没用的那类）
        health: dict[str, Any] = {}
        if self.llm is not None:
            try:
                health = self.llm.health() or {}
            except Exception as exc:  # noqa: BLE001
                log.debug("读上游健康失败：%s", exc)
        kind = str(health.get("kind") or "")
        if health.get("breaker_open") and kind in KIND_TEXT:
            out.append({
                "key": f"upstream:{kind}",
                "kind": kind,
                "text": KIND_TEXT[kind],
                "detail": str(health.get("kind_label") or kind),
            })

        # 2) 某条后台链路一直失败（这才是"静默退化"的主场）
        stale = float(self.cfg.get("stale_minutes") or 30) * 60.0
        need = int(self.cfg.get("stale_fails") or 3)
        for area, row in (self._book().get("areas") or {}).items():
            fails = int((row or {}).get("fails") or 0)
            if fails < need:
                continue
            last_ok = float((row or {}).get("ok_at") or 0)
            if last_ok and now_ts - last_ok < stale:
                continue
            label = AREA_LABEL.get(area, area)
            out.append({
                "key": f"area:{area}",
                "kind": "stale",
                "text": f"阿明，{label}这件事我连着 {fails} 次没做成……你抽空看一眼嘛。",
                "detail": str((row or {}).get("note") or "")[:120],
            })

        # 3) 磁盘快没了（11-10 那次就是这么丢记忆的）
        free_gb = None
        try:
            free_gb = shutil.disk_usage(str(self.data_dir)).free / GB
        except OSError as exc:
            log.debug("读磁盘余量失败：%s", exc)
        floor_raw = self.cfg.get("disk_min_gb")
        # 0 是“关掉磁盘告警”，不能被 `or 2.0` 吃掉；只有没配时才用默认 2G。
        floor = 2.0 if floor_raw is None else float(floor_raw)
        if free_gb is not None and free_gb < floor:
            out.append({
                "key": "disk",
                "kind": "disk",
                "text": f"阿明，我这边只剩 {free_gb:.1f}G 了，再塞就存不下了……",
                "detail": f"free={free_gb:.2f}G",
            })

        # 4) 状态一直存不上（磁盘满/权限问题时只有这个能说出来）
        save_fails = int(self.store.state.get("save_failures") or 0)
        if save_fails:
            out.append({
                "key": "save",
                "kind": "save",
                "text": f"阿明，我刚才有 {save_fails} 次没把记的东西存进硬盘，你看下是不是满了？",
                "detail": f"save_failures={save_fails}",
            })
        return out

    # ---------------- 说出来 ----------------
    def _sweep_disk(self) -> dict[str, Any]:
        """空间不够就清一遍（只删能再生成的缓存：tmp / traces / B站音视频 / 旧备份）。"""
        try:
            from . import disk_guard

            # 阈值沿用已有的 disk_min_gb（0 表示关掉清理/告警）。
            raw = self.cfg.get("disk_min_gb")
            conf = {"min_free_gb": 1.0 if raw is None else float(raw)}
            out = disk_guard.sweep_if_low(self.data_dir, conf)
        except Exception as exc:  # noqa: BLE001
            log.info("清理磁盘失败：%s", exc)
            return {"freed": 0}
        if out.get("freed"):
            log.warning(
                "空间不够，已清理 %s 个文件腾出 %.1f MB",
                out.get("removed"),
                out["freed"] / 1048576,
            )
        return out

    def run(self, send: Callable[[str], Any], now: datetime | float | None = None) -> list[str]:
        """该提醒的提醒、好了的补一句。`send(text)` 返回 False 表示没发出去。"""
        if not self.cfg.get("enabled", True):
            return []
        now_ts = _ts(now)
        # 空间不够就先清一遍能再生成的缓存，再去看还剩多少 —— 否则"磁盘满"这条
        # 会一直在报，人却没地方腾手。
        self._sweep_disk()
        book = self._book()
        current = self.issues(now)
        keys = {item["key"] for item in current}
        repeat = float(self.cfg.get("repeat_hours") or 6.0) * 3600.0
        sent: list[str] = []

        for issue in current:
            last = float(book["notified"].get(issue["key"]) or 0)
            if last and now_ts - last < repeat:
                continue
            try:
                ok = send(issue["text"])
            except Exception as exc:  # noqa: BLE001
                log.warning("健康提醒没发出去（%s）：%s", issue["key"], exc)
                continue
            if ok is False:
                continue
            book["notified"][issue["key"]] = now_ts
            sent.append(issue["key"])
            log.warning("已通知主人：%s（%s）", issue["key"], issue.get("detail") or "")

        # 好了补一句，并允许下次再坏时重新提醒
        was = set(book.get("open") or [])
        book["open"] = sorted(keys)
        for key in sorted(was - keys):
            book["notified"].pop(key, None)
            area = key.split(":", 1)[-1]
            label = AREA_LABEL.get(area, "")
            text = f"{label}那点毛病好了，我没事了。" if label else "刚才那点毛病好了，我没事了。"
            try:
                ok = send(text)
            except Exception as exc:  # noqa: BLE001
                log.debug("恢复通知没发出去：%s", exc)
                continue
            if ok is not False:
                sent.append(f"recovered:{key}")

        try:
            self.store.save_state()
        except Exception:  # noqa: BLE001
            log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: health_watch:L252 副路径，失败不影响本轮结果
        return sent

    # ---------------- 给控制台 ----------------
    def status(self, now: datetime | float | None = None) -> dict[str, Any]:
        book = self._book()
        return {
            "enabled": bool(self.cfg.get("enabled", True)),
            "config": {k: self.cfg.get(k) for k in DEFAULT_CFG},
            "issues": self.issues(now),
            "areas": {k: dict(v or {}) for k, v in (book.get("areas") or {}).items()},
            "notified": dict(book.get("notified") or {}),
        }


_INSTANCES: dict[int, HealthWatch] = {}


def shared(cfg: dict[str, Any] | None, store, *, llm_module=None) -> HealthWatch:
    """同一个 store 共用一份（各模块各自 new 会把失败计数算散）。"""
    key = id(store)
    inst = _INSTANCES.get(key)
    if inst is None:
        inst = HealthWatch(cfg, store, llm_module=llm_module)
        _INSTANCES[key] = inst
        return inst
    for name, value in (cfg or {}).items():
        if name in DEFAULT_CFG:
            inst.cfg[name] = value
    if llm_module is not None:
        inst.llm = llm_module
    return inst
