# -*- coding: utf-8 -*-
"""像人一样**把一条视频看完**，而不是读个简介就总结。

以前 `bili_feed.watch()` 一口气把字幕抓下来丢给模型 → 她"一眼看完"，没有观看过程：
不会看到一半放下、不会接着上次看、也不会"这集太长了看到一半就不看了"。

现在有观看会话（落盘 `data/bili_watching.json`，重启还记得）：

- **开看**：挑到一条视频 → 建会话（总时长、字幕全文、弹幕、评论）；
- **每轮推进**：按"真实过去的时间"往前看（默认最多一次看 45 分钟，长视频要好几轮），
  返回这一轮**看到的那段**字幕（不是全文）；
- **看完才算看完**：进度 ≥95% 才算，之前的记忆是"看了一半"（episode 里如实写）；
- **看完才总结**：整段字幕 + 弹幕氛围 + 评论区，一起喂给她写观后感（要点/想法/改进）；
- **看完才分享**：没看完不分享（不然就是"装看过了"）；
- 拖着好几天没看完 → 她可以自己放弃（`drop`），也会写一句"没看完"。

和别处的联动：
- 观看中 → `state["bili_watching"]` 的进度会进 mind 的提示词（"你正在看…"）；
- 看完 → `linker.learn()` 涨兴趣/心情、驱力被满足；看太久没看完 → 好奇继续绷着。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

FILE_NAME = "bili_watching.json"
DONE_AT = 0.95          # 看到 95% 就算看完
HISTORY_LIMIT = 2000    # 旧记录留够长；40 条会把"二刷"的证据截掉


def _now(now: datetime | None = None) -> datetime:
    return now or datetime.now()


def _dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


class BiliWatch:
    """一条视频的"观看过程"：分段推进、可续看、看完才算。"""

    def __init__(self, data_dir: Path | str, cfg: Any = None):
        self.path = Path(data_dir) / FILE_NAME
        self.cfg = cfg
        self.data: dict[str, Any] = self._load()

    # ------------------------------------------------------------------ 存取
    def _load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("current", None)
                raw.setdefault("finished", [])
                raw.setdefault("view_counts", {})
                return raw
        except (OSError, json.JSONDecodeError) as exc:
            _se.handle("bili_watch.py::BiliWatch._load::1", exc, level="log")
        return {"current": None, "finished": [], "view_counts": {}}

    def save(self) -> None:
        try:
            self.data["finished"] = list(self.data.get("finished") or [])[-HISTORY_LIMIT:]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1) + "\n",
                                 encoding="utf-8")
        except OSError as exc:
            log.debug("记 bili_watching 失败：%s", exc)

    def _conf(self) -> dict[str, Any]:
        try:
            return dict(self.cfg.get("bot.bili_watch", {}) or {}) if self.cfg else {}
        except Exception:  # noqa: BLE001
            return {}

    # ------------------------------------------------------------------ 会话
    def current(self) -> dict[str, Any] | None:
        cur = self.data.get("current")
        return cur if isinstance(cur, dict) and cur.get("bvid") else None

    def watching(self) -> bool:
        return self.current() is not None

    def progress(self) -> int:
        cur = self.current()
        if not cur:
            return 0
        total = float(cur.get("total_minutes") or 0) or 1.0
        return max(0, min(100, int(round(float(cur.get("seen_minutes") or 0) / total * 100))))

    def start(self, video: dict[str, Any], subtitles: str = "", danmaku: list[str] | None = None,
              comments: list[str] | None = None, total_minutes: float = 0.0,
              now: datetime | None = None) -> dict[str, Any]:
        """开始看一条：时长没给就当 8 分钟（宁可多看两轮，也别假装一眼看完）。"""
        now = _now(now)
        total = float(total_minutes or 0)
        if total <= 0:
            total = 8.0
        bvid = str(video.get("bvid") or "")
        # rounds 是分段推进次数，不是重看次数；viewings 才是这条视频第几次看。
        # counts 落盘保存，避免 finished 被截断后旧视频的次数被重置成 1。
        counts = dict(self.data.get("view_counts") or {})
        finished_count = sum(
            1 for row in (self.data.get("finished") or [])
            if bvid and str((row.get("video") or {}).get("bvid") or "") == bvid
        )
        viewings = max(int(counts.get(bvid) or 0) + 1, finished_count + 1, 1)
        session = {
            "bvid": bvid,
            "title": str(video.get("title") or "")[:120],
            "author": str(video.get("author") or "")[:40],
            "source": str(video.get("source") or ""),
            "total_minutes": round(total, 1),
            "seen_minutes": 0.0,
            "subtitles": str(subtitles or "")[:20000],
            "danmaku": [str(d)[:60] for d in (danmaku or [])][:30],
            "comments": [str(c)[:120] for c in (comments or [])][:12],
            "started_at": now.isoformat(timespec="seconds"),
            "last_at": now.isoformat(timespec="seconds"),
            "rounds": 0,
            "viewings": viewings,
        }
        self.data["current"] = session
        self.save()
        log.info("开始看《%s》（%.1f 分钟）", session["title"][:30], total)
        return session

    def advance(self, now: datetime | None = None) -> dict[str, Any]:
        """往前看一轮：按真实过去的时间推进，返回这一轮看到的字幕片段。"""
        cur = self.current()
        if not cur:
            return {"ok": False, "reason": "没在看东西"}
        now = _now(now)
        conf = self._conf()
        cap = float(conf.get("max_minutes_per_tick", 45) or 45)
        last = _dt(cur.get("last_at")) or now
        minutes = max(0.5, (now - last).total_seconds() / 60.0)
        minutes = min(minutes, cap)
        total = float(cur.get("total_minutes") or 8) or 8.0
        seen_before = float(cur.get("seen_minutes") or 0)
        seen = min(total, seen_before + minutes)
        subs = str(cur.get("subtitles") or "")
        before = int(len(subs) * (seen_before / total)) if subs else 0
        after = int(len(subs) * (seen / total)) if subs else 0
        chunk = subs[before:after]
        cur["seen_minutes"] = round(seen, 2)
        cur["last_at"] = now.isoformat(timespec="seconds")
        cur["rounds"] = int(cur.get("rounds") or 0) + 1
        done = seen >= total * DONE_AT
        self.save()
        return {"ok": True, "done": done, "pct": self.progress(), "read": chunk,
                "seen_minutes": round(seen, 1), "total_minutes": total,
                "video": {k: cur.get(k) for k in ("bvid", "title", "author", "source")}}

    def wait_reason(self, now: datetime | None = None) -> str:
        """为什么还没看完（给她自己/面板看）。"""
        cur = self.current()
        if not cur:
            return "没在看"
        now = _now(now)
        last = _dt(cur.get("last_at")) or now
        idle = (now - last).total_seconds() / 60.0
        return f"看到 {self.progress()}%，已经 {int(idle)} 分钟没动了"

    def finish(self) -> dict[str, Any]:
        """看完：把整条材料交出来（全文 + 弹幕 + 评论），并清掉当前会话。"""
        cur = self.current()
        if not cur:
            return {}
        material = str(cur.get("subtitles") or "")
        if not material:
            material = str(cur.get("title") or "")
        danmaku = list(cur.get("danmaku") or [])
        comments = list(cur.get("comments") or [])
        out = {
            "video": {k: cur.get(k) for k in ("bvid", "title", "author", "source")},
            "material": material[:20000],
            "danmaku": danmaku,
            "comments": comments,
            "total_minutes": cur.get("total_minutes"),
            "rounds": cur.get("rounds"),
            "viewings": cur.get("viewings", 1),
            "started_at": cur.get("started_at"),
            "finished_at": datetime.now().isoformat(timespec="seconds"),
            "complete": True,
        }
        self.data["current"] = None
        done = list(self.data.get("finished") or [])
        done.append({k: out[k] for k in ("video", "finished_at", "total_minutes", "rounds", "viewings")})
        self.data["finished"] = done[-HISTORY_LIMIT:]
        bvid = str((out.get("video") or {}).get("bvid") or "")
        if bvid:
            counts = dict(self.data.get("view_counts") or {})
            # 以本次会话的 viewings 为准；比"只按已存 finished 计数"更抗截断。
            counts[bvid] = max(int(counts.get(bvid) or 0), int(out.get("viewings") or 1))
            self.data["view_counts"] = counts
        self.save()
        log.info("看完《%s》", str(out["video"].get("title"))[:30])
        return out

    def drop(self, reason: str = "") -> dict[str, Any]:
        """不看了（太难看/太吵/看一半忘了）：如实记一笔，别装看完了。"""
        cur = self.current()
        if not cur:
            return {}
        row = {
            "bvid": cur.get("bvid"), "title": cur.get("title"),
            "author": cur.get("author"), "source": cur.get("source"),
            "pct": self.progress(), "reason": str(reason or "看不下去")[:60],
            "at": datetime.now().isoformat(timespec="seconds"),
        }
        self.data["current"] = None
        dropped = list(self.data.get("dropped") or [])
        dropped.append(row)
        self.data["dropped"] = dropped[-40:]
        self.save()
        return row

    def status(self) -> dict[str, Any]:
        cur = self.current()
        return {
            "watching": bool(cur),
            "progress": self.progress(),
            "current": ({k: cur.get(k) for k in ("bvid", "title", "author", "source",
                                                 "total_minutes", "seen_minutes", "rounds", "viewings",
                                                 "started_at")} if cur else {}),
            "finished": list(self.data.get("finished") or [])[-5:],
            "dropped": list(self.data.get("dropped") or [])[-5:],
        }
