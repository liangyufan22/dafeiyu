# -*- coding: utf-8 -*-
"""给说说按文案配一张大肥鱼图（2026-11-18）。

只从 data/qzone_photos/manifest.json 这张白名单里选——清单里的每一张都是
逐张核对过的蓝色鲸鱼娘角色图，所以「照片一定是关于大肥鱼的」是机制保证，
不是靠提示词求模型别乱配。

匹配是纯规则、零模型、可单测：
  标签直接命中 + 场景词分组命中 + 图权重，最近用过的图直接排除；
  完全没命中时从通用图里挑一张兜底（宁可配得泛，也不空着发）。
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "data" / "qzone_photos" / "manifest.json"

# (文案里的线索词, 对应图片标签要含有的词)。注意不用单字「鱼」：她自称就是鱼，
# 会把每条说说都误判成"想鲸鱼"。
SCENE_GROUPS = (
    (("吃饭", "干饭", "饭", "饿", "吃", "美食", "零食", "馋", "碗"),
     ("吃饭", "吃东西", "捧碗", "干饭", "美食", "一口")),
    (("睡觉", "困", "晚安", "被窝", "赖床", "熬夜", "睡前", "梦", "夜"),
     ("睡衣", "晚安", "睡觉", "睡前", "被窝", "床上", "夜间", "赖床")),
    (("鲸鱼", "小鲸", "抱鲸", "玩偶"),
     ("抱鲸鱼", "鲸鱼", "抱鲸", "小鲸")),
    (("开心", "高兴", "快乐", "哈哈", "好笑", "乐", "好玩", "兴奋", "笑"),
     ("招手", "微笑", "眨眼", "Q版", "萌", "可爱")),
    (("安静", "发呆", "无聊", "没事", "坐着", "一个人", "平静", "摸鱼"),
     ("安静", "平静", "发呆", "双手交叠", "站姿", "日常")),
    (("你好", "嗨", "打招呼", "招手", "挥手"),
     ("招手", "抬手", "挥手", "打招呼")),
)

FALLBACK_IDS = (
    "astrbot/10_安静微笑.png",
    "astrbot/05_站姿.png",
    "astrbot/01_招手微笑.png",
)


def load_manifest(path: Path | str | None = None) -> dict[str, Any]:
    target = Path(path) if path else MANIFEST
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"images": [], "sources": []}
    if not isinstance(data, dict) or not isinstance(data.get("images"), list):
        return {"images": [], "sources": []}
    return data


def _available(images: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for item in images:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        rel = str(item.get("path") or "")
        if not rel:
            continue
        p = Path(rel) if Path(rel).is_absolute() else ROOT / rel
        if p.is_file():
            out.append(dict(item, _file=p))
    return out


def _score(text: str, image: dict[str, Any]) -> float:
    tags = [str(t) for t in (image.get("tags") or [])]
    joined = " ".join(tags)
    score = 0.0
    for tag in tags:
        if len(tag) >= 2 and tag in text:
            score += 12 + min(len(tag), 6)
    for cues, hints in SCENE_GROUPS:
        if any(cue in text for cue in cues) and any(h in joined for h in hints):
            score += 18
    score *= float(image.get("weight", 1.0) or 0.0)
    return score


def pick(
    text: str,
    *,
    recent_ids: Iterable[str] = (),
    rng: random.Random | None = None,
    manifest_path: Path | str | None = None,
) -> dict[str, Any] | None:
    """按文案选图。返回含绝对 path 的字典；图库不存在/文件缺失时返回 None。"""
    used = {str(x) for x in (recent_ids or ())}
    images = [im for im in _available(load_manifest(manifest_path).get("images") or [])
              if im["id"] not in used]
    if not images:
        return None
    chooser = rng or random
    ranked = sorted(((_score(text, im), im) for im in images), key=lambda kv: -kv[0])
    best = ranked[0][0] if ranked else 0
    if best > 0:
        # 文案明确指向某类场景时优先最贴的那张；只在同分时随机。
        # 连续重复靠 recent_ids 去重，不靠随机性冲淡语义。
        top = [im for s, im in ranked if s == best]
    else:
        fallback = [im for im in images if im["id"] in FALLBACK_IDS] or images
        top = fallback
    chosen = chooser.choice(top)
    return {
        "id": chosen["id"],
        "path": str(chosen["_file"]),
        "tags": chosen.get("tags") or [],
        "source": chosen.get("source") or "",
        "license": chosen.get("license") or "",
    }
