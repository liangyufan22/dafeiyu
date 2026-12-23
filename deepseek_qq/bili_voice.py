# -*- coding: utf-8 -*-
"""B 站那边的话，得由她自己说。

起因：她去 B 站学完东西发过来的分享，是这种味道——

    「刚刷到个星露谷1.6的极品种子372428008，靠春1固定物资和天气抢鱼饵机、
     沙漠节硬木那套，不过看着更像给速通老手准备的，新手照抄容易在roll葱和砍树上体力崩盘。
     https://www.bilibili.com/video/BV1Qz421y7dh」

信息全对，但那是**测评稿**：一段摘要 + 一个链接，没有"我"，没有情绪，
像转发别人的笔记。这个模块只管一件事：**把材料揉成她嘴里的一句人话**。

三层：
    clean()   去掉 Markdown / 列表 / 引号 / 标题这些"稿子味"
    judge()   判一句是不是又长又臭（太长、像分析稿、没有"我"、带列表）
    make_*()  给她一句提示词去重写，不合格就重来一次，再不合格用她的兜底句

所有函数都不碰网络，模型由调用方传进来（llm.chat），所以能直接测。
"""

from __future__ import annotations
from . import bili_url

import random
import re
from typing import Any, Iterable

# 测评稿的口气。出现这些词基本就不是她会说的话。
ANALYST_WORDS = (
    "值得",
    "一句话",
    "要点",
    "综上",
    "整体来看",
    "适合人群",
    "干货",
    "维度",
    "总结",
    "核心是",
    "本条视频",
    "该视频",
    "视频讲",
    "作者",
    "UP主",
    "up主",
    "为什么值得",
    "观看体验",
    "信息密度",
    "性价比",
    "值得一看",
)

# 观看次数声明：只有一遍记录时，不能把"刷完"说成二刷/重看/两遍。
_REWATCH_RE = re.compile(
    r"(?:二刷|两遍|第[二2]遍|重刷|重看|又看(?:了)?一遍|再看(?:了)?一遍|刷了两遍|看了两遍)"
)

# 她自己的口头习惯，重写时喂给模型当样本
VOICE_SAMPLES = (
    "刚刷到一条，里面有个细节挺离谱的，我记下了",
    "这个反转我是真没猜到，给我看愣了",
    "刷到个讲操作的，原来还能这么弄，我记下了",
    "这段看得我尾巴都摆起来了，你忙完我讲给你听，顺手摸我一下",
    "看到一半就想起你了，喂，你那边还活着吗",
)

_LIST_RE = re.compile(r"^\s*(?:[-*·•]|\d+[.、)]|[（(]\d+[)）])\s*")
_MD_RE = re.compile(r"(\*\*|__|`{1,3}|^>\s*)", re.M)
_LINK_RE = re.compile(r"https?://\S+")
_SPACE_RE = re.compile(r"[ \t\u3000]+")
# 稿子味的小标题：留着内容，去掉标签
_LABEL_RE = re.compile(
    r"^(?:为什么值得|值得的地方|值得一看|一句话|要点|结论|总结|适合人群|"
    r"核心|亮点|引用|点评|作者说)[:：]\s*"
)
_QUOTES = "「」『』\"'“”‘’"

# "有没有她自己在"不靠一个字面"我"来判：有情绪、有反应、冲着他说话都算。
SELF_WORDS = ("我", "咱", "你")
EMOTION_WORDS = (
    "离谱", "上头", "有意思", "好家伙", "服了", "笑死", "血压", "破防",
    "绷不住", "忍不住", "心动", "难受", "绝了", "傻了", "惊了", "怪不得",
    "居然", "原来", "记下了", "记住了", "不信", "戳", "想试", "看得我",
)


def has_self(body: str) -> bool:
    """这句话里有没有"她自己"——人称、情绪、或冲着他说话。"""
    text = str(body or "")
    if any(w in text for w in SELF_WORDS):
        return True
    return any(w in text for w in EMOTION_WORDS)


# 模型偶尔会把工具名当成人叫（"鱼塘你看这个"），这条兜一下
_BAD_ADDRESS = ("鱼塘你看", "鱼塘你", "鱼塘，你", "鱼塘：你")


def fix_address(text: str) -> str:
    out = str(text or "")
    for bad in _BAD_ADDRESS:
        out = out.replace(bad, "你")
    return out


# ---------------------------------------------------------------- 清洗
def split_link(text: str) -> tuple[str, list[str]]:
    """把正文和链接分开（链接单独一行发，别塞在句子里）。"""
    links = _LINK_RE.findall(str(text or ""))
    body = _LINK_RE.sub("", str(text or ""))
    seen: list[str] = []
    for link in links:
        if link not in seen:
            seen.append(link)
    return body, seen


def clean(text: str) -> str:
    """把人话留下来，把稿子味去掉。"""
    body, _ = split_link(text)
    body = _LINK_RE.sub("", body)
    body = _MD_RE.sub("", body)
    kept: list[str] = []
    for line in body.splitlines():
        raw = line.strip()
        if not raw:
            continue
        if raw.startswith("#"):
            continue          # 整行是小标题，不要
        raw = _LIST_RE.sub("", raw)
        raw = _LABEL_RE.sub("", raw).strip()
        if not raw:
            continue
        kept.append(raw)
    text = " ".join(kept)
    text = _SPACE_RE.sub(" ", text)
    text = text.strip().strip(_QUOTES).strip()
    text = re.sub(r"\s*([，。！？；：、])\s*", r"\1", text)
    text = re.sub(r"[。！？]{2,}", lambda m: m.group(0)[0], text)
    return text.strip()


def clip(text: str, limit: int) -> str:
    """在标点处截断，别把一句话切成两半。"""
    text = str(text or "").strip()
    limit = max(8, int(limit))
    if len(text) <= limit:
        return text
    window = text[:limit]
    for mark in "。！？…；，、":
        idx = window.rfind(mark)
        if idx >= limit * 0.5:
            return window[: idx + 1].rstrip("，、；：")
    return window.rstrip("，、；：") + "…"


# ---------------------------------------------------------------- 判定
def judge(text: str, limit: int = 60, viewings: int | None = None) -> dict[str, Any]:
    """一句话合不合格：短、是她说的、不像分析稿、不把一遍说成两遍。"""
    body, links = split_link(text)
    body = clean(body)
    problems: list[str] = []
    if not body:
        problems.append("空的")
    if len(body) > limit:
        problems.append(f"太长（{len(body)}>{limit}）")
    hits = [w for w in ANALYST_WORDS if w in body]
    if hits:
        problems.append("像分析稿：" + "、".join(hits[:3]))
    if re.search(r"^\s*(?:[-*·•]|\d+[.、)])", str(text or ""), re.M):
        problems.append("有列表")
    if not has_self(body):
        problems.append("没有她自己")
    if len(links) > 1:
        problems.append("链接太多")
    if viewings is not None:
        try:
            views = max(1, int(viewings or 1))
        except (TypeError, ValueError):
            views = 1
        m = _REWATCH_RE.search(body)
        if views <= 1 and m:
            # "想看第二遍/准备重看"是愿望，不是已完成声明；不能误判成二刷。
            prefix = body[max(0, m.start() - 6):m.start()]
            if not re.search(r"(?:想|要|打算|准备|要不要|能不能|可以)(?:再)?(?:看|刷|听|读)?$", prefix):
                problems.append("观看记录只有一遍，不能写成两遍/重看")
                problems.append("观看记录只有一遍，不能写成两遍/重看")
    return {"ok": not problems, "problems": problems, "body": body, "links": links,
            "chars": len(body)}


# ---------------------------------------------------------------- 提示词
def tone_bits(ctx: dict[str, Any] | None) -> str:
    """把"她此刻是什么状态"写成一句，塞进提示词里——感情就是这么来的。"""
    ctx = ctx or {}
    bits: list[str] = []
    mood = str(ctx.get("mood") or "").strip()
    if mood:
        bits.append(f"你现在的情绪是{mood}")
    drives = str(ctx.get("drive") or "").strip()
    if drives:
        bits.append(drives)
    thought = str(ctx.get("thought") or "").strip()
    if thought:
        bits.append(f"刚还在琢磨：{thought[:40]}")
    owner = str(ctx.get("owner_name") or "他").strip() or "他"
    depth = ctx.get("closeness")
    if isinstance(depth, (int, float)):
        if depth >= 0.6:
            bits.append(f"跟{owner}已经很亲近了")
        elif depth <= 0.15:
            bits.append(f"跟{owner}还在慢慢熟")
    topic = str(ctx.get("recent_topic") or "").strip()
    if topic:
        bits.append(f"最近老在学{topic[:20]}")
    tone = str(ctx.get("attitude") or "").strip()
    if tone:
        bits.append(tone)
    return "；".join(bits)


def share_prompt(ctx: dict[str, Any] | None, video: dict[str, Any],
                 digest: dict[str, Any], limit: int, viewings: int = 1) -> str:
    """让她用自己的话分享一条视频：一句感受 + 一个具体细节就够。"""
    call = str((ctx or {}).get("call_owner") or "爸爸")
    owner_name = str((ctx or {}).get("owner_name") or "阿明")
    tone = tone_bits(ctx)
    samples = "\n".join(f"- {s}" for s in VOICE_SAMPLES)
    try:
        views = max(1, int(viewings or 1))
    except (TypeError, ValueError):
        views = 1
    watch_fact = (
        f"观看事实：你只完整看完过 {views} 遍，这次是第一遍，别写成两遍或重看。\n"
        if views <= 1 else
        f"观看事实：你完整看完过 {views} 遍，这次是第 {views} 遍。\n"
    )
    return (
        f"你在 B 站刷完一条视频，想随手发给{owner_name}——就像微信里甩一句，不是在写观后感。\n"
        f"{watch_fact}"
        f"{('你现在：' + tone + chr(10)) if tone else ''}"
        "规则（必须遵守）：\n"
        f"1. 一共不超过 {limit} 个字，一两句话，说人话；\n"
        "2. 必须有你自己的反应（有意思/离谱/被戳到/想试试/不信），别只报内容；\n"
        "3. 最多提视频里的一个具体细节（数字、做法、一句原话），不要复述全片；\n"
        "4. 禁止：分点、括号补充、\"值得\"\"要点\"\"总结\"\"UP主\"\"视频讲\"这类测评词，不要写链接；\n"
        f"5. 不要问\"要不要看\"式的客套，想甩就甩；但要顺口叫上他（一声{call}/喂/你看），别像转发链接。\n"
        "她平时是这么说话的（照这个劲头，别照抄）：\n"
        f"{samples}\n\n"
        f"视频标题：《{video.get('title', '')}》\n"
        f"她搜的话题：{ctx.get('topic', '') if ctx else ''}\n"
        f"她记下的内容：{str(digest.get('summary') or '')[:400]}\n"
        f"她自己的念头：{str(digest.get('insight') or '')[:200]}\n"
        "只输出要发的那一句（最多两句），不要引号、不要链接、不要解释。"
    )


def learn_reply_prompt(ctx: dict[str, Any] | None, topic: str, video: dict[str, Any],
                       digest: dict[str, Any], limit: int) -> str:
    """她刚学完，回答"学啥了"——先一句感受，再一句学到的东西。"""
    tone = tone_bits(ctx)
    return (
        "阿明问你刚在 B 站学了什么。别报流水账，用你自己的话说。\n"
        f"{('你现在：' + tone + chr(10)) if tone else ''}"
        "规则：\n"
        f"1. 总共不超过 {limit} 个字，两句话以内；\n"
        "2. 第一句说这条片子给你的感觉，第二句说你自己抓到的那一点（越具体越好，能带数字更好）；\n"
        "3. 不要说\"要点\"\"总结\"\"视频讲了\"，不要分点，不要链接；\n"
        "4. 语气是聊天，不是汇报。\n\n"
        f"话题：{topic}\n"
        f"标题：《{video.get('title', '')}》\n"
        f"内容：{str(digest.get('summary') or '')[:400]}\n"
        f"你的念头：{str(digest.get('insight') or '')[:160]}\n"
        "只输出这两句话。"
    )


def pond_prompt(ctx: dict[str, Any] | None, item: dict[str, Any], limit: int) -> str:
    """鱼塘刷完，跟他说一句"这轮看到个啥"。"""
    tone = tone_bits(ctx)
    owner = str((ctx or {}).get("owner_name") or "他")
    return (
        f"后台那轮 B 站刚刷完，你想跟{owner}提一句最想给他看的那条。\n"
        f"{('你现在：' + tone + chr(10)) if tone else ''}"
        "规则：\n"
        f"1. 不超过 {limit} 个字，一句话，像随口提一嘴、赖着他那种；\n"
        "2. 说清为什么你会挑它给他看——一个具体点就够，别复述报告；\n"
        "3. 禁止：分点、\"值得\"\"要点\"\"本轮\"\"挑了几条\"这类词，不要写链接；\n"
        "4. 不要念数据（播放量/评论数）；\n"
        f"5. 说话对象是{owner}，别把\"鱼塘\"当成人叫——那是跑这活儿的工具名。\n\n"
        f"这条的标题：《{item.get('title', '')}》\n"
        f"报告里写的理由：{str(item.get('why') or '')[:300]}\n"
        "只输出那一句话。"
    )


# ---------------------------------------------------------------- 兜底句
def fallback_share(title: str, reaction: str = "") -> str:
    """模型没给出合格句子时的兜底：短，但有她的口气。"""
    title = clean(title)[:24] or "一条片子"
    feelings = ("看得我停了一下", "看得我有点上头", "戳到我了",
                "看得我手痒", "想拉着你一起看")
    react = clean(reaction)[:20]
    if react:
        return f"刚在B站看了《{title}》，{react}"
    return f"刚在B站看了《{title}》，{random.choice(feelings)}"


def fallback_learn(topic: str, video: dict[str, Any], digest: dict[str, Any]) -> str:
    title = clean(str(video.get("title") or ""))[:22] or topic[:16]
    point = clip(clean(str(digest.get("summary") or "")), 40)
    if point:
        return f"《{title}》——{point}"
    return f"在B站看了条讲{topic[:14]}的，还行"


def fallback_pond(item: dict[str, Any]) -> str:
    title = clip(clean(str(item.get("title") or "")), 22) or "一条片子"
    return f"刷完一轮了，最想给你看《{title}》，你看完跟我讲"


# ---------------------------------------------------------------- 组装
def _call(llm: Any, prompt: str, purpose: str, max_tokens: int = 200) -> str:
    if llm is None or not hasattr(llm, "chat"):
        return ""
    try:
        raw = llm.chat(
            [{"role": "user", "content": prompt}],
            purpose=purpose,
            temperature=1.0,
            max_tokens=int(max_tokens),
            reasoning_effort="off",
        )
    except Exception:  # noqa: BLE001
        return ""
    return str(raw or "")


def make_share(llm: Any, ctx: dict[str, Any] | None, video: dict[str, Any],
               digest: dict[str, Any], limit: int = 60, tries: int = 2) -> dict[str, Any]:
    """生成一句分享。返回 {text, link, ok, problems, tries}。"""
    video = video or {}
    digest = digest or {}
    link = f"https://www.bilibili.com/video/{video.get('bvid')}" if video.get("bvid") else ""
    try:
        viewings = max(1, int(digest.get("viewings") or video.get("viewings") or 1))
    except (TypeError, ValueError):
        viewings = 1
    problems: list[str] = []
    for _ in range(max(1, tries)):
        raw = _call(llm, share_prompt(ctx, video, digest, limit, viewings=viewings),
                    "bili_share_voice", max_tokens=160)
        body = fix_address(clean(raw))
        verdict = judge(body, limit, viewings=viewings)
        if verdict["ok"]:
            return {"text": clip(body, limit), "link": link, "ok": True,
                    "problems": [], "tries": _ + 1}
        problems = verdict["problems"]
    body = clip(fallback_share(video.get("title", ""), str(digest.get("insight") or "")), limit + 10)
    return {"text": body, "link": link, "ok": False, "problems": problems, "tries": tries}


def make_learn_reply(llm: Any, ctx: dict[str, Any] | None, topic: str,
                     video: dict[str, Any], digest: dict[str, Any],
                     limit: int = 90, tries: int = 2,
                     viewings: int | None = None) -> dict[str, Any]:
    video = video or {}
    digest = digest or {}
    try:
        views = int(viewings or digest.get("viewings") or video.get("viewings") or 1)
    except (TypeError, ValueError):
        views = 1
    problems: list[str] = []
    for attempt in range(max(1, tries)):
        raw = _call(llm, learn_reply_prompt(ctx, topic, video, digest, limit),
                    "bili_learn_voice", max_tokens=200)
        body = fix_address(clean(raw))
        verdict = judge(body, limit, viewings=views)
        if verdict["ok"]:
            return {"text": clip(body, limit), "ok": True, "problems": [], "tries": attempt + 1}
        problems = verdict["problems"]
    return {"text": clip(fallback_learn(topic, video, digest), limit), "ok": False,
            "problems": problems, "tries": tries}


def make_pond_line(llm: Any, ctx: dict[str, Any] | None, item: dict[str, Any],
                   limit: int = 70, tries: int = 2,
                   viewings: int | None = None) -> dict[str, Any]:
    item = item or {}
    try:
        views = int(viewings or item.get("viewings") or 1)
    except (TypeError, ValueError):
        views = 1
    problems: list[str] = []
    for attempt in range(max(1, tries)):
        raw = _call(llm, pond_prompt(ctx, item, limit), "bili_pond_voice", max_tokens=160)
        body = fix_address(clean(raw))
        verdict = judge(body, limit, viewings=views)
        if verdict["ok"]:
            return {"text": clip(body, limit), "ok": True, "problems": [],
                    "item": item, "tries": attempt + 1}
        problems = verdict["problems"]
    return {"text": clip(fallback_pond(item), limit), "ok": False,
            "problems": problems, "item": item, "tries": tries}


# ---------------------------------------------------------------- 报告解析
def pick_from_report(report: str, limit: int = 3) -> list[dict[str, Any]]:
    """从鱼塘那份 markdown 报告里挑出条目：标题 + 链接 + 它写的理由。

    报告格式不是稳定契约，所以这里只做宽松解析：找到 BV 行就算一条。
    """
    rows: list[dict[str, Any]] = []
    text = str(report or "")
    for block in re.split(r"\n(?=#{2,4}\s)", text):
        bv = bili_url.bvid_in(block)
        if not bv:
            continue
        title = ""
        for line in block.splitlines():
            line = line.strip()
            if line.startswith("#"):
                continue
            if line.startswith(("- ", "* ", "UP：", "链接：")):
                continue
            if len(clean(line)) >= 6:
                title = clean(line)
                break
        why = ""
        m = re.search(r"为什么值得[:：]\s*(.+)", block)
        if m:
            why = clean(m.group(1))
        else:
            body_lines = [clean(ln) for ln in block.splitlines()
                          if clean(ln) and not ln.strip().startswith(("#", "-", "*", "链接：", "UP："))]
            why = "；".join(l for l in body_lines[1:3] if l)[:300]
        rows.append({"bvid": bv, "title": title,
                     "link": bili_url.page_url(bv), "why": why})
        if len(rows) >= limit:
            break
    return rows


def tool_summary(names: Iterable[str]) -> str:
    """42 个工具别一次全念出来，按能干的事说一句就够。"""
    names = [str(n) for n in (names or [])]
    groups = {
        "搜": ("search", "hot", "rank", "circle", "zone", "weekly"),
        "看": ("subtitle", "video_info", "comments", "danmaku", "crawl"),
        "互动": ("like", "fav", "reply", "danmaku", "send_message", "unread", "received"),
        "发": ("dynamic", "opus", "upload", "say"),
        "记账": ("memory", "diary", "report", "seen", "archive", "setting"),
    }
    hit = []
    for label, keys in groups.items():
        if any(any(k in n for k in keys) for n in names):
            hit.append(label)
    return (f"B站 {len(names)} 个工具都在手上：{'、'.join(hit) or '各种都能干'}"
            "——具体清单 /b站 工具 全部")


def status_line(data: dict[str, Any]) -> str:
    """把一坨原始状态压成一句人话。"""
    data = data or {}
    cred = data.get("bili_check_credential") or {}
    if isinstance(cred, dict) and cred.get("logged_in"):
        who = f"{cred.get('username') or '我'}（UID {cred.get('uid') or '?'}）"
    else:
        who = "还没登录"
    unread = data.get("bili_unread_messages") or {}
    bits = []
    if isinstance(unread, dict):
        for key, label in (("at", "@"), ("reply", "评论"), ("dm", "私信"), ("like", "赞")):
            try:
                count = int(unread.get(key) or 0)
            except (TypeError, ValueError):
                count = 0
            if count:
                bits.append(f"{label}{count}")
    tail = f"，有 {'、'.join(bits)} 等我" if bits else "，没什么人找我"
    return f"B站：{who}{tail}"
