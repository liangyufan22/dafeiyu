# -*- coding: utf-8 -*-
"""约定与纪念日账本。

她和他之间那些"说好的事"和"要记着的日子"，都存在一个文件里：

    data/life_ledger.json
      {"items": [ {...}, ... ], "rev": 3}

三种条目（`KINDS`）：

- `promise`     约定 —— 答应下来的、还欠着的事
- `anniversary` 纪念日 —— 每年都会回来的那一天（expire_stale 不碰它）
- `plan`        计划 —— 打算去做的事

状态（`STATUS`）：`open` / `done` / `dropped`。

几个取舍：

- 所有写盘都是 tmp + os.replace；`rev` 每次写 +1，方便以后做增量同步。
- 文件坏了（坏 JSON / 不是 dict）就先搬成 `.bak-broken-<ts>`，再从空账本起步——
  宁可丢一次索引，也不要让她因为一个坏字节彻底记不住约定。
- `due` 解析失败一律当"没有 due"，绝不抛异常：聊天文本里什么写法都有。
- 这个模块只管存和查；"该不该在这儿提一句"是调用方（提示词/persona）的事。
"""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import date as _date
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

KINDS = ("promise", "anniversary", "plan")
STATUS = ("open", "done", "dropped")

KIND_LABELS = {"promise": "约定", "anniversary": "纪念日", "plan": "计划"}
KIND_ALIASES = {
    "promise": "promise", "约定": "promise", "答应": "promise", "承诺": "promise", "约好的": "promise",
    "anniversary": "anniversary", "纪念日": "anniversary", "节日": "anniversary", "生日": "anniversary",
    "plan": "plan", "计划": "plan", "打算": "plan", "安排": "plan",
}

DEFAULT_DAYS = 7
CONTEXT_HEADER = "【你俩的约定与日子】"

_DATE_FULL = re.compile(r"(\d{4})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*[日号]?")
_DATE_MD = re.compile(r"^(\d{1,2})\s*[-/月]\s*(\d{1,2})\s*[日号]?$")
_TIME_HM = re.compile(r"(?:[ T]|^)(\d{1,2})\s*[:：]\s*(\d{2})")

_WEEK_CHARS = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6, "七": 6}

# 从聊天文本里抽候选用的词表（宁可漏，不要瞎记）
_PROMISE_VERB = re.compile(r"(约好|说好|讲好|答应|保证|拉勾|一言为定|约定|许下|欠你|得赔你)")
_ANNIV_WORD = re.compile(r"(第一次|头一次|周年|纪念日|过生日|认识你|认识他|在一起|领养)")
_PLAN_VERB = re.compile(r"(打算|计划|准备|想要|想去|要去|得去|该去|回头去)")
_TIME_WORD = re.compile(
    r"(大后天|后天|明天|明日|明晚|今天|今日|今晚|下下周[一二三四五六日天]|下周[一二三四五六日天]"
    r"|本周[一二三四五六日天]|这周[一二三四五六日天]|周[一二三四五六日天]|星期[一二三四五六日天]"
    r"|下下个月|下个月\d{1,2}[日号]?|下个月|下下周|下周|本周|这周|周末"
    r"|\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日号]?"
    r"|\d{1,2}月\d{1,2}[日号]?)"
)
_LEAD_NOISE = re.compile(r"^(?:对了|那个|话说|诶|哎|嗯|所以|然后|而且|还有|我们|咱们|你|我)\s*[,，、]?\s*")
# 计划类必须是"他自己许下的事"，不是"他问我几点睡"——以前把问句也记成计划，
# 两天后她还在问"11月7日（已经过了2天）计划：你今晚打算几点睡"（阿明：很烦）。
_ASK_WORD = re.compile(r"(几点|几号|哪天|了吗|吗|呢|嘛|[?？])")


# ---------------------------------------------------------------- 小工具


def _now() -> datetime:
    return datetime.now()


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _normal(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?~～：:；;“”\"'（）()【】\[\]]", "", str(text or "")).lower()


def _grams(text: str) -> set[str]:
    clean = _normal(text)
    if len(clean) < 2:
        return {clean} if clean else set()
    return {clean[i : i + 2] for i in range(len(clean) - 1)}


def _similar(a: str, b: str) -> bool:
    na, nb = _normal(a), _normal(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if len(na) > 3 and len(nb) > 3 and (na in nb or nb in na):
        return abs(len(na) - len(nb)) <= max(6, int(max(len(na), len(nb)) * 0.5))
    ta, tb = _grams(a), _grams(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / len(ta | tb) >= 0.72


def norm_kind(kind: Any) -> str:
    """认英文键，也认「约定/纪念日/计划」；认不出就报错，别静默存个废条目。"""
    key = str(kind or "").strip()
    hit = KIND_ALIASES.get(key) or KIND_ALIASES.get(key.lower())
    if not hit:
        raise ValueError(f"不认识的条类型：{kind!r}（只认 {KINDS}）")
    return hit


def norm_status(status: Any) -> str:
    key = str(status or "").strip().lower()
    alias = {"进行中": "open", "待办": "open", "完成": "done", "已完成": "done",
             "算了": "dropped", "放弃": "dropped", "取消": "dropped"}
    key = alias.get(key, key)
    if key not in STATUS:
        raise ValueError(f"不认识的状态：{status!r}（只认 {STATUS}）")
    return key


def parse_due(value: Any, now: datetime | None = None) -> str:
    """把各种 due 写法收成 "YYYY-MM-DD" 或 "YYYY-MM-DD HH:MM"；认不出就 ""。"""
    text = str(value or "").strip()
    if not text:
        return ""
    now = now or _now()
    text = text.replace("点", ":").replace("时", ":").replace("：", ":")
    full = _DATE_FULL.search(text)
    if full:
        try:
            day = _date(int(full.group(1)), int(full.group(2)), int(full.group(3)))
        except ValueError:
            return ""
        return day.isoformat() + _hm_suffix(text)
    md = _DATE_MD.match(text)
    if md:
        try:
            day = _date(now.year, int(md.group(1)), int(md.group(2)))
        except ValueError:
            return ""
        if day < now.date():  # 「10月29日」在 10 月 31 日说起，指的是明年
            try:
                day = day.replace(year=day.year + 1)
            except ValueError:
                return ""
        return day.isoformat() + _hm_suffix(text)
    rel = _relative_day(text, now)
    if rel is not None:
        return rel.isoformat() + _hm_suffix(text)
    return ""


def _hm_suffix(text: str) -> str:
    hit = _TIME_HM.search(text)
    if not hit:
        return ""
    hour, minute = int(hit.group(1)), int(hit.group(2))
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return f" {hour:02d}:{minute:02d}"
    return ""


def _relative_day(text: str, now: datetime) -> _date | None:
    today = now.date()
    if re.search(r"(大后天)", text):
        return today + timedelta(days=3)
    if re.search(r"(后天)", text):
        return today + timedelta(days=2)
    if re.search(r"(明天|明日|明晚)", text):
        return today + timedelta(days=1)
    if re.search(r"(今天|今日|今晚|今早)", text):
        return today
    monday = today - timedelta(days=today.weekday())
    hit = re.search(r"(下下周|下周|本周|这周|周|星期)\s*([一二三四五六日天七])", text)
    if hit:
        prefix, char = hit.group(1), hit.group(2)
        target = _WEEK_CHARS.get(char, 6)
        if prefix == "下下周":
            return monday + timedelta(days=14 + target)
        if prefix == "下周":
            return monday + timedelta(days=7 + target)
        if prefix in ("本周", "这周", "周", "星期"):
            candidate = monday + timedelta(days=target)
            if candidate < today and prefix in ("周", "星期"):
                candidate += timedelta(days=7)
            return candidate
    # 没有星期几的粗略说法：下周末 / 周末 / 下周 / 这周 / 下个月
    if re.search(r"下下个?周?末", text):
        return monday + timedelta(days=19)
    if re.search(r"下个?周?末", text):
        return monday + timedelta(days=12)
    if re.search(r"周末", text):
        return today + timedelta(days=(5 - today.weekday()) % 7)
    if re.search(r"下下周", text):
        return monday + timedelta(days=14)
    if re.search(r"下周|下星期", text):
        return monday + timedelta(days=7)
    if re.search(r"本周|这周", text):
        return monday + timedelta(days=6)
    if re.search(r"下下个月", text):
        month, year = _shift_month(now.year, now.month, 2)
        return _safe_date(year, month, 1)
    if re.search(r"下个月", text):
        month, year = _shift_month(now.year, now.month, 1)
        return _safe_date(year, month, 1)
    hit = re.search(r"下个月\s*(\d{1,2})\s*[日号]?", text)
    if hit:
        month, year = _shift_month(now.year, now.month, 1)
        return _safe_date(year, month, int(hit.group(1)))
    return None


def _shift_month(year: int, month: int, step: int) -> tuple[int, int]:
    index = (year * 12 + month - 1) + step
    return index % 12 + 1, index // 12


def _safe_date(year: int, month: int, day: int) -> _date | None:
    try:
        return _date(year, month, day)
    except ValueError:
        return None


def _due_date(value: Any) -> _date | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace(" ", "T")).date()
    except ValueError as exc:
        _se.handle("life_ledger.py::_due_date::1", exc, level="log")
    hit = _DATE_FULL.search(text)
    if hit:
        try:
            return _date(int(hit.group(1)), int(hit.group(2)), int(hit.group(3)))
        except ValueError:
            return None
    return None


def _md(day: _date) -> str:
    return f"{day.month}月{day.day}日"


def _effective_due(row: dict, today: _date) -> _date | None:
    """这一条在"日子"意义上最近的那个 due。

    纪念日是每年回来的：不拿原日期算差值，而是取"今天或之后的那一次"。
    所以纪念日永远不会变成"已经过了 365 天"，也不会进 overdue。
    """
    due = _due_date(row.get("due"))
    if due is None:
        return None
    if row.get("kind") != "anniversary":
        return due
    for year in (today.year, today.year + 1):
        try:
            occurrence = due.replace(year=year)
        except ValueError:  # 2 月 29 日这种
            occurrence = _date(year, 3, 1)
        if occurrence >= today:
            return occurrence
    return due


def _cfg_section(cfg: Any, name: str) -> dict:
    if not isinstance(cfg, dict):
        return {}
    bot = cfg.get("bot")
    if isinstance(bot, dict) and isinstance(bot.get(name), dict):
        return bot[name]
    if isinstance(cfg.get(name), dict):
        return cfg[name]
    return cfg


# ---------------------------------------------------------------- 账本


class Ledger:
    """约定 / 纪念日 / 计划的账本。root = 项目 data 目录。"""

    def __init__(self, root: str | Path, cfg: Any = None):
        self.root = Path(root)
        self.path = self.root / "life_ledger.json"
        self.cfg = cfg if isinstance(cfg, dict) else {}
        self.lock = threading.RLock()
        self.data = self._load()

    # ---------- 落盘 ----------

    def _backup_broken(self) -> None:
        stamp = _now().strftime("%Y%m%d-%H%M%S")
        target = self.path.with_name(self.path.name + f".bak-broken-{stamp}")
        try:
            os.replace(self.path, target)
        except OSError as exc:
            _se.handle("life_ledger.py::Ledger._backup_broken::1", exc, level="log")

    def _load(self) -> dict:
        empty = {"items": [], "rev": 0}
        if not self.path.exists():
            return empty
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            self._backup_broken()
            return empty
        if not isinstance(data, dict):
            self._backup_broken()
            return empty
        raw_items = data.get("items")
        items: list[dict] = []
        if isinstance(raw_items, list):
            for row in raw_items:
                item = self._normalize_item(row)
                if item is not None:
                    items.append(item)
        try:
            rev = int(data.get("rev") or 0)
        except (TypeError, ValueError):
            rev = 0
        return {"items": items, "rev": rev}

    @staticmethod
    def _normalize_item(row: Any) -> dict | None:
        if not isinstance(row, dict):
            return None
        text = str(row.get("text") or "").strip()
        if not text:
            return None
        kind = KIND_ALIASES.get(str(row.get("kind") or "").strip(), "promise")
        status = str(row.get("status") or "open").strip()
        if status not in STATUS:
            status = "open"
        stamp = str(row.get("created_at") or _now().isoformat(timespec="seconds"))
        return {
            "id": str(row.get("id") or f"lb-{uuid.uuid4().hex[:10]}"),
            "kind": kind,
            "text": text,
            "due": str(row.get("due") or ""),
            "who": str(row.get("who") or "阿明"),
            "notes": str(row.get("notes") or ""),
            "source": str(row.get("source") or ""),
            "status": status,
            "created_at": stamp,
            "updated_at": str(row.get("updated_at") or stamp),
        }

    def _save(self) -> None:
        payload = json.dumps(self.data, ensure_ascii=False, indent=1)
        _atomic_write(self.path, payload + "\n")

    def _bump(self) -> None:
        try:
            self.data["rev"] = int(self.data.get("rev") or 0) + 1
        except (TypeError, ValueError):
            self.data["rev"] = 1
        self._save()

    # ---------- 内部查找 ----------

    def _rows(self) -> list[dict]:
        return self.data.setdefault("items", [])

    def _find_by_id(self, item_id: Any) -> dict | None:
        key = str(item_id or "").strip()
        if not key:
            return None
        return next((r for r in self._rows() if str(r.get("id")) == key), None)

    def _find_duplicate(self, kind: str, text: str) -> dict | None:
        for row in self._rows():
            if row.get("kind") != kind or row.get("status") == "dropped":
                continue
            if _similar(row.get("text"), text):
                return row
        return None

    def _open(self) -> list[dict]:
        return [dict(r) for r in self._rows() if r.get("status") == "open"]

    # ---------- 写 ----------

    def add(
        self,
        kind: str,
        text: str,
        *,
        due: str | None = None,
        who: str = "阿明",
        notes: str = "",
        source: str = "",
    ) -> dict:
        """记一条；同 kind + 近似文本视为同一条，返回原条并标 duplicate=True。"""
        kind_key = norm_kind(kind)
        body = str(text or "").strip()
        if not body:
            return {}
        with self.lock:
            dup = self._find_duplicate(kind_key, body)
            if dup is not None:
                out = dict(dup)
                out["duplicate"] = True
                return out
            stamp = _now().isoformat(timespec="seconds")
            item = {
                "id": f"lb-{uuid.uuid4().hex[:10]}",
                "kind": kind_key,
                "text": body,
                "due": parse_due(due),
                "who": str(who or "阿明"),
                "notes": str(notes or ""),
                "source": str(source or ""),
                "status": "open",
                "created_at": stamp,
                "updated_at": stamp,
            }
            self._rows().append(item)
            self._bump()
            return dict(item)

    def mark(self, item_id: str, status: str) -> dict | None:
        status_key = norm_status(status)
        with self.lock:
            row = self._find_by_id(item_id)
            if row is None:
                return None
            stamp = _now().isoformat(timespec="seconds")
            row["status"] = status_key
            row["updated_at"] = stamp
            if status_key == "done":
                row["done_at"] = stamp
            else:
                row.pop("done_at", None)
            self._bump()
            return dict(row)

    def update(self, item_id: str, **fields: Any) -> dict | None:
        """改一条的字段；认不出的字段忽略，`due` 重新解析，状态/类型要合法。"""
        allowed = {"text", "kind", "due", "who", "notes", "source", "status"}
        with self.lock:
            row = self._find_by_id(item_id)
            if row is None:
                return None
            patch = {k: v for k, v in fields.items() if k in allowed}
            if not patch:
                return dict(row)
            if "kind" in patch:
                row["kind"] = norm_kind(patch.pop("kind"))
            if "status" in patch:
                row["status"] = norm_status(patch.pop("status"))
            if "text" in patch:
                body = str(patch.pop("text") or "").strip()
                if body:
                    row["text"] = body
            if "due" in patch:
                row["due"] = parse_due(patch.pop("due"))
            for key in ("who", "notes", "source"):
                if key in patch:
                    row[key] = str(patch.pop(key) or "")
            row["updated_at"] = _now().isoformat(timespec="seconds")
            self._bump()
            return dict(row)

    def expire_stale(self, now: datetime | None = None, days: int = 60) -> int:
        """超期太久还 open 的降级 dropped；纪念日不降级（每年都要回来）。"""
        now = now or _now()
        try:
            keep = max(1, int(days))
        except (TypeError, ValueError):
            keep = 60
        cutoff = now.date() - timedelta(days=keep)
        changed = 0
        with self.lock:
            for row in self._rows():
                if row.get("status") != "open" or row.get("kind") == "anniversary":
                    continue
                due = _due_date(row.get("due"))
                if due is None or due >= cutoff:
                    continue
                row["status"] = "dropped"
                row["updated_at"] = now.isoformat(timespec="seconds")
                changed += 1
            if changed:
                self._bump()
        return changed

    # ---------- 读 ----------

    def items(self, status: str | None = None) -> list[dict]:
        rows = [dict(r) for r in self._rows()]
        if status:
            key = norm_status(status)
            rows = [r for r in rows if r.get("status") == key]
        return sorted(rows, key=_sort_key)

    def upcoming(self, now: datetime | None = None, days: int = DEFAULT_DAYS) -> list[dict]:
        """due 落在今天 ~ N 天内的（含两端），只看 open。"""
        now = now or _now()
        try:
            span = max(0, int(days))
        except (TypeError, ValueError):
            span = DEFAULT_DAYS
        today = now.date()
        out = []
        for row in self._open():
            due = _effective_due(row, today)
            if due is None:
                continue
            if 0 <= (due - today).days <= span:
                out.append(row)
        return sorted(out, key=_sort_key)

    def overdue(self, now: datetime | None = None) -> list[dict]:
        now = now or _now()
        today = now.date()
        out = []
        for row in self._open():
            due = _effective_due(row, today)  # 纪念日取的是下一次，永远不算过期
            if due is not None and due < today:
                out.append(row)
        return sorted(out, key=_sort_key)

    def today(self, now: datetime | None = None) -> list[dict]:
        """今天到期的；纪念日按「月-日」每年回来一次。"""
        now = now or _now()
        today = now.date()
        out = []
        for row in self._open():
            if _effective_due(row, today) == today:
                out.append(row)
        return sorted(out, key=_sort_key)

    def find(self, keyword: str) -> list[dict]:
        needle = _normal(keyword)
        if not needle:
            return []
        out = []
        for row in self._rows():
            hay = " ".join(str(row.get(k) or "") for k in ("text", "notes", "who", "source"))
            if needle in _normal(hay):
                out.append(dict(row))
        return sorted(out, key=_sort_key)

    def context(
        self,
        now: datetime | None = None,
        *,
        max_items: int = 4,
        days: int = DEFAULT_DAYS,
    ) -> str:
        "给提示词的一块：只列 open、按日子由近到远；没东西就空串。",
        now = now or _now()
        try:
            max_items = max(1, int(max_items))
            span = max(0, int(days))
        except (TypeError, ValueError):
            max_items, span = 4, DEFAULT_DAYS
        today = now.date()
        rows = []
        skipped_overdue = 0
        for row in self._open():
            due = _effective_due(row, today)
            if due is None:
                continue
            delta = (due - today).days
            if delta < 0:
                # 过期的事不进常驻提示词：她还欠着，但不该每天拿出来念。
                # 他问起来时 `/账本` 和 `ledger.overdue()` 还看得到。
                skipped_overdue += 1
                continue
            if delta <= span:
                rows.append((0, delta, due.isoformat(), row, delta, due))
        if not rows:
            return ""
        rows.sort(key=lambda t: (t[0], t[1], t[2]))
        lines = [CONTEXT_HEADER]
        for _bucket, _abs, _due_s, row, delta, due in rows[:max_items]:
            label = KIND_LABELS.get(row.get("kind"), str(row.get("kind") or "事"))
            if delta == 0:
                when = "今天"
            elif delta == 1:
                when = "明天"
            elif delta > 1:
                when = f"{delta}天后"
            else:
                when = f"已经过了{-delta}天"
            lines.append(f"- {_md(due)}（{when}）{label}：{str(row.get('text') or '').strip()}")
        return "\n".join(lines)

    def stats(self, now: datetime | None = None) -> dict:
        """一句话体检用的计数（面板/命令都方便）。"""
        rows = self._rows()
        return {
            "total": len(rows),
            "open": sum(1 for r in rows if r.get("status") == "open"),
            "done": sum(1 for r in rows if r.get("status") == "done"),
            "dropped": sum(1 for r in rows if r.get("status") == "dropped"),
            "today": len(self.today(now)),
            "overdue": len(self.overdue(now)),
            "rev": self.data.get("rev", 0),
        }

    # ---------- 从聊天里认候选 ----------

    def from_text(self, text: str, now: datetime | None = None) -> list[dict]:
        """从聊天里抠「约定 / 纪念日」候选。只返回，不写账本（写不写由人决定）。"""
        now = now or _now()
        raw = str(text or "")
        if not raw.strip():
            return []
        chunks = [c.strip() for c in re.split(r"[。！？!?；;\n]", raw)]
        out: list[dict] = []
        seen: set[str] = set()
        for chunk in chunks:
            chunk = chunk.strip(" ，,、~～…\"“”'‘’（）()")
            if len(chunk) < 4 or len(chunk) > 80:
                continue
            time_word = _TIME_WORD.search(chunk)
            kind = ""
            if _PROMISE_VERB.search(chunk) and time_word:
                kind = "promise"
            elif _ANNIV_WORD.search(chunk):
                kind = "anniversary"
            elif _PLAN_VERB.search(chunk) and time_word and _is_commitment(chunk):
                kind = "plan"
            if not kind:
                continue
            body = _LEAD_NOISE.sub("", chunk).strip(" ，,、~～…")
            if len(body) < 3:
                continue
            key = _normal(body)
            if key in seen:
                continue
            seen.add(key)
            due = parse_due(time_word.group(0), now) if time_word else ""
            dup = self._find_duplicate(kind, body) is not None
            out.append({
                "kind": kind,
                "text": body[:60],
                "due": due,
                "who": "阿明",
                "notes": "",
                "source": "聊天",
                "duplicate": dup,
            })
            if len(out) >= 5:
                break
        return out


def _is_commitment(chunk: str) -> bool:
    """像"他自己定下的计划"（有第一人称或带对方的事 + 不带疑问）。

    2026-11-10 放宽了一点：中文常说"下周准备带你去吃那家面"，主语是省略掉的，
    只认"我/俺/咱"会把这种真计划漏掉。所以第一人称允许省略，但必须带
    "带/陪/给/接/请 + 你"这种"为她/为他做点什么"的动作；而
    "你今晚打算几点睡"这种**问句**一律不算（`_ASK_WORD` 挡住）。
    """
    value = str(chunk or "")
    if not value:
        return False
    if _ASK_WORD.search(value):
        return False
    if re.search(r"(我|俺|咱)", value):
        return True
    return bool(re.search(r"(带|陪|给|接|请|帮|送)(你|他|她)", value))


def _sort_key(row: dict) -> tuple[str, str, str]:
    """有 due 的按日子升序在前，没 due 的垫底。"""
    due = str(row.get("due") or "")
    return (due or "9999-99-99", str(row.get("created_at") or ""), str(row.get("id") or ""))