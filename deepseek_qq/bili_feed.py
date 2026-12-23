# -*- coding: utf-8 -*-
"""她自己去 B 站"刷"——像人划推荐那样，不是每次先想个关键词去搜。

以前 `bili_learn.learn(topic)` 只有一个入口：**先造一个搜索词，再搜**。
人刷 B 站不是这样的：打开排行榜/热门/每周必看/热搜，随手点两三条，
看标题简介决定哪条值得看，看完还会翻翻评论区。这个模块干的就是这件事。

数据源（都是现成的 B 站工具，不需要新登录、不需要新 key）：

| 源 | 工具 | 像人的什么动作 |
| --- | --- | --- |
| rank | `bili_rank`（按她兴趣选分区） | 点开某个分区的排行榜 |
| hot | `bili_hot_videos` | 首页热门 |
| weekly | `bili_weekly_hot` | 每周必看 |
| buzz | `bili_hot_buzzwords` → `bili_search` | 点一个热搜词进去看 |
| fav | `bili_favorite_lists` → `bili_favorite_content` | 翻自己的收藏夹 |
| up | `bili_user_videos`（她记得的 UP） | 追更某个 UP |

设计原则：
- **去重**：看过的记 `data/bili_feed_seen.json`，别老刷同一条；
- **会挑**：跟她兴趣/最近在琢磨的事对得上、时长合适、不是广告；
- **只看一条深看**：一次刷 3~5 条，标题简介都过一眼，只有一条真去读字幕；
- **看评论区**：读几条热门评论，这是"刷"的一部分，也是了解别人怎么想；
- 这一切只负责"拿回来"，怎么想、记不记、要不要分享仍然是主脑的事。
"""

from __future__ import annotations
from . import bili_url

import json
import logging
import random
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

BV_RE = bili_url.BV_RE

# 兴趣词 → 排行榜分区（bili_rank 的 category 取值）
ZONE_OF = {
    "游戏": "game", "手游": "game", "王者": "game", "三角洲": "game", "金铲铲": "game",
    "steam": "game", "单机": "game", "竞技": "game",
    "科技": "technology", "数码": "technology", "手机": "technology", "电脑": "technology",
    "编程": "technology", "软件": "technology", "硬件": "technology",
    "知识": "knowledge", "学习": "knowledge", "心理": "knowledge", "历史": "knowledge",
    "科学": "knowledge", "考研": "knowledge", "英语": "knowledge",
    "音乐": "music", "唱歌": "music", "翻唱": "music", "说唱": "music",
    "动画": "douga", "动漫": "douga", "二次元": "douga", "鬼畜": "douga", "剪辑": "douga",
    "美食": "food", "做饭": "food", "吃": "food",
    "生活": "life", "日常": "life", "vlog": "life", "手工": "life",
    "动物": "animal", "猫": "animal", "狗": "animal", "萌宠": "animal",
    "影视": "cinephile", "电影": "cinephile", "剧": "cinephile", "解说": "cinephile",
    "娱乐": "ent", "综艺": "ent", "明星": "ent",
    "时尚": "fashion", "穿搭": "fashion", "美妆": "fashion",
    "运动": "sports", "健身": "sports", "篮球": "sports", "足球": "sports",
    "汽车": "car", "车": "car",
    "舞蹈": "dance", "街舞": "dance",
}

ALL_ZONES = ("game", "knowledge", "technology", "life", "music", "douga",
             "food", "animal", "ent", "cinephile", "sports", "fashion")

# 明显不想点进去的：直播预告、恰饭硬广、纯广告
_LOW_VALUE = ("直播", "抽奖", "广告", "恰饭", "商务", "课程报名", "扫码", "加群", "兼职", "代理")

SOURCE_WEIGHT = {"rank": 3.0, "hot": 2.2, "weekly": 2.2, "fav": 1.6, "up": 1.4, "buzz": 1.0}


def _first_list(data: Any, keys: Iterable[str] = ("videos", "data", "list", "items", "result")) -> list:
    """B 站工具的返回结构五花八门，这里统一掏出"视频数组"。"""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in keys:
            value = data.get(key)
            if isinstance(value, list) and value:
                return value
            if isinstance(value, dict):
                for inner in ("videos", "list", "items", "archives"):
                    if isinstance(value.get(inner), list) and value[inner]:
                        return value[inner]
    return []


def _dur_minutes(text: str) -> float:
    parts = [p for p in str(text or "").split(":") if p.strip().isdigit()]
    try:
        if len(parts) == 2:
            return int(parts[0]) + int(parts[1]) / 60
        if len(parts) == 3:
            return int(parts[0]) * 60 + int(parts[1]) + int(parts[2]) / 60
    except ValueError:
        return 0.0
    return 0.0


def normalize(items: Any, source: str = "") -> list[dict[str, Any]]:
    """把任意一种返回结构压成统一的小卡片。"""
    out: list[dict[str, Any]] = []
    for item in _first_list(items) if not isinstance(items, list) else items:
        if not isinstance(item, dict):
            continue
        bvid = str(item.get("bvid") or item.get("bv") or "")
        if not bvid:
            match = BV_RE.search(json.dumps(item, ensure_ascii=False))
            bvid = match.group(0) if match else ""
        if not bvid:
            continue
        owner = item.get("owner") if isinstance(item.get("owner"), dict) else {}
        stat = item.get("stat") if isinstance(item.get("stat"), dict) else {}
        out.append({
            "bvid": bvid,
            "title": str(item.get("title") or "").strip()[:120],
            "author": str(item.get("author") or owner.get("name") or "").strip()[:40],
            "mid": item.get("mid") or owner.get("mid") or 0,
            "play": item.get("play") or item.get("views") or stat.get("view") or 0,
            "review": item.get("review") or item.get("comments") or stat.get("reply") or 0,
            "duration": str(item.get("duration") or ""),
            "description": str(item.get("description") or item.get("desc") or "")[:300],
            "source": source,
        })
    # 同一个 bvid 别重复（排行榜里常有重复）
    seen: set[str] = set()
    uniq = []
    for item in out:
        if item["bvid"] in seen:
            continue
        seen.add(item["bvid"])
        uniq.append(item)
    return uniq


class BiliFeed:
    """刷 B 站：拉流 → 挑一条 → 看 → 记下看过的。"""

    def __init__(self, learn: Any, data_dir: Path | str, keep: int = 3000):
        self.learn = learn
        self.path = Path(data_dir) / "bili_feed_seen.json"
        self.keep = int(keep)
        self._data: dict[str, Any] = self._load()

    # ------------------------------------------------------------------ 去重
    def _load(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                raw.setdefault("seen", {})
                raw.setdefault("log", [])
                return raw
        except (OSError, json.JSONDecodeError) as exc:
            _se.handle("bili_feed.py::BiliFeed._load::1", exc, level="log")
        return {"seen": {}, "log": []}

    def save(self) -> None:
        try:
            seen = self._data.get("seen") or {}
            if len(seen) > self.keep:
                rows = sorted(seen.items(), key=lambda kv: str(kv[1].get("at") or ""))
                self._data["seen"] = dict(rows[-self.keep:])
            self._data["log"] = list(self._data.get("log") or [])[-200:]
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self._data, ensure_ascii=False, indent=1) + "\n",
                                 encoding="utf-8")
        except OSError as exc:
            log.debug("记 bili_feed_seen 失败：%s", exc)

    def seen(self) -> dict[str, Any]:
        return self._data.get("seen") or {}

    def is_seen(self, bvid: str) -> bool:
        return str(bvid) in self.seen()

    def mark_seen(self, videos: Iterable[dict[str, Any]], watched: bool = False) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        seen = self._data.setdefault("seen", {})
        for item in videos:
            bvid = str(item.get("bvid") or "")
            if bvid:
                seen[bvid] = {"at": now, "title": str(item.get("title") or "")[:80],
                              "watched": bool(watched) or bool((seen.get(bvid) or {}).get("watched"))}
        # ⚠️ 一定要落盘：以前只写内存，进程一重启就全忘，同一批视频刷了又刷
        self.save()

    def recent(self, limit: int = 8) -> list[dict[str, Any]]:
        rows = list(self._data.get("log") or [])[-max(1, int(limit)):]
        return list(reversed(rows))

    def push_log(self, row: dict[str, Any]) -> None:
        self._data.setdefault("log", []).append(row)
        self.save()

    # ------------------------------------------------------------------ 兴趣
    @staticmethod
    def zones_for(interests: Iterable[Any], limit: int = 4) -> list[str]:
        """把她的兴趣词映射成分区，映射不上就给几个常用的。"""
        out: list[str] = []
        for word in interests:
            text = str(word or "").strip().lower()
            if not text:
                continue
            for key, zone in ZONE_OF.items():
                if key in text and zone not in out:
                    out.append(zone)
        if not out:
            out = ["game", "knowledge", "life"]
        random.shuffle(out)
        return out[:limit]

    # ------------------------------------------------------------------ 拉流
    def _call(self, tool: str, args: dict[str, Any]) -> Any:
        return self.learn.call(tool, dict(args or {}))

    def fetch(self, source: str, interests: Iterable[Any] = (), rng: random.Random | None = None) -> list[dict[str, Any]]:
        """按某个源拉一批视频；失败就返回空（上层换源）。"""
        rng = rng or random
        try:
            if source == "rank":
                zone = rng.choice(self.zones_for(interests))
                data = self._call("bili_rank", {"category": zone, "day": rng.choice((3, 7))})
                return normalize(data, f"rank:{zone}")
            if source == "hot":
                data = self._call("bili_hot_videos", {"pn": rng.choice((1, 1, 2)), "ps": 40})
                return normalize(data, "hot")
            if source == "weekly":
                weeks = self._call("bili_weekly_hot", {"week": 0})
                numbers = []
                for item in _first_list(weeks) or []:
                    if isinstance(item, dict):
                        num = item.get("number") or item.get("week") or item.get("id")
                        if num:
                            numbers.append(int(num))
                week = max(numbers) if numbers else 0
                if not week:
                    return []
                data = self._call("bili_weekly_hot", {"week": week})
                return normalize(data, "weekly")
            if source == "buzz":
                data = self._call("bili_hot_buzzwords", {"page_num": 1, "page_size": 20})
                words = []
                for item in _first_list(data) or []:
                    if isinstance(item, dict):
                        word = item.get("keyword") or item.get("word") or item.get("name")
                        if word:
                            words.append(str(word))
                    elif isinstance(item, str):
                        words.append(item)
                if not words:
                    return []
                word = rng.choice(words[:12])
                got = normalize(self._call("bili_search", {"keyword": word, "limit": 12}),
                                f"buzz:{word}")
                for item in got:
                    item["buzz"] = word
                return got
            if source == "fav":
                lists = self._call("bili_favorite_lists", {})
                ids = []
                for item in _first_list(lists) or []:
                    if isinstance(item, dict):
                        mid = item.get("id") or item.get("media_id") or item.get("fid")
                        if mid:
                            ids.append(int(mid))
                if not ids:
                    return []
                data = self._call("bili_favorite_content",
                                  {"media_id": rng.choice(ids), "page": 1})
                return normalize(data, "fav")
            if source == "up":
                # ⚠️ MCP 端的参数是 uid/pn/ps，以前传 mid/num —— 全被 Pydantic 拒，
                #    返回 None 被静默跳过，"追UP"这个源从来没工作过。
                mids = [int(v.get("mid") or 0) for v in self.recent(20) if v.get("mid")]
                mids = [m for m in mids if m > 0]
                if not mids:
                    return []
                data = self._call("bili_user_videos",
                                  {"uid": rng.choice(mids), "pn": 1, "ps": 12})
                return normalize(data, "up")
        except Exception as exc:  # noqa: BLE001
            log.info("从 %s 拉 B 站流失败：%s", source, exc)
        return []

    # ------------------------------------------------------------------ 挑片
    def pick(self, videos: list[dict[str, Any]], interests: Iterable[Any] = (),
             rng: random.Random | None = None) -> list[dict[str, Any]]:
        """给候选打分并排序：跟她有关、时长合适、别是广告。"""
        rng = rng or random
        words = [str(w).strip() for w in interests if str(w).strip()]
        scored = []
        for item in videos:
            if self.is_seen(item["bvid"]):
                continue
            title = f"{item.get('title','')} {item.get('description','')}"
            if any(bad in title for bad in _LOW_VALUE):
                continue
            minutes = _dur_minutes(item.get("duration") or "")
            if minutes and (minutes < 1.2 or minutes > 70):
                continue
            score = 0.0
            for word in words:
                if word and word in title:
                    score += 2.5
            if 2_000 <= float(item.get("play") or 0) <= 5_000_000:
                score += 0.6
            if 60 <= float(item.get("review") or 0) <= 200_000:
                score += 0.4          # 有讨论度的更容易"刷到"
            if minutes and minutes <= 25:
                score += 0.5          # 短的更适合随手刷
            score += rng.random() * 1.2   # 保留偶然性：人刷到的常常不是最优
            scored.append((score, item))
        scored.sort(key=lambda pair: -pair[0])
        return [item for _, item in scored]

    def browse(self, interests: Iterable[Any] = (), want: int = 4,
               sources: Iterable[str] | None = None,
               rng: random.Random | None = None,
               max_tries: int = 4) -> dict[str, Any]:
        """刷一轮：换几个源拉流，挑出 `want` 条候选（标题简介层面）。

        某个源挂了/空回来就换下一个（推荐流本身就有随机性，别一次没拿到就放弃）。
        """
        rng = rng or random
        pool_sources = list(sources or SOURCE_WEIGHT.keys())
        weights = [SOURCE_WEIGHT.get(s, 1.0) for s in pool_sources]
        picked: list[dict[str, Any]] = []
        used_sources: list[str] = []
        attempts = 0
        while pool_sources and len(picked) < want and attempts < max(1, int(max_tries)):
            attempts += 1
            source = rng.choices(pool_sources, weights=weights, k=1)[0]
            idx = pool_sources.index(source)
            pool_sources.pop(idx)
            weights = [SOURCE_WEIGHT.get(s, 1.0) for s in pool_sources] or [1.0]
            videos = self.fetch(source, interests, rng)
            if not videos:
                continue
            used_sources.append(source)
            for item in self.pick(videos, interests, rng):
                if item["bvid"] in {p["bvid"] for p in picked}:
                    continue
                picked.append(item)
                if len(picked) >= want:
                    break
        if picked:
            # 只把"过了一眼"的先记上，避免下一轮又刷到同一批
            self.mark_seen(picked[:want])
        return {"videos": picked[:want], "sources": used_sources}

    # ------------------------------------------------------------------ 看一条
    def watch(self, video: dict[str, Any], comment_limit: int = 8) -> dict[str, Any]:
        """真去看：读字幕；没字幕就读简介；顺手翻几条评论。"""
        bvid = str(video.get("bvid") or "")
        material = ""
        from_subtitle = False
        if bvid:
            try:
                material = self.learn.subtitle(bvid)
                from_subtitle = len(material) > 200
            except Exception as exc:  # noqa: BLE001
                log.info("取字幕失败（%s）：%s", bvid, exc)
        if not material:
            try:
                info = self.learn.info(bvid)
                material = " ".join(
                    str(info.get(k) or "") for k in ("title", "desc", "description")
                ).strip()
            except Exception as exc:  # noqa: BLE001
                log.info("取详情失败（%s）：%s", bvid, exc)
            material = material or str(video.get("description") or "")
        comments: list[str] = []
        try:
            data = self._call("bili_comments", {"bvid": bvid, "num": int(comment_limit)})
            rows = _first_list(data, ("comments", "replies", "data"))
            for row in rows[: int(comment_limit)]:
                if isinstance(row, dict):
                    text = str(row.get("content") or row.get("message") or "").strip()
                else:
                    text = str(row or "").strip()
                if text:
                    comments.append(text[:120])
        except Exception as exc:  # noqa: BLE001
            log.debug("翻评论失败（%s）：%s", bvid, exc)
        # 弹幕也是"看视频"的一部分（氛围/梗都在里面）
        danmaku: list[str] = []
        try:
            data = self._call("bili_danmaku", {"bvid": bvid, "num": 100})
            rows = _first_list(data, ("danmaku", "danmakus", "data", "items"))
            for row in rows[:60]:
                if isinstance(row, dict):
                    text = str(row.get("text") or row.get("content") or "").strip()
                else:
                    text = str(row or "").strip()
                if text:
                    danmaku.append(text[:60])
        except Exception as exc:  # noqa: BLE001
            log.debug("取弹幕失败（%s）：%s", bvid, exc)
        self.mark_seen([video], watched=True)
        return {
            "video": video,
            "material": material[:6000],
            "from_subtitle": from_subtitle,
            "comments": comments,
            "comments_text": "\n".join(f"· {c}" for c in comments)[:1200],
            "danmaku": danmaku,
            "danmaku_text": "、".join(danmaku[:20])[:400],
        }

    def status(self) -> dict[str, Any]:
        seen = self.seen()
        return {
            "seen": len(seen),
            "watched": sum(1 for v in seen.values() if v.get("watched")),
            "recent": self.recent(5),
        }
