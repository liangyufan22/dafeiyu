# -*- coding: utf-8 -*-
"""B 站追更：把一个 UP 主记下来，之后有新视频她自己去看看。

为什么要单独一个模块：`bili_learn` 只负责"去 B 站把东西拿回来"，
`notes/` 里存的是**看过的视频**。可"我关注的那个 UP 更新了吗"是另一种
动作——需要记住**谁**、**上次看到哪条**，还要防重复播报。

存储：`data/bili_follows.json`
    {"items": {"<mid>": {"mid", "name", "last_bvid", "last_title",
                         "seen": [bvid, ...], "added_at", "last_check_at",
                         "note"}},
     "updated_at": "..."}

对外只给四件事：add / remove / check / tick。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from . import adaptive

log = logging.getLogger(__name__)

MAX_SEEN = 40          # 每个 UP 记最近多少条 bvid，防止重复播报（容量，不是行为）


def _gap_minutes() -> float:
    if not adaptive.bound():
        # 没有系统状态就不主动追更；inf 是“永远不到点”，不是固定间隔。
        return float("inf")
    return adaptive._minutes(adaptive.signals(), kind="gap")


def _now() -> datetime:
    return datetime.now()


def _load(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"items": {}}
    if not isinstance(raw, dict):
        return {"items": {}}
    if not isinstance(raw.get("items"), dict):
        raw["items"] = {}
    return raw


class BiliFollow:
    """追更清单（谁在更、上次看到哪、下次什么时候查）。"""

    def __init__(self, learn: Any, root: Path | str, cfg: Any = None) -> None:
        self.learn = learn
        self.root = Path(root)
        self.cfg = cfg
        self.path = self.root / "bili_follows.json"
        self.lock = __import__("threading").RLock()
        self.data = _load(self.path)

    # ---------------------------------------------------------------- 落盘
    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data["updated_at"] = _now().isoformat(timespec="seconds")
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1) + "\n",
                       encoding="utf-8")
        tmp.replace(self.path)

    def _items(self) -> dict[str, dict[str, Any]]:
        return self.data.setdefault("items", {})

    # ---------------------------------------------------------------- 增删
    def add(self, mid: int | str, name: str = "", note: str = "",
            seen: list[str] | None = None) -> dict[str, Any]:
        mid = str(mid or "").strip()
        if not mid.isdigit():
            raise ValueError("mid 必须是数字")
        with self.lock:
            items = self._items()
            row = items.get(mid) or {}
            row["mid"] = mid
            if name:
                row["name"] = str(name)[:40]
            if note:
                row["note"] = str(note)[:120]
            row.setdefault("name", "")
            row.setdefault("seen", [])
            if seen:
                merged = list(dict.fromkeys(list(row["seen"]) + [str(b) for b in seen if b]))
                row["seen"] = merged[-MAX_SEEN:]
            row.setdefault("added_at", _now().isoformat(timespec="seconds"))
            items[mid] = row
            self._save()
            return dict(row)

    def remove(self, mid: int | str) -> bool:
        mid = str(mid or "").strip()
        with self.lock:
            items = self._items()
            gone = items.pop(mid, None)
            if gone is not None:
                self._save()
            return gone is not None

    def follow_bvid(self, bvid: str, note: str = "") -> dict[str, Any]:
        """从一条看过的视频，把她那位 UP 主记下来。"""
        info = {}
        try:
            info = self.learn.info(bvid) or {}
        except Exception as exc:  # noqa: BLE001
            log.debug("取视频信息失败（%s）：%s", bvid, exc)
        owner = info.get("owner") if isinstance(info.get("owner"), dict) else {}
        mid = owner.get("mid") or info.get("mid") or info.get("uid")
        name = owner.get("name") or info.get("author") or ""
        if not mid:
            raise ValueError("这条视频查不到 UP 主")
        return self.add(mid, name=str(name), note=note or str(info.get("title") or ""),
                        seen=[bvid])

    # ---------------------------------------------------------------- 查询
    def all(self) -> list[dict[str, Any]]:
        with self.lock:
            rows = [dict(v) for v in self._items().values()]
        rows.sort(key=lambda r: str(r.get("last_check_at") or ""))
        return rows

    def status(self) -> dict[str, Any]:
        rows = self.all()
        return {
            "count": len(rows),
            "items": [{
                "mid": r.get("mid"),
                "name": r.get("name"),
                "last_bvid": r.get("last_bvid"),
                "last_title": r.get("last_title"),
                "last_check_at": r.get("last_check_at"),
            } for r in rows],
            "updated_at": self.data.get("updated_at"),
        }

    # ---------------------------------------------------------------- 检查
    def _videos_of(self, mid: str, ps: int = 6) -> list[dict[str, Any]]:
        data = None
        try:
            data = self.learn.call("bili_user_videos",
                                   {"uid": int(mid), "pn": 1, "ps": int(ps),
                                    "order": "pubdate"})
        except Exception as exc:  # noqa: BLE001
            log.debug("查 UP 主 %s 的视频失败：%s", mid, exc)
            return []
        videos = []
        if isinstance(data, dict):
            videos = data.get("videos") or data.get("data") or data.get("list") or []
        elif isinstance(data, list):
            videos = data
        out = []
        for item in videos if isinstance(videos, list) else []:
            if not isinstance(item, dict):
                continue
            bvid = str(item.get("bvid") or item.get("bv") or "")
            if not bvid:
                continue
            out.append({
                "bvid": bvid,
                "title": str(item.get("title") or "").strip(),
                "author": str(item.get("author") or item.get("owner") or "").strip(),
                "duration": item.get("duration"),
                "pub": item.get("pubdate") or item.get("created") or item.get("pub"),
            })
        return out

    def check(self, mid: int | str, force: bool = False,
              now: datetime | None = None) -> dict[str, Any]:
        """查一个 UP 主有没有新视频；第一次查只记账不报（没有基线）。"""
        now = now or _now()
        mid = str(mid or "").strip()
        with self.lock:
            row = dict(self._items().get(mid) or {})
        if not row:
            return {"ok": False, "error": "没在追这个 UP 主", "mid": mid}
        last_check = str(row.get("last_check_at") or "")
        if last_check and not force:
            try:
                gap = (now - datetime.fromisoformat(last_check)).total_seconds() / 60.0
            except ValueError:
                gap = 1e9
            gap_minutes = _gap_minutes()
            if gap < gap_minutes:
                return {"ok": True, "skipped": "wait", "mid": mid,
                        "next_in_minutes": round(gap_minutes - gap, 1)}
        videos = self._videos_of(mid)
        seen = [str(b) for b in (row.get("seen") or [])]
        fresh = [v for v in videos if v["bvid"] not in seen]
        with self.lock:
            items = self._items()
            cur = items.get(mid) or row
            baseline = not seen
            merged = list(dict.fromkeys(seen + [v["bvid"] for v in videos]))[-MAX_SEEN:]
            cur["seen"] = merged
            cur["last_check_at"] = now.isoformat(timespec="seconds")
            if videos:
                cur["last_bvid"] = videos[0]["bvid"]
                cur["last_title"] = videos[0]["title"][:80]
                if not cur.get("name") and videos[0].get("author"):
                    cur["name"] = videos[0]["author"][:40]
            cur.setdefault("mid", mid)
            items[mid] = cur
            self._save()
            name = str(cur.get("name") or mid)
        return {
            "ok": True,
            "mid": mid,
            "name": name,
            "baseline": baseline,
            "new": [] if baseline else fresh[:3],
            "checked": len(videos),
        }

    def tick(self, max_ups: int = 3, now: datetime | None = None) -> dict[str, Any]:
        """一轮最多查几个 UP 主，把有新东西的带回来。"""
        now = now or _now()
        rows = self.all()[: max(1, int(max_ups))]
        found: list[dict[str, Any]] = []
        checked = 0
        for row in rows:
            mid = str(row.get("mid") or "")
            if not mid:
                continue
            result = self.check(mid, now=now)
            if result.get("skipped"):
                continue
            checked += 1
            for video in result.get("new") or []:
                found.append({
                    "mid": mid,
                    "name": result.get("name") or mid,
                    "bvid": video.get("bvid"),
                    "title": video.get("title"),
                    "duration": video.get("duration"),
                })
        return {"ok": True, "checked": checked, "found": found[:4]}