"""回合追踪器（Turn Trace）—— 让她每一句话都能被"回放"。

为什么要有这个：她有 91 个模块、每轮回复从十几个地方往提示词里塞东西
（人设、记忆、态度、心情、规划、B 站画面、天气、能力边界……）。
以前没人能回答"她这句话到底是怎么来的"，调她全靠猜。
这个模块在每一轮回复上挂一条链子，落一行 jsonl，控制台「回合回放」直接读。

一行一个 json（`data/traces/YYYY-MM-DD.jsonl`）：
    {
      "tid": "20261031-031522-a1b2", "at": "2026-10-31T03:15:22", "kind": "chat",
      "user": "在干嘛", "reply": "刚关了屏躺着呢", "speaker": "阿明",
      "ms": 3100, "prep_ms": 900, "llm_ms": 2100,
      "blocks": {"【你是谁】": 278, "【记忆】": 412, ...},       # 提示词每块占多少字符
      "sys_chars": 9055, "hist_chars": 1340, "total": 10395,
      "memories": "……这轮命中的记忆原文（最多 800 字）",
      "mood": "...", "attitude": "...", "plan": "...",
      "llm": {"prompt": 6714, "cache_hit": 4096, "completion": 118, "model": "deepseek-v4.1-flash"},
      "sys_ref": "3fa9c2d1",        # data/traces/sys/<ref>.txt 存着这轮真正发出去的人设全文
      "error": ""
    }

设计约束：
- 记录失败**绝不影响聊天**：全程 try/except，只打 warning。
- 没有 trace 上下文时所有钩子都是零成本的空操作（`current()` 返回 None）。
- 只留最近 14 天，人设全文按 sha1 去重存，重复的只写一次。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
# 2026-11-06：测试以前会往**真** data/traces 里写假回合（llm={}、reply 是
# tests 里的桩句子），控制台"回合回放"里全是她从没发过的消息。
# 现在认环境变量：跑测试时指到临时目录，正式运行照旧 data/traces。
DATA = Path(os.environ.get("FISH_TRACE_DIR") or (ROOT / "data" / "traces"))
SYS_DIR = DATA / "sys"

KEEP_DAYS = 14
MAX_TEXT = 500          # user/reply 落盘上限
MAX_MEMORY_TEXT = 800   # 记忆原文上限
MAX_BLOCKS = 60

_lock = threading.Lock()
_turn = threading.local()
_last_seq = 0


def _next_seq() -> int:
    """严格递增的回合序号：Windows 的 time_ns 精度可能只有十几毫秒，同一秒连开几轮会撞号。"""
    global _last_seq
    with _lock:
        seq = time.time_ns()
        if seq <= _last_seq:
            seq = _last_seq + 1
        _last_seq = seq
        return seq


# ---------------------------------------------------------------- 一层：Trace 对象
class Trace:
    """一轮回复的记账本。除 finish() 外都是攒在内存里。"""

    def __init__(self, kind: str = "chat", **meta: Any) -> None:
        now = datetime.now()
        self.kind = kind
        self.tid = f"{now:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"
        self.at = now.isoformat(timespec="seconds")
        self._t0 = now
        self.data: dict[str, Any] = {
            "tid": self.tid,
            "seq": _next_seq(),
            "at": self.at,
            "kind": kind,
            "user": "",
            "reply": "",
            "speaker": "",
            "ms": 0,
            "prep_ms": 0,
            "llm_ms": 0,
            "blocks": {},
            "sys_chars": 0,
            "hist_chars": 0,
            "total": 0,
            "memories": "",
            "mood": "",
            "attitude": "",
            "plan": "",
            "llm": {},
            "sys_ref": "",
            "error": "",
            "done": False,
        }
        for key, value in meta.items():
            self.data[key] = value

    # --- 攒数据 ---------------------------------------------------------
    def set(self, key: str, value: Any) -> "Trace":
        try:
            if key in ("user", "reply") and isinstance(value, str):
                value = value[:MAX_TEXT]
            self.data[key] = value
        except Exception as exc:  # noqa: BLE001
            _se.handle("turn_trace.py::Trace.set::1", exc, level="silent")
        return self

    def blocks(self, mapping: dict[str, Any] | None) -> "Trace":
        """提示词分块：`{块名: 字符数}`；`__memory__` 这个键放记忆原文。

        P3 之后 persona 会同时记"并块前的小块"和"并块后的大块"，这里优先存大块
        （小块是去重前的账，会重复计数）。
        """
        if not mapping:
            return self
        try:
            sizes: dict[str, int] = {}
            sections = mapping.get("__sections__")
            if isinstance(sections, list):
                self.data["sections"] = [str(x) for x in sections][:24]
            total = mapping.get("__total__")
            keep_only: set[str] | None = None
            if isinstance(total, int) and total > 0:
                try:
                    from . import prompt_lite
                    keep_only = {f"【{n}】" for n in prompt_lite.ORDER} | {"【开场】"}
                except Exception:  # noqa: BLE001
                    keep_only = None
            for name, value in list(mapping.items())[:MAX_BLOCKS]:
                if name == "__memory__":
                    self.data["memories"] = str(value or "")[:MAX_MEMORY_TEXT]
                    continue
                if str(name).startswith("__"):
                    continue
                if keep_only is not None and str(name) not in keep_only:
                    continue
                if isinstance(value, (int, float)):
                    sizes[str(name)] = int(value)
                elif isinstance(value, str):
                    sizes[str(name)] = len(value)
            self.data["blocks"] = sizes
            self.data["sys_chars"] = (
                int(total) if isinstance(total, int) and total > 0 else sum(sizes.values())
            )
        except Exception as exc:  # noqa: BLE001
            _se.handle("turn_trace.py::Trace.blocks::1", exc, level="silent")
        return self

    def llm(self, **kw: Any) -> "Trace":
        try:
            info = self.data.setdefault("llm", {})
            for key, value in kw.items():
                if value is not None:
                    info[key] = value
        except Exception as exc:  # noqa: BLE001
            _se.handle("turn_trace.py::Trace.llm::1", exc, level="silent")
        return self

    # --- 收尾 -----------------------------------------------------------
    def finish(
        self,
        reply: str = "",
        *,
        error: str = "",
        ms: int | None = None,
        **extra: Any,
    ) -> dict[str, Any] | None:
        if self.data.get("done"):
            return None
        self.data["done"] = True
        try:
            self.data["reply"] = (reply or "")[:MAX_TEXT]
            if error:
                self.data["error"] = str(error)[:600]
            for key, value in extra.items():
                if value not in (None, "", 0):
                    self.data[key] = value
            elapsed = (datetime.now() - self._t0).total_seconds()
            if ms is not None:
                self.data["ms"] = max(0, int(ms))
            elif not self.data.get("ms"):
                self.data["ms"] = int(elapsed * 1000)
            total = int(self.data.get("sys_chars") or 0) + int(self.data.get("hist_chars") or 0)
            if total:
                self.data["total"] = total
            entry = dict(self.data)
            entry.pop("done", None)
            _write(entry)
            return entry
        except Exception as exc:  # noqa: BLE001
            log.warning("回合追踪落盘失败：%s: %s", type(exc).__name__, exc)
            return None
        finally:
            if getattr(_turn, "current", None) is self:
                _turn.current = None


# ---------------------------------------------------------------- 二层：模块级钩子
def current() -> Trace | None:
    return getattr(_turn, "current", None)


def begin(kind: str = "chat", **meta: Any) -> Trace:
    """开一轮记账。上一轮没结账的（比如她压根没回）顺手按"没回"结掉。"""
    stale = getattr(_turn, "current", None)
    if stale is not None and not stale.data.get("done"):
        try:
            # 这一轮她压根没回，中途还可能隔了几十分钟：真实耗时不可知，
            # 记 0 并标 abandoned，别让空闲时间冒充"思考了 62 分钟"污染平均值。
            stale.finish("", error=stale.data.get("error") or "no_reply", ms=0, abandoned=True)
        except Exception as exc:  # noqa: BLE001
            _se.handle("turn_trace.py::begin::1", exc, level="silent")
    trace = Trace(kind=kind, **meta)
    _turn.current = trace
    return trace


def finish(reply: str = "", *, error: str = "", **extra: Any) -> dict[str, Any] | None:
    trace = current()
    if trace is None:
        return None
    return trace.finish(reply, error=error, **extra)


# 一条回合"没有话发出去"有三种，必须分开算，否则失败率永远是假的：
#   dismissed —— 她看过了，决定不说（睡觉时段 / 群里没点她 / 在回别人 / 出口拦下）。
#                这是**正常行为**，既不是成功也不是失败。
#   no_reply  —— 该说话，但一个字都没产出（模型空回、兜底也失败）。算失败。
#   abandoned —— 这一轮压根没结账就被下一轮顶掉了。这是**记账 bug**，目标恒为 0。
DISMISSED = "dismissed"
NO_REPLY = "no_reply"


def dismiss(why: str = "") -> dict[str, Any] | None:
    """这一轮她看过了、决定不说。

    2026-11-17：以前所有"决定不说"的分支都是裸 `return`，trace 开着不结账，
    被下一轮的 `begin()` 清算成 `no_reply`——于是面板上看起来"她天天失败"，
    实际是"她天天正常地选择不说话"。这个函数就是给那些分支用的。
    """
    trace = current()
    if trace is None:
        return None
    return trace.finish("", error=DISMISSED, dismissed=str(why or "")[:120])


def note(key: str, value: Any) -> None:
    trace = current()
    if trace is not None:
        trace.set(key, value)


def note_blocks(mapping: dict[str, Any] | None) -> None:
    trace = current()
    if trace is not None:
        trace.blocks(mapping)


def note_llm(**kw: Any) -> None:
    trace = current()
    if trace is not None:
        trace.llm(**kw)


def note_system_prompt(text: str) -> str:
    """把人设全文按内容去重存一份，返回引用（同一份内容只写一次）。"""
    raw = (text or "").encode("utf-8", "ignore")
    if not raw:
        return ""
    ref = hashlib.sha1(raw).hexdigest()[:16]
    try:
        SYS_DIR.mkdir(parents=True, exist_ok=True)
        target = SYS_DIR / f"{ref}.txt"
        if not target.exists():
            tmp = target.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(target)
    except Exception as exc:  # noqa: BLE001
        log.warning("人设全文存档失败：%s", exc)
        return ""
    trace = current()
    if trace is not None:
        trace.set("sys_ref", ref)
    return ref


# ---------------------------------------------------------------- 三层：落盘与读取
def _day_file(day: str | None = None) -> Path:
    stamp = str(day) if day else f"{datetime.now():%Y-%m-%d}"
    return DATA / f"{stamp}.jsonl"


def _write(entry: dict[str, Any]) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    line = json.dumps(entry, ensure_ascii=False)
    with _lock:
        with _day_file().open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def _read_day(day: str) -> list[dict[str, Any]]:
    path = _day_file(day)
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except Exception:  # noqa: BLE001
                continue
    except Exception as exc:  # noqa: BLE001
        log.warning("读回合追踪失败 %s：%s", path.name, exc)
    return rows


def recent(limit: int = 60, day: str | None = None, q: str = "") -> list[dict[str, Any]]:
    """最近的回合，新的在前。`q` 在 user/reply 里做子串过滤。"""
    limit = max(1, min(int(limit or 60), 500))
    days = [day] if day else [
        f"{(datetime.now() - timedelta(days=i)):%Y-%m-%d}" for i in range(0, 4)
    ]
    rows: list[dict[str, Any]] = []
    for name in days:
        rows.extend(_read_day(name))
        if len(rows) >= limit:
            break
    # 同一秒内的多轮靠 seq 分先后（at 只到秒，稳定排序会把新的排到后面）
    rows.sort(key=lambda r: (str(r.get("at") or ""), int(r.get("seq") or 0)), reverse=True)
    if q:
        needle = q.strip().lower()
        rows = [
            r for r in rows
            if needle in str(r.get("user") or "").lower()
            or needle in str(r.get("reply") or "").lower()
        ]
    return rows[:limit]


def get(tid: str) -> dict[str, Any] | None:
    tid = str(tid or "").strip()
    if not tid:
        return None
    day = tid[:8]
    day = f"{day[:4]}-{day[4:6]}-{day[6:8]}" if len(day) == 8 and day.isdigit() else ""
    for row in recent(limit=500, day=day or None):
        if str(row.get("tid")) == tid:
            return row
    return None


def system_prompt(ref: str) -> str:
    ref = str(ref or "").strip()
    if not ref or not ref.isalnum():
        return ""
    path = SYS_DIR / f"{ref}.txt"
    try:
        return path.read_text(encoding="utf-8") if path.exists() else ""
    except Exception:  # noqa: BLE001
        return ""


def _answered(row: dict[str, Any]) -> bool:
    """这一轮她真的回了话（用于平均值，别把没回的空壳算进来）。"""
    if row.get("abandoned"):
        return False
    err = str(row.get("error") or "")
    if err and err != "no_reply":
        return False
    return bool(str(row.get("reply") or "").strip())


def stats(days: int = 7) -> dict[str, Any]:
    """面板顶部那几个数：多少轮、平均耗时、命中率、各类块的平均字符、每天走势。"""
    out: dict[str, Any] = {
        "days": days, "turns": 0, "answered": 0, "by_kind": {}, "avg_ms": 0,
        "avg_total": 0, "cache_hit": 0, "prompt": 0, "cache_rate": 0.0,
        "blocks": {}, "by_day": [],
    }
    span = max(1, min(int(days or 1), 30))
    rows: list[dict[str, Any]] = []
    per_day: dict[str, dict[str, Any]] = {}
    for i in range(span):
        day = f"{(datetime.now() - timedelta(days=i)):%Y-%m-%d}"
        day_rows = _read_day(day)
        rows.extend(day_rows)
        day_prompt = sum(int((r.get("llm") or {}).get("prompt") or 0) for r in day_rows)
        day_done = sum(int((r.get("llm") or {}).get("completion") or 0) for r in day_rows)
        per_day[day] = {
            "day": day,
            "turns": len(day_rows),
            "answered": sum(1 for r in day_rows if _answered(r)),
            "total": sum(int(r.get("total") or 0) for r in day_rows),
            "prompt": day_prompt,
            "completion": day_done,
            "tokens": day_prompt + day_done,
            "cache_hit": sum(int((r.get("llm") or {}).get("cache_hit") or 0) for r in day_rows),
        }
    out["by_day"] = [per_day[d] for d in sorted(per_day)]
    out["turns"] = len(rows)
    if not rows:
        return out
    by_kind: dict[str, int] = {}
    ms = total = prompt = hit = 0
    answered = 0
    block_sum: dict[str, int] = {}
    for row in rows:
        kind = str(row.get("kind") or "chat")
        by_kind[kind] = by_kind.get(kind, 0) + 1
        total += int(row.get("total") or 0)
        info = row.get("llm") or {}
        prompt += int(info.get("prompt") or 0)
        hit += int(info.get("cache_hit") or 0)
        for name, size in (row.get("blocks") or {}).items():
            block_sum[name] = block_sum.get(name, 0) + int(size or 0)
        if _answered(row):
            answered += 1
            spark = int(row.get("ms") or 0)
            if 0 < spark < 600000:      # 超过 10 分钟的不算真实耗时（多半是跨轮闲置）
                ms += spark
    count = len(rows)
    out["by_kind"] = by_kind
    out["answered"] = answered
    out["avg_ms"] = int(ms / answered) if answered else 0
    out["avg_total"] = int(total / count)
    out["prompt"] = prompt
    out["cache_hit"] = hit
    out["cache_rate"] = round(hit / prompt, 3) if prompt else 0.0
    out["blocks"] = {k: int(v / count) for k, v in sorted(block_sum.items(), key=lambda kv: -kv[1])[:24]}
    return out


def quality(days: int = 1, *, day: str | None = None) -> dict[str, Any]:
    """「她今天状态好不好」——面板质量卡的数据源。

    与 `stats()` 的区别：stats 关心"提示词多大、缓存命中多少"，
    这个只关心**能不能正常说话**，并且把三种"没说话"分开算：
      dismissed  看过了决定不说（正常）
      no_reply   该说没说出去（失败）
      abandoned  没结账（记账 bug，目标 0）
    """
    span = max(1, min(int(days or 1), 30))
    rows: list[dict[str, Any]] = []
    if day:
        rows = _read_day(day)
    else:
        for i in range(span):
            rows.extend(_read_day(f"{(datetime.now() - timedelta(days=i)):%Y-%m-%d}"))

    out: dict[str, Any] = {
        "days": span, "turns": 0, "answered": 0,
        "dismissed": 0, "no_reply": 0, "abandoned": 0, "other_error": 0,
        "empty_rate": 0.0, "dismiss_rate": 0.0, "abandon_rate": 0.0,
        "fallback_hits": 0, "median_ms": 0, "p90_ms": 0,
        "avg_chars": 0.0, "comma_rate": 0.0, "kaomoji_rate": 0.0,
    }
    if not rows:
        return out

    # 兜底话术命中：她说的每句都是正常话，出现这些句子就是上游出过事
    try:
        from .speech_out import HONEST_STALLS
        stall_markers = tuple(HONEST_STALLS)
    except Exception:  # noqa: BLE001
        stall_markers = ()
    import re as _re
    kaomoji = _re.compile(r"[（(][^）)]{0,12}[°´｀・ω・ﾟ▽╥╯╰﹏´｀][^）)]{0,12}[）)]|[≧≦╥╯╰▽ω]")

    answered_ms: list[int] = []
    lengths: list[int] = []
    commas = 0
    kaos = 0
    for row in rows:
        err = str(row.get("error") or "")
        reply = str(row.get("reply") or "")
        if row.get("abandoned") or err == "abandoned":
            out["abandoned"] += 1
        elif err == DISMISSED:
            out["dismissed"] += 1
        elif err:
            out["no_reply"] += 1
        elif not reply.strip():
            out["no_reply"] += 1
        else:
            out["answered"] += 1
            spark = int(row.get("ms") or 0)
            if 0 < spark < 600000:
                answered_ms.append(spark)
            lengths.append(len(reply))
            if any(ch in reply for ch in "，,"):
                commas += 1
            if kaomoji.search(reply):
                kaos += 1
        if reply and stall_markers and any(reply.strip().startswith(m[:6]) for m in stall_markers):
            out["fallback_hits"] += 1

    total = len(rows)
    out["turns"] = total
    out["empty_rate"] = round(out["no_reply"] / total, 3) if total else 0.0
    out["dismiss_rate"] = round(out["dismissed"] / total, 3) if total else 0.0
    out["abandon_rate"] = round(out["abandoned"] / total, 3) if total else 0.0
    if answered_ms:
        answered_ms.sort()
        out["median_ms"] = int(answered_ms[len(answered_ms) // 2])
        out["p90_ms"] = int(answered_ms[min(len(answered_ms) - 1, int(len(answered_ms) * 0.9))])
    n = len(lengths) or 1
    out["avg_chars"] = round(sum(lengths) / n, 1) if lengths else 0.0
    out["comma_rate"] = round(commas / n, 3) if lengths else 0.0
    out["kaomoji_rate"] = round(kaos / n, 3) if lengths else 0.0
    return out


def prune(days: int = KEEP_DAYS) -> int:
    """删掉太旧的日文件与没人引用的人设全文。返回删了几个文件。"""
    removed = 0
    cutoff = datetime.now() - timedelta(days=max(1, int(days or KEEP_DAYS)))
    try:
        for path in DATA.glob("*.jsonl"):
            try:
                stamp = datetime.strptime(path.stem, "%Y-%m-%d")
            except Exception:  # noqa: BLE001
                continue
            if stamp < cutoff:
                path.unlink(missing_ok=True)
                removed += 1
        if SYS_DIR.exists():
            keep: set[str] = set()
            for path in DATA.glob("*.jsonl"):
                for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                    try:
                        keep.add(str(json.loads(line).get("sys_ref") or ""))
                    except Exception:  # noqa: BLE001
                        continue
            for path in SYS_DIR.glob("*.txt"):
                if path.stem not in keep:
                    path.unlink(missing_ok=True)
                    removed += 1
    except Exception as exc:  # noqa: BLE001
        log.warning("清理回合追踪失败：%s", exc)
    return removed