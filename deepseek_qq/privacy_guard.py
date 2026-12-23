"""出口的最后一道：只看"这句话里有没有不该出现的具体信息"（纯规则，不调模型）。

为什么还要这一层——`privacy_lens.filter_text()` 是**按事实相似度**判"她是不是在说那件事"，
它擅长拦"用别的说法把私聊讲出去"，但有两类它会漏：

1. **数字**：手机号拆成"138 然后是 0"，或者金额"三十来万"、卡号、学号、门牌号。
2. **专名**：全名、学校、公司、宿舍楼。这些不是"某条事实"，是句子里直接带上来的。

所以这层不做语义判断，只做三件笨事：
- 硬规则（手机号/邮箱/身份证/真实全名）→ 换成 REFUSE_LINE；
- **带"他/我主人/爸爸"的句子里出现 6 位以上数字或金额** → 拐话题（不解释）；
- 其余原样放行。

它跑在 `brain_safety._privacy_safe()` 的**最末尾**，只管群聊/半公开场合；
私聊和面板全部放行（他自己的事他自己看）。

设计取舍：**宁可显得记性差，不可漏**。所以命中后不重写、不解释，直接换一句能接上下文的短话。
"""

from __future__ import annotations

import logging
import re
from typing import Any

from . import privacy_lens

log = logging.getLogger(__name__)

DEFAULT_CFG = {
    "enabled": True,
    "min_chars": 12,      # 太短的句子（"嗯""好"）不值得判，省点开销
    "number_hits": True,  # 带主人的句子里出现长数字/金额要不要拦
}

# 4 位以上数字：手机尾号"8000"、身份证尾号"1234"、房号"3 号楼 402"都属于这一类。
# 只在"这句话在说他"的时候才用它（见 `_owner_talk`），所以不会误伤"我玩了两局 2048"。
_DIGITS = re.compile(r"(?<!\d)\d{4,}(?!\d)")
# 金额/数量：3.5 万、两千块、三十多万
_MONEY = re.compile(r"\d+(?:\.\d+)?\s*(?:万|千|百)?\s*(?:块|元|q|Q)")
_CN_MONEY = re.compile(r"[一二三四五六七八九十百千万两]{2,}(?:多)?\s*(?:块|元)")
# 指代主人的词：出现这些 + 数字才算"在说他具体的事"
_OWNER_WORDS = ("他", "爸爸", "主人", "阿明", "我爸", "我爹")
_COVERING = "这个真不能说"      # 命中数字类时的兜底（比拐话题更直接，因为数字没法编）


def _conf(cfg: dict | None) -> dict:
    out = dict(DEFAULT_CFG)
    if isinstance(cfg, dict):
        for key in DEFAULT_CFG:
            if key in cfg and cfg[key] is not None:
                out[key] = cfg[key]
    return out


def _owner_talk(value: str) -> bool:
    return any(word in value for word in _OWNER_WORDS)


def check(text: str, *, audience: str = "group", cfg: dict | None = None) -> tuple[str, dict[str, Any]]:
    """返回 `(新文本, 说明)`；没命中就原样返回、说明为空。"""
    value = str(text or "")
    conf = _conf(cfg)
    if not conf["enabled"] or not value.strip():
        return value, {}
    if audience not in ("group", "shared"):
        return value, {}          # 私聊/面板放行

    hit = privacy_lens.hard_hit(value)
    if hit:
        log.info("出口复核：硬规则命中 %s", hit[:10])
        return privacy_lens.REFUSE_LINE, {"acted": "hard", "why": f"含 {hit[:6]}…"}

    # 短句也要查数字：`他花了两万多块` 只有 9 个字，但正是最该拦的那种。
    # min_chars 只用来省"纯口水短句"的开销，不许把数字放过。
    has_number = bool(_DIGITS.search(value) or _MONEY.search(value) or _CN_MONEY.search(value))
    if not has_number and len(value) < int(conf["min_chars"]):
        return value, {}

    if conf["number_hits"] and _owner_talk(value):
        found = _DIGITS.search(value) or _MONEY.search(value) or _CN_MONEY.search(value)
        if found:
            log.info("出口复核：数字类命中 %s", found.group(0)[:12])
            return _COVERING, {"acted": "number", "why": f"含 {found.group(0)[:8]}"}
    return value, {}


def panel(*, cfg: dict | None = None) -> dict[str, Any]:
    """控制台看的：这一层开着没有、阈值多少。"""
    conf = _conf(cfg)
    return {"ok": True, "enabled": bool(conf["enabled"]), "config": conf,
            "rules": ["手机号/邮箱/身份证/真实全名", "带主人的句子 + 6 位以上数字或金额"]}
