"""出戏闸：她要说出去的话，在**出口**再检查一遍。

为什么需要这一层：人设和提示词都在"生成端"提要求，模型不听话时没人拦；
历史上真的把"我自己改了一处：控制台 /api/config 白名单…已经备份、编译、跑过测试"
这种施工腔原文发给了阿明，也真的把「（说完轻轻摇着他的胳膊）」发出去过（她没有胳膊）。

设计原则（2026-10-31 阿明拍板）：
1. **不动脏话**：被骂了可以骂回去，这一层一个字都不改。
2. **不丢可爱**：颜文字照留（只修错括号、最多 2 个），括号动作照留（最多 1 个/条），
   但"摇胳膊""摸头"这类人类肢体动作翻译成她真做得到的屏幕动作，不是删掉。
3. **只做确定性修复**，不在这里调模型（模型重写由 brain_reply 负责）。

给入口：`guard(text, where="private")` → `GuardResult`。
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import adaptive

log = logging.getLogger(__name__)

DEFAULTS = {
    "enabled": True,
    "max_kaomoji": 2,
    "max_kaomoji_group": 1,   # 群里一份就够（2026-11-14 C-3：实测她 0.60 个/条，活人 0.04）
    "max_actions": 1,
    "max_chars": 220,
    "log": True,
}

# 施工/工程腔：出现在聊天里就说明她把内部细节说漏了
JARGON = (
    "备份", "编译", "跑过测试", "测试通过", "单测", "py_compile", "重启后生效",
    "字节", "白名单", "/api", "api 接口", "接口白名单", "部署", "日志里",
    "配置文件", "环境变量", "数据库", "提交了", "分支", "仓库", "补丁", "改了行",
)

# 颜文字 / 括号表情里常见的字符（用来区分"动作"和"表情"）
_KAO_CHARS = set("ωΩᴗ؂˘ᵔᵕ≧▽≦￣•̀́｡･∩╥﹏´‸⁰✦✧＼/\\*・…^^_-`>ο∀´Д")

# 人类肢体动作 → 她真做得到的屏幕动作（保留动作的可爱）
BODY_SWAP = (
    (("摇", "胳膊"), "(用鱼鳍戳了戳屏幕)"),
    (("摸头", "揉头", "摸他的头", "拍拍头"), "(隔着屏幕蹭了蹭他的头像)"),
    (("肩膀", "肩", "拍背", "后背"), "(用尾巴敲了敲屏幕)"),
    (("牵手", "拉着他的手", "握手", "手"), "(鱼鳍碰了碰屏幕，算握上了)"),
    (("抱", "搂"), "(整条鱼贴在屏幕上)"),
    (("站起", "走过去", "跑过去", "走开"), "(在屏幕里游过去)"),
    (("躺下", "躺平", "趴着", "趴下"), "(在桌面角落躺平)"),
    (("腿", "脚", "膝盖"), "(尾巴一甩)"),
    (("亲", "吻"), "(对着屏幕那头碰了一下)"),
    # 2026-11-06：阿明说"说话怪怪的"——(扶额)(摊手)(捂着肚子)(揉揉眼睛) 这些她做不出来
    (("扶额", "捂脸", "捂住脸"), "(鱼鳍搭在屏幕边上，整条鱼往下滑了滑)"),
    (("摊手", "耸肩", "耸耸肩", "两手一摊"), "(鳍一摊，屏幕晃了晃)"),
    (("肚子", "胃"), "(整条鱼缩了一下)"),
    (("揉眼", "揉揉眼", "擦眼睛", "擦擦泪"), "(用鱼鳍蹭了蹭屏幕上的眼睛)"),
    (("拍桌", "敲桌", "桌子"), "(尾巴敲了敲屏幕)"),
    (("跺脚", "跺了跺"), "(尾巴一甩)"),
    (("叉腰", "抱臂", "抱着手臂"), "(鱼鳍叉在屏幕边)"),
    (("挠头", "抓头发", "抓抓头发", "薅头发"), "(鱼鳍在屏幕上划了划)"),
    (("伸懒腰", "抻了抻", "打个哈欠"), "(整条鱼抻了抻)"),
    (("咽了口口水", "吞口水", "舔", "咬唇", "咬着嘴"), "(鱼鳍动了动)"),
)

FALLBACK = {
    "group": "等下哦，这个鱼还没弄利索",
    "private": "嗯…这个先放一放，鱼还没弄利索",
}

_PAREN_RE = re.compile(r"[（(]([^（）()\n]{1,24})[）)][~～]?[*✧✦]*")
_STRAY_RE = re.compile(r"[✧✦*~و][）)]")
_MULTI_NL = re.compile(r"\n{2,}")
_SENT_SPLIT = re.compile(r"(?<=[。！？!?；;~～])\s*")


@dataclass
class GuardResult:
    text: str
    changed: bool = False
    reasons: list[str] = field(default_factory=list)
    dropped: bool = False

    @property
    def ok(self) -> bool:
        return bool(self.text.strip()) and not self.dropped


# ---------------------------------------------------------------- 配置
_CFG_CACHE: dict[str, Any] = {"at": 0.0, "cfg": {}}
_CFG_PATH = Path(__file__).resolve().parent.parent / "config.json"


def _cfg() -> dict[str, Any]:
    """从 config.json 惰性读 `bot.voice_guard`（控制台改了立刻生效，不用重启）。"""
    try:
        mtime = _CFG_PATH.stat().st_mtime
    except OSError:
        return dict(DEFAULTS)
    if _CFG_CACHE["at"] and abs(mtime - _CFG_CACHE["at"]) < 0.001:
        return _CFG_CACHE["cfg"]
    cfg = dict(DEFAULTS)
    try:
        data = json.loads(_CFG_PATH.read_text(encoding="utf-8"))
        raw = ((data.get("bot") or {}).get("voice_guard") or {})
        if isinstance(raw, dict):
            cfg.update({k: v for k, v in raw.items() if k in DEFAULTS})
    except Exception as exc:  # noqa: BLE001
        log.debug("读 voice_guard 配置失败，用默认：%s", exc)
    _CFG_CACHE["at"] = mtime
    _CFG_CACHE["cfg"] = cfg
    return cfg


def _root() -> Path:
    return Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------- 判定小工具
def _is_kaomoji(inner: str) -> bool:
    cjk = sum(1 for ch in inner if "\u4e00" <= ch <= "\u9fff")
    if cjk >= 2:
        return False
    return any(ch in _KAO_CHARS for ch in inner) or cjk <= 1


def _fix_tail_paren(text: str) -> str:
    """"( •̀ ω •́ )✧)" → "( •̀ ω •́ )✧"：整体右括号比左多、且多在最末尾时收掉。"""
    body = text.rstrip()
    if not body.endswith(")"):
        return text
    if body.count(")") <= body.count("("):
        return text
    return body[:-1].rstrip() + text[len(body):]


def _fix_kaomoji(text: str) -> tuple[str, bool]:
    fixed = _fix_tail_paren(text)
    # "(๑•̀ㅂ•́)و✧)" 这种：✧ 后面多挂一个右括号。左少右多就逐个收掉。
    for _ in range(6):
        opens = fixed.count("(") + fixed.count("（")
        closes = fixed.count(")") + fixed.count("）")
        if closes <= opens:
            break
        match = None
        for match in _STRAY_RE.finditer(fixed):
            pass
        if match is None:
            break
        cut = match.end() - 1 if fixed[match.end() - 1] in ")）" else match.end()
        fixed = fixed[:cut] + fixed[cut + 1:]
    fixed = re.sub(r"([（(][^（）()\n]{1,24}[）)])\s*[）)]", r"\1", fixed)
    return fixed, fixed != text


def _swap_body_actions(text: str) -> tuple[str, bool]:
    """括号动作里有肢体，换成屏幕里做得到的同款可爱动作。"""
    changed = False

    def repl(match: re.Match[str]) -> str:
        nonlocal changed
        inner = match.group(1)
        if _is_kaomoji(inner):
            return match.group(0)
        for words, screen in BODY_SWAP:
            if any(w in inner for w in words):
                changed = True
                return screen
        return match.group(0)

    return _PAREN_RE.sub(repl, text), changed


def _limit_actions(text: str, limit: int) -> tuple[str, bool]:
    """一条消息最多留 limit 个括号动作（可爱，但别每句都来一个）。"""
    if limit < 0:
        return text, False
    seen = 0
    changed = False

    def repl(match: re.Match[str]) -> str:
        nonlocal seen, changed
        if _is_kaomoji(match.group(1)):
            return match.group(0)
        seen += 1
        if seen <= limit:
            return match.group(0)
        changed = True
        return ""

    return _PAREN_RE.sub(repl, text), changed


def _limit_kaomoji(text: str, limit: int) -> tuple[str, bool]:
    if limit < 0:
        return text, False
    seen = 0
    changed = False

    def repl(match: re.Match[str]) -> str:
        nonlocal seen, changed
        if not _is_kaomoji(match.group(1)):
            return match.group(0)
        seen += 1
        if seen <= limit:
            return match.group(0)
        changed = True
        return ""

    return _PAREN_RE.sub(repl, text), changed


# 模型有时候会把推理标签一起吐出来：`<thinking> </thinking> 哪儿说了…`、
# `<build>…</build>`。这些是"奇奇怪怪的话"的头号来源（2026-11-06 阿明报的问题①），
# 必须在出口剥掉——**成对的开闭标签连内容一起删**，孤立标签只删标签本身。
_TAG_PAIRS = ("thinking", "build", "analysis", "reasoning", "tool_call", "function_call")
_TAG_OPEN_RE = re.compile(r"<\s*(?:%s)\b[^>]*>(.*?)<\s*/\s*(?:%s)\s*>" % ("|".join(_TAG_PAIRS), "|".join(_TAG_PAIRS)), re.S | re.I)
_TAG_LOOSE_RE = re.compile(r"<\s*/?\s*(?:%s)\b[^>]*>" % "|".join(_TAG_PAIRS), re.I)


def _strip_model_tags(text: str) -> tuple[str, bool]:
    fixed = _TAG_OPEN_RE.sub("", text)
    fixed = _TAG_LOOSE_RE.sub("", fixed)
    # 剥完之后可能开头留了个空括号或多余空白
    fixed = re.sub(r"^[ \t]*[（(]\s*[）)][ \t]*", "", fixed)
    fixed = fixed.strip()
    return fixed, fixed != text


# 系统提示词里的"此刻"行偶尔会被整句复读出来（`现在是 10:16`），
# 这不是聊天，是把她自己脑子里的时间戳念出来了——直接不发。
_ECHO_PATTERNS = (
    re.compile(r"^现在是\s*\d{1,2}[:：]\d{2}$"),
    re.compile(r"^现在是\s*\d{1,2}月\d{1,2}日(\s*\d{1,2}[:：]\d{2})?$"),
    re.compile(r"^【[^】]{1,8}】.*$"),
    re.compile(r"^今天是\s*\d{1,4}年\d{1,2}月\d{1,2}日$"),
)


def _is_system_echo(text: str) -> bool:
    body = (text or "").strip()
    if not body or len(body) > 40:
        return False
    return any(pat.match(body) for pat in _ECHO_PATTERNS)


def _strip_markdown(text: str) -> tuple[str, bool]:
    fixed = text
    fixed = re.sub(r"\*\*([^*\n]+)\*\*", r"\1", fixed)
    fixed = re.sub(r"__([^_\n]+)__", r"\1", fixed)
    fixed = re.sub(r"`([^`\n]+)`", r"\1", fixed)
    fixed = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", fixed)
    fixed = re.sub(r"(?m)^\s*[-*]\s+", "", fixed)
    fixed = fixed.replace("```", "")
    return fixed, fixed != text


def _drop_jargon(text: str, where: str) -> tuple[str, bool]:
    """把带施工词的句子整句去掉；一句不剩就用兜底人话。"""
    if not any(word in text for word in JARGON):
        return text, False
    parts = [p for p in _SENT_SPLIT.split(text) if p.strip()]
    kept = [p for p in parts if not any(word in p for word in JARGON)]
    body = "".join(kept).strip()
    if not body:
        return FALLBACK.get(where, FALLBACK["private"]), True
    return body, True


def _strip_paths(text: str) -> tuple[str, bool]:
    """绝不把电脑上的路径甩给阿明（2026-11-10：她曾在 QQ 里发「完整版我放这了：C:\\…」。

    2026-11-16 修：原来那条 `[A-Za-z]:[\\/]...` 会把 **https:// 里的 `s://`**
    当成盘符路径删掉，结果一条 B 站分享被削成 `…我有点无语。\\nhttp`
    （QQ 截图实锤）。现在加 `(?<![\\w/])`：盘符前面必须是行首/空格/标点，
    `https` 里的 `s` 前面是 `p`（\\w），就不匹配了。
    """
    fixed = text
    fixed = re.sub(r"完整版我放这了[：:]\s*\S*", "", fixed)
    # (?<![\w/]) 是关键：别把 https:// 的 s:/ 当盘符
    fixed = re.sub(r"(?<![\w/])[A-Za-z]:[\\/][^\s，。！？；、）)]*", "", fixed)
    fixed = re.sub(r"\\\\[^\s，。！？；、）)]+", "", fixed)
    fixed = re.sub(r"file://\S*", "", fixed)
    fixed = re.sub(r"(?<![\w/])(?:data|deepseek_qq|docs|tools|web)[\\/][^\s，。！？；、）)]*", "", fixed)
    # 分享型链接：单独占一行的 URL 整行删掉（2026-11-16 P0-2：说感受就够，不贴链接）。
    # 不删正文中间的链接——他明确说"发我看看"时那是有用的。
    fixed = re.sub(r"\n\s*https?://\S+\s*$", "", fixed)
    # 兜底：万一别的环节已经把链接削成半截（http / https: / https://），
    # 这种孤儿串一眼就是 bug，直接抹掉，别让它落到 QQ 上。
    fixed = re.sub(r"\n?\s*(?:https?://?|https?:|http)\s*$", "", fixed, flags=re.I)
    return fixed, fixed != text


def _tidy_blank(text: str) -> str:
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\s+([，。！？、；：])", r"\1", text)
    # 去掉现在被清空的括号残骸 "()"、"（）"
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"（\s*）", "", text)
    return text.strip()


def _trim_chars(text: str, limit: int) -> tuple[str, bool]:
    if limit <= 0 or len(text) <= limit:
        return text, False
    head = text[:limit]
    cut = max(head.rfind("。"), head.rfind("！"), head.rfind("？"), head.rfind("~"), head.rfind("～"))
    if cut >= limit // 3:
        return head[: cut + 1].strip(), True
    return head.rstrip("，、；： ").strip(), True


def _log_hit(text: str, reasons: list[str], where: str) -> None:
    if not _cfg().get("log", True):
        return
    path = _root() / "data" / "voice_guard.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "where": where,
                "reasons": reasons,
                "text": text[:200],
            }, ensure_ascii=False) + "\n")
        _trim_log(path)
    except Exception as exc:  # noqa: BLE001
        log.debug("写 voice_guard 记录失败：%s", exc)


def _trim_log(path: Path, keep: int = 2000) -> None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    if len(lines) <= keep:
        return
    path.write_text("\n".join(lines[-keep:]) + "\n", encoding="utf-8")



# 上游错误话术绝不能当成她说的话发出去（2026-11-06 群里连出 3 条「模型请求失败…」还配了颜文字）
_UPSTREAM_ERROR = (
    "模型请求失败", "请稍后重试", "稍后再试", "insufficient_user_quota",
    "upstream service", "rate limit", "余额不足", "invalid_api_key",
    "请求过于频繁", "服务暂时不可用", "系统繁忙", "服务异常",
)
# 纯占位符（表情/图片/语音的入站标记）不是话，别单独发出去
_PLACEHOLDER_ONLY = ("[表情]", "[图片]", "[动画表情]", "[语音]", "[视频]", "[文件]", "[分享]")

# 连着两条都以（动作）开头就是舞台剧了：记一下上一条的时间，第二条把动作去掉
_LAST_OPEN_ACTION = {"at": 0.0}


def _is_upstream_error(text: str) -> bool:
    body = (text or "").strip()
    low = body.lower()
    if not body or len(body) > 120:
        return False
    if any(marker in low for marker in _UPSTREAM_ERROR):
        return True
    if len(body) <= 40 and "更换模型" in body and ("失败" in body or "重试" in body):
        return True
    return False


def _is_placeholder_only(text: str) -> bool:
    body = (text or "").strip()
    if not body:
        return False
    if body in _PLACEHOLDER_ONLY:
        return True
    # 只由问号/叹号/省略号组成的一小串（"？""？？""……"）不是话
    return len(body) <= 4 and all(ch in "？?！!…。.~～ " for ch in body)


def _strip_repeat_action(text: str, gap: float | None = None) -> tuple[str, bool]:
    """上一条也是（动作）开头，这条就只留话、不留动作。"""
    if gap is None:
        # 没有状态就不去重动作开头（gap=0），原文照发。
        gap = (adaptive._minutes(adaptive.signals(), kind="cooldown") * 60.0
               if adaptive.bound() else 0.0)
    match = _PAREN_RE.match(text.lstrip())
    if match is None or _is_kaomoji(match.group(1)):
        return text, False
    if _LAST_OPEN_ACTION["at"] and time.monotonic() - _LAST_OPEN_ACTION["at"] < gap:
        return text.lstrip()[match.end():].lstrip(), True
    return text, False


def _note_open_action(text: str) -> None:
    match = _PAREN_RE.match(text.lstrip())
    if match is not None and not _is_kaomoji(match.group(1)):
        _LAST_OPEN_ACTION["at"] = time.monotonic()


def reset_rhythm() -> None:
    """忘掉「上一条是不是动作开头」。

    测试里每句都当独立一句来验，不然前一句的（动作）会把后一句的动作削掉；
    重启/换会话时也可以调一下。
    """
    _LAST_OPEN_ACTION["at"] = 0.0


# ---------------------------------------------------------------- 主入口
def guard(text: str, *, where: str = "private", cfg: dict[str, Any] | None = None) -> GuardResult:
    """出口前收拾一遍。**不碰脏话**，不删颜文字/动作（只限量、翻译肢体）。"""
    raw = str(text or "")
    conf = dict(DEFAULTS)
    conf.update(cfg or _cfg())
    if not conf.get("enabled", True):
        return GuardResult(text=raw, changed=False)
    if not raw.strip():
        return GuardResult(text="", dropped=True, reasons=["empty"])

    body = raw
    reasons: list[str] = []

    body, hit = _fix_kaomoji(body)
    if hit:
        reasons.append("颜文字括号")

    body, hit = _strip_model_tags(body)
    if hit:
        reasons.append("模型标签")

    if _is_system_echo(body):
        return GuardResult(text="", dropped=True, reasons=["系统提示词回声"])

    if _is_upstream_error(body):
        return GuardResult(text="", dropped=True, reasons=["上游错误话术"])

    if _is_placeholder_only(body):
        return GuardResult(text="", dropped=True, reasons=["占位符不是话"])

    body, hit = _strip_paths(body)
    if hit:
        reasons.append("甩路径")

    body, hit = _strip_markdown(body)
    if hit:
        reasons.append("markdown")

    body, hit = _swap_body_actions(body)
    if hit:
        reasons.append("肢体动作→屏幕动作")

    body, hit = _strip_repeat_action(body)
    if hit:
        reasons.append("动作连发")

    body, hit = _limit_actions(body, int(conf.get("max_actions", 1)))
    if hit:
        reasons.append("动作过多")

    # 群里只留一个颜文字（2026-11-14 C-3）：实测她平均 0.60 个/条，群里活人 0.04 个/条
    kao_limit = int(conf.get("max_kaomoji_group", 1) if where == "group" else conf.get("max_kaomoji", 2))
    body, hit = _limit_kaomoji(body, kao_limit)
    if hit:
        reasons.append("颜文字过多")
    body, hit = _drop_jargon(body, where)
    if hit:
        reasons.append("施工腔")

    if _MULTI_NL.search(body):
        body = _MULTI_NL.sub("\n", body)
        reasons.append("分段太多")

    body, hit = _trim_chars(body, int(conf.get("max_chars", 220)))
    if hit:
        reasons.append("太长")

    body = _tidy_blank(body)
    _note_open_action(body)
    if not body.strip():
        return GuardResult(text="", dropped=True, reasons=reasons + ["empty_after_fix"])

    if reasons:
        _log_hit(raw, reasons, where)
        log.info("出戏闸收拾了一句（%s）：%s", "、".join(reasons), raw[:60])
    return GuardResult(text=body, changed=bool(reasons), reasons=reasons)


# ---------------------------------------------------------------- 假装做了没做的事
CLAIM_WORDS = ("画好了", "画完了", "给你画了", "我画了", "发你了", "发给你了", "做好了发你",
               "喏，", "看看这个", "图给你", "画得", "画的")
_MEDIA_HINT = ("[画]", "[图片]", "image", "drawings/")
# 反问/还没画/否认，都不算"我已经给你了"
_ASK_HINT = ("？", "?", "吗", "还没", "没画", "没做", "画不出", "不会画")


def claims_media(text: str) -> bool:
    """这句话是不是在说"我已经把图/文件给你了"。"""
    body = str(text or "")
    if any(h in body for h in _MEDIA_HINT):
        return False
    if any(h in body for h in _ASK_HINT):
        return False
    return any(w in body for w in CLAIM_WORDS)


def fake_claim_line(text: str, *, media: bool, where: str = "private") -> str:
    """她声称发了图/文件，但这一轮确实没有 → 返回该替换成的人话；没问题返回 ""。"""
    if media or not claims_media(text):
        return ""
    if where == "group":
        return "等下，鱼还没画出来，别急"
    return "等一下，鱼还没画出来呢，别急爸"


def stats() -> dict[str, Any]:
    path = _root() / "data" / "voice_guard.jsonl"
    out: dict[str, Any] = {"count": 0, "recent": []}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()[-200:]
    except OSError:
        return out
    out["count"] = len(lines)
    rows = []
    for line in lines[-12:]:
        try:
            rows.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    out["recent"] = rows
    return out