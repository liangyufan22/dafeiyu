# -*- coding: utf-8 -*-
"""出口整形：称呼剥离 / 精确去重 / 标点收敛 / 颜文字配额。

全部是"出口后处理"，不依赖模型配合、不消耗 token、可单测。
为什么不用提示词：模型不会数数——「少用颜文字」「别每句都喊爸」这类
可枚举的东西，写在提示词里不可靠（SillyTavern 官方文档：模型更难遵循否定指令）。

用法（接在 variety / 长度闸之后、发送之前）：
    from . import outlet_polish as op
    text = op.polish(text, prev_prefix=last_prefix, is_owner=True, is_group=False)
"""

from __future__ import annotations

import random
from . import adaptive
import re
from collections import deque

try:  # 包内导入
    from .bili_url import BV_RE, SHORT_HOSTS, URL_RE
    from . import safe_errors as _se
except ImportError:  # 直接当脚本跑时
    from deepseek_qq.bili_url import BV_RE, SHORT_HOSTS, URL_RE
    import deepseek_qq.safe_errors as _se

# 开头的称呼（后面可跟标点/破折号/空白）
_LEAD = re.compile(r"^(爸爸|爸|主人|喂)[，,、—\-\s]*")
# 常用颜文字/括号脸：括号内含非中英文数字的符号
_KAO = re.compile(r"[（(][^（()）]{1,14}[)）]")
# 技术词（出口兜底：真不该出现在聊天里）
_TECH = re.compile(
    r"(配置|接口|模块|字段|日志|重启|优化|参数|代码|函数|部署|数据库|缓存|索引|"
    r"同步|进程|脚本|变量|报错|bug|版本|上线|算法|模型|文件|目录|回滚|只读)")
# 被别的环节削剩的半截链接（http / https / https:// / 裸域名 / 域名+空路径）——一眼就是 bug，
# 2026-11-16 QQ 截图实锤：voice_guard 把 https:// 当盘符路径删了，只留下 "http"。
# 2026-11-17 补：裸 https、只剩域名（https://www.bilibili.com）也会在 QQ 里显示成半截，一起兜。
# 关键：完整链接（带路径/BV 号）必须保留——他说"发我看看"时要用。
# 只有这些才是孤儿：裸 http/https、http(s)://、只有域名没有路径、b23.tv/短码。
_BROKEN_URL = re.compile(
    r"\n?\s*(?:"
    r"https?\s*:?\s*/?\s*/?\s*(?:[\w-]+\.)+[a-z]{2,}\s*/?|"  # http(s)://域名（无路径）
    r"(?:[\w-]+\.)+[a-z]{2,}\s*/?|"                            # 裸域名
    r"b23\.tv\s*/\s*\w*|"                                       # b23 短链残段
    r"https?\s*:?\s*/?\s*/?|"                                   # http(s):// 空壳
    r"https?"                                                    # 裸协议
    r")\s*$",
    re.I,
)


def strip_broken_url(text: str) -> str:
    """抹掉结尾的孤儿 URL 片段；**完整链接（带路径）保留**，他明确要"发我看看"时有用。

    只删末尾孤零零的半截链接；正文中间的链接不碰。
    """
    return _BROKEN_URL.sub("", str(text or "")).strip()


def is_kaomoji_token(m: str) -> bool:
    inner = m[1:-1]
    return bool(re.search(r"[^\u4e00-\u9fff0-9A-Za-z，。！？、；：\s]", inner))


def strip_repeat_lead(text: str, prev_prefix: str = "") -> str:
    """上一条也是这个开头 → 把开头称呼剥掉（只动称呼，不删正文）。"""
    s = str(text or "").strip()
    if not s:
        return s
    if prev_prefix and s[:3] == prev_prefix:
        stripped = _LEAD.sub("", s, count=1).strip()
        return stripped or s
    return s


def maybe_move_lead(text: str, rng: random.Random | None = None, chance: float | None = None) -> str:
    """把句首称呼挪到句尾：'爸爸，我困了' -> '我困了，爸爸'。

    只在**短句且没有逗号**时做（长句里把称呼甩到末尾读着别扭，
    实测会出「…鱼有点心疼 ，爸」这种半口气的句子）。
    """
    s = str(text or "").strip()
    m = _LEAD.match(s)
    if not m:
        return s
    chooser = rng or random
    lead = m.group(1)
    rest = s[m.end():].strip()
    if not rest:
        return s
    if len(rest) > 18 or "，" in rest or "," in rest:
        return s
    if chance is None:
        # 没有状态就不额外加“嗯/哦”这类口头垫（chance=0）。
        chance = adaptive._chance(adaptive.signals()) if adaptive.bound() else 0.0
    if chooser.random() >= chance:
        return s
    return f"{rest}，{lead}"


def police_punct(text: str, rng: random.Random | None = None, comma_drop: float | None = None) -> str:
    """标点收敛：破折号→逗号、顿号→逗号、删条尾逗号、按概率删句中逗号。"""
    chooser = rng or random
    s = str(text or "")
    s = s.replace("——", "，").replace("—", "，")
    s = s.replace("、", "，")
    s = re.sub(r"[，,]\s*$", "", s)
    if comma_drop is None:
        # 没有状态就不删句中逗号（0 概率），保留原句。
        comma_drop = (1.0 - adaptive.attention()) if adaptive.bound() else 0.0
    if chooser.random() < max(0.0, min(1.0, comma_drop)) and s.count("，") + s.count(",") > 0:
        s = re.sub(r"[，,]", "", s, count=1)
    return s.strip()


def kaomoji_gate(text: str, keep_chance: float | None = None,
                 rng: random.Random | None = None) -> str:
    """颜文字概率门：命中但没抽中就删掉（正文不动）。

    删的时候要连带括号**后面紧邻的装饰符号**——实测 `(#•̀ㅂ•́)و✧` 只删括号
    会留下 `و✧` 这种半个表情，比不删更怪。
    """
    chooser = rng or random
    s = str(text or "")
    hits = [m.group(0) for m in _KAO.finditer(s) if is_kaomoji_token(m.group(0))]
    if not hits:
        return s
    if keep_chance is None:
        # 没有状态就保留原句里的颜文字（keep=1.0），不主动删。
        keep_chance = adaptive.kaomoji_chance() if adaptive.bound() else 1.0
    if chooser.random() < keep_chance:
        return s
    for h in hits:
        # 括号本体 + 后面 0~3 个非文字符号一起删
        s = re.sub(re.escape(h) + r"[^\u4e00-\u9fff0-9A-Za-z，。！？、；：\s]{0,3}", "", s)
        s = s.replace(h, "")
    return re.sub(r"\s{2,}", " ", s).strip()


def has_url(text: str) -> bool:
    """带不带 B 站链接/BV 号。正则从 bili_url 复用，不在这里另写一份。"""
    s = str(text or "")
    if URL_RE.search(s) or BV_RE.search(s):
        return True
    return any(host in s for host in SHORT_HOSTS)


def has_tech(text: str) -> bool:
    return bool(_TECH.search(str(text or "")))


class DupGuard:
    """精确去重：normalize 后最近 N 条不许重发。

    2026-11-17 修：加最短长度门槛。以前 1 个字的"好""嗯"也会被判重复，
    多气泡时第二条起就被整条吞掉（用户看到的是"话说了一半"）。
    跟 `variety.dup_of` 保持一致：少于 4 个字（去掉标点后）本来就会重复，不算抄。
    """

    MIN_CHARS = 4

    def __init__(self, keep: int = 30):
        self.seen: deque[str] = deque(maxlen=keep)

    @staticmethod
    def norm(text: str) -> str:
        s = str(text or "").lower()
        s = re.sub(r"[\s，。、！？!?,.~～…—\-（）()\[\]【】\"'“”‘’]+", "", s)
        return s

    def is_dup(self, text: str) -> bool:
        n = self.norm(text)
        return len(n) >= self.MIN_CHARS and n in self.seen

    def note(self, text: str) -> None:
        n = self.norm(text)
        if len(n) >= self.MIN_CHARS:
            self.seen.append(n)


_shared_guard: DupGuard | None = None


def shared_guard() -> DupGuard:
    """进程级单例：让「刚说过的那句」跨轮也能记住（重启后从空开始，可接受）。"""
    global _shared_guard
    if _shared_guard is None:
        _shared_guard = DupGuard()
    return _shared_guard


def polish(text: str, *, prev_prefix: str = "", is_owner: bool = True,
           is_group: bool = False, guard: DupGuard | None = None,
           rng: random.Random | None = None) -> str:
    """一次过完：去重复开头 → 标点 → 颜文字 → 技术词兜底（返回空串表示别发）。"""
    chooser = rng or random
    s = strip_repeat_lead(text, prev_prefix)
    s = maybe_move_lead(s, chooser)
    # 出口最后一道鱼八股：删假坦诚/黑话/自称过密；不碰事实、链接和代码。
    try:
        from . import voice_profile
        s = voice_profile.repair(s)
    except Exception as exc:  # noqa: BLE001
        _se.handle("outlet_polish.py::polish::voice_repair", exc, level="silent")
    s = police_punct(s, chooser)
    keep = 0.015 if is_group else (0.04 if is_owner else 0.02)
    s = kaomoji_gate(s, keep_chance=keep, rng=chooser)
    # 兜底：任何环节削剩的半截链接都别落到 QQ 上（完整链接保留）
    s = strip_broken_url(s)
    # 删掉颜文字后可能留下孤零零的逗号/空格，再收一次尾
    s = re.sub(r"[，,、—\-\s]+$", "", s).strip()
    if guard is not None and guard.is_dup(s):
        return ""
    if guard is not None:
        guard.note(s)
    return s


# ---------------------------------------------------------------- 自测
if __name__ == "__main__":
    ok = True

    def check(name: str, cond: bool, extra: str = "") -> None:
        global ok
        print(("  PASS  " if cond else "  FAIL  ") + name + (f"  {extra}" if extra else ""))
        ok = ok and cond

    print("== 称呼剥离 ==")
    check("上条同开头则剥掉称呼",
          strip_repeat_lead("爸爸，我困了", "爸爸，") == "我困了")
    check("不同开头不动",
          strip_repeat_lead("爸爸，我困了", "喂，你") == "爸爸，我困了")
    check("只有称呼时不剥成空",
          strip_repeat_lead("爸爸，", "爸爸，") == "爸爸，")

    print("== 称呼移位 ==")
    r = random.Random(0)
    moved = [maybe_move_lead("爸爸，我困了", r) for _ in range(20)]
    check("有挪到句尾的", any(x == "我困了，爸爸" for x in moved), counter := str(moved[:3]))
    check("也有不动的", any(x == "爸爸，我困了" for x in moved))

    print("== 标点收敛 ==")
    s = police_punct("我看了岭南印象园、中心湖——还有樱花", random.Random(1))
    check("顿号没了", "、" not in s, s)
    check("破折号没了", "——" not in s, s)
    check("条尾逗号删掉", not police_punct("你好，").endswith("，"))

    print("== 颜文字配额 ==")
    plain = [kaomoji_gate("好耶 (｡•́︿•̀｡)", keep_chance=0.0, rng=random.Random(i)) for i in range(5)]
    check("keep_chance=0 时全删", all("｡" not in x for x in plain), str(plain[:2]))
    kept = [kaomoji_gate("好耶 (｡•́︿•̀｡)", keep_chance=1.0, rng=random.Random(i)) for i in range(3)]
    check("keep_chance=1 时保留", all("｡" in x for x in kept))
    check("普通括号不当颜文字",
          kaomoji_gate("这个（真的）不错", keep_chance=0.0) == "这个（真的）不错")

    print("== 链接/技术词检测 ==")
    check("识别裸链接", has_url("看这个 https://www.bilibili.com/video/BV1xx411c7mD"))
    check("识别 BV 号", has_url("BV1xx411c7mD 这个好看"))
    check("普通话不误判", not has_url("我在看鲸鱼"))
    check("识别技术词", has_tech("我改了一下配置"))
    check("普通话不误判技术词", not has_tech("我吃了饭"))

    print("== 精确去重 ==")
    g = DupGuard()
    check("第一次不是重复", not g.is_dup("还在改着呢"))
    g.note("还在改着呢")
    check("标点不同也算重复", g.is_dup("还在改着呢。"), str(g.seen))
    check("不同句不算", not g.is_dup("我饿了"))
    check("短句不算重复（好/嗯这种本来就会重复）", not g.is_dup("好"))
    g.note("好")
    check("短句也不进账本", not g.is_dup("好"), str(g.seen))

    print("== 一次过 polish ==")
    g2 = DupGuard()
    r2 = random.Random(7)
    out1 = polish("爸爸，我看了个修老唱片的、挺有意思——(｡•́︿•̀｡)", prev_prefix="爸爸，",
                  guard=g2, rng=r2)
    check("polish 后没有顿号/破折号", "、" not in out1 and "——" not in out1, out1)
    dup_out = polish(out1, guard=g2, rng=r2)
    check("同句二次进 polish 被判重", dup_out == "", repr(dup_out))

    print()
    print("出口整形自测：" + ("全部通过 [OK]" if ok else "有失败"))
    raise SystemExit(0 if ok else 1)
