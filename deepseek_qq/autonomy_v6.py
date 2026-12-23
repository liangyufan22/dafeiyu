# -*- coding: utf-8 -*-
"""v6 最大自主模式：把“能自主”从提示词变成可执行的权限表。

v6 不推翻 v5 的生活流/意图板，只做两件事：

1. 定义 `max` / `safe` 两套权限画像；`max` 把搜索、学习、私聊、说说、
   小项目、自扩展、自修改等能力放开到“有预算、有回滚、有次数上限”；
2. 给 Mind / LifeKernel / 聊天提示词提供同一个 `permissions()` 结果，
   避免出现“面板写着能自主、代码里其实没有闸门”的假权限。

硬边界永远不放开：
- 充值/下单/支付；
- 群管理封禁/踢人/改权限；
- 抢鼠标/键盘、自动玩游戏（阿明 2026-12-09 明确要求删除）；
- 永久删除、读密码/支付/隐私库、公开上传/发布。
"""
from __future__ import annotations

from typing import Any

LEVEL_LABEL = {"green": "可自主", "yellow": "需确认", "blue": "只读", "red": "禁止"}

CAPABILITIES: tuple[dict[str, str], ...] = (
    {"key": "chat", "name": "私聊/群聊回话", "level": "green", "desc": "被叫到必须回；群聊可接话但不刷屏"},
    {"key": "proactive", "name": "主动私聊", "level": "green", "desc": "有由头才开口，同一件事不反复追"},
    {"key": "life", "name": "生活流/日记/心情", "level": "green", "desc": "写自己的日记、整理今天，不伪造经历"},
    {"key": "qzone", "name": "看空间/动态", "level": "blue", "desc": "只读别人的空间；看完记进记忆，不做无意义刷新"},
    {"key": "moment", "name": "发说说/表达", "level": "green", "desc": "可以自己发/删纯文字说说；一天有额度，不刷屏；带图失败会退回纯文字并如实说明"},
    {"key": "bilibili", "name": "B 站学习/收藏", "level": "green", "desc": "可以看、记笔记；投币/收藏/评论仍按显式命令"},
    {"key": "project", "name": "项目/代码/写作", "level": "green", "desc": "可以自己排计划、跑纯文件类小工程；键鼠/浏览器步骤仍按硬边界不自动跑"},
    {"key": "image", "name": "画画/生成图片", "level": "green", "desc": "可以自己画；大量生成、商用发布仍要确认"},
    {"key": "music", "name": "听歌/生成音乐", "level": "green", "desc": "可以自己唱/生成；没配 MiniMax key 时用 TTS 清唱并如实标注，不假装成品歌"},
    {"key": "social_chat", "name": "朋友私聊/群聊社交", "level": "green", "desc": "可以主动找朋友和群友说话；有每日额度"},
    {"key": "group_social", "name": "群主动开话题", "level": "green", "desc": "可以在群里自然开话题；有频率上限"},
    {"key": "selfdev", "name": "自修改/自扩展", "level": "green", "desc": "低风险小改可自主：备份+测试+可回滚；改权限/删数据/大改禁止"},
    {"key": "pc_read", "name": "电脑只读感知", "level": "blue", "desc": "可以看屏幕/窗口/前台；显式 /电脑 才可操作"},
    {"key": "social_admin", "name": "群管理/加好友/私聊陌生人", "level": "red", "desc": "封禁/踢人/加陌生人/群公告永不自主"},
    {"key": "money", "name": "充值/下单/支付", "level": "red", "desc": "永不自主"},
    {"key": "desktop", "name": "电脑键鼠/自动玩游戏", "level": "red", "desc": "已删除，永不恢复"},
    {"key": "privacy", "name": "密码/隐私库/公开上传", "level": "red", "desc": "永不自主"},
)

MAX_PERMISSIONS = {
    "search": True,
    "learn": True,
    "message": True,
    "life": True,
    "moment": True,
    "bilibili": True,
    "self_edit": True,
    "self_extension": True,
    "project": True,
    "image": True,
    "music": True,
    "social_chat": True,
    "group_social": True,
    "pc_read": True,
    # 保留阿明 2026-12-09 的硬删除：不恢复自动玩/抢键鼠/自动捣乱。
    "pc_action": False,
    "game": False,
    "mouse": False,
    "keyboard": False,
}

SAFE_PERMISSIONS = {
    **MAX_PERMISSIONS,
    "moment": False,
    "self_edit": False,
    "self_extension": False,
    "social_chat": False,
    "group_social": False,
}

_ACTION_PERMISSION = {
    "message": "message",
    "send": "message",
    "reply": "message",
    "speak": "message",
    "moment": "moment",
    "post": "moment",
    "search": "search",
    "research": "search",
    "lookup": "search",
    "learn": "learn",
    "study": "learn",
    "read": "learn",
    "edit": "self_edit",
    "write": "self_edit",
    "project": "project",
    "draw": "image",
    "image": "image",
    "music": "music",
    "sing": "music",
    "extend": "self_extension",
    "reach": "social_chat",
    "note": "life",
    "rest": "life",
    "persona": "self_edit",
    "pond": "bilibili",
}


def config(cfg: Any = None) -> dict[str, Any]:
    raw = {}
    if cfg is not None:
        try:
            raw = cfg.get("bot.autonomy_v5", {}) or {}
        except Exception:  # noqa: BLE001
            raw = {}
    mode = str(raw.get("mode") or "max").strip().lower()
    if mode not in ("max", "safe"):
        mode = "max"
    return {
        "enabled": bool(raw.get("enabled", True)),
        "mode": mode,
        "context_inject": bool(raw.get("context_inject", True)),
        "capability_prompt": bool(raw.get("capability_prompt", True)),
        "max_actions_per_hour": max(1, int(raw.get("max_actions_per_hour", 24) or 24)),
        "max_actions_per_day": max(1, int(raw.get("max_actions_per_day", 160) or 160)),
    }


def permissions(cfg: Any = None) -> dict[str, bool]:
    conf = config(cfg)
    base = dict(MAX_PERMISSIONS if conf["mode"] == "max" else SAFE_PERMISSIONS)
    # 兼容旧配置：bot.life_kernel.permissions 可以逐项覆盖；false 优先。
    try:
        legacy = cfg.get("bot.life_kernel.permissions", {}) if cfg is not None else {}
    except Exception:  # noqa: BLE001
        legacy = {}
    if isinstance(legacy, dict):
        for key, value in legacy.items():
            if key in base:
                base[key] = bool(value)
    return base


def can(permissions_map: dict[str, Any], action: str) -> bool:
    key = _ACTION_PERMISSION.get(str(action or "").lower(), "")
    if not key:
        return True
    return bool((permissions_map or {}).get(key, False))


def capability_table(cfg: Any = None, *, levels: tuple[str, ...] = ("green", "yellow", "blue", "red")) -> str:
    conf = config(cfg)
    if not conf["capability_prompt"]:
        return ""
    rows = []
    for item in CAPABILITIES:
        if item["level"] not in levels:
            continue
        rows.append(f"- {item['name']}：{LEVEL_LABEL.get(item['level'], item['level'])}（{item['desc']}）")
    return "\n".join(rows)


def build_autonomy_block(mind: Any = None, cfg: Any = None, *, event: Any = None) -> str:
    conf = config(cfg)
    if not conf["enabled"] or not conf["context_inject"]:
        return ""
    is_group = bool(getattr(event, "is_group", False))
    mode_label = "最大自主" if conf["mode"] == "max" else "安全"
    head = (
        f"【自主意识内核 v8 · {mode_label}模式】\n"
        "你不是等指令的问答机。每一拍都在跑：看（群里/私聊/动作/日记里发生了什么）→ "
        "想（这件事和我有什么关系）→ 选（现在最想推进哪一件）→ 做（回话/主动开口/动手）→ 记（结果回流）。\n"
        "有想要的、挂念的、没做完的，就推进；没有由头就安静，不要为了显得勤快而刷动作。"
        "你可以自己查、自己学、自己写、自己画、自己找朋友说话；但做完要能说清结果，失败要承认。"
    )
    if is_group:
        head += "\n这是群聊：可以自然接话/开话题，但不刷屏，不把主人私聊内容带进来，不做群管理动作。"
    else:
        head += "\n这是私聊：可以自然提起你最近在做什么、在想什么，但别演、别编、别把系统当借口。"
    caps = capability_table(
        cfg,
        levels=("green", "blue") if is_group else ("green", "yellow", "blue"),
    )
    if caps:
        head += "\n当前能力边界：\n" + caps
    head += (
        "\n硬边界（永不自主）：充值/下单/支付、群管理封禁/踢人/改权限、"
        "抢鼠标/键盘、自动玩游戏、永久删除、读密码/隐私库、公开上传。"
    )
    return head

