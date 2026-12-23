"""随用随学（2026-11-14 C-2）：用到谁才学谁，别给 597 个哑巴烧钱。

阿明问过"lazy 提炼是什么"。批量提炼是**囤货**：每天挑 N 个人先猜"谁值得学"，
猜错了白花钱，没猜到的永远是空的（现场 91% 空壳就是这么来的）。
lazy 是**随用随买**，只有三种时机才现读现学：

1. 这人**私聊她**了；
2. 群里**有人点她的名**（"大肥鱼你怎么看"）——只学这一个人；
3. **他自己问**"某某是谁"。

一次约 400 token，结果存 24 小时，全站每天上限 30 次（超了退回规则名片，不给钱）。
学到的三条事实进 `hub.person_scope(qq)`（跟她记别人的方式是同一套），印象/关系进名片。
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from . import people_card, people_gate
from .llm import parse_json

log = logging.getLogger(__name__)

DEFAULT_CFG: dict[str, Any] = {
    "enabled": True,
    "cache_hours": 24.0,
    "per_day": 30,
    "max_logs": 30,
    "min_logs": 5,
    "max_tokens": 400,
    "temperature": 0.5,
    "facts_limit": 3,
}

_SYSTEM = (
    "你在整理对群里一个人的印象。只根据下面的发言提取稳定、可复用的信息。"
    "不要记录住址、电话、密码、身份证、群号等隐私；不要猜测；不确定就留空。"
    "只输出 JSON："
    '{"facts":["最多3条，他/她自己说过的事或稳定的喜好"],'
    '"impression":"一句话印象，20字内，只写你能从发言里看出来的",'
    '"relation":"一句话关系定位，比如普通群友/爱开玩笑/有点熟"}'
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


def settings(cfg: Any = None) -> dict[str, Any]:
    data = dict(DEFAULT_CFG)
    node: dict[str, Any] = {}
    if cfg is not None:
        try:
            # Config 支持点号路径；普通 dict 这里拿到 None
            got = cfg.get("bot.people.lazy", None)
            if isinstance(got, dict):
                node = got
        except Exception:  # noqa: BLE001
            node = {}
        if not node and isinstance(cfg, dict):
            probe = cfg.get("bot", {}).get("people", {}).get("lazy") if "bot" in cfg else cfg
            if isinstance(probe, dict):
                node = probe
    for key, default in DEFAULT_CFG.items():
        if key not in node:
            continue
        value = node.get(key)
        if isinstance(default, bool):
            data[key] = bool(value)
        elif isinstance(default, float):
            try:
                data[key] = float(value)
            except (TypeError, ValueError):
                data[key] = default
        else:
            try:
                data[key] = int(value)
            except (TypeError, ValueError):
                data[key] = default
    return data


# ---------- 账本 ----------


class LazyBook:
    """一天一个文件里的两件事：今天花了几次、每个人上次学到啥（24 小时有效）。"""

    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "people_lazy.json"
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError) as exc:
            _se.handle("person_lazy.py::LazyBook._load::1", exc, level="log")
        return {"day": "", "count": 0, "cards": {}}

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.debug("随用随学账本写不进去：%s", exc)

    def _roll(self, now: datetime) -> None:
        day = now.strftime("%Y-%m-%d")
        if self._data.get("day") != day:
            self._data["day"] = day
            self._data["count"] = 0
            # 卡片留着（有 at 时间戳自己会过期），只清当天计数

    def used_today(self, now: datetime) -> int:
        self._roll(now)
        return int(self._data.get("count") or 0)

    def bump(self, now: datetime) -> int:
        self._roll(now)
        self._data["count"] = int(self._data.get("count") or 0) + 1
        return self._data["count"]

    def cached(self, qq: int, now: datetime, hours: float) -> dict[str, Any] | None:
        item = (self._data.get("cards") or {}).get(str(qq))
        if not isinstance(item, dict):
            return None
        try:
            when = datetime.fromisoformat(str(item.get("at") or ""))
        except (TypeError, ValueError):
            return None
        if hours <= 0:
            return None
        if (now - when).total_seconds() > hours * 3600:
            return None
        return item

    def put(self, qq: int, item: dict[str, Any]) -> None:
        cards = self._data.setdefault("cards", {})
        cards[str(qq)] = item
        if len(cards) > 800:
            # 只留最近 800 张（按 at 排序，够用了）
            ordered = sorted(cards.items(), key=lambda kv: str(kv[1].get("at") or ""))
            self._data["cards"] = dict(ordered[-800:])
        self._save()

    def stats(self) -> dict[str, Any]:
        return {
            "day": self._data.get("day") or "",
            "count": int(self._data.get("count") or 0),
            "cards": len(self._data.get("cards") or {}),
        }


# ---------- 主入口 ----------


def _text_of(rule: str, facts: list[str], impression: str, relation: str) -> str:
    parts = [rule] if rule else []
    if facts:
        parts.append("我知道的事：" + "；".join(facts) + "。")
    if impression:
        parts.append(f"印象：{impression}。")
    if relation:
        parts.append(f"关系：{relation}。")
    return "".join(parts)


def ensure(
    qq: int,
    people: Any,
    *,
    hub: Any = None,
    llm: Any = None,
    cfg: Any = None,
    now: datetime | None = None,
    why: str = "",
    data_dir: Path | None = None,
    book: LazyBook | None = None,
) -> dict[str, Any]:
    """要一个人的资料：命中缓存就直接给；不然按需学一次（有额度闸）。

    返回 `{"ok", "text", "cached", "learned", "reason"}`。`text` 永远不为空——
    最差也有规则名片兜底，所以调用方不用写"没学到怎么办"的分支。
    """
    now = now or datetime.now()
    conf = settings(cfg)
    root = Path(data_dir) if data_dir else getattr(people, "data_dir", None) or getattr(people, "dir", None)
    if root is None:
        try:
            root = Path(people.dir)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            root = Path("data")
    root = Path(root)
    book = book or LazyBook(root)

    rule = people_card.for_qq(people, qq, now=now, hedge=False)
    if not conf.get("enabled", True):
        return {"ok": bool(rule), "text": rule, "cached": False, "learned": False, "reason": "disabled"}

    hit = book.cached(int(qq), now, float(conf.get("cache_hours") or 0))
    if hit:
        text = _text_of(rule, list(hit.get("facts") or []),
                        str(hit.get("impression") or ""), str(hit.get("relation") or ""))
        return {"ok": bool(text), "text": text, "cached": True, "learned": False, "reason": "cached"}

    if llm is None:
        return {"ok": bool(rule), "text": rule, "cached": False, "learned": False, "reason": "no_llm"}

    logs = []
    try:
        logs = people._logs(int(qq), int(conf.get("max_logs") or 30))  # noqa: SLF001
    except Exception:  # noqa: BLE001
        logs = []
    if len(logs) < int(conf.get("min_logs") or 5):
        return {"ok": bool(rule), "text": rule, "cached": False, "learned": False, "reason": "few_logs"}

    used = book.used_today(now)
    if used >= int(conf.get("per_day") or 0):
        return {"ok": bool(rule), "text": rule, "cached": False, "learned": False, "reason": "over_budget"}

    text_in = "\n".join(
        f"{item.get('name') or '某人'}：{item.get('text', '')}" for item in logs
    )[:4000]
    started = time.time()
    try:
        raw = llm.chat(
            [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": text_in}],
            purpose="person_lazy",
            json_mode=True,
            temperature=float(conf.get("temperature") or 0.5),
            max_tokens=int(conf.get("max_tokens") or 400),
        )
        data = parse_json(raw)
    except Exception as exc:  # noqa: BLE001
        log.warning("随用随学失败（%s，%s）：%s", qq, why or "", exc)
        return {"ok": bool(rule), "text": rule, "cached": False, "learned": False, "reason": "llm_failed"}
    if not isinstance(data, dict) or not (
        data.get("facts") or data.get("impression") or data.get("relation")
    ):
        return {"ok": bool(rule), "text": rule, "cached": False, "learned": False, "reason": "bad_json"}

    facts = people_gate.gate_list(
        data.get("facts") or [], people_gate.MAX_FACT, max_items=int(conf.get("facts_limit") or 3)
    )
    impression = people_gate.gate(data.get("impression"), people_gate.MAX_IMPRESSION, kind="impression")
    relation = people_gate.gate(data.get("relation"), people_gate.MAX_RELATION, kind="relation")

    book.bump(now)
    book.put(
        int(qq),
        {
            "at": now.isoformat(timespec="seconds"),
            "facts": facts,
            "impression": impression,
            "relation": relation,
            "why": str(why or "")[:40],
            "ms": int((time.time() - started) * 1000),
        },
    )

    # 写进她的记忆（跟批量提炼/好友聊天同一个作用域，别开第二条路）
    if hub is not None and facts:
        try:
            scope = hub.person_scope(int(qq))
            for fact in facts:
                hub.remember(scope, "fact", fact, importance=0.55, source="person_lazy", origin="", now=now)
        except Exception as exc:  # noqa: BLE001
            log.debug("随用随学写记忆跳过（%s）：%s", qq, exc)

    # 名片里也落一份（下次不用再调模型，`people.context()` 直接用）
    try:
        with people.lock:
            profile = people.people.get(str(qq))
            if profile:
                for fact in facts:
                    if fact not in profile.get("facts", []):
                        profile["facts"] = (list(profile.get("facts") or []) + [fact])[-10:]
                if impression:
                    profile["impression"] = impression
                if relation:
                    profile["relation"] = relation
                profile["updated_at"] = now.isoformat(timespec="seconds")
                people._save()  # noqa: SLF001
    except Exception as exc:  # noqa: BLE001
        log.debug("随用随学写名片跳过（%s）：%s", qq, exc)

    text = _text_of(rule, facts, impression, relation)
    return {"ok": bool(text), "text": text, "cached": False, "learned": True, "reason": why or "learned"}


def panel(*, cfg: Any = None, data_dir: Path | None = None) -> dict[str, Any]:
    conf = settings(cfg)
    book = LazyBook(Path(data_dir or "data"))
    return {
        "ok": True,
        "enabled": bool(conf.get("enabled", True)),
        "config": conf,
        "today": book.stats(),
    }
