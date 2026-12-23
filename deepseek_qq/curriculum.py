"""中小学课程知识地图：按学段/科目检索，不复制教材原文。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

PATH = Path("data/curriculum.json")
_CACHE: dict[str, Any] | None = None

STAGES = ("小学", "初中", "高中")
SUBJECT_ALIASES = {
    "语文": ("语文", "作文", "阅读", "文言文", "古诗", "字词"),
    "数学": ("数学", "函数", "方程", "几何", "三角", "导数", "概率", "计算题"),
    "英语": ("英语", "单词", "语法", "时态", "完形", "阅读", "续写", "听力"),
    "物理": ("物理", "力学", "电学", "电路", "浮力", "压强", "电磁", "牛顿"),
    "化学": ("化学", "化学式", "方程式", "酸碱盐", "元素", "有机", "摩尔"),
    "生物": ("生物", "细胞", "遗传", "光合", "呼吸", "生态", "免疫"),
    "历史": ("历史", "朝代", "抗战", "改革", "古代史", "近代史", "世界史"),
    "地理": ("地理", "地图", "气候", "等高线", "洋流", "区域", "经纬"),
    "道德与法治": ("道德与法治", "政治", "法治", "宪法", "未成年人", "权利义务"),
    "思想政治": ("思想政治", "政治", "哲学", "经济生活", "政治生活", "文化生活"),
    "科学": ("科学", "实验", "观察", "植物", "动物", "天气"),
    "信息技术": ("信息技术", "编程", "python", "算法", "电脑", "网络", "人工智能"),
    "通用技术": ("通用技术", "设计", "结构", "流程", "控制"),
    "音乐": ("音乐", "乐理", "简谱", "五线谱", "唱歌", "乐器"),
    "美术": ("美术", "素描", "色彩", "国画", "设计", "美术史"),
    "体育与健康": ("体育", "运动", "体能", "篮球", "足球", "健康"),
}

STAGE_PATTERNS = (
    ("小学", r"小学|小升初|[一二三四五六]年级"),
    ("初中", r"初中|初一|初二|初三|中考|七年级|八年级|九年级"),
    ("高中", r"高中|高一|高二|高三|高考|必修|选择性必修"),
)


def _load() -> dict[str, Any]:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {"entries": [], "note": ""}
    _CACHE = data if isinstance(data, dict) else {"entries": [], "note": ""}
    return _CACHE


def entries() -> list[dict[str, Any]]:
    rows = _load().get("entries") or []
    return [row for row in rows if isinstance(row, dict)]


def detect_stage(text: str) -> str:
    value = text or ""
    for stage, pattern in STAGE_PATTERNS:
        if re.search(pattern, value):
            return stage
    return ""


def detect_subject(text: str) -> str:
    value = (text or "").lower()
    best = ""
    best_hit = 0
    for subject, aliases in SUBJECT_ALIASES.items():
        hits = sum(1 for alias in aliases if alias.lower() in value)
        if hits > best_hit:
            best, best_hit = subject, hits
    return best


def is_academic(text: str) -> bool:
    value = text or ""
    if detect_stage(value) or detect_subject(value):
        return True
    return bool(re.search(r"作业|题目|这道题|公式|定理|单词|语法|作文|考试|复习|预习|课本|教材|知识点", value))


def lookup(query: str, limit: int = 3) -> list[dict[str, Any]]:
    stage = detect_stage(query)
    subject = detect_subject(query)
    rows = entries()
    if stage:
        rows = [row for row in rows if row.get("stage") == stage]
    if subject:
        rows = [row for row in rows if row.get("subject") == subject]
    if not rows:
        return []
    # 优先匹配 query 里出现的主题词
    scored = []
    for row in rows:
        score = 0
        for topic in row.get("topics") or []:
            for word in re.findall(r"[\u4e00-\u9fa5]{2,6}", str(topic)):
                if word in query:
                    score += 1
        if str(row.get("subject") or "") in query:
            score += 3
        if str(row.get("stage") or "") in query:
            score += 2
        scored.append((score, row))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [row for _, row in scored[:limit]]


def context(query: str, limit: int = 3) -> str:
    if not is_academic(query):
        return ""
    rows = lookup(query, limit)
    if not rows:
        return ""
    stage_hint = detect_stage(query)
    subject_hint = detect_subject(query)
    lines = [
        "【中小学课程知识地图】",
        "这是你脑子里存的一份速查表：你不是学生、不上学，谁问题目你就照这个范围讲。",
        "以下只是学段/科目的范围提示，不是教材原文；具体教材版本、地区进度可能有差异。",
    ]
    for row in rows:
        topics = "、".join((row.get("topics") or [])[:14])
        lines.append(
            f"- {row.get('stage')} · {row.get('subject')}（{row.get('grade')}）：{topics}"
        )
    if not stage_hint:
        lines.append("如果题目没有说明年级，先按最常见学段解释，再用一句话问清是小学/初中/高中。")
    if not subject_hint:
        lines.append("如果题目跨科目，先判断它在问哪一科，不要混着讲。")
    lines.append(
        "回答要求：按这个学段能懂的方式讲；数学/物理/化学写清步骤和公式；"
        "语文/英语给结构和例子；历史/地理用时间线或地图；不确定教材版本就说明。"
        "不要超纲，不要只报答案。"
    )
    return "\n".join(lines)


def catalog(stage: str = "") -> str:
    stage = stage if stage in STAGES else detect_stage(stage)
    rows = [row for row in entries() if not stage or row.get("stage") == stage]
    if not rows:
        return "课程库还没有这个学段。"
    grouped: dict[str, list[str]] = {}
    for row in rows:
        grouped.setdefault(str(row.get("stage")), []).append(str(row.get("subject")))
    lines = ["中小学课程库："]
    for key in STAGES:
        if key in grouped:
            lines.append(f"- {key}：" + "、".join(grouped[key]))
    lines.append("用法：/课程 初中 数学；直接问题目也可以。")
    return "\n".join(lines)


def detail(stage: str, subject: str) -> str:
    rows = [
        row for row in entries()
        if (not stage or row.get("stage") == stage) and (not subject or row.get("subject") == subject)
    ]
    if not rows:
        return ""
    lines = []
    for row in rows:
        lines.append(f"{row.get('stage')} · {row.get('subject')}（{row.get('grade')}）")
        lines.append("范围：" + "、".join(row.get("topics") or []))
        lines.append("重点：" + str(row.get("key_points") or ""))
    return "\n".join(lines)
