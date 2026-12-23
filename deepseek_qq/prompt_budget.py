"""提示词预算器：每一块内容先领一份字符额度，装不下就从最不重要的末尾砍。

为什么要有这个（2026-11-14 阶段四）：
`brain_reply._reply()` 那一轮会往"他那一句"里拼十几个来源——读空气提示、常识块、
空间看见的、态度/机况/心理/认知/行为/语言/中枢、群聊记忆、能力卡、日记、动作总线摘要、
分诊提醒……谁都可以无限长，谁也不知道别人占了多少。结果是：
- prompt 一点一点长胖，缓存命中掉下来（前缀被挤走）；
- 真出事的时候查不清"这 1 万字是谁塞进来的"。

这份预算器只做一件事：**给每个槽位一个上限，超了就截（截在句号/换行处，末尾留个"…"），
并且把"谁超了、超了多少"记进 trace。** 它不删内容、不改话术，砍掉的永远是尾巴。

槽位（默认值，可被 `bot.prompt.budget` 覆盖）：
    system   6500   人设 + 常识底线（这块不许砍，是她的本体）
    volatile 2200   此刻 / 记忆 / 最近 / 你刚说过的
    extra    2400   态度 / 机况 / 心理 / 认知 / 群聊记忆 / 能力卡 / 日记
    act      600    最近你自己做过的事（动作总线投影）
    total    12000  全部加起来的天花板

顺序上的讲究：`system` 永远不动；`act` 最先让位（它最"可省"）；
`volatile`（记忆/此刻）最后让——那是她"接着上次说"的凭据。
"""

from __future__ import annotations

from typing import Any, Iterable

from . import adaptive

SLOTS = ("system", "volatile", "extra", "act")
DEFAULT_SLOTS = {"system": 6500, "volatile": 2200, "extra": 2400, "act": 600}
DEFAULT_TOTAL = 12000
# 总数超了时，按这个顺序往外丢（先丢尾巴，system 不在名单里 = 永不让位）
SHED_ORDER = ("act", "extra", "volatile")
ELLIPSIS = "…"
MIN_KEEP = 40  # 一个槽位里最后一块至少留这么多字，不然就整块丢掉


def settings(cfg: dict | None = None) -> dict[str, int]:
    """读 `bot.prompt.budget`（或直接传 budget 段），返回补齐后的槽位表。

    2026-11-23：槽位额度不再用 6500/2200/2400/600 这套固定值；由 adaptive
    按当前负载/关系/记忆压力分配。`total` 是外部上下文上限，只作分母。
    """
    raw = cfg or {}
    if "budget" in raw and isinstance(raw.get("budget"), dict):
        raw = raw["budget"]
    try:
        if not adaptive.bound() or not adaptive.enabled():
            raise RuntimeError("adaptive not bound")
        out = adaptive.prompt_budget_table()
    except Exception:  # noqa: BLE001
        out = dict(DEFAULT_SLOTS)
        out["total"] = DEFAULT_TOTAL
    # 主人明确写死的非 auto 值可以覆盖；"auto" 字符串一律忽略。
    for slot in SLOTS:
        value = raw.get(slot)
        if value is None or isinstance(value, bool):
            continue
        if isinstance(value, str) and value.strip().lower() == "auto":
            continue
        try:
            val = int(float(value))
        except (TypeError, ValueError):
            continue
        if val > 0:
            out[slot] = val
    try:
        total = int(float(raw.get("total") or 0))
    except (TypeError, ValueError):
        total = 0
    if total > 0:
        out["total"] = total
    return out


def _cut_point(text: str, limit: int) -> int:
    """在 limit 之前找一个"体面的断点"：换行 > 句号/问号/叹号 > 逗号。"""
    window = text[:limit]
    for marks in ("\n", "。", "！", "？", "；", ".", "，", "、"):
        pos = window.rfind(marks)
        # 断点太靠前（会砍掉半句还多）就宁可硬切：门槛取 MIN_KEEP 与 limit/3 的较小者
        if pos >= min(MIN_KEEP, max(1, limit // 3)):
            return pos + 1
    return limit


def trim(text: str, limit: int) -> str:
    """把一段话截到 limit 以内，截在体面的断点上，末尾加"…"。"""
    text = str(text or "")
    limit = int(limit or 0)
    if limit <= 0 or len(text) <= limit:
        return text
    # 省略号也算长度：先少截一个字，保证结果不超过 limit
    cut = _cut_point(text, max(1, limit - len(ELLIPSIS)))
    return text[:cut].rstrip() + ELLIPSIS


def _slot_len(lines) -> int:
    return sum(len(line) + 1 for line in lines)


def assemble(parts: dict[str, Any], *, cfg: dict | None = None, system_chars: int = 0) -> dict[str, Any]:
    """按槽位装配。

    `parts` 形如 `{"volatile": [a, b], "extra": [c, ""], "act": d}`，值是字符串或字符串列表，
    空串/None 会被忽略。返回：

        {"lines": [...],                     拼好的行（已截断、已按总数砍过）
         "report": {"system": {...}, ...},   每个槽位 raw/kept/trimmed 记账
         "total": int, "limit": int,
         "shed": ["act", ...]}              因为总数超限被让位的槽位
    """
    conf = settings(cfg)
    report: dict[str, dict[str, Any]] = {}
    kept: dict[str, list[str]] = {}

    for slot in SLOTS:
        chunks = parts.get(slot)
        if isinstance(chunks, str):
            chunks = [chunks]
        chunks = [str(c).strip() for c in (chunks or []) if str(c or "").strip()]
        raw = sum(len(c) for c in chunks)
        budget = conf[slot]
        out: list[str] = []
        trimmed = False
        for chunk in chunks:
            room = budget - sum(len(line) + 1 for line in out)
            if room <= MIN_KEEP // 2:
                trimmed = True
                break
            if len(chunk) > room:
                chunk = trim(chunk, max(MIN_KEEP, room - 1))
                trimmed = True
            out.append(chunk)
        kept[slot] = out
        report[slot] = {
            "raw": raw,
            "kept": sum(len(line) for line in out),
            "chunks": len(out),
            "trimmed": trimmed,
            "budget": budget,
        }

    # 总数超限：按 SHED_ORDER 从尾巴往外丢，system 永不参与
    system_len = max(int(system_chars or 0), 0)
    shed: list[str] = []
    for slot in SHED_ORDER:
        total = system_len + sum(len(line) + 1 for slot_ in SLOTS for line in kept[slot_])
        if total <= conf["total"]:
            break
        if not kept.get(slot):
            continue
        # system 是她的本体，超了也不砍；只剩 system 还超就认了（记在 over 里）
        if total - (system_len + _slot_len(kept.get("system") or [])) <= 0:
            break
        overflow = total - conf["total"]
        lines = kept[slot]
        while lines and overflow > 0:
            drop = lines.pop()
            overflow -= len(drop) + 1
        shed.append(slot)
        report[slot]["trimmed"] = True
        report[slot]["kept"] = sum(len(line) for line in lines)

    lines_all: list[str] = []
    for slot in SLOTS:
        lines_all.extend(kept.get(slot) or [])

    total_all = system_len + sum(len(line) + 1 for line in lines_all)
    return {
        "lines": lines_all,
        "report": report,
        "total": total_all,
        "limit": conf["total"],
        "over": max(0, total_all - conf["total"]),
        "shed": shed,
    }


def panel(cfg: dict | None = None) -> dict[str, Any]:
    """控制台/自检用：当前生效的额度表。"""
    conf = settings(cfg)
    return {
        "ok": True,
        "slots": {slot: conf[slot] for slot in SLOTS},
        "total": conf["total"],
        "shed_order": list(SHED_ORDER),
        "note": "每块先领额度，超了截尾巴；总数超了先丢动作摘要，system 永不让位",
    }


def describe(lines: Iterable[str]) -> str:
    """把装配结果压成一行，给日志/trace 用。"""
    return " / ".join(f"{line}" for line in lines if str(line or "").strip())
