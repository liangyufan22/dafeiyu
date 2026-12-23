# -*- coding: utf-8 -*-
"""她的日记本（第一人称）。

这里记的不是日志，是「大肥鱼」今天怎么过的、心里什么味道——
日志在 `data/bot.log`，日记在 `data/diary/` 的 markdown 里，
她能自己翻回去看，也会被当成提示词的一块材料（`recent_context`）。

目录长这样：

    data/diary/
      YYYY-MM-DD.md          正文：第一行 `# YYYY-MM-DD`，心情行 `> 心情：xx` 可选
      index.json             索引：[{"date","title","mood","chars","at","tags"}]，日期倒序
      .versions/             同一天重写前的旧稿 YYYY-MM-DD-HHMMSS.md（每天留最近 20 份）
      .trash/                软删除（delete 只是搬家，不真删）

几个取舍：

- 正文用 md、索引用 json：想看她某天写了什么就直接开文件，索引只负责排序和列表。
- 所有写盘都是 tmp + os.replace，写到一半断电也不会留下半截文件。
- index.json 坏了就搬成 `.bak-broken-<ts>` 再从空索引起步——日记不能因为一个索引坏掉就全丢。
"""

from __future__ import annotations

from . import safe_errors

import inspect
import json
import os
import re
import threading
from datetime import date as _date
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
from . import adaptive

MAX_INDEX = 400
MAX_VERSIONS = 20
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
DIARY_HEADER = "【你最近写的日记】"

_DATE_RE = re.compile(r"(\d{4})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})")
_MOOD_RE = re.compile(r"^>\s*(?:心情|情绪)\s*[:：]\s*(.+)$")
_HEADER_RE = re.compile(r"^#+\s*\d{4}\s*[-/]\s*\d{1,2}\s*[-/]\s*\d{1,2}\s*$")
_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*")
_SELF_EXPOSE_RE = re.compile(r"^(?:作为|身为)(?:一个|一名)?(?:AI|人工智能|语言模型|助手)[，,。、]?\s*")


# ---------------------------------------------------------------- 小工具


def _now() -> datetime:
    return datetime.now()


def _atomic_write(path: Path, text: str) -> None:
    """tmp + os.replace：要么是旧内容，要么是完整新内容，没有半截。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _cfg_section(cfg: Any, name: str) -> dict:
    """cfg 可能是整份 config、`bot` 段、或者本模块自己的段，一路找下去。"""
    if not isinstance(cfg, dict):
        return {}
    bot = cfg.get("bot")
    if isinstance(bot, dict) and isinstance(bot.get(name), dict):
        return bot[name]
    if isinstance(cfg.get(name), dict):
        return cfg[name]
    return cfg


def _cfg_num(cfg: Any, name: str, key: str, default: float) -> float:
    section = _cfg_section(cfg, name)
    try:
        return float(section.get(key, default))
    except (TypeError, ValueError):
        return default


def as_date(value: Any, default: _date | None = None) -> _date:
    """date / datetime / "YYYY-MM-DD" / "2026年10月29日" 都收，乱的就退回默认。"""
    if value is None:
        return default or _now().date()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, _date):
        return value
    text = str(value).strip()
    if not text:
        return default or _now().date()
    match = _DATE_RE.search(text)
    if match:
        try:
            return _date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError as exc:
            _se.handle("diary.py::as_date::1", exc, level="log")
    try:
        return datetime.fromisoformat(text.replace("/", "-")).date()
    except ValueError:
        return default or _now().date()


def month_day(day: _date) -> str:
    return f"{day.month}月{day.day}日"


def weekday_of(day: _date) -> str:
    return WEEKDAYS[day.weekday()]


def _one_line(text: str) -> str:
    """压缩成一行：日记正文里的换行在提示词块里没必要。"""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _clean_body(text: str) -> str:
    """去掉模型爱加的标题行/围栏，保留正文自己的分段。"""
    lines = []
    for line in str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = line.rstrip()
        if not lines and (_HEADER_RE.match(line.strip()) or not line.strip()):
            continue
        lines.append(line)
    body = "\n".join(lines).strip()
    return re.sub(r"\n{3,}", "\n\n", body)


def _title_of(body: str, limit: int = 18) -> str:
    line = _one_line(body)
    line = re.sub(r"^[#>\-\*\s]+", "", line)
    if not line:
        return ""
    for i, ch in enumerate(line):
        if ch in "。！？…，,；;" and i >= 6:
            return line[:i][:limit]
    return line[:limit]


def _split_md(raw: str) -> tuple[str, str]:
    """从 md 正文里拆出（心情, 正文），标题行和心情行都不算正文。"""
    mood = ""
    body: list[str] = []
    for line in str(raw or "").splitlines():
        stripped = line.strip()
        if not body and (_HEADER_RE.match(stripped) or not stripped):
            continue
        hit = _MOOD_RE.match(stripped)
        if hit and not body:
            mood = hit.group(1).strip()
            continue
        body.append(line.rstrip())
    return mood, "\n".join(body).strip()


def _accepts_kwargs(fn: Callable[..., Any]) -> bool:
    """llm 是 `llm(prompt, system="", max_tokens=400)` 还是只收一个参数。"""
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return True
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return True
    return "system" in params and "max_tokens" in params


# ---------------------------------------------------------------- 日记本


class Diary:
    """她的日记本。root = 项目 data 目录。"""

    def __init__(self, root: str | Path, cfg: Any = None):
        self.root = Path(root)
        self.dir = self.root / "diary"
        self.versions_dir = self.dir / ".versions"
        self.trash_dir = self.dir / ".trash"
        self.index_path = self.dir / "index.json"
        self.cfg = cfg if isinstance(cfg, dict) else {}
        self.lock = threading.RLock()
        self._index: list[dict] | None = None
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            _se.handle("diary.py::Diary.__init__::1", exc, level="log")

    # ---------- 路径 / 索引 ----------

    def path_for(self, date: Any) -> Path:
        return self.dir / f"{as_date(date).isoformat()}.md"

    def _backup_broken(self) -> None:
        stamp = _now().strftime("%Y%m%d-%H%M%S")
        target = self.index_path.with_name(self.index_path.name + f".bak-broken-{stamp}")
        try:
            os.replace(self.index_path, target)
        except OSError as exc:
            _se.handle("diary.py::Diary._backup_broken::1", exc, level="log")

    def _load_index(self) -> list[dict]:
        with self.lock:
            if self._index is not None:
                return self._index
            items: list[dict] = []
            if self.index_path.exists():
                try:
                    data = json.loads(self.index_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    self._backup_broken()
                    data = None
                rows = data.get("items") if isinstance(data, dict) else data
                if isinstance(rows, list):
                    seen: set[str] = set()
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        key = str(row.get("date") or "").strip()
                        if not key or key in seen:
                            continue
                        seen.add(key)
                        items.append(dict(row))
            items.sort(key=lambda r: str(r.get("date") or ""), reverse=True)
            self._index = items[:MAX_INDEX]
            return self._index

    def _save_index(self) -> None:
        payload = json.dumps(self._load_index(), ensure_ascii=False, indent=1)
        _atomic_write(self.index_path, payload + "\n")

    # ---------- 写 ----------

    def _archive_version(self, target: Path, day: str) -> None:
        """同一天重写：先把旧稿搬进 .versions/，留最近 MAX_VERSIONS 份。"""
        try:
            self.versions_dir.mkdir(parents=True, exist_ok=True)
            stamp = _now().strftime("%H%M%S")
            dest = self.versions_dir / f"{day}-{stamp}.md"
            bump = 1
            while dest.exists():
                dest = self.versions_dir / f"{day}-{stamp}-{bump}.md"
                bump += 1
            dest.write_text(target.read_text(encoding="utf-8", errors="replace"), encoding="utf-8")
            olds = sorted(self.versions_dir.glob(f"{day}-*.md"))
            for old in olds[:-MAX_VERSIONS]:
                try:
                    old.unlink()
                except OSError as exc:
                    _se.handle("diary.py::Diary._archive_version::1", exc, level="log")
        except OSError as exc:
            _se.handle("diary.py::Diary._archive_version::2", exc, level="log")

    def write_entry(
        self,
        text: str,
        date: Any = None,
        *,
        mood: str = "",
        tags: list[str] | None = None,
        materials: dict | None = None,
    ) -> dict:
        """写一天的日记；同一天再写就是覆盖（旧稿进 .versions/）。空文本不写盘。"""
        body = _clean_body(text)
        if not body:
            return {}
        day = as_date(date)
        day_s = day.isoformat()
        mats = materials if isinstance(materials, dict) else {}
        mood = str(mood or mats.get("mood") or "").strip()
        raw_tags = tags if tags is not None else mats.get("tags")
        tag_list = [str(t).strip() for t in (raw_tags or []) if str(t).strip()][:8]
        target = self.path_for(day)
        now_s = _now().isoformat(timespec="seconds")
        with self.lock:
            existed = target.exists()
            if existed:
                self._archive_version(target, day_s)
            lines = [f"# {day_s}", ""]
            if mood:
                lines.extend([f"> 心情：{mood}", ""])
            lines.extend([body, ""])
            _atomic_write(target, "\n".join(lines))
            entry: dict[str, Any] = {
                "date": day_s,
                "title": str(mats.get("title") or _title_of(body)),
                "mood": mood,
                "chars": len(_one_line(body)),
                "at": now_s,
                "tags": tag_list,
            }
            if existed:
                entry["updated_at"] = now_s
            rest = [e for e in self._load_index() if str(e.get("date") or "") != day_s]
            rest.insert(0, entry)
            rest.sort(key=lambda r: str(r.get("date") or ""), reverse=True)
            self._index = rest[:MAX_INDEX]
            self._save_index()
        return dict(entry)

    # ---------- 读 ----------

    def has(self, date: Any = None) -> bool:
        return self.path_for(date).exists()

    def entries(self, limit: int = 30) -> list[dict]:
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 30
        rows = self._load_index()
        if limit <= 0:
            return []
        return [dict(r) for r in rows[:limit]]

    def get(self, date: Any) -> dict | None:
        day = as_date(date)
        path = self.path_for(day)
        if not path.exists():
            return None
        try:
            raw = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        mood, body = _split_md(raw)
        entry = next((e for e in self._load_index() if str(e.get("date")) == day.isoformat()), {})
        at = str(entry.get("at") or "")
        if not at:
            try:
                at = datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")
            except OSError:
                at = ""
        return {"date": day.isoformat(), "text": body, "mood": mood, "at": at}

    def recent_context(self, days: int = 3, max_chars: int = 500,
                       now: Any = None) -> str:
        """给提示词用的一块：两三行，`10月29日：……`。没写过日记就是空串。"""
        try:
            max_chars = int(max_chars)
            days = max(1, int(days))
        except (TypeError, ValueError):
            max_chars, days = 500, 3
        if max_chars <= 0:
            return ""
        cutoff = (now or _now()).date() - timedelta(days=days - 1)
        picked: list[dict] = []
        for row in self._load_index():
            try:
                day = as_date(row.get("date"), default=None)  # type: ignore[arg-type]
            except (TypeError, ValueError):
                continue
            if day < cutoff:
                continue
            hit = self.get(day)
            if hit and hit.get("text"):
                picked.append(hit)
            if len(picked) >= 3:
                break
        if not picked:
            return ""
        head_len = len(DIARY_HEADER) + 1
        share = max(16, (max_chars - head_len) // len(picked))
        lines = [DIARY_HEADER]
        for hit in picked:
            prefix = f"{month_day(as_date(hit['date']))}："
            snippet = _one_line(hit["text"])
            room = max(8, share - len(prefix))
            if len(snippet) > room:
                snippet = snippet[:room].rstrip("，,、 ") + "…"
            lines.append(prefix + snippet)
        out = "\n".join(lines)
        if len(out) > max_chars:
            out = out[: max(1, max_chars - 1)].rstrip() + "…"
            out = out[:max_chars]
        return out

    def last_written(self) -> str | None:
        rows = self._load_index()
        if not rows:
            return None
        return str(rows[0].get("date") or "") or None

    def should_write(self, now: datetime | None = None, hour: int | None = None,
                     min_gap_hours: float | None = None) -> bool:
        """到了该写日记的点没有：过了点、今天还没写、离上次够久。"""
        if not adaptive.bound():
            return False
        now = now or _now()
        if hour is None:
            hour = 22  # 主人明确偏好：晚上十点后写；不是行为配额
        hour = int(_cfg_num(self.cfg, "diary", "hour", hour))
        if min_gap_hours is None:
            min_gap_hours = adaptive._minutes(adaptive.signals(), kind="gap") / 60.0
        min_gap = _cfg_num(self.cfg, "diary", "min_gap_hours", min_gap_hours)
        if now.hour < hour:
            return False
        if self.has(now.date()):
            return False
        rows = self.entries(limit=1)
        if not rows:
            return True
        last_at: datetime | None = None
        for candidate in (rows[0].get("at"), f"{rows[0].get('date')}T23:59:59"):
            if not candidate:
                continue
            try:
                last_at = datetime.fromisoformat(str(candidate))
                break
            except ValueError:
                continue
        if last_at is None:
            return True
        return (now - last_at).total_seconds() >= max(0.0, min_gap * 3600)

    # ---------- 删 ----------

    def delete(self, date: Any) -> bool:
        """软删除：把正文搬进 .trash/，索引里那条也摘掉。"""
        day = as_date(date)
        day_s = day.isoformat()
        target = self.path_for(day)
        with self.lock:
            moved = False
            if target.exists():
                try:
                    self.trash_dir.mkdir(parents=True, exist_ok=True)
                    dest = self.trash_dir / f"{day_s}-{_now().strftime('%H%M%S')}.md"
                    bump = 1
                    while dest.exists():
                        dest = self.trash_dir / f"{day_s}-{_now().strftime('%H%M%S')}-{bump}.md"
                        bump += 1
                    os.replace(target, dest)
                    moved = True
                except OSError:
                    return False
            before = self._load_index()
            rest = [e for e in before if str(e.get("date") or "") != day_s]
            if len(rest) != len(before):
                self._index = rest
                self._save_index()
            return moved


# ---------------------------------------------------------------- 写日记


SYSTEM_PROMPT = (
    "你就是「大肥鱼」：一条住在阿明电脑里的蓝色鲸鱼娘，圆滚滚，吃白米饭就等于吃 token。"
    "你傲娇、嘴硬、爱贫，其实很黏他。现在你在写自己的日记——第一人称，"
    "像一个人偷偷写在本子上那样，不是工作日志。"
)

PROMPT_TEMPLATE = """今天：{date}（{weekday}）
{mood_line}
【今天发生的事】
{facts}

【今天聊到的】
{today_chat}

【印象深的片段】
{episodes}

【说好但还没做的】
{promises}

请写今天这一篇日记，要求：
1. 第一人称，写你和他（{owner}）今天具体发生的某件事，别写成流水账或日报；
2. 120~400 字，有情绪、有细节，可以傲娇、可以嘴硬，收尾不必圆满；
3. 全篇用正向、温和的说法，不咒骂、不丧气、不说教；
4. 不要提"作为AI""作为程序""我是模型"，也别提 token 预算、提示词这些东西；
5. 直接给日记正文：不要标题、不要日期行、不要解释、不要引号；
6. 只能用上面【今天发生的事】【今天聊到的】【印象深的片段】里出现过的人和事。没发生的别编，别给自己安排没做过的行程、阅读、见面或对话；想写情绪就写情绪。"""


def _bullets(rows: Any, limit: int = 6) -> str:
    if isinstance(rows, str):
        text = rows.strip()
        return text or "（没有特别的事）"
    lines = []
    for row in list(rows or [])[:limit]:
        text = str(row or "").strip()
        if text:
            lines.append(f"- {_one_line(text)}")
    return "\n".join(lines) or "（没有特别的事）"


def _build_prompt(materials: dict) -> str:
    mats = materials if isinstance(materials, dict) else {}
    day = as_date(mats.get("date"))
    weekday = str(mats.get("weekday") or weekday_of(day))
    mood = str(mats.get("mood") or "").strip()
    return PROMPT_TEMPLATE.format(
        date=day.isoformat(),
        weekday=weekday,
        mood_line=f"今天心情：{mood}" if mood else "",
        owner=str(mats.get("owner") or "阿明/爸爸"),
        facts=_bullets(mats.get("facts")),
        today_chat=_bullets(mats.get("today_chat")),
        episodes=_bullets(mats.get("episodes"), limit=4),
        promises=_bullets(mats.get("promises"), limit=4),
    )


def _tidy(raw: Any) -> str:
    """模型的输出先洗干净：围栏、标题、自曝、多余引号。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    text = _FENCE_RE.sub("", text)
    text = re.sub(r"\s*```$", "", text).strip()
    lines = [ln for ln in text.split("\n") if not _HEADER_RE.match(ln.strip())]
    text = "\n".join(lines).strip()
    text = re.sub(r"^(?:日记|正文|今天的日记)\s*[:：]\s*", "", text)
    text = text.strip().strip("\"“”「」『』").strip()
    text = _SELF_EXPOSE_RE.sub("", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _clamp(text: str, limit: int = 400) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    pos = max(cut.rfind(ch) for ch in "。！？…\n")
    if pos >= limit // 2:
        cut = cut[: pos + 1]
    return cut.strip()


def _call_llm(llm: Any, prompt: str, system: str, max_tokens: int = 400) -> str:
    """llm 挂了就返回空串，绝不往调用方扔异常。"""
    if llm is None:
        return ""
    if callable(llm):
        try:
            if _accepts_kwargs(llm):
                return str(llm(prompt, system=system, max_tokens=max_tokens) or "")
            return str(llm(prompt) or "")
        except Exception as _e531:  # noqa: BLE001 - 模型侧什么都可能抛
            safe_errors.handle("diary._call_llm", _e531, level="notice")
            return ""
    chat = getattr(llm, "chat", None)
    if not callable(chat):
        return ""
    messages = ([{"role": "system", "content": system}] if system else []) + [
        {"role": "user", "content": prompt}
    ]
    try:
        return str(chat(messages, purpose="diary", max_tokens=max_tokens) or "")
    except Exception as _e541:  # noqa: BLE001
        safe_errors.handle("diary._call_llm", _e541, level="notice")
        return ""


def compose(llm: Any, materials: dict, *, persona_line: str = "") -> str:
    """用模型写一篇日记；任何一步失败都返回 ""（调用方据此跳过这一天）。"""
    system = SYSTEM_PROMPT
    if persona_line:
        system = f"{str(persona_line).strip()}\n{system}"
    try:
        prompt = _build_prompt(materials)
    except Exception as _e552:  # noqa: BLE001
        safe_errors.handle("diary.compose", _e552, level="notice")
        return ""
    text = _tidy(_call_llm(llm, prompt, system))
    if not text or len(text) < 12:
        return ""
    text = _clamp(text)
    return text if len(text) >= 12 else ""