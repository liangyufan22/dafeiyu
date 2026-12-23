"""QQ 在线状态 / 昵称 / 签名 自助修改。"""

from __future__ import annotations

from typing import Any

STATUS_MAP: dict[str, int] = {
    "在线": 10, "离开": 30, "隐身": 40, "忙碌": 50, "忙": 50,
    "q我吧": 60, "请勿打扰": 70, "勿扰": 70, "听歌中": 80,
    "听歌": 80, "睡觉": 90, "睡觉中": 90, "睡觉了": 90, "离线": 40,
}

STATUS_NAMES: dict[int, str] = {
    10: "在线", 30: "离开", 40: "隐身", 50: "忙碌",
    60: "Q我吧", 70: "请勿打扰", 80: "听歌中", 90: "睡觉",
}

DEFAULT_STATUS = 10  # 默认在线


def resolve_status(raw: Any) -> int:
    """中文 / 数字状态 -> OneBot status 码，认不出兜底在线。"""
    if isinstance(raw, bool):
        return DEFAULT_STATUS
    if isinstance(raw, int):
        return raw if raw in STATUS_NAMES else DEFAULT_STATUS
    text = str(raw or "").strip().lower().replace(" ", "")
    if not text:
        return DEFAULT_STATUS
    if text.isdigit():
        value = int(text)
        return value if value in STATUS_NAMES else DEFAULT_STATUS
    if text in STATUS_MAP:
        return STATUS_MAP[text]
    for name, code in STATUS_MAP.items():
        if name and name in text:
            return code
    return DEFAULT_STATUS


def status_name(code: int) -> str:
    return STATUS_NAMES.get(int(code), str(code))


def _check(result: Any) -> None:
    """NapCat 返回 retcode 非 0 时当失败。"""
    if isinstance(result, dict):
        retcode = result.get("retcode")
        if retcode not in (None, 0):
            message = result.get("message") or result.get("wording") or "接口返回失败"
            raise RuntimeError(str(message))


UNSUPPORTED_STATUS = {80: "听歌中", 90: "睡觉"}  # 这版 QQ（9.9.33）实测不支持


def apply_online(onebot: Any, raw_status: Any) -> str:
    code = resolve_status(raw_status)
    if code in UNSUPPORTED_STATUS:
        return (f"这版 QQ 设不了「{UNSUPPORTED_STATUS[code]}」，换一个？"
                "在线/离开/隐身/忙碌/Q我吧/请勿打扰")
    try:
        _check(onebot.set_online_status(code))
    except Exception as exc:  # noqa: BLE001 - 失败要说清楚
        return f"没改成：{exc}"
    return f"行，我换成{status_name(code)}了"


def apply_diy(onebot: Any, wording: str) -> str:
    text = str(wording or "").strip()
    if not text:
        return "自定义状态写什么？比如：/状态 自定义 太阳挺好，懒得动"
    try:
        _check(onebot.set_diy_online_status(text))
    except Exception as exc:  # noqa: BLE001
        return f"没改成：{exc}"
    return f"行，状态挂成「{text}」了"


def apply_profile(onebot: Any, nickname: str = "", personal_note: str = "") -> str:
    nick = str(nickname or "").strip()
    note = str(personal_note or "").strip()
    if not nick and not note:
        return "要改什么？昵称还是签名？"
    try:
        _check(onebot.set_profile(nick, note))
    except Exception as exc:  # noqa: BLE001
        return f"没改成：{exc}"
    parts = []
    if nick:
        parts.append(f"名字改成「{nick}」")
    if note:
        parts.append(f"签名改成「{note}」")
    return "行，我" + "，".join(parts) + "了"


_STATUS_WORDS = ("在线", "离开", "隐身", "忙碌", "忙", "q我吧", "请勿打扰", "勿扰", "听歌中", "听歌", "睡觉", "离线")


def _looks_like_status(text: str) -> bool:
    low = text.lower().replace(" ", "")
    if low.isdigit():
        return int(low) in STATUS_NAMES
    return any(word in low for word in _STATUS_WORDS)


def handle_command(onebot: Any, arg: str) -> str:
    """处理 /状态 后面的参数。"""
    text = str(arg or "").strip()
    if not text:
        return "想换成什么？在线/离开/隐身/忙碌/Q我吧/请勿打扰/听歌中/睡觉，或者：自定义 一句话、名片 新名字、签名 新签名"
    head, _, rest = text.partition(" ")
    if not rest:
        head, _, rest = text.partition("　")
    head = head.strip()
    rest = rest.strip()
    if head in ("自定义", "diy", "DIY"):
        return apply_diy(onebot, rest or text[len(head):].strip())
    if head in ("名片", "昵称", "名字", "nick"):
        return apply_profile(onebot, nickname=rest)
    if head in ("签名", "个签", "sign"):
        return apply_profile(onebot, personal_note=rest)
    if head in ("帮助", "help", "?"):
        return "换状态示例：/状态 忙碌、/状态 自定义 太阳挺好懒得动、/状态 名片 大肥鱼不肥、/状态 签名 慢慢来"
    if _looks_like_status(head) and not rest:
        return apply_online(onebot, head)
    if _looks_like_status(text):
        return apply_online(onebot, text)
    # 认不出状态就当中文自定义话术兜底，避免误判成失败
    if rest:
        return f"没听懂「{text}」。换状态可以是：/状态 忙碌，或者 /状态 自定义 {text}"
    return f"「{text}」不是我能设的状态，试试：在线/离开/隐身/忙碌/Q我吧/请勿打扰/听歌中/睡觉"


def handle_natural(onebot: Any, message: str) -> str | None:
    """闲聊里说的「换个状态」「把状态改成忙碌」走同一个执行函数。"""
    text = str(message or "").strip()
    if not text or len(text) > 40:
        return None
    if "状态" not in text and "个签" not in text and "签名" not in text:
        return None
    compact = text.replace(" ", "")
    # 名片 / 签名先处理，避免「签名改成X」被下面的「改成」误当成状态
    if "名片" in compact or "昵称" in compact or "签名" in compact or "个签" in compact:
        is_sign = "签名" in compact or "个签" in compact
        for trigger in ("改成", "换成", "写成", "设为", "：", ":"):
            if trigger in compact:
                tail = compact.split(trigger, 1)[1].strip("。！!~ 吧的")
                if tail:
                    if is_sign:
                        return apply_profile(onebot, personal_note=tail)
                    return apply_profile(onebot, nickname=tail)
    for trigger in ("换个状态", "换状态", "改状态", "改成", "换成", "设置状态", "切换"):
        if trigger in compact:
            tail = compact.split(trigger, 1)[1]
            tail = tail.strip("。！!~ 吧的")
            if tail:
                return handle_command(onebot, tail)
    return None
