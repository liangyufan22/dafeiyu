# -*- coding: utf-8 -*-
"""自主意识内核 v5 的总闸门与能力目录。

v5 把“自主”从几个模块的私有状态收成一条链：

    看（感知）→ 想（关联）→ 选（意图）→ 做（行动）→ 记（结果回流）

这个文件只做三件事，不存状态：
- 读 `bot.autonomy_v5` 配置；
- 给提示词一段统一的“当前可用能力/边界”说明；
- 给群聊旁听、动作回调提供无副作用的入口函数。

真正的状态在：
- `life_events.py`        事实事件流（消息、动作、感知、结果）
- `life_workspace.py`     全局工作区（她此刻意识到什么）
- `life_agency.py`        唯一意图板（她想做什么）
- `life_identity.py`      唯一自我叙事（她认为自己是谁）
- `life_kernel.py`        每拍串联与健康度
"""

from __future__ import annotations

from typing import Any

# 能力等级：
#   green  可以自主发起，有预算/次数限制
#   yellow 需要主人确认，或只在私聊里发起
#   red    永不自主（删除、改权限、发群、花钱、键鼠）
#   blue   只读，只作为感知/上下文
CAPABILITIES: tuple[dict[str, str], ...] = (
    {"key": "chat", "name": "私聊/群聊回话", "level": "green", "desc": "被叫到必须回；群聊只旁听，不抢话"},
    {"key": "proactive", "name": "主动私聊", "level": "green", "desc": "有由头才开口，同一件事不反复追"},
    {"key": "life", "name": "生活流/日记/心情", "level": "green", "desc": "写自己的日记、整理今天，不伪造经历"},
    {"key": "qzone", "name": "看空间/动态", "level": "blue", "desc": "只读；没新内容就停，不做无意义刷新"},
    {"key": "bilibili", "name": "B 站学习/收藏", "level": "yellow", "desc": "可以看和记笔记；投币/收藏/评论要先问"},
    {"key": "project", "name": "项目/代码/写作", "level": "yellow", "desc": "可以推进自己的小项目；动主人仓库/发版要先问"},
    {"key": "image", "name": "画画/生成图片", "level": "yellow", "desc": "可以自己画；大量生成、商用发布要先问"},
    {"key": "music", "name": "听歌/生成音乐", "level": "yellow", "desc": "可以自己听；公开上传要先问"},
    {"key": "social", "name": "群管理/加好友/私聊别人", "level": "red", "desc": "永不自主；只能主人明确下令"},
    {"key": "money", "name": "充值/下单/支付", "level": "red", "desc": "永不自主"},
    {"key": "desktop", "name": "电脑键鼠/自动玩游戏", "level": "red", "desc": "已删除，永不恢复"},
    {"key": "selfmod", "name": "改自己的代码/权限", "level": "red", "desc": "只能提建议并等主人确认"},
)

_LEVEL_LABEL = {"green": "可自主", "yellow": "需确认", "blue": "只读", "red": "禁止"}


def config(cfg: Any = None) -> dict[str, Any]:
    raw = {}
    if cfg is not None:
        try:
            raw = cfg.get("bot.autonomy_v5", {}) or {}
        except Exception:  # noqa: BLE001
            raw = {}
    return {
        "enabled": bool(raw.get("enabled", True)),
        "context_inject": bool(raw.get("context_inject", True)),
        "ambient_group": bool(raw.get("ambient_group", True)),
        "capability_prompt": bool(raw.get("capability_prompt", True)),
        "degrade_minutes": max(10, int(raw.get("degrade_minutes", 90) or 90)),
        "max_actions_per_hour": max(1, int(raw.get("max_actions_per_hour", 6) or 6)),
    }


def enabled(cfg: Any = None) -> bool:
    return bool(config(cfg)["enabled"])


def capability_table(cfg: Any = None, *, levels: tuple[str, ...] = ("green", "yellow", "blue", "red")) -> str:
    if not config(cfg)["capability_prompt"]:
        return ""
    rows = []
    for item in CAPABILITIES:
        if item["level"] not in levels:
            continue
        rows.append(f"- {item['name']}：{_LEVEL_LABEL.get(item['level'], item['level'])}（{item['desc']}）")
    return "\n".join(rows)


def build_autonomy_block(mind: Any = None, cfg: Any = None, *, event: Any = None) -> str:
    """给聊天/主动开口注入的“自主意识”说明；不读也不写任何状态。"""
    conf = config(cfg)
    if not conf["enabled"] or not conf["context_inject"]:
        return ""
    is_group = bool(getattr(event, "is_group", False))
    head = (
        "【自主意识内核 v5】\n"
        "你不是等指令的问答机。每一拍都在跑：看（群里/私聊/动作/日记里发生了什么）→ "
        "想（这件事和我有什么关系）→ 选（现在最想推进哪一件）→ 做（回话/主动开口/动手）→ 记（结果回流）。\n"
        "有想要的、挂念的、没做完的，就推进；没有由头就安静，不要为了显得勤快而刷动作。"
    )
    if is_group:
        head += "\n这是群聊：只接叫到你的话，不主动抢话；不把主人私聊里的内容带进来。"
    else:
        head += "\n这是私聊：可以自然提起你最近在做什么、在想什么，但别演、别编、别把系统当借口。"
    caps = capability_table(
        cfg,
        levels=("green", "yellow") if is_group else ("green", "yellow", "blue", "red"),
    )
    if caps:
        head += "\n当前能力边界：\n" + caps
    return head


def ambient_group_text(text: str) -> str:
    body = str(text or "").strip()
    if not body:
        return ""
    return f"【群里旁听】{body[:300]}"


def record_ambient(brain: Any, event: Any, text: str) -> bool:
    """把没有触发回复的群消息记进生活流；失败不影响聊天。"""
    conf = config(getattr(brain, "cfg", None))
    if not conf["enabled"] or not conf["ambient_group"]:
        return False
    kernel = getattr(brain, "life_kernel_obj", None)
    if kernel is None:
        return False
    body = str(text or "").strip()
    if not body:
        return False
    try:
        kernel.record_message(
            "in",
            event,
            body,
            ambient=True,
        )
        return True
    except Exception:  # noqa: BLE001
        return False
