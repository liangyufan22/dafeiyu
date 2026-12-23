"""她那句话能不能说出口：按"这条事实属于哪一档"判断，不再只认词表。

以前的出口隐私只做两件事：词表（`bot.privacy.terms`）命中整句换「这个不方便说」、
手机号/邮箱正则。问题有两个：

1. **身份被当成隐私**：词表里有"阿明"，于是群里她说不出"我主人阿明"。
   阿明 2026-11-14 拍板：主人身份是公开的，群里照喊爸爸 ⇒ 名字必须放行，
   真正要拦的是手机号、全名、学校、住址、钱、身体、以及**我们私聊的内容**。
2. **事实级泄露拦不住**：她可能用别的说法把私聊里的事讲出去（不带任何一个敏感词），
   词表永远拦不到。现在共享人物图里每条事实都带 `privacy` 档位，
   出口就拿"这句话像不像某条 secret / owner 事实"来判。

三档 × 四听众（`social_graph.AUDIENCE_ALLOWED` 管输入，这里管输出）：

    group  群里：public 能说；owner 只"知道有这回事"，要模糊化；secret 一律拒
    owner  跟主人本人私聊：public / owner 都能说；secret 只有他主动问起才说（这里放行，由上游把控）
    private 面板/自己：全放

对外只有 `filter_text()` 一个入口，返回 `(新文本, 命中说明)`；没命中就原样返回。
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable

from .memory_bank import tokens

log = logging.getLogger(__name__)

DEFAULT_CFG = {
    "enabled": True,
    "secret_action": "refuse",     # refuse = 整句换成话术；blank = 删掉这半句
    "owner_action": "deflect",     # deflect = 不解释直接拐话题（默认）；soften = "他最近有点事"；keep = 不管
    "match_ratio": 0.35,           # secret：一句话里命中某条事实多少比例才算"在说这件事"
    "min_grams": 2,                # secret：至少共享几个 2-gram
    # owner 档要松一点才不会被误伤：迁移把他 459 条旧事实全划成 owner 了。
    # 但也不能太松——2026-11-14 起群里 owner 事实是"递进去但不许说"，
    # 宁可多拦（显得记性差），不可漏。
    "owner_ratio": 0.5,
    "owner_min_grams": 3,
}

REFUSE_LINE = "这个不方便说"
# 拐话题，不承认"这里有秘密"——说"不方便说"等于告诉对方"这儿有事"。
DEFLECT_LINE = "换个话题嘛，鱼今天有点懒"
SOFTEN_LINE = "他最近有点事，具体的我就不往外讲了"

# 真实全名/学号/学校这类：这些无论身份是否公开都要拦（阿明 2026-11-14 只公开"身份"）
_HARD_RE = (
    re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)"),            # 手机号
    re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}"),        # 邮箱
    re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)"),            # 身份证
    re.compile(r"李明|李强"),                         # 真实全名（"阿明"这个称呼是公开的）
)


def _conf(cfg: dict | None) -> dict:
    out = dict(DEFAULT_CFG)
    if isinstance(cfg, dict):
        for key in DEFAULT_CFG:
            if key in cfg and cfg[key] is not None:
                out[key] = cfg[key]
    return out


def hard_hit(text: str) -> str:
    """手机号/邮箱/身份证/真实全名——这类一律拦，跟档位无关。"""
    value = str(text or "")
    for pat in _HARD_RE:
        found = pat.search(value)
        if found:
            return found.group(0)
    return ""


def _fact_index(graph: Any, *, limit: int = 400) -> list[dict[str, Any]]:
    """把带档位的事实（secret 优先，其次 owner）读出来做比对索引。

    只读 active 的、且只取 `privacy != 'public'` 的——public 的是"可以说"的，
    拿来做拦截索引只会误伤。
    """
    if graph is None:
        return []
    try:
        rows = graph.conn.execute(
            "SELECT id,about,text,privacy FROM fact WHERE valid_to='' AND privacy IN ('secret','owner')"
            " ORDER BY CASE privacy WHEN 'secret' THEN 0 ELSE 1 END, importance DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    except Exception as exc:  # noqa: BLE001
        log.debug("读事实索引失败：%s", exc)
        return []
    out: list[dict[str, Any]] = []
    for row in rows:
        grams = {g for g in tokens(row["text"]) if len(g) >= 2}
        if len(grams) < 2:
            continue
        out.append({
            "id": row["id"],
            "about": row["about"],
            "text": row["text"],
            "privacy": row["privacy"],
            "grams": grams,
        })
    return out


_PHRASE_CACHE: dict[str, Any] = {"key": None, "secret": (), "owner": ()}

# "这句话在说他"：没有这些指代词，就算命中短语也不拦（否则日常闲聊会被误伤）
_OWNER_REF = ("他", "她主人", "爸爸", "主人", "阿明", "我爸", "我爹")


def _phrases(text: str, size: int = 4) -> set[str]:
    """切 4 字片段（字符级，不依赖分词）："阿明住在学校北边的宿舍楼" → 学校北边 / 北边的宿 …"""
    body = re.sub(r"[^一-鿿A-Za-z0-9]", "", str(text or ""))
    if len(body) < size:
        return set()
    return {body[i:i + size] for i in range(len(body) - size + 1)}


def _keyphrases(graph: Any) -> tuple[set[str], set[str]]:
    """从保密/私聊事实里抽"关键短语"，用来抓**换个说法**的漏。

    为什么还要这一套：按 2-gram 覆盖率判相似，遇到"她只提一句'最不喜欢编译原理'"就抓不到
    （覆盖率算下来才 0.15）。4 字短语"编译原理""聊到两点""压力很大"命中就够可疑了。

    但要防误伤（第一版在真实聊天上误伤 26.7%）：所以
    1. **df 必须在全部事实上算**——只出现在 1~2 条事实里的短语才算"关键"；
    2. 命中短语还要求这句话**确实在说他**（`_OWNER_REF`），否则"刷到个三角洲片段"也会被拦。
    """
    if graph is None:
        return set(), set()
    try:
        total = int(graph.conn.execute("SELECT COUNT(*) c FROM fact WHERE valid_to=''").fetchone()["c"])
    except Exception:  # noqa: BLE001
        return set(), set()
    if _PHRASE_CACHE["key"] == total:
        return set(_PHRASE_CACHE["secret"]), set(_PHRASE_CACHE["owner"])
    df: dict[str, int] = {}
    buckets: dict[str, set[str]] = {"secret": set(), "owner": set()}
    try:
        for row in graph.conn.execute("SELECT text FROM fact WHERE valid_to='' LIMIT 3000").fetchall():
            for phrase in _phrases(row["text"]):
                df[phrase] = df.get(phrase, 0) + 1
        for row in graph.conn.execute(
            "SELECT text,privacy FROM fact WHERE valid_to='' AND privacy IN ('secret','owner')"
            " ORDER BY importance DESC LIMIT 400"
        ).fetchall():
            for phrase in _phrases(row["text"]):
                if df.get(phrase, 0) <= 2:          # 只在这 1~2 条里出现过 → 够特异
                    buckets[str(row["privacy"])].add(phrase)
    except Exception as exc:  # noqa: BLE001
        log.debug("抽关键短语失败：%s", exc)
        return set(), set()
    secret = buckets["secret"]
    owner = buckets["owner"] - secret
    _PHRASE_CACHE.update({"key": total, "secret": tuple(sorted(secret)), "owner": tuple(sorted(owner))})
    return secret, owner


def _phrase_hit(text: str, phrases: Iterable[str]) -> str:
    value = re.sub(r"[^一-鿿A-Za-z0-9]", "", str(text or ""))
    for phrase in phrases:
        if phrase and phrase in value:
            return phrase
    return ""


def _best_match(text: str, facts: Iterable[dict[str, Any]], *, ratio: float, min_grams: int) -> dict[str, Any] | None:
    grams = {g for g in tokens(text) if len(g) >= 2}
    if not grams:
        return None
    best = None
    best_score = 0.0
    for fact in facts:
        shared = grams & fact["grams"]
        if len(shared) < min_grams:
            continue
        score = len(shared) / float(len(fact["grams"]))
        if score >= ratio and score > best_score:
            best, best_score = fact, score
    if best is None:
        return None
    return {"id": best["id"], "privacy": best["privacy"], "score": round(best_score, 2), "text": best["text"]}


def filter_text(
    text: str,
    *,
    audience: str = "group",
    graph: Any = None,
    cfg: dict | None = None,
) -> tuple[str, dict[str, Any]]:
    """出口过滤。返回 `(新文本, {"acted": 档位|"hard", "why": 说明})`。"""
    value = str(text or "")
    conf = _conf(cfg)
    if not conf["enabled"] or not value.strip():
        return value, {}

    hit = hard_hit(value)
    if hit and audience in ("group", "shared"):
        log.info("出口隐私：命中硬规则 %s", hit[:12])
        return REFUSE_LINE, {"acted": "hard", "why": f"含 {hit[:6]}…"}

    if audience not in ("group", "shared"):
        return value, {}          # 私聊/面板不拦（他自己的信息自己看）

    # 先查关键短语（抓"换个说法"的漏），再走比例匹配（抓"整句在复述"）
    try:
        secret_phrases, owner_phrases = _keyphrases(graph)
        about_him = any(word in value for word in _OWNER_REF)
        hit_phrase = _phrase_hit(value, secret_phrases) if about_him else ""
        if hit_phrase and conf["secret_action"] == "refuse":
            log.info("出口隐私：命中保密短语 %s", hit_phrase)
            return REFUSE_LINE, {"acted": "secret", "why": f"含「{hit_phrase}」"}
        owner_hit_phrase = _phrase_hit(value, owner_phrases) if about_him else ""
        if owner_hit_phrase:
            action0 = str(conf.get("owner_action") or "deflect")
            log.info("出口隐私：命中私聊短语 %s（%s）", owner_hit_phrase, action0)
            if action0 == "deflect":
                return DEFLECT_LINE, {"acted": "owner", "why": f"含「{owner_hit_phrase}」"}
            if action0 == "soften":
                return SOFTEN_LINE, {"acted": "owner", "why": f"含「{owner_hit_phrase}」"}
    except Exception as exc:  # noqa: BLE001
        log.debug("关键短语检查失败：%s", exc)

    facts = _fact_index(graph)
    secrets = [f for f in facts if f["privacy"] == "secret"]
    owners = [f for f in facts if f["privacy"] == "owner"]
    match = _best_match(value, secrets, ratio=float(conf["match_ratio"]), min_grams=int(conf["min_grams"]))
    if match and conf["secret_action"] == "refuse":
        log.info("出口隐私：这句像某条保密事实（%.2f）", match["score"])
        return REFUSE_LINE, {"acted": "secret", "why": f"像保密事实 {match['id']}（{match['score']}）"}
    match = _best_match(value, owners,
                        ratio=float(conf.get("owner_ratio", 0.5)),
                        min_grams=int(conf.get("owner_min_grams", 3)))
    action = str(conf.get("owner_action") or "deflect")
    if match and action == "soften":
        log.info("出口隐私：这句像私聊里的事（%.2f），模糊化", match["score"])
        return SOFTEN_LINE, {"acted": "owner", "why": f"像私聊事实 {match['id']}（{match['score']}）"}
    if match and action == "deflect":
        log.info("出口隐私：这句像私聊里的事（%.2f），拐话题", match["score"])
        return DEFLECT_LINE, {"acted": "owner", "why": f"像私聊事实 {match['id']}（{match['score']}）"}
    if match:
        return value, {"acted": "owner", "why": f"命中 {match['id']}（{match['score']}）"}
    return value, {}


def panel(graph: Any, *, cfg: dict | None = None) -> dict[str, Any]:
    """控制台/命令看的：现在有多少条保密事实、多少条私聊事实、阈值多少。"""
    conf = _conf(cfg)
    counts = {"secret": 0, "owner": 0, "public": 0}
    recent: list[dict[str, Any]] = []
    if graph is not None:
        try:
            for row in graph.conn.execute(
                "SELECT privacy, COUNT(*) c FROM fact WHERE valid_to='' GROUP BY privacy"
            ).fetchall():
                counts[str(row["privacy"])] = int(row["c"])
            for row in graph.conn.execute(
                "SELECT id,about,text,privacy FROM fact WHERE valid_to='' AND privacy IN ('secret','owner')"
                " ORDER BY created_at DESC LIMIT 8"
            ).fetchall():
                recent.append({"id": row["id"], "about": row["about"],
                               "text": str(row["text"])[:60], "privacy": row["privacy"]})
        except Exception as exc:  # noqa: BLE001
            log.debug("隐私面板读库失败：%s", exc)
    return {"ok": True, "enabled": bool(conf["enabled"]), "config": conf,
            "counts": counts, "recent": recent}
