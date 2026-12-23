# -*- coding: utf-8 -*-
"""QQ 空间通道：她"看见"空间里的东西，并且能在聊天里自然提起。

读写：v9（2026-12-09）起 `qzone_client.py` 已能发/删纯文字说说；这个通道
本身仍只负责“看”和“记”，不在这里自动发。它做的事：
1. 定期把她自己空间里的新说说、以及几个常来往好友的新说说捞回来；
2. 存进记忆（`kind="episode"`，带 `source="qzone"`），副本留 `data/qzone/seen.json` 防重复；
3. 给聊天一个"你最近在空间看到什么"的提示块（**塞进用户那一句**，塞 system 尾巴她会当没看见）。

零模型调用：这里一个字都不生成，只是"把看见的记下来 + 给个提示"。
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import qzone_client

log = logging.getLogger(__name__)

DEFAULT_CFG = {
    "enabled": False,
    "read_own": True,
    "read_friends": 3,        # 最多看几个好友的空间
    "per_friend": 5,          # 每人最多几条
    "pages": 1,               # 自己空间翻几页
    "max_age_hours": 48,      # 只记 48 小时内的新东西，别把陈年旧事翻出来
    "hint_max": 3,            # 聊天里最多提几条
    "hint_hours": 6,          # 同一条 6 小时内只提一次
    "tick_minutes": 20,
}


def _cfg(cfg: dict | None) -> dict:
    out = dict(DEFAULT_CFG)
    if isinstance(cfg, dict):
        out.update({k: v for k, v in cfg.items() if k in DEFAULT_CFG or k == "note"})
    return out


def _now_ts(now: datetime | None) -> float:
    return (now or datetime.now()).timestamp()


class QzoneBook:
    """记"哪些说说已经看过了"，防重复进门。存 `data/qzone/seen.json`。"""

    def __init__(self, data_dir: Path | str):
        self.path = Path(data_dir) / "qzone" / "seen.json"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data: dict[str, Any] = {"tids": {}, "hinted": {}}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(raw, dict):
            self._data["tids"] = dict(raw.get("tids") or {})
            self._data["hinted"] = dict(raw.get("hinted") or {})

    def save(self) -> None:
        try:
            self.path.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=1), encoding="utf-8"
            )
        except OSError as exc:
            log.warning("存空间已读记录失败：%s", exc)

    def seen(self, tid: str) -> bool:
        return tid in self._data["tids"]

    def mark(self, tid: str, when: float | None = None) -> None:
        self._data["tids"][tid] = int(when or time.time())
        self._trim(1200)

    def _trim(self, keep: int) -> None:
        items = sorted(self._data["tids"].items(), key=lambda kv: kv[1], reverse=True)
        self._data["tids"] = dict(items[:keep])

    def hinted_recently(self, tid: str, hours: float, now: float) -> bool:
        ts = self._data["hinted"].get(tid)
        return bool(ts) and (now - float(ts)) < hours * 3600

    def mark_hinted(self, tid: str, now: float) -> None:
        self._data["hinted"][tid] = int(now)
        self._trim_hinted(now, 48.0)

    def _trim_hinted(self, now: float, hours: float) -> None:
        cut = now - hours * 3600
        self._data["hinted"] = {
            k: v for k, v in self._data["hinted"].items() if float(v) >= cut
        }


class QzoneChannel:
    """空间这条通道。`run()` 是定时任务，`hint()` 给聊天用。"""

    def __init__(
        self,
        cfg_getter: Callable[[], dict] | None = None,
        data_dir: Path | str = "data",
        onebot: Any = None,
        *,
        memory_hub: Any = None,
        people: Any = None,
        client: qzone_client.QzoneClient | None = None,
        uin: str = "",
    ):
        self._cfg_getter = cfg_getter or (lambda: {})
        self.data_dir = Path(data_dir)
        self.onebot = onebot
        self.memory_hub = memory_hub
        self.people = people
        self._client = client
        self.uin = str(uin or "")
        if self._client is None and onebot is not None and self.uin:
            self._client = qzone_client.QzoneClient(
                onebot, data_dir=self.data_dir / "qzone", uin=self.uin
            )
        self._book = QzoneBook(self.data_dir)
        self.last_result: dict[str, Any] = {}

    # ---------- 基础设施 ----------
    @property
    def cfg(self) -> dict:
        try:
            return _cfg(self._cfg_getter())
        except Exception:  # noqa: BLE001
            return dict(DEFAULT_CFG)

    def client(self, uin: str = "") -> qzone_client.QzoneClient:
        conf = self.cfg
        if self._client is None:
            self._client = qzone_client.QzoneClient(
                self.onebot, data_dir=self.data_dir / "qzone", uin=uin or self.uin
            )
        if uin:
            self._client.uin = str(uin)
        return self._client

    # ---------- 好友名单 ----------
    def _friends(self, limit: int) -> list[str]:
        """挑"常来往"的好友。没有 people 数据就返回空（不瞎猜）。"""
        if limit <= 0 or self.people is None:
            return []
        try:
            items = self.people.all() if hasattr(self.people, "all") else []
        except Exception:  # noqa: BLE001
            return []
        scored: list[tuple[int, str]] = []
        for item in items or []:
            if not isinstance(item, dict):
                continue
            qq = str(item.get("qq") or item.get("user_id") or "").strip()
            if not qq.isdigit():
                continue
            score = int(item.get("count") or item.get("messages") or 0)
            last = item.get("last_at") or item.get("updated_at") or 0
            try:
                recent = float(last)
            except (TypeError, ValueError):
                recent = 0.0
            if recent and (time.time() - recent) > 30 * 86400:
                continue
            scored.append((score, qq))
        scored.sort(reverse=True)
        out: list[str] = []
        for _score, qq in scored:
            if qq not in out:
                out.append(qq)
            if len(out) >= limit:
                break
        return out

    # ---------- 主流程 ----------
    def run(self, now: datetime | None = None) -> dict[str, Any]:
        conf = self.cfg
        if not conf["enabled"]:
            return {"ok": True, "skipped": "空间通道是关着的"}
        now_ts = _now_ts(now)
        cutoff = now_ts - conf["max_age_hours"] * 3600
        client = self.client()
        uin = client.uin or self.uin
        if not uin:
            return {"ok": True, "skipped": "不知道她自己的 QQ 号（bot.qzone.uin 没配）"}
        client.uin = uin

        fresh: list[qzone_client.Post] = []
        errors: list[str] = []

        if conf["read_own"]:
            try:
                for post in client.fetch_all_posts(uin, pages=int(conf["pages"])):
                    if self._book.seen(post.tid) or post.created < cutoff:
                        continue
                    fresh.append(post)
            except qzone_client.QzoneError as exc:
                errors.append(f"自己的空间：{exc}（{exc.kind}）")
                if exc.kind == "auth":
                    return self._report(0, errors, auth_failed=True)

        for qq in self._friends(int(conf["read_friends"])):
            try:
                for post in client.fetch_posts(qq, num=int(conf["per_friend"])):
                    if self._book.seen(post.tid) or post.created < cutoff:
                        continue
                    fresh.append(post)
            except qzone_client.QzoneError as exc:
                errors.append(f"{qq} 的空间：{exc}")
                if exc.kind == "auth":
                    break

        fresh.sort(key=lambda p: p.created)
        saved = 0
        for post in fresh[:12]:
            self._remember(post)
            self._book.mark(post.tid, now_ts)
            saved += 1
        if saved:
            self._book.save()

        result = self._report(saved, errors)
        self.last_result = result
        return result

    def _report(self, saved: int, errors: list[str], *, auth_failed: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "ok": not errors,
            "saved": saved,
            "errors": errors[:4],
        }
        if auth_failed:
            result["skipped"] = "登录态失效，得重新拿一次 Cookie"
        return result

    def _remember(self, post: qzone_client.Post) -> None:
        hub = self.memory_hub
        if hub is None:
            return
        text = f"{post.when} {post.name or post.uin} 在 QQ 空间说：{post.content[:180]}"
        # 2026-11-17 修：`remember` 第一个位置参数是 Scope 不是 text，参数名也是
        # topics 不是 tags。旧代码主干和 fallback 两处都错，每次必抛 TypeError
        # 又被下面这行 log.info 吞掉 —— 空间记忆其实一条都没写进去过。
        try:
            hub.remember(
                hub.shared_scope(), "episode", text,
                importance=0.4, topics=["空间", str(post.name or post.uin)],
                source="qzone",
            )
        except Exception as exc:  # noqa: BLE001
            log.info("记空间记忆失败：%s", exc)

    # ---------- 给聊天用 ----------
    def hint(self, now: datetime | None = None, *, limit: int | None = None) -> str:
        """聊天提示块：她最近在空间看见的事。返回空串表示没什么可说的。"""
        conf = self.cfg
        if not conf["enabled"]:
            return ""
        now_ts = _now_ts(now)
        limit = limit or int(conf["hint_max"])
        try:
            client = self.client()
        except Exception:  # noqa: BLE001
            return ""
        uin = client.uin or self.uin
        if not uin:
            return ""
        client.uin = uin
        lines: list[str] = []
        try:
            posts = client.fetch_posts("", num=8)
        except qzone_client.QzoneError:
            return ""
        for post in posts[:12]:
            if len(lines) >= limit:
                break
            if self._book.hinted_recently(post.tid, conf["hint_hours"], now_ts):
                continue
            text = post.content.replace("\n", " ")[:60]
            if not text:
                continue
            lines.append(f"- {post.when} 你自己在空间发过：{text}")
            self._book.mark_hinted(post.tid, now_ts)
        if lines:
            self._book.save()
            return "【你最近在 QQ 空间看见的】\n" + "\n".join(lines)
        return ""

    def status(self) -> dict[str, Any]:
        conf = self.cfg
        health: dict[str, Any] = {}
        try:
            health = self.client().health()
        except Exception as exc:  # noqa: BLE001
            health = {"ok": False, "error": str(exc)}
        return {
            "enabled": bool(conf["enabled"]),
            "mode": "read-only",
            "seen": len(self._book._data["tids"]),  # noqa: SLF001 - 自己人
            "hinted": len(self._book._data["hinted"]),  # noqa: SLF001
            "last": self.last_result or {},
            "health": health,
            "config": {k: conf[k] for k in DEFAULT_CFG},
        }
