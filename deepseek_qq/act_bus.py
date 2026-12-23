"""一条总线记"她到底做过什么"。

问题（2026-11-14 体检）：动作记录散在四处，字段各不相同，而且只有
`brain_mind._note_act_result()` 那 11 个调用点在记 —— 改代码、画画、玩游戏、
学 B 站、看空间全都记不到；`self_model.prompt_block()` 又只进"她做决定"的 prompt，
不进聊天。于是聊起天来，她干过的事等于没发生（还会说"我没弄过"）。

做法：一个只追加的事件文件 `data/act_bus.jsonl`，一行一个动作：

    {"id","at","actor","verb","object","result","summary","project","owner",
     "cost","refs","idem","source"}

- `emit()` 是唯一写入口，靠 `idem` 去重（同一个动作重复上报只算一次）。
- 三个纯函数投影（不写状态、随时可重算）：
    `recent_summary(n)`  → 最近做过什么（给聊天用，一行一句人话）
    `open_items()`       → 说要做却没做的（给"她还记得"用）
    `stats(days)`        → 面板用：各动作次数、成功失败比、花费

### 12 个原子动词（以后新动作往这里加）
    edit_code  write_test  run_tests  restart  learn  draw
    play  touch_qzone  search  write_memory  write_diary  send_message
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

VERBS = (
    "edit_code", "write_test", "run_tests", "restart", "learn", "draw",
    "play", "touch_qzone", "search", "write_memory", "write_diary", "send_message",
    "edit_profile",
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

# 别的模块里的老名字 → 总线动词（写入口只有一处，老调用点不用改）
VERB_ALIAS = {
    "self_edit": "edit_code", "edit": "edit_code", "write": "edit_code", "patch": "edit_code",
    "test": "run_tests", "tests": "run_tests",
    "sing": "play", "game": "play",
    "bili": "learn", "bili_learn": "learn", "qzone": "touch_qzone",
    "画": "draw", "drawing": "draw",
    "remember": "write_memory", "memory": "write_memory",
    "diary": "write_diary", "journal": "write_diary",
    "message": "send_message", "say": "send_message", "proactive": "send_message",
    "search": "search", "learn_web": "search",
}

VERB_LABEL = {
    "edit_code": "改代码", "write_test": "写测试", "run_tests": "跑测试", "restart": "重启自己",
    "learn": "学东西", "draw": "画画", "play": "玩游戏", "touch_qzone": "看/发空间",
    "search": "查资料", "write_memory": "记东西", "write_diary": "写日记", "send_message": "发消息",
    "edit_profile": "改资料",
    # 老账本里出现过的几种（`_note_act_result` 直接把动作名当 verb 传过来）
    "moment": "发说说", "mood": "记心情", "think": "想事情", "rest": "歇一会儿",
    "self_check": "自检", "learn_web": "上网查", "song": "唱歌", "video": "看视频",
}

MAX_LINES = 20000          # 文件大了就保留最近这么多行
DEFAULT_KEEP_DAYS = 30


def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def _verb(value: str) -> str:
    key = str(value or "").strip().lower()
    if not key:
        return ""
    if key in VERBS:
        return key
    return VERB_ALIAS.get(key, key)


class ActBus:
    """一个 JSONL 文件。她只有一个进程在写，够用。"""

    def __init__(
        self,
        data_dir: str | Path,
        *,
        keep_days: int = DEFAULT_KEEP_DAYS,
        cfg: dict[str, Any] | None = None,
    ):
        self.dir = Path(data_dir)
        self.path = self.dir / "act_bus.jsonl"
        self.keep_days = int(keep_days or DEFAULT_KEEP_DAYS)
        # 额度表（bot.act_allowance）；只用来在事件上打标记，不拦活
        self.cfg = dict(cfg or {})
        self._cache: list[dict[str, Any]] | None = None
        self._seen: set[str] = set()
        # v5：生活流监听器。brain 在 LifeKernel 构造后挂上，把动作写进 life_events。
        self.on_emit: Any = None

    # ---------- 写 ----------
    def emit(
        self,
        verb: str,
        *,
        object: str = "",
        result: str = "ok",
        summary: str = "",
        actor: str = "大肥鱼",
        project: str = "",
        owner: str = "",
        cost: dict[str, Any] | None = None,
        refs: list[str] | None = None,
        idem: str = "",
        source: str = "",
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """记一个动作。`idem` 相同就只记一次（重复上报不重复记）。"""
        name = _verb(verb)
        if not name:
            return {}
        key = str(idem or "")
        if key and key in self._seen:
            return {}
        event = {
            "id": f"a-{uuid.uuid4().hex[:10]}",
            "at": _now_iso(now),
            "actor": str(actor or "大肥鱼")[:20],
            "verb": name,
            "object": str(object or "")[:160],
            "result": str(result or "ok")[:20],
            "summary": str(summary or "")[:200],
            "project": str(project or "")[:20],
            "owner": str(owner or "")[:20],
            "cost": cost or {},
            "refs": [str(x)[:120] for x in (refs or [])][:6],
            "idem": key,
            "source": str(source or "")[:40],
        }
        # 阶段四·act_allowance：只标注不拦截——超额度就打 over_quota，面板/日报看得见"她今天有点上头"
        try:
            from . import act_allowance

            info = act_allowance.peek(self, name, now=now, cfg=self.cfg or {})
            if info.get("over"):
                event["over_quota"] = str(info["over"])[:40]
        except Exception:  # noqa: BLE001
            log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: act_bus:L145 副路径，失败不影响本轮结果
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, ensure_ascii=False) + "\n")
        except Exception as exc:  # noqa: BLE001
            log.warning("动作总线写不进去（不影响干活）：%s", exc)
            return event
        if key:
            self._seen.add(key)
        if self._cache is not None:
            self._cache.append(event)
            if len(self._cache) > MAX_LINES:
                self._cache = self._cache[-MAX_LINES:]
        # v5：动作总线只负责记；生活流监听器在这里接，失败不影响动作本身。
        try:
            if callable(self.on_emit):
                self.on_emit(event)
        except Exception as exc:  # noqa: BLE001
            _se.handle("act_bus.py::ActBus.emit::on_emit", exc, level="silent")
        # 桌面实体：把刚做完的事顺手投到 dsh-pet；游戏进行中会被桥接层自己跳过，
        # 保证“正在玩”时不会被一条旧动作总结抢掉动画。
        try:
            from . import desktop_pet

            desktop_pet.for_config().activity_async(
                str(event.get("summary") or ""),
                str(event.get("verb") or ""),
            )
        except Exception as exc:  # noqa: BLE001
            _se.handle("act_bus.py::ActBus.emit::1", exc, level="silent")
        return event

    # ---------- 读 ----------
    def events(self, *, days: int = DEFAULT_KEEP_DAYS, limit: int = 0,
               max_rows: int = 0, now: datetime | None = None) -> list[dict[str, Any]]:
        """读最近的事件。

        `max_rows`：先砍到尾部的这么多条再筛日期（0 = 不砍）。
        热路径（`act_allowance.counts` 每次 emit 都调）必须传它，
        否则每记一件都要把整个 cache 扫一遍，写成 O(n²)。

        `now`：算"最近几天"的基准时刻。默认用真实时间，但**调用方带着自己的
        时间轴来问就必须传**——`counts(now=X)` 以前只把 X 用于分桶，`events`
        却拿真实时间卡窗口，两个时钟混用，回填/补算历史时统计会整片变 0
        （2026-11-17：test_prompt_budget 里写死 11-14，跑了两天就全红）。
        """
        if self._cache is None:
            rows: list[dict[str, Any]] = []
            try:
                if self.path.exists():
                    for line in self.path.read_text(encoding="utf-8", errors="replace").splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            rows.append(json.loads(line))
                        except Exception:  # noqa: BLE001
                            continue
            except Exception as exc:  # noqa: BLE001
                log.warning("动作总线读不进来：%s", exc)
            self._cache = rows[-MAX_LINES:]
            self._seen = {str(r.get("idem")) for r in self._cache if r.get("idem")}
        rows = self._cache or []
        if max_rows and len(rows) > int(max_rows):
            rows = rows[-int(max_rows):]
        base = now or datetime.now()
        cutoff = base - timedelta(days=max(1, int(days or DEFAULT_KEEP_DAYS)))
        out = []
        for row in rows:
            try:
                at = datetime.fromisoformat(str(row.get("at") or ""))
            except Exception:  # noqa: BLE001
                continue
            if at >= cutoff:
                out.append(row)
        if limit:
            out = out[-int(limit):]
        return out

    def rotate(self) -> int:
        """文件太大就砍成最近 MAX_LINES 行（调度里偶尔调一次）。"""
        try:
            if not self.path.exists():
                return 0
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
            if len(lines) <= MAX_LINES:
                return 0
            keep = lines[-MAX_LINES:]
            self.path.write_text("\n".join(keep) + "\n", encoding="utf-8")
            self._cache = None
            return len(lines) - len(keep)
        except Exception as exc:  # noqa: BLE001
            log.warning("动作总线瘦身失败：%s", exc)
            return 0

    # ---------- 投影 ----------
    def recent_summary(self, limit: int = 4, *, hours: int = 72) -> list[str]:
        """最近做过什么，一行一句人话（给聊天用）。"""
        rows = self.events(days=1)
        cutoff = datetime.now() - timedelta(hours=max(1, int(hours)))
        picked: list[str] = []
        for row in reversed(rows):
            try:
                if datetime.fromisoformat(str(row.get("at"))) < cutoff:
                    continue
            except Exception:  # noqa: BLE001
                continue
            text = str(row.get("summary") or "").strip()
            # 老记录是英文动词开头（"edit 没做成：…"），面板上换成中文，不动历史数据
            raw_verb = str(row.get("verb") or "")
            label = VERB_LABEL.get(_verb(raw_verb), "")
            if str(row.get("result") or "") == "gave_up":
                # 放弃的事不进聊天提示词：她老提"这事我不做了"很烦，也显得没劲
                continue
            if text and label:
                keys = {raw_verb, _verb(raw_verb)}
                keys |= {k for k, v in VERB_ALIAS.items() if v == _verb(raw_verb)}
                for key in keys:
                    if not key:
                        continue
                    text = text.replace(f"我自己{key}：", f"我自己{label}：")
                    text = text.replace(f"{key} 没做成：", f"{label}没做成：")
            if not text:
                label = VERB_LABEL.get(str(row.get("verb")), str(row.get("verb")))
                target = str(row.get("object") or "")[:40]
                text = f"{label}{('：' + target) if target else ''}"
                if row.get("result") not in ("ok", ""):
                    text += "（没成）"
            if text not in picked:
                picked.append(text)
            if len(picked) >= limit:
                break
        return picked

    def open_items(self, limit: int = 5) -> list[str]:
        """说要做、但没看到做成的（同一 object 后面有 ok 记录就算做完了）。"""
        rows = self.events(days=7)
        done_objects: set[str] = set()
        for row in rows:
            # ok = 做成了；gave_up = 她自己放弃了 —— 两种都算"这件事有结论了"，
            # 别再挂在"还没收尾"里催她（以前只有 ok 算，放弃的会一直冒出来）。
            if row.get("result") in ("ok", "gave_up") and row.get("object"):
                done_objects.add(str(row["object"]))
        out: list[str] = []
        for row in reversed(rows):
            if row.get("result") in ("ok", "gave_up"):
                continue
            obj = str(row.get("object") or "")
            if obj and obj in done_objects:
                continue
            label = VERB_LABEL.get(str(row.get("verb")), str(row.get("verb")))
            text = str(row.get("summary") or f"{label}：{obj[:40]}")
            if text not in out:
                out.append(text)
            if len(out) >= limit:
                break
        return out

    def gave_up(self, verb: str, *, reason: str = "", **kw: Any) -> dict[str, Any]:
        """如实记一笔"这事我放弃了"——三种终态之一，跟 ok/fail 平级。"""
        kw.setdefault("result", "gave_up")
        kw.setdefault("summary", (str(reason or "") or "想了想，不做了"))
        return self.emit(verb, **kw)

    def stats(self, days: int = 7) -> dict[str, Any]:
        rows = self.events(days=days)
        by_verb: dict[str, dict[str, Any]] = {}
        for row in rows:
            verb = str(row.get("verb") or "?")
            slot = by_verb.setdefault(verb, {"count": 0, "ok": 0, "fail": 0, "tokens": 0})
            slot["count"] += 1
            if row.get("result") == "ok":
                slot["ok"] += 1
            elif row.get("result"):
                slot["fail"] += 1
            try:
                slot["tokens"] += int((row.get("cost") or {}).get("tokens") or 0)
            except Exception:  # noqa: BLE001
                log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: act_bus:L281 副路径，失败不影响本轮结果
        return {
            "ok": True,
            "days": int(days),
            "total": len(rows),
            "verbs": dict(sorted(by_verb.items(), key=lambda kv: -kv[1]["count"])),
            "recent": [
                {"at": row.get("at"), "verb": row.get("verb"), "object": row.get("object"),
                 "result": row.get("result"), "summary": row.get("summary")}
                for row in rows[-10:]
            ],
        }

    def last_of(self, verb: str, *, hours: int = 24) -> dict[str, Any] | None:
        """最近一次某类动作（claims_action 要用它核对"我真做过吗"）。"""
        name = _verb(verb)
        cutoff = datetime.now() - timedelta(hours=max(1, int(hours)))
        for row in reversed(self.events(days=max(1, hours // 24 + 1))):
            if str(row.get("verb")) != name:
                continue
            try:
                if datetime.fromisoformat(str(row.get("at"))) < cutoff:
                    return None
            except Exception:  # noqa: BLE001
                log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: act_bus:L305 副路径，失败不影响本轮结果
            return row
        return None

    def touched(self, needle: str, *, hours: int = 6) -> bool:
        """最近有没有碰过某个东西（文件/关键词）——她说"我改了 X"时要能对上。"""
        text = str(needle or "").strip()
        if not text:
            return False
        cutoff = datetime.now() - timedelta(hours=max(1, int(hours)))
        for row in reversed(self.events(days=1)):
            try:
                if datetime.fromisoformat(str(row.get("at"))) < cutoff:
                    continue
            except Exception:  # noqa: BLE001
                continue
            haystack = " ".join([str(row.get("object") or ""), str(row.get("summary") or ""),
                                 " ".join(str(x) for x in (row.get("refs") or []))])
            if text in haystack:
                return True
        return False


_SHARED: dict[str, ActBus] = {}


def shared(
    data_dir: str | Path,
    *,
    keep_days: int = DEFAULT_KEEP_DAYS,
    cfg: dict[str, Any] | None = None,
) -> ActBus:
    key = str(Path(data_dir).resolve())
    bus = _SHARED.get(key)
    if bus is None:
        bus = ActBus(data_dir, keep_days=keep_days, cfg=cfg)
        _SHARED[key] = bus
    elif cfg:
        bus.cfg = dict(cfg)          # 配置热更新：额度改了不用重启
    return bus


def prompt_block(bus: ActBus, *, limit: int = 4) -> str:
    """拼成聊天里能用的那段【最近你做过的事】。"""
    lines = bus.recent_summary(limit)
    if not lines:
        return ""
    out = ["【最近你自己做过的事】"]
    out.extend(f"- {line}" for line in lines)
    left = bus.open_items(2)
    if left:
        out.append("还没做完的：" + "；".join(left))
    return "\n".join(out)
