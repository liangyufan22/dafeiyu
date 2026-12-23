"""规则名片（2026-11-14 C-2 的 B 版）。

阿明的原话：「91% 的人一个字都没有」——因为批量提炼要先猜"谁值得学"，猜错了白花，
没猜到的永远是空的。所以补一层**不用模型**的名片：只要她见过这人说话，就有一条。

三条硬规矩（这是"不像客服"的关键）：

1. **她自己的口吻**：说"我见过她在「某某群」说话"，不说"该用户发言 87 条"。
2. **只写真实发生过的事**：时间来自 `last_seen`，原话来自 `data/memory/people/<qq>.jsonl`
   的 `text`（`PeopleMemory.observe()` 落盘前已经 `mask_sensitive` 过），群名来自 profile。
   一条编的都不许有。
3. **一个评价词都不给**：不写"热心/健谈/看起来/应该是"——那些只能等她真跟这人聊过
   （`lazy` 或 `learn` 出印象）才配说。

用法：`people.context()` 在 `impression` 为空时拿它兜底；`/他是谁` 也用它。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

# 评价词表：只要出现在候选句里就整句丢掉（宁可只说"见过"，也不给她贴标签）
_JUDGE_WORDS = (
    "热心", "健谈", "活泼", "开朗", "内向", "腼腆", "看起来", "应该是", "估计",
    "可能", "似乎", "好像", "感觉", "应该", "肯定", "一定", "大约", "估计是",
    "很有", "非常", "特别", "十分", "挺", "有点",
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

_QUOTE_MAX = 22


def _data_root(path: Path | str) -> Path:
    """PeopleMemory.dir 是 `data/memory`（它自己拼 memory），而 state.json 在 `data/`。

    这里往上找一层：谁手里有 state.json 谁就是数据根。
    """
    root = Path(path)
    if (root / "state.json").exists():
        return root
    parent = root.parent
    if (parent / "state.json").exists() or (parent / "memory").is_dir():
        return parent
    return root


def _rel_time(ts: str, now: datetime | None = None) -> str:
    """把 ISO 时间说成人话：今天下午/昨天晚上/三天前/上周。"""
    now = now or datetime.now()
    try:
        when = datetime.fromisoformat(str(ts))
    except (TypeError, ValueError):
        return ""
    delta = now - when
    minutes = delta.total_seconds() / 60.0
    if minutes < 0:
        return ""
    if minutes < 10:
        return "刚才"
    if minutes < 60:
        return "刚一会儿"
    hour = when.hour
    part = "凌晨" if hour < 6 else "上午" if hour < 12 else "下午" if hour < 18 else "晚上"
    # 昨天/前天要按日历天算：18:30 看「昨晚 20:00」只过了 22 小时，但它就是昨天
    day_gap = (now.date() - when.date()).days
    if day_gap <= 0:
        return f"今天{part}"
    if day_gap == 1:
        return "昨天"
    if day_gap == 2:
        return "前天"
    if day_gap < 7:
        return f"{day_gap}天前"
    if day_gap < 30:
        return f"{max(1, day_gap // 7)}周前"
    return f"{max(1, day_gap // 30)}个月前"


def _clean_quote(text: str) -> str:
    """原话片段：去掉表情码、链接、@、多余空白，截到 22 字。"""
    raw = str(text or "")
    raw = re.sub(r"\[em\][^\[\]]*\[/em\]", "", raw)
    raw = re.sub(r"\[[^\[\]]{1,8}\]", "", raw)
    raw = re.sub(r"https?://\S+", "", raw)
    raw = re.sub(r"@\S+", "", raw)
    raw = re.sub(r"\s+", " ", raw).strip(" ，,。.、~")
    if len(raw) > _QUOTE_MAX:
        raw = raw[:_QUOTE_MAX] + "…"
    return raw


def _judged(text: str) -> bool:
    return any(word in text for word in _JUDGE_WORDS)


def _group_names(
    profile: dict[str, Any],
    limit: int = 2,
    *,
    group_names: dict[str, str] | None = None,
) -> list[str]:
    """她在哪些群见过这人——**必须用真群名**。

    `profile["groups"][gid]["name"]` 是这个人在这群里的**名片**（常常就是昵称），
    拿它当群名会说出「在『轻松望野』说过话」这种怪句子。真群名从 `state.json`
    的 `groups_cache` 或 `data/memory_groups/<gid>` 来；解析不到就只说「在这个群里」。
    """
    groups = [g for g in (profile.get("groups") or {}).values() if isinstance(g, dict)]
    groups.sort(key=lambda g: int(g.get("count") or 0), reverse=True)
    names_map = group_names or {}
    out: list[str] = []
    for key, group in (profile.get("groups") or {}).items():
        if not isinstance(group, dict):
            continue
        name = str(names_map.get(str(key)) or "").strip()
        if name and name not in out:
            out.append(name)
        if len(out) >= limit:
            break
    return out


def resolve_group_names(data_dir: Path, gids: list[str] | tuple[str, ...]) -> dict[str, str]:
    """gid → 真群名（state.json 的 groups_cache 优先，其次 memory_groups 的群档案）。"""
    out: dict[str, str] = {}
    wanted = {str(g) for g in (gids or []) if str(g)}
    if not wanted:
        return out
    data_dir = _data_root(data_dir)
    try:
        from . import state_store

        state = state_store.load(data_dir / "state.json")  # 双读：顶层与 _ns 都认
        for item in state.get("groups_cache") or []:
            if not isinstance(item, dict):
                continue
            gid = str(item.get("group_id") or "")
            name = str(item.get("group_name") or item.get("group_remark") or "").strip()
            if gid in wanted and name:
                out[gid] = name
    except (OSError, json.JSONDecodeError) as exc:
        _se.handle("people_card.py::resolve_group_names::1", exc, level="log")
    for gid in wanted - set(out):
        try:
            raw = json.loads(
                (data_dir / "memory_groups" / gid / "memory" / "profile.json").read_text(encoding="utf-8")
            )
            items = raw.get("items") or {}
            value = items.get("群名")
            name = str(value.get("value") if isinstance(value, dict) else value or "").strip()
            if name:
                out[gid] = name
        except (OSError, json.JSONDecodeError):
            continue
    return out



def _last_line(logs: list[dict[str, Any]]) -> tuple[str, str]:
    """最近一条发言的（时间, 原话）。没日志就返回空。"""
    for item in reversed(logs or []):
        quote = _clean_quote(item.get("text"))
        if quote and not _judged(quote):
            return str(item.get("ts") or ""), quote
    return "", ""


def card(
    profile: dict[str, Any] | None,
    *,
    logs: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
    name_hint: str = "",
    group_names: dict[str, str] | None = None,
    hedge: bool = True,
    with_name: bool = True,
) -> str:
    """一条她口吻的名片。信息不足就给最短的那句（或者空）。"""
    profile = profile or {}
    count = int(profile.get("message_count") or 0)
    if not count:
        return ""
    names = [str(n) for n in (profile.get("names") or []) if str(n).strip()]
    who = name_hint or (names[-1] if names else "")
    groups = _group_names(profile, group_names=group_names)
    when, quote = _last_line(logs or [])

    parts: list[str] = []
    if who and with_name:
        parts.append(f"这人我见过，群里叫「{who}」")
    else:
        parts.append("这人我见过")
    if groups:
        where = "、".join(f"「{g}」" for g in groups)
        parts.append(f"在{where}说过话")
    elif profile.get("groups"):
        parts.append("在群里说过话")
    said = _rel_time(profile.get("last_seen") or "", now)
    if said:
        parts.append(f"最近一次是{said}")
    head = "，".join(parts) + "。"

    if quote:
        tail = f"当时说了句「{quote}」。"
        if _judged(tail):
            tail = ""
    else:
        tail = ""
    if hedge and not profile.get("impression"):
        tail += "别的我还说不上来，得真跟她/他聊过才知道。"
    return head + tail


# ---------- 供 people.context() 用 ----------


def for_qq(
    people: Any,
    qq: int,
    *,
    now: datetime | None = None,
    name_hint: str = "",
    hedge: bool = True,
    with_name: bool = True,
) -> str:
    """从 PeopleMemory 实例直接取名片（省得调用方自己读文件）。"""
    try:
        profile = people.get(qq) or {}
        logs = people._logs(qq, 30)  # noqa: SLF001 —— 同包内部工具，故意复用
    except Exception:  # noqa: BLE001
        return ""
    names_map = {}
    try:
        raw_root = getattr(people, "data_dir", None) or getattr(people, "dir", "data")
        gids = [str(k) for k in (profile.get("groups") or {}).keys()]
        names_map = resolve_group_names(_data_root(raw_root), gids)
    except Exception:  # noqa: BLE001
        names_map = {}
    return card(profile, logs=logs, now=now, name_hint=name_hint, group_names=names_map,
                hedge=hedge, with_name=with_name)


def _log_path(data_dir: Path, qq: int) -> Path:
    return Path(data_dir) / "memory" / "people" / f"{qq}.jsonl"


def from_files(data_dir: Path, qq: int, *, now: datetime | None = None, name_hint: str = "") -> str:
    """不依赖 PeopleMemory 实例的版本（工具脚本用）。"""
    data_dir = Path(data_dir)
    profile: dict[str, Any] = {}
    try:
        people_file = data_dir / "memory" / "people.json"
        profile = (json.loads(people_file.read_text(encoding="utf-8")) or {}).get(str(qq)) or {}
    except (OSError, json.JSONDecodeError):
        profile = {}
    logs: list[dict[str, Any]] = []
    try:
        for line in _log_path(data_dir, qq).read_text(encoding="utf-8").splitlines()[-30:]:
            try:
                logs.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    except OSError:
        logs = []
    return card(profile, logs=logs, now=now, name_hint=name_hint)
