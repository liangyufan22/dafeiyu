"""提示词注册表（2026-11-15 第 3 批）。

以前"往提示词里塞东西"散在十几个文件里：谁都能拼一段 `f"\\n【某某】{x}"` 塞进去，
没有任何一处知道**一共有哪些块、每块多少字、这块该给谁看**。后果是：
  - 加了一个块忘了算预算，system 越拼越长（曾经 14,341 字符）；
  - 块的标题随手起（`【你现在】` / `【现在的你】` / `【此刻】`），
    `prompt_lite` 认不出就落【其他】，把【此刻】顶出末位、前缀缓存直接废掉；
  - 谁写了块、谁读过，全凭 grep。

这里只做三件事（都很薄，不接管拼装）：
  1. `BLOCKS`：**一张表**，每个块有 title / name / budget / volatile / audience；
  2. `render(sections, cfg=…)`：按表裁剪 + 丢掉没登记的块（开发期直接抛）；
  3. `audit(text)`：扫一段现成的提示词，把"没登记的【标题】"数出来（面板与测试用）。

稳态块（identity/说话/底线…）仍然由 `persona.py` + `prompt_lite.py` 负责；
这里管的是"这一轮临时塞进去的那些块"。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# 【标题】——标题里不许有空白和右括号，长度 ≤20，避免把正文里的书名号误判成块
_TITLE_RE = re.compile(r"【([^】\s]{1,20})】")
ELLIPSIS = "…"


@dataclass(frozen=True)
class Block:
    key: str
    title: str
    name: str
    budget: int
    volatile: bool = True
    audience: str = "all"  # all / private / group
    note: str = ""
    extra: dict = field(default_factory=dict, compare=False)


def _b(key, title, name, budget, **kw) -> Block:
    return Block(key=key, title=title, name=name, budget=budget, **kw)


# 表就是这一份真相：加新块**先加这里**，再加拼装代码。
BLOCKS: dict[str, Block] = {
    b.key: b
    for b in (
        # —— 这一轮临时塞进去的（易变，进"他那一句"）——
        _b("mood", "你现在", "心情与身体", 260, note="心情/身体/驱力合成的一句"),
        _b("machine", "机况", "机况", 220, note="网络/显卡/温度/省电"),
        _b("attitude", "我对他的感觉", "态度", 260, note="好感/耐心/火气翻成的可执行说法"),
        _b("date", "日期", "日期", 180),
        _b("dayplan", "今天的安排", "日程", 240),
        _b("social_group", "群里的近况", "群聊近况", 700, audience="group"),
        _b("social_person", "我私下记得的这个人", "个人记忆", 700, audience="group"),
        _b("social_graph", "你现在看见的人", "共享人物图", 800, audience="group"),
        _b("social_quiet", "你知道但不说的", "不能说的事", 400, audience="group"),
        _b("skills", "她会做的事", "能力卡", 500),
        _b("diary", "你写过的日记", "日记", 400),
        _b("act", "最近你自己做过的事", "动作总线", 600),
        _b("ledger", "你答应过他的", "账本", 300),
        _b("kb", "常识底线", "常识", 400, volatile=False),
        _b("qzone", "你最近在 QQ 空间看见的", "空间", 400),
        _b("bili", "最近 B 站学到的", "B 站", 400),
        _b("now", "此刻", "此刻", 220),
        # —— 人设正文（system 常驻，2026-11-15 补登记：这 8 块一直是"野块"没人管）——
        _b("persona_open", "开场", "人设开场", 400, volatile=False,
           note="prompt_lite 的第一段，没有标题头"),
        _b("persona_who", "身份", "她是谁", 550, volatile=False),
        _b("persona_world", "你的世界", "她的世界", 450, volatile=False),
        _b("persona_char", "性格", "性格底子", 700, volatile=False),
        _b("persona_speech", "说话", "说话方式（最大一块）", 1900, volatile=False),
        _b("persona_rel", "关系", "她和谁什么关系", 500, volatile=False),
        _b("persona_base", "底线", "底线", 900, volatile=False),
        _b("persona_quirk", "小毛病", "小毛病", 700, volatile=False),
        _b("persona_chat", "聊天原则", "聊天原则", 1000, volatile=False),
        _b("plan", "这一轮的打算", "规划", 300),
        _b("memory", "记忆", "记忆", 2000, volatile=True),
        _b("other", "其他", "未归类", 400, note="prompt_lite 的兜底桶"),
        _b("situation", "你现在的情况", "易变块合并", 3000, note="P3 拆分后的总桶"),
        # —— 记忆块（2026-11-15 预览实测报出来的野块，补登记好让面板看得见）——
        _b("memory_self", "我记得的几件小事", "她自己的记忆", 700),
        _b("memory_owner", "你记得的他", "关于他", 700),
        _b("memory_related", "相关联的", "相关记忆合并", 500),
        _b("memory_hits", "相关的事实", "检索命中", 600),
    )
}

_BY_TITLE = {b.title: b for b in BLOCKS.values()}

# 最近一次"这一轮临时块"的记账（面板用；只写不改任何提示词内容）
_LAST: dict = {}


def note_last(stats: dict) -> None:
    """记下最近一轮的注册表统计（拼提示词时调用，失败不抛）。"""
    global _LAST
    try:
        _LAST = dict(stats or {})
    except Exception:  # noqa: BLE001
        _LAST = {}


def last_stats() -> dict:
    return dict(_LAST)


def settings(cfg=None) -> dict[str, dict]:
    """把 `bot.prompt.blocks` 的覆盖叠到表上（键是 block key）。"""
    conf = (cfg or {}).get("blocks") if isinstance(cfg, dict) else None
    conf = conf if isinstance(conf, dict) else {}
    out = {}
    for key, blk in BLOCKS.items():
        item = {"key": key, "title": blk.title, "name": blk.name,
                "budget": blk.budget, "volatile": blk.volatile, "audience": blk.audience}
        got = conf.get(key) or {}
        if isinstance(got, dict):
            if isinstance(got.get("budget"), int) and got["budget"] > 0:
                item["budget"] = got["budget"]
            if isinstance(got.get("volatile"), bool):
                item["volatile"] = got["volatile"]
            if isinstance(got.get("audience"), str) and got["audience"]:
                item["audience"] = got["audience"]
        out[key] = item
    return out


def block_of_title(title: str) -> Block | None:
    return _BY_TITLE.get(title.strip())


def _cut(text: str, limit: int) -> str:
    text = str(text or "").strip()
    if limit <= 0 or len(text) <= limit:
        return text
    limit = max(8, limit - len(ELLIPSIS))
    seg = text[:limit]
    for mark in ("\n", "。", "！", "？", "；", "，", "、", " "):
        pos = seg.rfind(mark)
        if pos >= limit // 2:
            seg = seg[: pos + 1]
            break
    return seg + ELLIPSIS


def render(sections: dict[str, str], *, cfg=None, audience: str = "all",
           strict: bool | None = None) -> tuple[list[str], dict]:
    """把"块名 → 文本"渲染成若干行。没登记的块：开发期抛错，线上跳过并记账。

    sections 的键可以是 block key（`social_group`），也可以是块标题（`群里的近况`）。
    """
    table = settings(cfg)
    by_title = {v["title"]: v for v in table.values()}
    lines: list[str] = []
    kept: dict[str, dict] = {}
    skipped: list[str] = []
    if strict is None:
        conf = cfg if isinstance(cfg, dict) else {}
        strict = bool(conf.get("registry_strict", False))
    for name, raw in (sections or {}).items():
        text = str(raw or "").strip()
        if not text:
            continue
        item = table.get(name) or by_title.get(str(name).strip())
        if item is None:
            if strict:
                raise KeyError(f"提示词里有没登记的块：{name}（先去 prompt_registry.BLOCKS 登记）")
            skipped.append(str(name))
            continue
        if item["audience"] not in ("all", audience):
            skipped.append(str(name))
            continue
        body = _cut(text, item["budget"])
        kept[item["key"]] = {"raw": len(text), "kept": len(body),
                             "trimmed": len(body) < len(text)}
        if body.startswith("【"):
            lines.append(body)
        else:
            lines.append(f"【{item['title']}】{body}")
    return lines, {"audience": audience, "blocks": kept, "skipped": skipped,
                   "chars": sum(len(x) for x in lines)}


def audit(text: str) -> dict:
    """扫一段现成的提示词：哪些【标题】是登记过的、哪些是野的。"""
    seen: list[str] = []
    unknown: list[str] = []
    for title in _TITLE_RE.findall(str(text or "")):
        seen.append(title)
        if title not in _BY_TITLE:
            unknown.append(title)
    return {"titles": seen, "count": len(seen), "unknown": unknown,
            "unknown_count": len(unknown), "ok": not unknown}


def panel(cfg=None, *, last: dict | None = None) -> dict:
    table = settings(cfg)
    return {
        "ok": True,
        "blocks": len(table),
        "volatile": sorted(k for k, v in table.items() if v["volatile"]),
        "table": [table[k] for k in table],
        "total_budget": sum(v["budget"] for v in table.values()),
        "last": last or last_stats(),
    }
