"""事件人话层：系统的活儿要跟阿明汇报时，说人话。

历史问题（10-31 审计）：
    我自己改了一处：控制台 /api/config 白名单加了一项（20261024_215458_366）。
    已经备份、编译、跑过测试，重启后生效。
—— 这是日志，不是她说话。她住在他电脑里、知道他写代码，但汇报的口吻应该是
「我刚给自己动了个小手术」，不是贴构建输出。

原则：**保留信息**（改了什么/成没成/要不要他管），只换口径；一个 ID、一条路径、
一句"跑过测试"都不许落到 QQ 上。脏话和可爱不动。
"""

from __future__ import annotations

import re
from typing import Any, Iterable

PLAIN = (
    ("/api/config", "控制台的设置"),
    ("/api/", "控制台"),
    ("白名单", "允许的名单"),
    ("黑名单", "挡掉的名单"),
    ("接口", "通道"),
    ("参数", "设置项"),
    ("配置项", "设置项"),
    ("配置", "设置"),
    ("重构", "重新理了一遍"),
    ("异常处理", "出错时的兜底"),
    ("空值", "空着的地方"),
    ("校验", "检查"),
    ("字段", "项"),
    ("bug", "小毛病"),
    ("BUG", "小毛病"),
    ("null", "空"),
    ("None", "空"),
    ("报错", "出错"),
    ("日志", ""),
    ("提交", ""),
    ("分支", ""),
    ("代码", ""),
)

_ID_IN_PAREN = re.compile(r"[（(][^（）()]{0,24}\d{8,}[_\-.\d]*[^（）()]{0,12}[）)]")
# 路径：C:\a\b.py、/var/tmp/x、data/self_dev/backups/ 都要认（相对路径可能没有扩展名）
_PATH = re.compile(
    r"(?:[A-Za-z]:)?(?:[\\/][\w.\-]+){1,}[\\/]?"
    r"|(?:\b[\w\-]+[\\/]){2,}[\w.\-]*[\\/]?"
)
# 下划线名（_maybe_interject_memory）：开头的下划线也得算在词里
_SNAKE = re.compile(r"\b_?[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_BYTES = re.compile(r"[（(]?\s*\d+\s*(?:字节|bytes|B)\s*[）)]?")
# "改了 34 行""写了 875 行" 这类工程账
_LINES = re.compile(r"(?:改了|写了|动了|删了|加了)?\s*\d+\s*行(?:代码)?")


def _strip_tech(text: str) -> str:
    """把技术渣子带走：ID、路径、字节、行数、下划线名。"""
    out = _ID_IN_PAREN.sub("", text)
    out = _PATH.sub("", out)
    out = _BYTES.sub("", out)
    out = _LINES.sub("", out)
    out = _SNAKE.sub("", out)
    out = re.sub(r"[（(]\s*[）)]", "", out)
    return out


def plain(text: str) -> str:
    """把一段技术描述翻成人话（只换词，不删意思）。

    先换词再清渣子：否则 `/api/config` 会先被当成路径删掉，
    那句话就残成「我把 的允许的名单改了」。
    """
    out = str(text or "")
    for src, dst in PLAIN:
        out = out.replace(src, dst)
    out = _strip_tech(out)
    out = re.sub(r"[（(]\s*[）)]", "", out)
    out = re.sub(r"\s{2,}", " ", out)
    return out.strip(" ，、;；。\n\t")


def _items(items: Iterable[Any] | str) -> list[str]:
    if isinstance(items, str):
        rows = [items]
    else:
        rows = [str(x) for x in (items or [])]
    return [plain(r) for r in rows if str(r).strip()]


TEMPLATES = {
    # 自己给自己改了东西（自动优化）
    "self_edit": "我刚给自己动了个小手术：{summary}。现在已经生效了，不对劲我兜着。",
    "self_edit_failed": "我试着给自己改一处，没改成，已经退回去了。别担心，还是原来那个我。",
    "proposal": "我给自己想了个小改进，不过感觉有点冒险（改了 {edits} 处），先压着没动。你要看我再翻出来。",
    "rollback": "刚才那步我退回去了，还是按原来的来。",
    # 学新东西
    "learned": "刚学会点新东西：{name}。以后你发「{first}」我就懂。",
    # 追更
    "follow": "{up} 更新了《{title}》，要不要一起看？",
    # 提醒
    "reminder": "到点了！你之前让我提醒你：",
    # 群 / 人
    "bot_blocked": "群里那个「{name}」看着不像真人，我先把它挡在外面了。",
    "group_invite": "有人请我进新群 {gid}，要去吗？",
    # 表情包
    "sticker": "表情包又多了一张，现在一共 {count} 张。",
    # 睡醒补消息
    "catch_up": "刚才有 {count} 条没顾上，我都看完了。",
    # 兜底
    "done": "弄好了：{what}。",
}


def event(kind: str, *, where: str = "private", **fields: Any) -> str:
    """按事件类型说一句人话。字段缺了就用空串，不抛异常。"""
    tpl = TEMPLATES.get(kind)
    if not tpl:
        return plain(str(fields.get("text") or ""))
    values = {k: plain(str(v)) if isinstance(v, str) else v for k, v in fields.items()}
    try:
        text = tpl.format(**values)
    except (KeyError, IndexError):
        return plain(str(fields.get("text") or tpl))
    return text


def scrub(text: str, *, where: str = "private") -> str:
    """最后一道保险：任何要发给他的系统话，都把残留的 ID/路径/字节带走。"""
    from . import voice_guard

    body = str(text or "")
    if not body.strip():
        return body
    body = _strip_tech(body)
    return voice_guard.guard(body, where=where, cfg={"max_chars": 500}).text