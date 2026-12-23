"""提示词瘦身：把四十几个【小块】并成十来个大块，并给总长装一个闸。

为什么要做（审计 `docs/audit-voice-20261031.md`）：
- 她的 system prompt 由八九个模块各写几块，拼起来 42 块、9879~14341 字符；
- 块与块之间互相重复（"短句""别列点""不许装人类"各说了三遍）、互相打架（一个说沉浸一个说别装）；
- 没有优先级、没有去重、没有总长上限 —— 模型不知道该听哪条，于是挑最响的那条听，
  表现就是忽而客服腔、忽而人类身体动作。

这里只做三件事，**一个字的信息都不删**（除了完全重复的行）：
1. 按主题把小块并成大块（42 块 → 11 块），标题统一；
2. 同一条重复的行只留一次；
3. 给记忆和总长装上闸，超了先削"最近说过什么"这种最不重要的。

刻意**不动**的东西：
- 脏话系统：她爱骂就骂，这层一个字都不管；
- 颜文字和括号动作：只做限量，不做删除（可爱是她的）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

# 每块的标题 → 并到哪个大块
SECTION_OF: dict[str, str] = {
    # 身份
    "你是谁": "身份",
    "你的真实身份": "身份",
    "名字": "身份",
    "你的人生轨迹": "身份",
    "账号": "身份",
    "你不上学": "身份",
    "你是一个AI": "身份",
    "你的底色": "身份",
    # 世界
    "你的世界": "你的世界",
    "你的兴趣": "你的世界",
    "你最近在看": "你的世界",
    "别把日常当台词": "你的世界",
    # 性格
    "性格": "性格",
    "你的活泼": "性格",
    "你对外人的态度": "性格",
    "你怎么对待自己": "性格",
    "你最近想明白的事": "性格",
    # 说话
    "说话方式": "说话",
    "别像AI": "说话",
    "聊天节奏": "说话",
    "表达模式·自然": "说话",
    "表达模式·专家/旧版": "说话",
    "说话用普通话": "说话",
    "最近学到的说话习惯": "说话",
    # 关系
    "你怎么黏人": "关系",
    "对主人更主动": "关系",
    "主人优先级": "关系",
    "群里对主人": "关系",
    "群里怎么接": "关系",
    "别硬聊": "关系",
    "刚认识": "关系",
    "说话分寸": "关系",
    "这是朋友/熟人": "关系",
    "怎么跟对方聊": "关系",
    "场景": "关系",
    "这次不是回复": "关系",
    "任务": "关系",
    "你对这个人的印象": "关系",
    # 底线
    "在意的事": "底线",
    "底线": "底线",
    "隐私底线": "底线",
    "能力边界": "底线",
    # 小毛病
    "你的一些小毛病": "小毛病",
    "什么时候会露一点呆": "小毛病",
    # 单块
    "聊天原则": "聊天原则",
    "记忆": "记忆",
    # 记忆里的子块（它们本来是【记忆】肚子里的，这里防一手散出来的情况）
    "绝对不能忘的事": "记忆",
    "你记得的他": "记忆",
    "相关的事实": "记忆",
    "你们一起经历的": "记忆",
    "你写过的日记": "记忆",
    "时间线记忆·最近": "记忆",
    "时间线记忆": "记忆",
    "你最近自己查到的": "记忆",
    "你最近发过的说说": "最近",
    # 此刻（全篇唯一每分钟都变，必须最后）
    "现在的你": "此刻",
    "今天": "此刻",
    "时间背景": "此刻",
    "此刻": "此刻",
    "你脑子里还挂着的事": "此刻",
    "你最近对自己的想法": "此刻",
    # ---- 2026-11-06：这些标题来自 extra（语用结论/人脑总控/意识循环/能力卡/日记）。
    # 以前 extra 整块塞进来、merge 看不见它们；现在拆开了，必须各有归处。
    # 一律不许落到【其他】：【其他】排在末尾，会把【此刻】顶出最后一位、废掉前缀缓存。
    "这一轮先想清楚": "关系",
    "连续消息": "关系",
    "别追问": "关系",
    "补充说明": "关系",
    "他分享了一份聊天记录，原文如下（可能是别人转的）": "关系",
    "人脑式总控": "关系",
    "你心里做了个决定": "关系",
    "你此刻的注意力在": "关系",
    "你此刻意志力很低": "关系",
    "你此刻很清醒、有定力": "关系",
    "你这时候用得上的本事": "说话",
    "追更": "说话",
    "群聊记忆": "记忆",
    "图片": "关系",
    "今天说说": "最近",
    "你刚说过的": "最近",
    # 2026-11-10 P2：常识底线（A 档）别落到【其他】，它属于底线那一大块
    "常识底线": "底线",
}

# 大块的顺序 = 提示词里的顺序。此刻永远最后（前缀缓存靠它）。
ORDER = [
    "开场", "身份", "你的世界", "性格", "说话", "关系", "底线", "小毛病",
    "聊天原则", "最近", "记忆", "此刻",
]

# 有些标题是带名字拼出来的（【你和{主人}的关系】），按前缀归位
PREFIX_OF: tuple[tuple[str, str], ...] = (
    ("你和", "关系"),
    ("阿明的身份", "关系"),
    ("群里", "关系"),
    ("对主人", "关系"),
    # extra 里这些标题带后缀（【人脑式总控·owner】），按前缀归
    ("人脑式总控", "关系"),
    ("你此刻", "关系"),
    ("你心里做了个决定", "关系"),
    ("你刚说过", "最近"),
)

# 超长时先牺牲谁：只牺牲"最近说过什么"这种可有可无的，
# 身份/底线/说话/小毛病/聊天原则一律不动（砍了会变笨、变平淡）。
DROP_ORDER = ("最近",)

DEFAULTS = {
    "merge": True,
    # max_chars 是"防重新长胖的闸"，不是砍到她变笨的手术刀：
    # 实测 12 大块关闸 8300，留足余量；真超了只会先牺牲【最近说过什么】。
    "max_chars": 8200,     # 整篇（含记忆、含此刻）的上限
    "memory_max": 2000,    # 【记忆】单独的上限（她的经历别砍）
    # extra（语用结论/人脑总控/能力卡/日记…）单独的总预算。2026-11-06 加：
    # 它以前是整块 append、根本不在闸门里；拆块之后也给它一道预算，别顶破 max_chars。
    "extra_max": 2400,
    "dedupe": True,
}

_HDR = re.compile(r"^【([^】]{1,20})】(.*)$", re.S)


def _cfg(cfg: dict[str, Any] | None = None, root: Any = None) -> dict[str, Any]:
    """读 config.json 的 bot.prompt；按 mtime 缓存，改配置不重启也能生效。"""
    out = dict(DEFAULTS)
    if isinstance(cfg, dict):
        out.update({k: v for k, v in cfg.items() if k in DEFAULTS})
        return out
    try:
        base = Path(root) if root else Path(__file__).resolve().parent.parent
        path = base / "config.json"
        # 缓存键要带路径：只按 mtime 的话，换个目录的同 mtime 文件会串味
        st = path.stat()
        key = (str(path), st.st_mtime, st.st_size)  # 带上大小：同秒内改坏内容也能看出来
        cached = getattr(_cfg, "_cache", None)
        if cached and cached[0] == key:
            return dict(cached[1])
        data = json.loads(path.read_text(encoding="utf-8"))
        live = ((data.get("bot") or {}).get("prompt") or {})
        out.update({k: v for k, v in live.items() if k in DEFAULTS})
        _cfg._cache = (key, dict(out))  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001
        _se.handle("prompt_lite.py::_cfg::1", exc, level="silent")
    return out


def _title_of(item: str) -> tuple[str, str]:
    """拆成（标题, 正文）。不带【】的开场白返回（"开场", 原文）。"""
    text = str(item or "").strip()
    if not text:
        return "", ""
    m = _HDR.match(text)
    if not m:
        return "开场", text
    return m.group(1).strip(), m.group(2).strip()


def _dedupe_lines(body: str, seen: set[str] | None = None) -> str:
    """完全相同的行只留第一次出现的那条（不动别的）。

    `seen` 跨块共用：同一句话在【性格】里说过，就不在【聊天原则】里再说一遍。
    """
    if seen is None:
        seen = set()
    out: list[str] = []
    for line in body.split("\n"):
        key = line.strip()
        if not key:
            out.append(line)
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(line)
    return "\n".join(out)


def _cap_lines(body: str, limit: int) -> str:
    """按整行截到 limit 字符以内，不切半句话。"""
    if len(body) <= limit:
        return body
    kept: list[str] = []
    used = 0
    for line in body.split("\n"):
        if used + len(line) + 1 > limit:
            break
        kept.append(line)
        used += len(line) + 1
    return "\n".join(kept).strip() or body[:limit]


def merge(
    items: Iterable[str],
    *,
    collect: dict[str, Any] | None = None,
    cfg: dict[str, Any] | None = None,
) -> str:
    """把一堆【小块】并成十来个大块，返回拼好的提示词。"""
    conf = _cfg(cfg)
    if not conf.get("merge", True):
        text = "\n\n".join(str(x) for x in items if str(x or "").strip())
        if collect is not None:
            collect["__total__"] = len(text)
        return text

    buckets: dict[str, list[str]] = {}
    extra_order: list[str] = []
    for item in items:
        title, body = _title_of(item)
        if not title or not body:
            continue
        section = SECTION_OF.get(title)
        if not section:
            for prefix, target in PREFIX_OF:
                if title.startswith(prefix):
                    section = target
                    break
        if not section:
            section = "其他" if title not in ORDER else title
        buckets.setdefault(section, []).append(body)
        if section not in ORDER and section not in extra_order:
            extra_order.append(section)

    sections: list[tuple[str, str]] = []
    seen_lines: set[str] = set()
    for name in ORDER + extra_order:
        bodies = buckets.get(name) or []
        if not bodies:
            continue
        body = "\n".join(bodies)
        if conf.get("dedupe", True):
            # seen_lines 跨块共用：同一句话只让她说一遍
            body = _dedupe_lines(body, seen_lines)
        if not body.strip():
            continue
        sections.append((name, body))

    # 先给记忆单独上闸（它是唯一会长成几百字的部分）
    memory_max = int(conf.get("memory_max") or 0)
    sections = [
        (name, _cap_lines(body, memory_max) if name == "记忆" and memory_max else body)
        for name, body in sections
    ]

    def render(parts: list[tuple[str, str]]) -> str:
        out: list[str] = []
        for name, body in parts:
            out.append(body if name == "开场" else f"【{name}】\n{body}")
        return "\n\n".join(out)

    text = render(sections)

    # 总长闸：先牺牲"最近说过什么"，再把记忆压到 900；宁可超长也绝不砍身份/底线/说话
    max_chars = int(conf.get("max_chars") or 0)
    over = 0
    if max_chars and len(text) > max_chars:
        for name in DROP_ORDER:
            if len(text) <= max_chars:
                break
            if any(n == name for n, _ in sections):
                sections = [(n, b) for n, b in sections if n != name]
                text = render(sections)
        if len(text) > max_chars:
            sections = [
                (n, _cap_lines(b, 900) if n == "记忆" else b) for n, b in sections
            ]
            text = render(sections)
        # 还超：把最胖的"可牺牲"大块按行削到刚好放得下。
        # 身份/底线/说话/聊天原则/开场/此刻一律不动——那是她本人。
        if len(text) > max_chars:
            _keep = {"开场", "身份", "底线", "说话", "聊天原则", "此刻", "记忆"}
            for _ in range(6):
                need = len(text) - max_chars
                if need <= 0:
                    break
                cands = [(n, b) for n, b in sections if n not in _keep]
                if not cands:
                    break
                name, body = max(cands, key=lambda pair: len(pair[1]))
                if len(body) <= 200:
                    break
                trimmed = _cap_lines(body, max(200, len(body) - need - 40))
                if trimmed == body:
                    break
                sections = [(n, trimmed if n == name else b) for n, b in sections]
                text = render(sections)
        over = max(0, len(text) - max_chars)

    if collect is not None:
        for name, body in sections:
            key = "【开场】" if name == "开场" else f"【{name}】"
            collect[key] = len(body) if name != "开场" else len(body)
        collect["__total__"] = len(text)
        collect["__sections__"] = [n for n, _ in sections]
        if over:
            collect["__over__"] = over
    return text


def stats() -> dict[str, Any]:
    """给面板看的：现在用的是什么配置。"""
    return dict(_cfg())