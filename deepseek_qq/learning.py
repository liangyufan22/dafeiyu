"""
学习系统：加载心理学知识库，注入到每次对话的prompt里
让大肥鱼基于心理学定律自然行动，而不是靠硬编码规则。
"""
import random
import logging
import re
from datetime import date
from pathlib import Path

log = logging.getLogger("deepseek_qq.learning")

_KNOWLEDGE_DIR = Path(__file__).resolve().parent.parent / "data" / "knowledge"
_cache: dict[str, str] = {}
_loaded = False
_daily_state: dict | None = None
_daily_state_date: str = ""


def reload(force: bool = False) -> None:
    """重新加载所有知识库文件（幂等：已加载过且没要求强制，就跳过）。

    以前 `brain.__init__` 每次都直接调 `reload()` 绕过 `_loaded` 守卫，
    进程一重建就整批重读 —— 日志里"学习系统加载了 12 个知识库文件"出现 44 次。
    """
    global _cache, _loaded
    if _loaded and not force:
        return
    _cache = {}
    _digest_cache.clear()
    if not _KNOWLEDGE_DIR.exists():
        _loaded = True
        return
    for f in sorted(_KNOWLEDGE_DIR.glob("*.md")):
        try:
            text = f.read_text(encoding="utf-8")
            lines = []
            for line in text.splitlines():
                s = line.strip()
                if not s or s.startswith("#") or s.startswith("更新时间"):
                    continue
                lines.append(line)
            _cache[f.stem] = "\n".join(lines)
        except Exception as e:
            log.warning("加载知识库 %s 失败: %s", f.name, e)
    _loaded = True
    log.info("学习系统加载了 %d 个知识库文件: %s", len(_cache), ", ".join(_cache.keys()))


def _ensure_daily_state() -> dict:
    """每天早上生成一次今日状态。"""
    global _daily_state, _daily_state_date
    today = date.today().isoformat()
    if _daily_state is None or _daily_state_date != today:
        _daily_state = {
            "extraversion": random.choice(["外向", "安静", "正常"]),
            "stability": random.choice(["情绪稳", "有点敏感", "起伏大"]),
            "talkativeness": random.choice(["话多", "正常", "话少"]),
            "energy": random.choice(["有劲", "正常", "有点累"]),
        }
        _daily_state_date = today
        log.info("今日状态: %s", _daily_state)
    return _daily_state


# 情境 → 知识库文件（按优先级）。每条规则只在命中时取 1~2 句要点，
# 不再把 6 千多字的整库塞进每轮 prompt（那是 token 消耗最大的一块）。
_DIGEST_RULES: tuple[tuple[str, str], ...] = (
    (r"群|大家|群友|@", "10_groupchat"),
    (r"困|睡|熬夜|早八|起床|失眠|几点", "08_sleep"),
    (r"累|没电|人多|不想说话|社交|社恐", "07_social_battery"),
    (r"难过|难受|委屈|哭|emo|烦|生气|气死|不爽|伤心", "01_mood"),
    (r"懒|拖延|摆烂|坚持|控制不住|意志|自律", "04_willpower"),
    (r"为什么|是不是|觉得|理解|意思|矛盾|凭什么", "03_cognition"),
    (r"怎么样|怎么|咋|说|语气|表达|回我", "06_language"),
    (r"习惯|动作|老是|总是|又", "05_behavior"),
)
_DIGEST_FALLBACK = ("01_mood", "06_language")
_digest_cache: dict[str, str] = {}

# 每个知识库压成一句"能直接影响说话方式"的准则：保留结论，丢掉实验细节。
# 完整知识库（12 个 md）仍然保留在 data/knowledge 里供学习/控制台查看。
_PRINCIPLES: dict[str, str] = {
    "01_mood": "情绪会回落到基线，被惹了不会一直气；阴雨闷热只会让人稍微烦一点",
    "02_psychology": "被需要会开心，被忽视会闷；先接住情绪再讲道理",
    "03_cognition": "人不是完全理性：累了会多想，会把中性的话听成针对自己；先确认再反应",
    "04_willpower": "意志力是会用完的，累了就容易摆烂；别在最累的时候硬撑",
    "05_behavior": "紧张或尴尬时会有小动作，习惯比决心更可靠",
    "06_language": "对方短我也短，对方长我别比他长；先回他那句，再补自己的",
    "07_social_battery": "聊久了社交电量会掉，没电时回复会变短、想一个人待着",
    "08_sleep": "连续熬夜会累积情绪问题；困的时候说话短、卡壳、语序乱",
    "09_memory": "刚发生的事记得清，久了只记得情绪和结论；细节要现问",
    "10_groupchat": "群里看到不回是常态，被@才回是默认；别抢话、别刷屏",
    "11_timing": "晚上情绪更容易低，深夜别做重大决定，也别在深夜翻旧账",
    "12_drives": "亲密感靠日常小事累积，不靠一次说很多；被记住的小事最戳人",
}


def _digest_of(stem: str) -> str:
    """优先用人工压缩的准则；没有就退回去抽知识库里的短句。"""
    curated = _PRINCIPLES.get(stem)
    if curated:
        return curated
    text = _cache.get(stem, "")
    if not text:
        return ""
    picks: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("- "):
            s = s[2:].strip()
        elif s[:2] in ("1.", "2.", "3.", "4.", "5."):
            s = s[2:].strip()
        else:
            continue
        s = s.replace("**", "")
        if len(s) < 6:
            continue
        picks.append(s[:46])
        if len(picks) >= 2:
            break
    return "；".join(picks)


def get_prompt_digest(situation: str = "", budget: int = 320) -> str:
    """给每轮对话用的极简版心理学提示：只挑当前情境相关的两三条要点。"""
    if not _loaded:
        reload()
    if not _cache:
        return ""
    key = f"{situation}|{budget}"
    if key in _digest_cache:
        return _digest_cache[key]
    stems: list[str] = []
    for pattern, stem in _DIGEST_RULES:
        if stem in stems:
            continue
        if situation and re.search(pattern, situation):
            stems.append(stem)
        if len(stems) >= 2:
            break
    if not stems:
        stems = list(_DIGEST_FALLBACK)
    bits = [b for b in (_digest_of(s) for s in stems) if b]
    ds = _ensure_daily_state()
    mood_line = "、".join(str(v) for v in ds.values())
    body = "｜".join(bits)
    out = f"【内化的心理学要点】{body}" if body else ""
    if mood_line:
        out += f"\n【今日状态】{mood_line}"
    if len(out) > budget:
        out = out[:budget] + "…"
    _digest_cache[key] = out
    return out

