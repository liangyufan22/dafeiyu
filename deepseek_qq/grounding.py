# -*- coding: utf-8 -*-
"""统一事实接地层（Grounding Layer）。

这套层只做一件事：**把"她说的经历"和"系统真实记录"对齐**。

以前的毛病不是某一句提示词没写好，而是链路上有三段各自为政：
1. 内部念头 / 记忆 / 提示词 / 语音模板都能各自生成"我刚二刷完"；
2. 生成完以后没有统一出口核对，聊天、主动消息、空间说说、B站分享各走各的；
3. 只有 `claims_action` 这种"动作总线最近 6 小时有没有同类动作"的粗校验，
   它会把"6 小时内学过任何东西"当成"看过这条视频"。

这里的边界：
- `Evidence` 是**可观察的真实事件**（B站观看完成、空间发布、动作总线成功、游戏记录、
  电脑前台窗口、书库有可读文件等）。没有登记的证据，不能拿来支撑第一人称经历。
- `Claim` 是文本里的第一人称经历声明（"我刚/我在/我二刷/我读了/我发了"）。
- `verify_claim` 用证据账本核验；"二刷"必须同一 bvid 至少有两条完整观看记录，
  `rounds` 是推进轮次，永远不能当观看次数。
- `check_text` / `enforce` 是统一出口闸；聊天、主动消息、空间、B站分享都调用它。
- `prompt_block` 把"今天真正发生过什么"写进提示词，让模型没有空白可以补。

注意：本模块不做"抠字眼式"的文学审查。它只拦**经历声明**；情绪、比喻、愿望
（"想再看一遍"）不算声明，不能误伤。
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------- 基础


def _now(now: datetime | None = None) -> datetime:
    return now or datetime.now()


def _dt(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError as exc:
        _se.handle("grounding.py::_dt::1", exc, level="silent")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%m-%d %H:%M:%S",
                "%H:%M:%S", "%H:%M"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if fmt in ("%H:%M:%S", "%H:%M"):
            # 只有时间：用今天补日期；跨零点由调用方窗口处理
            return datetime.combine(datetime.now().date(), parsed.time())
        return parsed
    return None


def _clean(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _json_lines(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except OSError:
        return []
    return rows


def _json_file(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


# --------------------------------------------------------------------------- 证据

@dataclass
class Evidence:
    """一条真实事件。`at` 是事件发生/被观察到的时刻，不是写入时刻。"""

    at: datetime
    source: str
    kind: str
    subject: str = ""
    object: str = ""
    detail: str = ""
    meta: dict[str, Any] = field(default_factory=dict)
    eid: str = ""

    @property
    def key(self) -> str:
        if self.eid:
            return self.eid
        return f"{self.source}:{self.kind}:{self.at.isoformat()}:{self.object[:30]}"

    def line(self) -> str:
        stamp = self.at.strftime("%m-%d %H:%M")
        return f"{stamp} {self.detail or self.object}".strip()


@dataclass
class Claim:
    """文本里的一条第一人称经历声明。"""

    kind: str
    text: str
    object: str = ""
    at: datetime | None = None
    requires: str = ""
    count: int = 1


@dataclass
class Verdict:
    claim: Claim
    ok: bool
    reason: str
    evidence: list[Evidence] = field(default_factory=list)
    severity: str = "block"      # block / warn

    @property
    def evidence_keys(self) -> list[str]:
        return [e.key for e in self.evidence]


# --------------------------------------------------------------------------- 账本

class EvidenceLedger:
    """从现有真实记录里拼出证据账本；不另写一份"真相"，避免双写不一致。"""

    def __init__(self, data_dir: Path | str, store: Any = None, now: datetime | None = None):
        self.data_dir = Path(data_dir)
        self.store = store
        self._evidence: list[Evidence] = []
        self._loaded_at = datetime.min
        self._signature: tuple[Any, ...] = ()
        self.refresh(now=now)

    # ------------------------------------------------------------------ 读取
    def _state(self) -> dict[str, Any]:
        if self.store is None:
            return {}
        try:
            return self.store.state
        except Exception:  # noqa: BLE001
            return {}

    def _sig(self) -> tuple[Any, ...]:
        files = (
            "bili_watching.json", "qzone/feed.json", "act_bus.jsonl",
            "play.jsonl", "pc_sense.jsonl", "state.json",
            "bili_actions.jsonl",
        )
        out: list[Any] = []
        for rel in files:
            path = self.data_dir / rel
            try:
                stat = path.stat()
                out.append((rel, stat.st_mtime_ns, stat.st_size))
            except OSError:
                out.append((rel, 0, 0))
        return tuple(out)

    def refresh(self, *, force: bool = False, now: datetime | None = None) -> "EvidenceLedger":
        sig = self._sig()
        # state 里的日志是内存里的最新值，必须每次重算；文件部分可以缓存。
        if force or sig != self._signature or not self._evidence:
            self._evidence = self._load_files()
            self._signature = sig
        self._evidence = list(self._evidence) + self._load_state_logs()
        self._loaded_at = _now(now)
        return self

    def _add(self, rows: list[Evidence], *, at: Any, source: str, kind: str,
             detail: str = "", obj: str = "", subject: str = "",
             meta: dict[str, Any] | None = None, eid: str = "") -> None:
        stamp = _dt(at)
        if stamp is None:
            return
        rows.append(Evidence(at=stamp, source=source, kind=kind, subject=subject,
                             object=_clean(obj), detail=_clean(detail) or _clean(obj),
                             meta=dict(meta or {}), eid=eid))

    def _load_files(self) -> list[Evidence]:
        rows: list[Evidence] = []
        # 1) B站观看：唯一可信的"看完"记录；`rounds` 只是推进轮次。
        watch = _json_file(self.data_dir / "bili_watching.json", {}) or {}
        for item in watch.get("finished") or []:
            video = item.get("video") or {}
            bvid = str(video.get("bvid") or "")
            title = str(video.get("title") or "")
            viewings = int(item.get("viewings") or 0) or None
            self._add(rows, at=item.get("finished_at") or item.get("started_at"),
                      source="bili_watch", kind="watch_finished",
                      obj=title, detail=f"看完《{title}》" + (f"（第{viewings}遍）" if viewings else ""),
                      meta={"bvid": bvid, "title": title, "author": str(video.get("author") or ""),
                            "started_at": item.get("started_at"), "finished_at": item.get("finished_at"),
                            "rounds": item.get("rounds"), "viewings": viewings,
                            "total_minutes": item.get("total_minutes")},
                      eid=f"bw:{bvid}:{item.get('finished_at')}")
        current = watch.get("current") or {}
        if isinstance(current, dict) and current.get("bvid"):
            title = str(current.get("title") or "")
            self._add(rows, at=current.get("started_at"), source="bili_watch",
                      kind="watch_current", obj=title, detail=f"正在看《{title}》",
                      meta={"bvid": str(current.get("bvid") or ""), "title": title,
                            "last_at": current.get("last_at"),
                            "seen_minutes": current.get("seen_minutes"),
                            "total_minutes": current.get("total_minutes"),
                            "viewings": int(current.get("viewings") or 1)},
                      eid=f"bwc:{current.get('bvid')}:{current.get('started_at')}")
        for item in watch.get("dropped") or []:
            title = str(item.get("title") or "")
            self._add(rows, at=item.get("at"), source="bili_watch", kind="watch_dropped",
                      obj=title, detail=f"没看完《{title}》（{item.get('pct')}%）",
                      meta={"bvid": str(item.get("bvid") or ""), "title": title},
                      eid=f"bwd:{item.get('bvid')}:{item.get('at')}")

        # 2) 空间发布：帖子本身能证明"发了空间"，不能证明正文里的设备状态。
        feed = _json_file(self.data_dir / "qzone/feed.json", []) or []
        if isinstance(feed, dict):
            feed = feed.get("items") or []
        for item in feed:
            if not isinstance(item, dict):
                continue
            content = _clean(item.get("content") or item.get("text") or "")
            self._add(rows, at=item.get("time") or item.get("created"),
                      source="qzone", kind="qzone_post", obj=content[:40],
                      detail=f"空间说了一句：{content[:80]}",
                      meta={"tid": item.get("tid") or item.get("id"), "text": content},
                      eid=f"qz:{item.get('tid') or item.get('id')}")

        # 3) 动作总线：改代码、画画、学习、发消息等"真做过"的记录。
        for item in _json_lines(self.data_dir / "act_bus.jsonl"):
            verb = str(item.get("verb") or "")
            result = str(item.get("result") or "")
            if result and result not in ("ok", "done", "success", "true", "True"):
                continue
            self._add(rows, at=item.get("at"), source="act_bus", kind="act",
                      obj=str(item.get("object") or ""), subject=str(item.get("actor") or ""),
                      detail=f"{verb}：{item.get('object') or item.get('summary') or ''}",
                      meta={"verb": verb, "summary": item.get("summary") or "",
                            "project": item.get("project") or "", "id": item.get("id") or ""},
                      eid=f"ab:{item.get('id') or item.get('at')}")

        # 4) 游戏记录：棋牌/2048 等有真实分数才算"玩过"。
        for item in _json_lines(self.data_dir / "play.jsonl"):
            self._add(rows, at=item.get("at"), source="play", kind="play",
                      obj=str(item.get("game") or ""),
                      detail=f"玩了一局{item.get('game') or ''}，{item.get('detail') or ''}",
                      meta={"game": item.get("game"), "score": item.get("score"),
                            "turns": item.get("turns"), "detail": item.get("detail")},
                      eid=f"pl:{item.get('at')}:{item.get('game')}")

        # 5) 电脑/浏览器观察：新日志才落历史；旧日志由审计脚本单独读。
        for item in _json_lines(self.data_dir / "pc_sense.jsonl"):
            self._add(rows, at=item.get("at"), source="pc_sense", kind="pc_window",
                      obj=str(item.get("text") or ""),
                      detail=str(item.get("text") or ""),
                      meta={"kind": item.get("kind"), "title": item.get("title"),
                            "exe": item.get("exe"), "issue": bool(item.get("issue"))},
                      eid=f"pc:{item.get('at')}:{item.get('text')}")

        # 6) B站抓取/互动记录：不等于观看，但能证明"刷到/查过这条"。
        for item in _json_lines(self.data_dir / "bili_actions.jsonl"):
            tool = str(item.get("tool") or "")
            if tool in ("bili_send_message", "bili_reply"):
                self._add(rows, at=item.get("at"), source="bili_actions", kind="bili_interact",
                          obj=tool, detail=f"B站互动：{tool}",
                          meta={"tool": tool, "bvid": item.get("bvid")},
                          eid=f"ba:{item.get('at')}:{tool}:{item.get('bvid')}")
        return rows

    def _load_state_logs(self) -> list[Evidence]:
        rows: list[Evidence] = []
        state = self._state()

        def _items(key: str) -> list[dict[str, Any]]:
            value = state.get(key) if hasattr(state, "get") else None
            if isinstance(value, dict):
                value = value.get("items")
            return [x for x in (value or []) if isinstance(x, dict)]

        # B站推荐流/学习：抓取和摘要，不是播放；但能证明"接触过这条"。
        for item in _items("bili_feed_log"):
            title = str(item.get("title") or "")
            if item.get("watched") and float(item.get("pct") or 0) >= 95:
                self._add(rows, at=item.get("at"), source="bili_feed", kind="watch_finished",
                          obj=title, detail=f"B站推荐流里看完《{title}》",
                          meta={"bvid": item.get("bvid"), "title": title,
                                "pct": item.get("pct"), "source": item.get("source")},
                          eid=f"bf:{item.get('bvid')}:{item.get('at')}")
            else:
                self._add(rows, at=item.get("at"), source="bili_feed", kind="bili_browse",
                          obj=title, detail=f"B站刷到《{title}》",
                          meta={"bvid": item.get("bvid"), "title": title,
                                "watched": item.get("watched"), "pct": item.get("pct")},
                          eid=f"bfb:{item.get('bvid')}:{item.get('at')}")
        for item in _items("bili_learn_log"):
            title = str(item.get("title") or item.get("topic") or "")
            self._add(rows, at=item.get("at"), source="bili_learn", kind="bili_learn",
                      obj=title, detail=f"看完并记了笔记《{title}》",
                      meta={"bvid": item.get("bvid"), "title": title,
                            "summary": item.get("summary") or ""},
                      eid=f"bl:{item.get('bvid')}:{item.get('at')}")

        # 书库：只有 state 里有 current 且 data/books 有可读文件，才算"在读"。
        reading = state.get("reading") if hasattr(state, "get") else None
        if isinstance(reading, dict):
            title = str(reading.get("title") or reading.get("name") or "")
            if title and self.book_file(title):
                self._add(rows, at=reading.get("updated_at") or state.get("last_reading_at"),
                          source="book", kind="book_reading", obj=title,
                          detail=f"在读《{title}》", meta={"title": title, "path": str(self.book_file(title))},
                          eid=f"bk:{title}:{reading.get('updated_at') or state.get('last_reading_at')}")

        # 当前 PC 状态（如果 store 里带）
        pc = state.get("pc_sense") if hasattr(state, "get") else None
        if isinstance(pc, dict) and pc.get("text"):
            self._add(rows, at=pc.get("at") or pc.get("ts"), source="pc_sense", kind="pc_window",
                      obj=str(pc.get("text") or ""), detail=str(pc.get("text") or ""),
                      meta={"kind": pc.get("kind"), "title": pc.get("title"), "issue": bool(pc.get("issue"))},
                      eid=f"pcstate:{pc.get('at')}:{pc.get('text')}")
        return rows

    # ------------------------------------------------------------------ 查询
    @property
    def evidence(self) -> list[Evidence]:
        return list(self._evidence)

    def recent(self, *, kinds: Iterable[str] | None = None, hours: float = 24,
               now: datetime | None = None, limit: int = 20) -> list[Evidence]:
        end = _now(now)
        start = end - timedelta(hours=float(hours or 24))
        wanted = set(kinds or [])
        rows = [e for e in self._evidence if start <= e.at <= end and (not wanted or e.kind in wanted)]
        return sorted(rows, key=lambda e: e.at, reverse=True)[:limit]

    def book_file(self, title: str = "") -> Path | None:
        """只认 data/books 下真实存在、非空的文本/PDF/EPUB；catalog 描述不算书。"""
        root = self.data_dir / "books"
        if not root.exists():
            return None
        suffixes = {".txt", ".md", ".pdf", ".epub", ".mobi", ".azw3", ".docx"}
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in suffixes:
                continue
            if path.stat().st_size <= 512:
                continue
            if path.name.lower() in {"readme.txt", "catalog.json", "index.json"}:
                continue
            if title and title not in path.name and path.stem not in title:
                continue
            return path
        return None

    def has_book(self) -> bool:
        return self.book_file() is not None

    def bili_watches(self, *, bvid: str = "", title: str = "", before: datetime | None = None,
                     window_hours: float = 0) -> list[Evidence]:
        rows = [e for e in self._evidence if e.kind == "watch_finished"]
        if bvid:
            rows = [e for e in rows if str(e.meta.get("bvid") or "") == bvid]
        if title:
            rows = [e for e in rows if _title_match(title, str(e.meta.get("title") or e.object))]
        if before is not None:
            rows = [e for e in rows if e.at <= before + timedelta(minutes=2)]
        if window_hours:
            end = before or _now()
            start = end - timedelta(hours=float(window_hours))
            rows = [e for e in rows if start <= e.at <= end + timedelta(minutes=2)]
        return sorted(rows, key=lambda e: e.at)

    def qzone_posts(self, *, before: datetime | None = None, window_minutes: int = 30) -> list[Evidence]:
        rows = [e for e in self._evidence if e.kind == "qzone_post"]
        if before is not None:
            start = before - timedelta(minutes=window_minutes)
            end = before + timedelta(minutes=window_minutes)
            rows = [e for e in rows if start <= e.at <= end]
        return sorted(rows, key=lambda e: e.at)

    def pc_windows(self, *, before: datetime | None = None, window_minutes: int = 60) -> list[Evidence]:
        rows = [e for e in self._evidence if e.kind == "pc_window"]
        if before is not None:
            start = before - timedelta(minutes=window_minutes)
            end = before + timedelta(minutes=window_minutes)
            rows = [e for e in rows if start <= e.at <= end]
        return sorted(rows, key=lambda e: e.at)

    def acts(self, *, verb: str = "", obj: str = "", before: datetime | None = None,
             window_hours: float = 6) -> list[Evidence]:
        rows = [e for e in self._evidence if e.kind == "act"]
        if verb:
            rows = [e for e in rows if str(e.meta.get("verb") or "") == verb]
        if obj:
            rows = [e for e in rows if _object_overlap(obj, str(e.meta.get("summary") or e.object))]
        if before is not None:
            start = before - timedelta(hours=float(window_hours))
            end = before + timedelta(minutes=5)
            rows = [e for e in rows if start <= e.at <= end]
        return sorted(rows, key=lambda e: e.at)

    def plays(self, *, game: str = "", before: datetime | None = None,
              window_minutes: int = 90) -> list[Evidence]:
        rows = [e for e in self._evidence if e.kind == "play"]
        if game:
            rows = [e for e in rows if game in str(e.meta.get("game") or e.object)]
        if before is not None:
            start = before - timedelta(minutes=window_minutes)
            end = before + timedelta(minutes=15)
            rows = [e for e in rows if start <= e.at <= end]
        return sorted(rows, key=lambda e: e.at)

    def last_pc_text(self) -> str:
        rows = self.pc_windows() or [e for e in self._evidence if e.kind == "pc_window"]
        return rows[-1].object if rows else ""


def _title_match(wanted: str, actual: str) -> bool:
    a = _clean(wanted).strip("《》「」\"'“”")
    b = _clean(actual).strip("《》「」\"'“”")
    if not a or not b:
        return True
    # 取标题里较长的连续片段，避免"烂奇迹"匹配不到整条长标题。
    for chunk in re.split(r"[，。！？、；：\s]", a):
        chunk = chunk.strip("《》「」\"'“”")
        if len(chunk) >= 4 and (chunk in b or b in chunk):
            return True
    # "世一上第18集" vs "…恭迎世一上归位！【第18集】"：关键词 + 集数能对上就算同一条。
    ep = re.search(r"第\s*([0-9一二三四五六七八九十]+)\s*集", a)
    if ep and re.search(rf"第\s*{re.escape(ep.group(1))}\s*集", b):
        base = a.split("第", 1)[0].strip("《》「」\"'“” ")
        if len(base) >= 2 and base in b:
            return True
        keywords = [w for w in re.findall(r"[\u4e00-\u9fff]{2,}", a) if len(w) >= 2]
        if any(len(w) >= 3 and w in b for w in keywords):
            return True
    return a in b or b in a


def _object_overlap(wanted: str, actual: str) -> bool:
    a = set(_tokens(wanted))
    b = set(_tokens(actual))
    if not a or not b:
        return False
    return bool(a & b)


def _tokens(text: str) -> list[str]:
    text = _clean(text).lower()
    # 中文按 2-4 字滑窗；英文按词。只用它做"同一条"匹配，不用于语义判断。
    out = re.findall(r"[a-z0-9]{2,}", text)
    for n in (2, 3, 4):
        for i in range(0, max(0, len(text) - n + 1)):
            chunk = text[i:i + n]
            if re.search(r"[\u4e00-\u9fff]", chunk):
                out.append(chunk)
    return out[:120]


# --------------------------------------------------------------------------- 抽取

_REWATCH_RE = re.compile(
    r"(?:二刷|三刷|第[二2]遍|重看|重刷|再看(?:了)?一遍|又看(?:了)?一遍|"
    r"(?:看|刷|听|读|翻|拉|拖|过|盯|瞅)(?:了)?(?:两|2|三|3)遍|"
    r"(?:两|2|三|3)遍(?:看|刷|听|读|翻)(?:完|了)?)"
)
_QZONE_RE = re.compile(
    r"(?:刚|刚刚|刚才|今天|昨天|这两天)?(?:在空间|空间里|朋友圈|动态)"
    r"(?:发了|发|更新了|贴了)(?:条|个)?(?:说说|动态)?"
)
_DEVICE_RE = re.compile(
    r"(?:我|鱼)(?:这边|这头|电脑|浏览器|页面|屏幕|网络|手机|系统).{0,14}"
    r"(?:卡住|卡死|卡了|卡着|卡在|没加载|加载不出|加载失败|断网|断了|崩了|闪退|蓝屏|黑屏|死机)"
    r"|(?:浏览器|电脑|页面|网页).{0,10}(?:卡在一个|卡在|没加载着|没加载|加载失败|打不开)"
)
_BOOK_RE = re.compile(
    r"(?:我|鱼)?(?:手头|这边|现在|最近|还在|正在|这两天).{0,6}(?:有|是|在)?(?:这|那)?本(?:电子版|书)"
    r"|(?:我|鱼)?(?:最近|现在|正在|还在|这两天).{0,6}(?:在看|重)?读(?:着)?(?:《[^》]{1,40}》|[\u4e00-\u9fff]{2,12}(?:这本书|那本书|小说))"
    r"|(?:我|鱼)?(?:今天|昨天|前天|刚才|刚刚|这两天|最近).{0,8}(?:重)?读(?:完|过|了|着){0,2}"
    r"《[^》]{1,40}》"
    r"|(?:手头|电子版).{0,8}(?:这本|那本|书)"
    r"|《[^》]{1,40}》(?:重读|读到|读到一半|正在读|看了一半)"
    r"|(?:最近|现在|正在|还在).{0,4}(?:在看|读|重读)《[^》]{1,40}》"
)
_WATCH_RE = re.compile(
    r"(?:刚|刚刚|刚才|今天|昨天|最近|才|又|已经|正在|还在)?(?:在B站|B站|b站)"
    r".{0,8}(?:看了|看完|刷完|追完|补完|听了|在看|正在看).{0,18}"
    r"(?:《[^》]{1,40}》|视频|片|集|那歌|那部|这首|这集|条)"
    r"|(?:刚|刚刚|刚才|今天|昨天|最近|才|又|已经|正在|还在)"
    r".{0,4}(?:看了|看完|刷完|追完|补完|看了个)"
    r".{0,16}(?:视频|片|集|《[^》]{1,40}》)"
)
_PLAY_RE = re.compile(
    r"(?:刚|刚刚|刚才|今天|昨天|最近|才|又|已经)?"
    r"(?:玩了|玩了一?局|打了|打了一?局|通关了|赢了|输了|下了|翻牌)"
    r".{0,12}(?:翻牌|贪吃蛇|2048|游戏|牌|棋|局|残局)"
    r"|(?:刚|刚刚|刚才|今天|昨天|最近|才|又|已经)?"
    r"(?:翻牌|贪吃蛇|2048).{0,8}(?:全中|翻完|吃了|最大块|分)"
)
_GENERAL_RE = re.compile(
    r"(?:我刚|我刚刚|我刚才|我今天|我昨天|我前几天|我最近|我才|我又|我已经)"
    r"(?:把|给|在|去|写|改|画|做|弄|跑|发|学|查|整理|修|装|删|买|拿|吃|喝|"
    r"看|听|读|玩|刷|练|唱|剪|录|拍|扫|搜|订|约|叫)"
    r".{0,30}(?:了|完|好|过|到|出|成)"
)
_NEGATIVE_VIEW = re.compile(
    r"(?:没|没有|不|别|甭|无法|不能|打不开|看不了|看不见|没法|还没|尚未|不用|不需要)"
    r"(?:在)?(?:看|刷|读|听|追|补)"
)

# 只在明确"不是第一人称"的上下文才跳过，避免把"你说你看了两遍"误判成她的经历。
_NOT_SELF = re.compile(r"(?:你说|你说你|你刚|你刚才|你之前|他说|他说他|她说的|别人说|有人說|有人说)")


def extract_claims(text: str, *, now: datetime | None = None) -> list[Claim]:
    """抽取第一人称经历声明；同一段文字里重叠的匹配只保留一个。"""
    body = _clean(text)
    if not body:
        return []
    claims: list[Claim] = []
    taken: list[tuple[int, int]] = []

    def add(kind: str, match: re.Match, requires: str, *, count: int = 1) -> None:
        start, end = match.span()
        if any(not (end <= a or start >= b) for a, b in taken):
            return
        prefix = body[max(0, start - 18):start]
        if _NOT_SELF.search(prefix) and not re.search(r"我|鱼", prefix[-8:]):
            return
        # 否定/能力边界不是完成态："看不了视频"、"打不开B站"、"能上B站看视频"。
        if _NEGATIVE_VIEW.search(prefix[-14:]) or _NEGATIVE_VIEW.search(match.group(0)):
            return
        if kind == "watch" and re.search(r"(?:能|可以|会|支持|只能|不能|没法|无法).{0,3}$", prefix[-8:]):
            return
        # 疑问/愿望不是完成态声明："想再看一遍"、"要不要二刷"、"如果二刷"。
        tail = body[end:end + 4]
        if re.match(r"(?:吗|么|呢|吧|？|。|！|!)", tail) and "完" not in match.group(0):
            return
        if re.search(r"(?:想|要|准备|打算|如果|要是|要不要|能不能|可以)(?:再)?(?:看|刷|听|读)?$",
                     prefix[-8:]):
            return
        if kind == "qzone" and re.search(r"(?:要|想|准备|打算|下次|以后).{0,4}$", prefix[-6:]):
            return
        if kind == "play" and re.search(r"你", prefix[-6:]) and not re.search(r"我|鱼", prefix[-18:]):
            return
        if kind == "rewatch":
            strong = re.search(r"(?:二刷|三刷|重刷|重看|第[二2]遍)", match.group(0))
            if not strong and not re.search(r"我|鱼|刚才|刚刚|刚把|顺手|自己", prefix[-16:]):
                return
        if kind == "rewatch" and re.search(r"(?:问|说|讲|催|提醒|骂|夸|叫|喊)(?:了)?$", prefix[-4:]):
            return
        taken.append((start, end))
        obj = _object_from(body, match, kind)
        claims.append(Claim(kind=kind, text=match.group(0), object=obj, at=now,
                            requires=requires, count=count))

    for m in _REWATCH_RE.finditer(body):
        add("rewatch", m, "rewatch", count=2)
    for m in _QZONE_RE.finditer(body):
        add("qzone", m, "qzone")
    for m in _DEVICE_RE.finditer(body):
        add("device", m, "device")
    for m in _BOOK_RE.finditer(body):
        add("book", m, "book")
    for m in _PLAY_RE.finditer(body):
        add("play", m, "play")
    for m in _WATCH_RE.finditer(body):
        # "刚看了个视频"也可能只是刷到；仍然按观看核验，没看完记录就降级为"刷到"。
        add("watch", m, "watch")
    return claims


def _object_from(body: str, match: re.Match, kind: str) -> str:
    segment = body[match.start():match.end()]
    title = re.search(r"《([^》]{1,50})》", segment)
    if title:
        return _clean(title.group(1))
    # 看视频/读书类：标题常常在声明前面（"《龙族》重读到一半，就手头这本"），
    # 所以往前后各看一段，而不是只看匹配本身。
    around = body[max(0, match.start() - 50):min(len(body), match.end() + 24)]
    for quoted in re.findall(r"《([^》]{1,50})》", around):
        if _clean(quoted):
            return _clean(quoted)
    for quoted in re.findall(r"[「“\"']([^」”\"']{4,40})[」”\"']", around):
        if quoted.strip():
            return _clean(quoted)
    if kind == "watch":
        # "刚看完世一上第18集"：看完后面紧跟的短标题
        tail = body[match.end():min(len(body), match.end() + 30)]
        m2 = re.match(r"([^，。！？\n]{2,18})(?:[，。！？\n]|$)", tail)
        if m2:
            candidate = _clean(m2.group(1)).strip("《》「」")
            if candidate and candidate not in ("个视频", "视频", "一眼", "一遍"):
                return candidate
        # 标题在匹配内部（"刚看完世一上第18集"整段被匹配）
        m3 = re.search(r"(?:看完|看了|刷完|追完|补完)([^，。！？\n]{2,18})", segment)
        if m3:
            candidate = _clean(m3.group(1)).strip("《》「」")
            if candidate and candidate not in ("个视频", "视频", "一眼", "一遍"):
                return candidate
    if kind in ("watch", "rewatch"):
        for word in ("烂奇迹", "那歌", "那部", "这集", "那个视频"):
            if word in around:
                return word
    if kind == "book":
        # "手头这本" 没有书名时，别把"这本"当书名；只认上面 around 里的《》
        return ""
    if kind == "play":
        for game in ("翻牌", "贪吃蛇", "2048", "残局", "五子棋", "象棋"):
            if game in segment or game in around:
                return game
    return ""


# --------------------------------------------------------------------------- 核验

_GENERIC_OBJECTS = {"", "那歌", "那部", "这集", "那个视频", "个视频", "视频", "一遍", "两遍", "烂奇迹"}


def _recent_watch_candidates(ledger: EvidenceLedger, claim: Claim) -> list[Evidence]:
    """找这条声明最可能指的那条 B 站观看（同标题优先，其次最近 6 小时）。"""
    if claim.at is None:
        return []
    if claim.object:
        rows = ledger.bili_watches(title=claim.object, before=claim.at, window_hours=8)
        if not rows:
            rows = [e for e in ledger.bili_watches(before=claim.at, window_hours=8)
                    if _title_match(claim.object, str(e.meta.get("title") or e.object))]
        if rows:
            return rows
        # "烂奇迹"这类是视频里的歌词/细节，不在标题里：用学习摘要反查 bvid。
        learn = [e for e in ledger.evidence
                 if e.kind == "bili_learn"
                 and abs((e.at - claim.at).total_seconds()) <= 8 * 3600
                 and claim.object in str(e.meta.get("summary") or "")]
        if learn:
            bvids = [str(e.meta.get("bvid") or "") for e in learn if e.meta.get("bvid")]
            for bvid in bvids:
                rows = ledger.bili_watches(bvid=bvid, before=claim.at, window_hours=8)
                if rows:
                    return rows
        # 具体标题没有对应记录：不要拿"任意一条最近视频"顶包。
        if claim.object not in _GENERIC_OBJECTS:
            return []
    return ledger.bili_watches(before=claim.at, window_hours=6)


def verify_claim(claim: Claim, ledger: EvidenceLedger, *, now: datetime | None = None) -> Verdict:
    at = claim.at or _now(now)
    if claim.requires == "rewatch":
        rows = _recent_watch_candidates(ledger, claim)
        if not rows:
            return Verdict(claim, False, "没有找到这条视频的完整观看记录，不能称二刷/两遍", [])
        # 同一 bvid 必须至少两条 finished；没有 bvid 时按标题归组。
        groups: dict[str, list[Evidence]] = {}
        for e in rows:
            key = str(e.meta.get("bvid") or e.meta.get("title") or e.object)
            groups.setdefault(key, []).append(e)
        best = max(groups.values(), key=len)
        # 新版记录带 viewings：第 2 遍看完本身就是一条可信的第二次观看记录；
        # 旧记录没有 viewings，仍要求同一 bvid 至少两条 finished，绝不能用 rounds。
        views = max([int(e.meta.get("viewings") or 0) for e in best] or [0])
        if len(best) >= 2 or views >= 2:
            return Verdict(claim, True, f"同一视频有 {max(len(best), views)} 次完整观看记录", best)
        return Verdict(
            claim, False,
            f"只有 {len(best)} 条完整观看记录；rounds 是推进轮次，不是重看次数",
            best,
        )

    if claim.requires == "watch":
        rows = _recent_watch_candidates(ledger, claim)
        if rows:
            # "看完"才要求 finished；"在看"可接受当前会话
            return Verdict(claim, True, "有对应的 B 站观看记录", rows)
        current = [e for e in ledger.evidence if e.kind == "watch_current"
                   and abs((e.at - at).total_seconds()) <= 3600]
        if current:
            return Verdict(claim, True, "有正在观看的会话", current)
        # 推荐流里刷到不等于看完；只允许把"刚刷到"降级
        browse = [e for e in ledger.evidence if e.kind in ("bili_browse", "bili_learn")
                  and abs((e.at - at).total_seconds()) <= 3600
                  and (not claim.object or _title_match(claim.object, str(e.meta.get("title") or e.object)))]
        if browse:
            return Verdict(claim, False, "只有刷到/记笔记记录，没有播放完成记录", browse)
        return Verdict(claim, False, "没有对应的 B 站观看记录", [])

    if claim.requires == "qzone":
        rows = ledger.qzone_posts(before=at, window_minutes=30)
        if rows:
            return Verdict(claim, True, "空间有对应发布记录", rows)
        return Verdict(claim, False, "空间没有对应发布记录", [])

    if claim.requires == "device":
        rows = ledger.pc_windows(before=at, window_minutes=60)
        # 只有"浏览器/电脑在前台"不能证明"卡住/没加载"；必须有 issue 标记。
        issue = [e for e in rows if e.meta.get("issue")]
        if issue:
            return Verdict(claim, True, "有设备异常观察记录", issue)
        if rows:
            return Verdict(claim, False,
                           "只看到窗口在前台，没有卡住/加载失败的观察记录", rows)
        return Verdict(claim, False, "没有设备/浏览器观察记录", [])

    if claim.requires == "book":
        file = ledger.book_file(claim.object)
        if file:
            return Verdict(claim, True, f"书库里有可读文件：{file.name}",
                           [Evidence(at=at, source="book", kind="book_file",
                                     object=file.name, detail=f"书库文件：{file.name}")])
        return Verdict(claim, False, "书库没有对应可读文件，不能声称手头有电子版/正在读", [])

    if claim.requires == "play":
        rows = ledger.plays(game=claim.object, before=at)
        if rows:
            return Verdict(claim, True, "有游戏记录", rows)
        return Verdict(claim, False, "没有对应的游戏记录", [])

    if claim.requires == "act":
        # 动作总线只认同一动词/同一对象；不再用"6 小时内任意 learn"洗白。
        rows = ledger.acts(obj=claim.object, before=at, window_hours=6)
        if rows:
            return Verdict(claim, True, "动作总线有对应成功记录", rows)
        return Verdict(claim, False, "动作总线没有对应成功记录", [])

    return Verdict(claim, False, "未知声明类型", [])


def check_text(text: str, ledger: EvidenceLedger, *, now: datetime | None = None) -> list[Verdict]:
    claims = extract_claims(text, now=now or _now())
    out: list[Verdict] = []
    for claim in claims:
        verdict = verify_claim(claim, ledger, now=now)
        if not verdict.ok:
            out.append(verdict)
    return out


# --------------------------------------------------------------------------- 出口

def enforce(text: str, ledger: EvidenceLedger, *, now: datetime | None = None,
            drop_unsupported: bool = True) -> tuple[str, list[Verdict]]:
    """统一出口：删掉无证据的经历句；返回 (清理后文本, 问题列表)。"""
    body = str(text or "").strip()
    if not body:
        return "", []
    verdicts = check_text(body, ledger, now=now)
    if not verdicts:
        return body, []
    if not drop_unsupported:
        return body, verdicts
    # 逐句删；先按中文句末切，再处理分句。
    pieces = re.split(r"(?<=[。！？!?；;\n])", body)
    kept: list[str] = []
    for piece in pieces:
        if not piece.strip():
            continue
        piece_verdicts = check_text(piece, ledger, now=now)
        if piece_verdicts:
            continue
        kept.append(piece)
    cleaned = "".join(kept).strip()
    # 删完如果只剩语气词/标点，就当空话
    if len(re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", cleaned)) < 2:
        cleaned = ""
    return cleaned, verdicts


def safe_fallback(verdicts: Iterable[Verdict]) -> str:
    """给主动消息/空间说说的安全句：只保留情绪，不补经历。"""
    kinds = {v.claim.kind for v in verdicts}
    if "device" in kinds:
        return "刚有点走神，没顾上说话。"
    if "book" in kinds:
        return "突然想跟你说句话，没别的事。"
    if "rewatch" in kinds or "watch" in kinds:
        return "刚想跟你说句话，脑子里的调子还没散。"
    if "qzone" in kinds:
        return "刚想发点什么，最后又咽回去了。"
    return "刚有点走神，没顾上说话。"


# --------------------------------------------------------------------------- 提示词

def _avoid_hit(ev: Evidence, words: tuple[str, ...]) -> bool:
    """这条证据是否踩到主人设的避让词（游戏/2048 等）。"""
    if not words:
        return False
    text = " ".join(
        str(x or "")
        for x in (
            ev.object,
            ev.meta.get("title"),
            ev.meta.get("game"),
            ev.meta.get("summary"),
        )
    )
    return any(word and word in text for word in words)


def prompt_block(
    ledger: EvidenceLedger,
    *,
    now: datetime | None = None,
    limit: int = 8,
    avoid: tuple[str, ...] = (),
) -> str:
    """给聊天/主动/说说共用的【事实边界】。只列真实事件，不列记忆里的二手经历。"""
    now = _now(now)
    start = now - timedelta(hours=24)
    rows = [
        e
        for e in ledger.evidence
        if start <= e.at <= now and not _avoid_hit(e, avoid)
    ]
    # 先去重：play/act 可能有同一秒重复写入。
    seen: set[str] = set()
    unique: list[Evidence] = []
    for e in rows:
        key = e.key
        if key in seen:
            continue
        seen.add(key)
        unique.append(e)
    # 先放 B 站/空间/游戏这类"可核验经历"，再放动作；最后书库/电脑状态。
    order = {"watch_finished": 0, "watch_current": 1, "qzone_post": 2, "play": 3, "act": 4}
    unique = sorted(unique, key=lambda e: (order.get(e.kind, 9), -e.at.timestamp()))
    rows = unique[:limit]
    lines: list[str] = []
    for e in rows:
        if e.kind == "watch_finished":
            view = e.meta.get("viewings")
            suffix = f"（第{view}遍）" if view else ""
            lines.append(f"- B站看完《{e.meta.get('title') or e.object}》{suffix}，{e.at:%H:%M}")
        elif e.kind == "watch_current":
            lines.append(f"- 正在看《{e.meta.get('title') or e.object}》，{e.at:%H:%M} 开始")
        elif e.kind == "qzone_post":
            # 只证明"发过"，不引正文：正文本身可能含无来源的设备/经历补写。
            lines.append(f"- 空间发过一条（{e.at:%H:%M}），正文不作为经历证据")
        elif e.kind == "play":
            lines.append(f"- 玩过一局{e.meta.get('game') or e.object}，{e.at:%H:%M}")
        elif e.kind == "act" and str(e.meta.get("verb") or "") in (
                "edit", "draw", "write", "learn", "build", "code", "send_message"):
            lines.append(f"- {e.meta.get('verb')}：{str(e.meta.get('summary') or e.object)[:36]}，{e.at:%H:%M}")
    book = ledger.has_book()
    pc = ledger.last_pc_text()
    if book:
        lines.append("- 书库：有可读文件，可以说在读")
    else:
        lines.append("- 书库：没有可读电子书，不能声称手头有书/正在读/重读")
    if pc:
        lines.append(f"- 最近看到的电脑前台：{pc[:40]}")
    block = [
        "【事实边界·硬约束】",
        "下面只列系统真实记录；没有列的，不许说成自己刚做过/刚看过/刚去过。",
        *lines,
        "说“二刷/两遍/重看”必须同一视频有两条完整观看记录；只有一条就说“看了一遍”。",
        "不要写“浏览器卡住/页面没加载/电脑卡/断网”，除非上面明确有设备异常记录。",
        "情绪、愿望、比喻可以写；不要把想象补成经历。",
    ]
    return "\n".join(block)


# --------------------------------------------------------------------------- 记忆

_VERIFY_VALUES = {"verified", "user_stated", "unverified", "quarantined", "legacy"}


def normalize_verification(value: Any, default: str = "legacy") -> str:
    text = str(value or "").strip().lower()
    return text if text in _VERIFY_VALUES else default


def is_high_risk_experience(text: str) -> bool:
    """记忆/念头里的高风险经历声明；用于旧数据审计和写入降级。"""
    if not text:
        return False
    if _REWATCH_RE.search(text) or _BOOK_RE.search(text) or _DEVICE_RE.search(text):
        return True
    if _QZONE_RE.search(text):
        return True
    # "刚看/刚刷/刚玩" 这类最近动作，没有 verification 就不要当事实
    if re.search(r"(?:刚|刚刚|刚才|今天|昨天|最近|才)(?:看|刷|玩|读|发|去|吃|听|写|改|画|做)", text):
        return True
    return False


def memory_visible(item: dict[str, Any]) -> bool:
    """记忆是否允许进入提示词/主动素材。

    - verified / user_stated：可见
    - legacy：老数据默认可见（迁移时会给高风险项显式标 unverified/quarantined）
    - unverified：只可被用户明确搜索，不进提示词
    - quarantined：完全不进检索/提示词
    """
    value = normalize_verification(item.get("verification"), "legacy")
    return value in ("verified", "user_stated", "legacy")
