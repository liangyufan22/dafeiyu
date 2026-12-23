"""记忆库的常量与纯工具（2026-11-15 从 memory_bank.py 抽出）。

这里是唯一真身：`memory_bank.py` 与 `memory_parts/*` 都从这里取，别各留一份。
"""

from __future__ import annotations

from ..affect_dynamics import tag as affect_tag
from .. import adaptive

import json
import logging
import math
import re
import threading
import uuid
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

log = logging.getLogger(__name__)

FACT_CATEGORIES = ("偏好", "事件", "计划", "人物", "习惯", "边界", "工作", "其他")
MAX_FACTS = 2000
MAX_EPISODES = 2500
MAX_JOURNAL = 600
MAX_CORE = 40
MAX_KNOWLEDGE = 300


def _prune(rows: list[dict[str, Any]], cap: int) -> list[dict[str, Any]]:
    """超上限时按「重要性 + 强度 + 被想起次数 − 年龄」淘汰，别无脑砍最早的。

    2026-11-06 修（阿明："记不住东西"）：以前 `rows[-cap:]` 是纯粹的先进先出，
    600 条一到，10 月记下的、重要的、她反复想过的事实就全被最近几天刷屏的
    流水账挤掉了。现在只丢"不重要 + 弱 + 老"的那一批，且保持原有时间顺序。
    """
    if cap <= 0 or len(rows) <= cap:
        return rows
    now = datetime.now()

    def score(row: dict[str, Any]) -> float:
        try:
            imp = float(row.get("importance", 0.5) or 0.5)
        except (TypeError, ValueError):
            imp = 0.5
        try:
            strength = float(row.get("strength", 1.0) or 1.0)
        except (TypeError, ValueError):
            strength = 1.0
        try:
            recalled = int(row.get("recall_count", 0) or 0)
        except (TypeError, ValueError):
            recalled = 0
        age_days = 999.0
        try:
            age_days = (now - datetime.fromisoformat(str(row.get("ts") or ""))).total_seconds() / 86400
        except (TypeError, ValueError):
            log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: memory_bank:L70 副路径，失败不影响本轮结果
        bonus = 1.0 if row.get("status") == "active" else 0.0
        imp_w, recall_w, age_w = (adaptive.memory_prune_weights() if adaptive.bound()
                                   else (2.0, 0.3, 0.02))
        return imp * imp_w + strength + min(recalled, 5) * recall_w + bonus - age_days * age_w

    order = {id(row): idx for idx, row in enumerate(rows)}
    keep = sorted(rows, key=score, reverse=True)[:cap]
    keep.sort(key=lambda row: order[id(row)])
    return keep

# 提示词配额（全项目唯一一份）：以前 bank 直连切 facts[:8]/episodes[:5]、
# 分层 hub 切 facts[:9]/episodes[:6]，同一个 query 两条路召回的不是同一批，
# 现在只在这里切。`context_for_prompt(caps=...)` 可以覆盖，但没人该覆盖。
# 2026-11-10（阿明：她老翻旧账）：配额从 9/6/2/3 收到 6/4/2/2，核心从 12 条收到 6 条。
# 12 条"绝对不能忘的事"每轮都灌，是"每句话都证明自己记得"的直觉来源；
# 现在只留"他是谁 + 你们的规矩"，其余靠检索——检索不到就不提，这才是人。
CONTEXT_CAPS: dict[str, int] = {"facts": 6, "episodes": 4, "journals": 2, "knowledge": 2}
CONTEXT_CORE_LIMIT = 6
# 相关度门槛：命中分数里"真的和这句话有词/标签交集"的那部分（`recall_hits` 的 `match`）
# 低于它就整条不要。以前只按重要性/新鲜度也能凑满配额，于是每轮都在念清单。
CONTEXT_MIN_MATCH = 0.01
# 时间线兜底的"相关"判定用：这些 2-gram 是口水词，撞上了不代表在说同一件事
# （"为什么"里有"什么"、"今天中午吃什么"也会撞上"什么"）。
# 判定要求：至少 2 个非口水词交集，才把时间线端上来。
_TIMELINE_STOP = {
    "什么", "怎么", "为什", "么好", "好呢", "今天", "明天", "昨天", "现在",
    "我们", "你们", "他们", "自己", "这个", "那个", "一个", "一下", "可以",
    "不是", "就是", "还是", "然后", "所以", "因为", "但是", "如果", "没有",
}
# 只有他这句话明显在"提旧事"时，才允许模糊回忆插一条；否则宁可空着。
_MEMORY_ASK = re.compile(r"(记得|还记得|以前|上次|曾经|那时候|你说过|我是不是说过)")
# 检索"命中"判定时不算数的词：纯数字（"12"会撞上所有日期/时间）和口水词、泛用动词
# （"等于""乘以"）。撞上这些不代表在说同一件事，不能当作记忆相关的证据。
_MATCH_STOP = _TIMELINE_STOP | {
    "等于", "乘以", "除以", "加上", "减去", "多少", "几个", "几呀", "几呢",
    "可以", "是不", "不是", "就是", "还是", "然后", "所以", "因为", "但是",
    "如果", "没有", "一个", "一下", "这个", "那个", "我们", "你们", "他们",
    "自己", "什么", "怎么", "为何", "为什", "么好", "好呢",
}
# 检索候选池：16 条时常被经历/日记挤占，最后只剩两条事实进提示词
CONTEXT_POOL = 48

# 配额能不能被配置改：以前不能（写死的模块常量），面板上那 6 个键改了等于没改。
# 现在 run.py 启动时调一次 `configure(cfg)`，把 `bot.memory_context` 真的接上。
_CONTEXT_CONFIGURED = False


def configure(cfg: Any) -> dict[str, Any]:
    """把 `bot.memory_context` 接进模块常量。返回实际生效的值，方便自检。

    2026-11-23：auto 键不再从 config 里读固定数字；配额、门槛、tag 权重都由
    adaptive 从当前关系/负载/记忆压力投影。`raw` 只保留给非 auto 的 pool。
    """
    global CONTEXT_CAPS, CONTEXT_CORE_LIMIT, CONTEXT_MIN_MATCH, CONTEXT_POOL, _CONTEXT_CONFIGURED
    global TAG_WEIGHT, GROUP_NOISE_PENALTY, EXTERNAL_PENALTY
    raw: dict[str, Any] = {}
    try:
        raw = (cfg.get("bot.memory_context", {}) or {}) if cfg is not None else {}
    except Exception:  # noqa: BLE001
        raw = {}
    try:
        from .. import adaptive

        dyn = adaptive.memory_context_caps()
        CONTEXT_CAPS = {
            "facts": max(0, int(dyn["facts"])),
            "episodes": max(0, int(dyn["episodes"])),
            "journals": max(0, int(dyn["journals"])),
            "knowledge": max(0, int(dyn["knowledge"])),
        }
        CONTEXT_CORE_LIMIT = max(0, int(dyn["core_limit"]))
        CONTEXT_MIN_MATCH = max(0.0, min(1.0, float(dyn["min_match"])))
        TAG_WEIGHT = adaptive.tag_weight()
        GROUP_NOISE_PENALTY = adaptive.group_noise_penalty()
        EXTERNAL_PENALTY = adaptive.external_penalty()
    except Exception as exc:  # noqa: BLE001  # silent-ok: adaptive 未 bind 时保留模块默认
        log.debug("自适应投影失败，保留模块默认：%s", exc)
    try:
        if "pool" in raw:
            CONTEXT_POOL = max(8, min(400, int(raw["pool"])))
    except (TypeError, ValueError):
        log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: memory_bank:L132 副路径，失败不影响本轮结果
    _CONTEXT_CONFIGURED = True
    return {
        "caps": dict(CONTEXT_CAPS),
        "core_limit": CONTEXT_CORE_LIMIT,
        "min_match": CONTEXT_MIN_MATCH,
        "pool": CONTEXT_POOL,
    }


def context_settings() -> dict[str, Any]:
    """当前真正在用的配额（控制台/自检用）。"""
    return {
        "caps": dict(CONTEXT_CAPS),
        "core_limit": CONTEXT_CORE_LIMIT,
        "min_match": CONTEXT_MIN_MATCH,
        "pool": CONTEXT_POOL,
        "configured": _CONTEXT_CONFIGURED,
    }


_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
_LATIN = re.compile(r"[a-zA-Z0-9]{2,}")


def normalize(text: str) -> str:
    return re.sub(r"[\s，。！？、,.!?~～：:；;“”\"'（）()]", "", text or "").lower()


def tokens(text: str) -> set[str]:
    text = (text or "").lower()
    out: set[str] = set(_LATIN.findall(text))
    for run in _CJK_RUN.findall(text):
        if len(run) == 1:
            out.add(run)
        else:
            out.update(run[i : i + 2] for i in range(len(run) - 1))
    return out


# 近义/同指词组：同一件事她和他会说成不同的词（"白米饭"就是 token，"闹脾气"就是
# 生气），纯字面命中抓不到。把每组词收成一个 tag，检索时 tag 相同算一次弱命中。
SYNONYM_GROUPS: dict[str, tuple[str, ...]] = {
    "吃饭": ("白米饭", "米饭", "吃饭", "token", "tokens", "喂饭", "口粮", "吃的", "加餐"),
    "生气": ("闹脾气", "生气", "不高兴", "气鼓鼓", "委屈", "恼", "甩脸色", "瘪嘴"),
    "累困": ("累", "困", "睡", "睡觉", "躺下", "熬夜", "没精神", "蔫", "打哈欠", "困了"),
    "撒娇": ("撒娇", "撒个娇", "黏人", "赖着", "抱抱", "摸摸", "要人陪", "缠着", "傲娇", "哄我"),
    "游戏": ("游戏", "打游戏", "开黑", "副本", "上分", "steam", "手柄", "联机"),
    "视频": ("b站", "bilibili", "哔哩哔哩", "视频", "刷视频", "投稿", "up主", "弹幕", "直播"),
    "电脑": ("电脑", "机器", "主机", "屏幕", "显卡", "内存", "机箱", "进程", "程序"),
    "恋爱": ("爸爸", "主人", "阿明", "男朋友", "他", "想他", "喜欢", "爱他"),
    "学习": ("学", "教程", "笔记", "记住", "看懂", "研究", "琢磨"),
    "群聊": ("群", "群里", "群聊", "群友", "讨论", "热闹"),
    "天气": ("天气", "下雨", "晴", "温度", "冷不冷", "热不热"),
    "钱": ("钱", "充值", "余额", "额度", "贵", "便宜", "账单"),
}

_TAG_INDEX: dict[str, str] = {}
for _tag, _words in SYNONYM_GROUPS.items():
    for _w in _words:
        _TAG_INDEX[_w.lower()] = _tag

# 一个近义 tag 命中 ≈ 共享两个实词的分量（idf 对常见词约 0.6~1.2）
TAG_WEIGHT = 1.45
# 群聊摘要（"群 xxxx 里刚才在聊：…"）在问"她自己的事"时不该霸榜
GROUP_NOISE_PENALTY = 0.55

# 记忆来自哪儿：owner=他说的/我们之间的事；bili=B 站；friend_space=别人空间；self_infer=她自己想的。
# 2026-11-06 加：以前"UP 主的观点"和"他说过的事"躺在同一层，她会拿别人的话当他的喜好讲。
EXTERNAL_ORIGINS = ("bili", "friend_space")
ORIGIN_LABEL = {"bili": "B 站", "friend_space": "别人空间", "self_infer": "我自己想的"}
EXTERNAL_PENALTY = 0.85


def origin_of(hit: dict[str, Any]) -> str:
    """这条记忆来自哪儿。认不出就当 owner（老数据没有 origin 字段）。"""
    item = hit.get("item") if isinstance(hit, dict) else None
    src = item if isinstance(item, dict) else (hit if isinstance(hit, dict) else {})
    return str((src or {}).get("origin") or "owner")


def origin_tag(hit: dict[str, Any]) -> str:
    """渲染用的出处前缀；owner 的事不加前缀（保持老格式）。"""
    label = ORIGIN_LABEL.get(origin_of(hit))
    return f"（{label}）" if label else ""


def _is_group_noise(text: str) -> bool:
    head = (text or "")[:48]
    return head.startswith("群 ") or "里刚才在聊" in head or "群里在聊" in head


def tags_of(text: str) -> set[str]:
    """把一句话里出现的近义词都映射成 tag（用于跨说法召回）。"""
    low = (text or "").lower()
    out: set[str] = set()
    for word, tag in _TAG_INDEX.items():
        if word in low:
            out.add(tag)
    return out


def _similar(a: str, b: str) -> bool:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return False
    jaccard = len(ta & tb) / len(ta | tb)
    return jaccard >= 0.86 and abs(len(na) - len(nb)) <= max(6, int(len(na) * 0.6))


def _recency(ts: str | None, now: datetime, half_life_days: float | None = None) -> float:
    if not ts:
        return 0.0
    try:
        then = datetime.fromisoformat(ts)
    except ValueError:
        return 0.0
    if half_life_days is None:
        try:
            from .. import adaptive

            half_life_days = adaptive.memory_half_life_days()
        except Exception:  # noqa: BLE001
            half_life_days = 30.0
    days = max(0.0, (now - then).total_seconds() / 86400.0)
    return 0.5 ** (days / max(0.1, float(half_life_days)))


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _load_list(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    items = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            items.append(item)
    return items


def _write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _write_list(path: Path, items: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for item in items:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
    tmp.replace(path)
def _why_line(age_days: float | None, item: dict[str, Any],
              hits: list[str], tag_hits: list[str]) -> str:
    """一句人话，面板直接显示。"""
    bits: list[str] = []
    if age_days is not None:
        if age_days < 1:
            bits.append("今天刚记的")
        elif age_days < 7:
            bits.append(f"{int(age_days)} 天前记的")
        elif age_days < 60:
            bits.append(f"{int(age_days)} 天前记的（有点旧了）")
        else:
            bits.append(f"{int(age_days)} 天前记的（很旧，除非很重要否则少提）")
    importance = float(item.get("importance") or 0)
    if importance >= 0.8:
        bits.append("分量很重")
    elif importance >= 0.6:
        bits.append("中等分量")
    elif importance > 0:
        bits.append("分量轻")
    strength = float(item.get("strength") or 0)
    if strength >= 1.6:
        bits.append("被反复想起过")
    if hits:
        bits.append("命中：" + "、".join(hits[:4]))
    if tag_hits:
        bits.append("换说法也对得上：" + "、".join(tag_hits[:3]))
    if not hits and not tag_hits:
        bits.append("这次没命中关键词（靠时间或重要性进来）")
    return "；".join(bits)
