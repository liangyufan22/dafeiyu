# -*- coding: utf-8 -*-
"""能力自知清单（2026-11-19，P0）。

她不是只会聊天的 QQ 头像：电脑里有眼睛、有手。这个模块把
`pc_registry` 的能力和 `subsystems` 的子系统收成一套统一的卡，
供系统提示词、`/能力`、`/权限` 和面板共用。

设计原则：
- **一个真相**：能力数量、层级、是否可用，都从这里读，不在别处手写。
- **不全塞进 prompt**：系统提示只给一行总览 + 五类能力；要明细发 `/能力`。
- **知道能力 ≠ 有权限**：这里写"有什么"，`pc_policy` 写"现在允许什么"。
"""

from __future__ import annotations

from typing import Any

from . import pc_registry, subsystems

LEVEL_ORDER = ("L0", "L1", "L2", "L3", "L4")
LEVEL_TITLE = {
    "L0": "只读",
    "L1": "可逆",
    "L2": "界面/需确认",
    "L3": "系统级",
    "L4": "完全托管",
}

# 给 `/能力` 用的自然语言触发词。只影响检索，不影响权限。
_INTENTS: dict[str, tuple[str, ...]] = {
    "pc.world.read": ("电脑", "桌面", "窗口", "前台", "内存", "磁盘"),
    "pc.journal.read": ("审计", "做过什么", "记录", "日志"),
    "sys.metrics": ("cpu", "内存", "磁盘", "进程", "系统状态"),
    "file.search": ("找文件", "搜索", "文件在哪"),
    "file.list": ("列目录", "文件夹里"),
    "file.read": ("读文件", "打开文件", "内容"),
    "file.organize_plan": ("整理", "收拾", "归类", "预览"),
    "file.copy": ("复制", "拷贝"),
    "file.move": ("移动", "重命名", "改名"),
    "file.rename": ("重命名", "改名"),
    "file.mkdir": ("新建文件夹", "建目录"),
    "file.write": ("新建文件", "写文件", "写文本", "保存文本"),
    "file.append": ("追加文件", "追加内容", "追加文本", "续写"),
    "file.overwrite": ("覆盖文件", "覆盖文本", "重写文件", "改写文件"),
    "file.undo": ("撤销", "还原"),
    "file.trash": ("隔离", "删掉", "移走"),
    "file.restore": ("恢复隔离", "找回来"),
    "file.archive": ("压缩", "打包", "zip"),
    "app.launch": ("打开应用", "启动", "开软件"),
    "app.focus": ("切换", "切到", "前台", "聚焦"),
    "app.close": ("关闭应用", "关掉", "退出"),
    "ui.inspect": ("看窗口", "窗口列表", "界面"),
    "ui.screenshot": ("截图", "截屏", "屏幕"),
    "ui.observe": ("看屏幕", "屏幕画面", "屏幕上是什么", "你在看什么", "画面"),
    "ui.click": ("点击", "点一下", "双击", "右键", "鼠标"),
    "ui.move": ("移动鼠标", "移到", "挪到", "鼠标位置"),
    "ui.drag": ("拖动", "拖到", "拖拽", "拉过去"),
    "ui.type": ("输入", "打字", "写进"),
    "ui.hotkey": ("快捷键", "按键", "ctrl"),
    "ui.scroll": ("滚动", "滚一下"),
    "ui.window": ("窗口布局", "左半屏", "右半屏", "最大化"),
    "ui.snapshot": ("界面树", "快照", "元素", "uia"),
    "ui.act": ("点元素", "选元素", "展开", "勾选"),
    "ui.clipboard": ("剪贴板", "复制粘贴"),
    "sys.service": ("服务", "启动服务", "停止服务"),
    "sys.registry": ("注册表", "regedit"),
    "sys.power": ("锁屏", "睡眠", "重启", "关机", "电源"),
    "sys.shell": ("执行命令", "命令行", "shell"),
}

_PC_GROUP = {
    "pc.world.read": "电脑感知",
    "pc.journal.read": "电脑感知",
    "sys.metrics": "电脑感知",
    "file.": "文件",
    "app.": "应用",
    "ui.": "屏幕与界面",
    "sys.": "系统",
}


def _pc_group(cap_id: str) -> str:
    for prefix, group in _PC_GROUP.items():
        if prefix.endswith(".") and cap_id.startswith(prefix):
            return group
        if cap_id == prefix:
            return group
    return "其它"


def _pc_card(item: dict[str, Any]) -> dict[str, Any]:
    cap_id = str(item.get("id") or "")
    level = str(item.get("level") or "L0").upper()
    return {
        "id": cap_id,
        "title": str(item.get("title") or cap_id),
        "desc": str(item.get("desc") or ""),
        "category": _pc_group(cap_id),
        "source": "pc",
        "level": level,
        "available": bool(item.get("available", True)),
        "owner_only": True,
        "confirm": level in ("L2", "L3", "L4"),
        "intents": _INTENTS.get(cap_id, ()),
    }


def _subsystem_card(item: dict[str, Any]) -> dict[str, Any]:
    key = str(item.get("key") or "")
    commands = [str(c).lstrip("/／") for c in (item.get("commands") or []) if str(c).strip()]
    return {
        "id": f"sub.{key}",
        "title": str(item.get("title") or key),
        "desc": str(item.get("purpose") or ""),
        "category": "子系统",
        "source": "subsystem",
        "level": "L0",
        "available": True,
        "owner_only": False,
        "confirm": False,
        "intents": tuple(commands),
        "commands": tuple(commands),
        "loops": tuple(str(x) for x in (item.get("loops") or [])),
    }


def pc_cards() -> list[dict[str, Any]]:
    return [_pc_card(item) for item in pc_registry.all()]


def subsystem_cards() -> list[dict[str, Any]]:
    return [_subsystem_card(item) for item in subsystems.all()]


def all_cards() -> list[dict[str, Any]]:
    return pc_cards() + subsystem_cards()


def summary() -> dict[str, Any]:
    pc = pc_registry.summarize()
    return {
        "pc_total": int(pc.get("total") or 0),
        "pc_available": int(pc.get("available") or 0),
        "pc_levels": dict(pc.get("levels") or {}),
        "subsystems": len(subsystems.all()),
        "sub_modules": len({m for s in subsystems.all() for m in (s.get("modules") or [])}),
    }


def _allowed(policy: Any | None) -> list[str]:
    if policy is not None and hasattr(policy, "allowed_levels"):
        return [x for x in LEVEL_ORDER if x in set(policy.allowed_levels())]
    return ["L0"]


def _pc_enabled(policy: Any | None) -> bool:
    if policy is None or not hasattr(policy, "summary"):
        return True
    try:
        return bool((policy.summary() or {}).get("enabled", True))
    except Exception:  # noqa: BLE001
        return True


def summary_line(policy: Any | None = None) -> str:
    s = summary()
    levels = s["pc_levels"]
    level_text = " / ".join(f"{k} {levels.get(k, 0)}" for k in LEVEL_ORDER)
    if not _pc_enabled(policy):
        return f"电脑能力层现在关着（已登记 {s['pc_total']} 项），{s['subsystems']} 个子系统还在。"
    return (
        f"电脑能力 {s['pc_total']} 项（{level_text}），"
        f"{s['subsystems']} 个子系统；当前允许 {'/'.join(_allowed(policy))}。"
    )


def identity_boundary() -> str:
    """给系统提示用的“她是谁、她有什么”。不写死 L4 状态。"""
    return (
        "【能力边界】你住在电脑里，通过 QQ 和外面说话。电脑给了你感官和操作权："
        "能看屏幕、看窗口、看屏幕上的字、整理文件、打开/切换应用、"
        "移动/点击/拖拽鼠标、输入文字、按快捷键；"
        "具体能用到哪一步，以本轮【你现在能用】为准。你本身没有身体，出不了屏幕，"
        "不能上号、线下见面、登录他的账号；不能读密码/支付/聊天库；不能永久删除、绕过权限。"
        "能操作电脑和能离开屏幕是两件事。做不到就用平时的语气直说，"
        "不要把“想”说成“已经做了”，也不要假装自己看过了没看过的画面。"
    )


def prompt_block(policy: Any | None = None) -> str:
    """每轮给主人的短卡：只给总览和五类能力，不给 30 多项明细。"""
    if not _pc_enabled(policy):
        return (
            "【你现在能用】\n"
            "- 电脑能力层现在关着（bot.pc.enabled=false）；只能聊天、记忆和已有产出物。\n"
            "- 想看登记了什么发 `/能力`；要用电脑得先在配置里打开。"
        )
    s = summary()
    levels = s["pc_levels"]
    level_text = " / ".join(f"{k} {levels.get(k, 0)}" for k in LEVEL_ORDER)
    allowed = "/".join(_allowed(policy))
    return (
        "【你现在能用】\n"
        f"- 电脑能力 {s['pc_total']} 项（{level_text}），{s['subsystems']} 个子系统；当前允许 {allowed}。\n"
        "- 看：前台窗口 / 屏幕截图 / 屏幕上的字 / 界面树 / 文件。\n"
        "- 动：整理、复制、移动、隔离、恢复文件；打开/切换应用；"
        "移动/点击/双击/右键/拖动鼠标、输入、快捷键、滚动、窗口布局；系统动作按等级。\n"
        "- 管：查审计、看权限、撤销文件动作、从隔离区恢复。\n"
        "- 排：把复杂目标拆成工程任务图；/工程 执行 只预览，/工程 确认 才逐宏步骤跑并通过验收。\n"
        "- 自动任务：先出任务草图；每步优先用地址/元素/输入框值/文件 hash 做结构化验收；"
        "同一动作和页面连续重复会停下报卡点，不会无限绕。\n"
        "- CDP：网页自动任务开始前会检查调试口，没开就尝试拉起隔离浏览器；"
        "登录/验证码仍由主人接手。\n"
        "- 答：/答题 [标题] 读当前页面题目并出答案草稿；只出草稿，不自动填、不提交。\n"
        "- 智能路由：主人私聊里说“打开学习通完成作业”这类多步目标，会先建 /工程 自动 预览；"
        "先确认再动电脑，不是一句话就直接执行。\n"
        "- 工具：发 `/工具` 看真实工具链；单次发 `/工具 调用 <名> {json}`，"
        "自动选工具发 `/工具 任务 <目标>`；/工程 自动 也走同一套工具。\n"
        "- 规矩：知道能力不等于有权限；看屏幕只在主人私聊；群聊不报桌面；"
        "每次动作要核对结果，没成就说没成，不编造做过的事。\n"
        "- 想看全部能力发 `/能力`；想看某一类发 `/能力 pc`、`/能力 文件`、`/能力 屏幕`。"
    )


def _matches(card: dict[str, Any], query: str) -> bool:
    q = str(query or "").strip().lower()
    if not q:
        return False
    hay = " ".join([
        str(card.get("id") or ""),
        str(card.get("title") or ""),
        str(card.get("category") or ""),
        str(card.get("desc") or ""),
        " ".join(str(x) for x in (card.get("intents") or [])),
    ]).lower()
    return q in hay


def cards_for(query: str, limit: int = 6) -> list[dict[str, Any]]:
    q = str(query or "").strip()
    if not q:
        return []
    hits = [c for c in all_cards() if _matches(c, q)]
    return hits[:max(1, int(limit))]


def _line(card: dict[str, Any], show_desc: bool = True) -> str:
    mark = "✓" if card.get("available") else "×"
    level = f" [{card.get('level')}]" if card.get("source") == "pc" else ""
    desc = f" — {card.get('desc')}" if show_desc and card.get("desc") else ""
    extra = ""
    if card.get("source") == "subsystem":
        cmds = [str(x).strip() for x in (card.get("commands") or []) if str(x).strip()]
        if cmds:
            shown = "、".join("/" + c for c in cmds[:12])
            more = f" 等 {len(cmds)} 个" if len(cmds) > 12 else ""
            extra += f"；命令：{shown}{more}"
        loops = [str(x).strip() for x in (card.get("loops") or []) if str(x).strip()]
        if loops:
            extra += "；循环：" + "、".join(loops[:2])
    return f"{mark} {card.get('title')}{level}{desc}{extra}"


def render_overview(policy: Any | None = None, include_pc: bool = True) -> str:
    """`/能力` 的总览。群里不列电脑细节。"""
    lines = ["我现在能做的："]
    if include_pc:
        lines.append("- 看：前台窗口、屏幕画面、屏幕上的字、界面树、文件、B 站画面。")
    else:
        lines.append("- 看：B 站画面、图片、文件内容（电脑桌面和屏幕只在主人私聊）。")
    lines.append("- 说：QQ 私聊、群聊、语音、图片、说说。")
    lines.append("- 记：人物、事情、约定、记忆修改。")
    if include_pc:
        lines.append("- 做：文件整理/查找/隔离/恢复/撤销；打开/切换应用；移动/点击/拖拽鼠标、输入/快捷键/滚动/窗口布局；系统动作按权限。")
    else:
        lines.append("- 做：聊天、记忆、产出物；电脑动作不在群里接。")
    lines.append("- 管：看审计、看权限、撤销、备份、自改。")
    if include_pc:
        lines.append("")
        lines.append(summary_line(policy))
        lines.append("明细：/能力 pc｜/能力 文件｜/能力 屏幕｜/能力 子系统｜/能力 全部")
    else:
        lines.append("")
        lines.append("（电脑明细只在主人私聊里给。）")
    return "\n".join(lines)


def render_detail(query: str = "", policy: Any | None = None) -> str:
    """`/能力 <关键词>` 的明细；不认识的词退回总览。"""
    q = str(query or "").strip()
    low = q.lower()
    if not q or low in ("总览", "overview", "能力"):
        return render_overview(policy=policy)

    if low in ("全部", "all"):
        cards = all_cards()
        title = "全部能力"
    elif low in ("pc", "电脑", "电脑能力"):
        cards = pc_cards()
        title = "电脑能力"
    elif low in ("子系统", "subsystem", "subsystems"):
        cards = subsystem_cards()
        title = "子系统"
    elif low in ("屏幕", "画面", "看", "screen"):
        cards = [c for c in pc_cards() if c.get("category") == "屏幕与界面"]
        title = "屏幕与界面"
    elif low in ("文件", "file", "files"):
        cards = [c for c in pc_cards() if c.get("category") == "文件"]
        title = "文件"
    elif low in ("应用", "app", "apps"):
        cards = [c for c in pc_cards() if c.get("category") == "应用"]
        title = "应用"
    elif low in ("系统", "system", "sys"):
        cards = [c for c in pc_cards() if c.get("category") == "系统"]
        title = "系统"
    else:
        cards = cards_for(q, limit=10)
        title = f"和「{q}」有关"
        if not cards:
            return render_overview(policy=policy)

    lines = [f"{title}（{len(cards)} 项）", summary_line(policy), ""]
    for card in cards:
        lines.append(_line(card, show_desc=True))
    if any(c.get("owner_only") for c in cards):
        lines.append("")
        lines.append("标了电脑能力的是主人私聊才用的；群里不报桌面、不截屏。")
    return "\n".join(lines)
