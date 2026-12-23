"""她说"我做了 X"时，先核对是不是真做过。

体检发现的最难看的出戏：说"我给你画了南瓜"，`image=None`；说"我改了配置"，
`data/self_dev` 里根本没这条记录。以前只在"发图"这一种情况上拦
（`brain_reply._media_claim_safe`），别的动作全靠她自觉。

现在有动作总线了，就能对所有"我做过"核对：最近 6 小时总线里没有对得上的动作，
就把这句换成实话（不装、也不认账），并把原因留给 trace。

三类口径：
    行为声明（我改了/我写好了/我跑过测试/我发了/我学了/我玩了）
    没做 → 换话术；做了 → 原样放行
    疑问/假设（"我要是改了…""你改了吗"）→ 不拦
"""

from __future__ import annotations

import logging
import re
from typing import Any

log = logging.getLogger(__name__)

# 声明自己做过什么：第一人称 + 完成态
_CLAIM_RE = re.compile(
    r"我(?:已经|刚刚|刚|才|昨天|今天|刚才|先)?"
    r"(?:把|给|帮|替|去|又|再|还|自己)?"
    r"[^，。！？\s]{0,8}?"
    r"(?:改|写|敲|修|建|加|删|拆|搭|跑|测|做|画|发|学|读|看|玩|整理|记|存|生成|搞定|弄)"
    r"[^，。！？\s]{0,6}?"
    r"(?:了|好|完|过|出来|上去|进去|一下)"
)
# 疑问/条件句不算声明
_NOT_CLAIM = re.compile(r"(?:吗|么|嘛|呢|吧|？|\?)|要是|如果|假如|要不要|该不该|是不是|有没有|我想|我要|我得|我该|打算|准备")
# 声明里出现这些，就当"这事儿是真的"（对着已有能力说的固定说法，不需要总线证据）
_TRUSTED = ("我记下了", "我记住了", "我听着", "我陪着你")

# 书架/读书功能已下线，书库也是空的；以下说法一律不是真事。
# 以前只拦完成态（我读完了），“我在读/我最近在重读”会漏过去——这就是《龙族》那类假电子版的入口。
_BOOK_CLAIM_RE = re.compile(
    r"(?:我|鱼)(?:手头|这边|现在|最近|还在|正在|这两天){0,2}(?:有|是|在)?(?:这|那)?本(?:电子版|书)"
    r"|(?:我|鱼)(?:最近|现在|正在|还在|这两天){0,2}(?:在)?(?:重)?读(?:着)?《"
    r"|(?:我|鱼)(?:今天|昨天|前天|刚才|刚刚|这两天|最近)(?:在)?(?:重)?读(?:完|过|了|着){0,2}《"
)

HONEST = "这个我还真没弄，别记我好——等弄好了再跟你说"
HONEST_SHORT = "还没弄完，弄好了告诉你"
BOOK_HONEST = "书架功能下线了，我手头没电子书；以前读过的角色可以聊。"


def is_claim(text: str) -> bool:
    value = str(text or "")
    if not value or len(value) < 4:
        return False
    if any(word in value for word in _TRUSTED):
        return False
    if _NOT_CLAIM.search(value):
        return False
    if _BOOK_CLAIM_RE.search(value):
        return True
    return bool(_CLAIM_RE.search(value))


def _guess_verb(text: str) -> str:
    value = str(text or "")
    table = (
        ("画", "draw"), ("发", "send_message"), ("写日记", "write_diary"), ("记", "write_memory"),
        ("学", "learn"), ("看", "learn"), ("玩", "play"), ("测", "run_tests"),
        ("跑", "run_tests"), ("重启", "restart"), ("查", "search"),
        ("拆", "edit_code"), ("搭", "edit_code"), ("通读", "learn"),
        ("改", "edit_code"), ("敲", "edit_code"), ("写", "edit_code"),
        ("修", "edit_code"), ("建", "edit_code"), ("加", "edit_code"), ("删", "edit_code"),
    )
    for key, verb in table:
        if key in value:
            return verb
    return ""


def check(text: str, *, bus: Any = None, hours: int = 6) -> tuple[str, dict[str, Any]]:
    """返回 `(可以发出去的文本, {"acted":..., "why":...})`。"""
    value = str(text or "")
    if not is_claim(value):
        return value, {}
    if _BOOK_CLAIM_RE.search(value):
        # 书库是空的、读书功能也下线了：不管有没有总线记录，这句都不是真的。
        log.info("她说在读/手头有书，但书库是空的：%s", value[:40])
        return BOOK_HONEST, {"acted": "book_claim", "why": "书架/读书已下线，没有电子书"}
    if bus is None:
        return value, {}
    verb = _guess_verb(value)
    try:
        row = bus.last_of(verb, hours=hours) if verb else None
        if row and str(row.get("result") or "") not in ("ok",):
            row = None      # 最近那次没成，就别拿它当她"做过"的证据
    except Exception as exc:  # noqa: BLE001
        log.debug("核对动作失败（当没做过处理）：%s", exc)
        row = None
    if row:
        return value, {"acted": "claim_ok", "why": f"{verb} 有记录 {row.get('id')}"}
    log.info("她说做过但总线里没有：%s", value[:40])
    return (HONEST if len(value) > 18 else HONEST_SHORT), {"acted": "claim", "why": f"没有 {verb or '相关'} 动作记录"}


def panel(bus: Any, *, days: int = 7) -> dict[str, Any]:
    try:
        return bus.stats(days=days)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}
