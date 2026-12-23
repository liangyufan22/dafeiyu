"""主人切面：同一个"他"，对不同主人说话时称呼、记忆库、额度都不一样。

由来（2026-11-14）：
`bot.owners` 里现在有两个人。可代码里到处是"阿明 / 爸爸"的硬编码：
- `people.context()` 见到 `is_owner` 就返回「这是阿明本人…不喜欢句号」，姐姐也会收到这段；
- `social_graph.identity_card()` 里的名字和称呼写死在参数里；
- 主动消息默认只发主号，姐姐那边一句也没有。

这一层把"主人 = 谁"收成一份表：每个 uid 一条 `{name, call, relation, weight, protect}`。
称呼、身份卡、主动消息额度、动作额度都从这里取，别再各写一份。

配置 `bot.owner_profiles` 可以逐人覆盖；没写的按主号（`bot.owner_name` + `bot.social.call_owner`）
和"第二个主人"（默认喊姐姐）补出来。
"""

from __future__ import annotations

from typing import Any

DEFAULT_CALL_PRIMARY = "爸爸"
DEFAULT_CALL_OTHER = "姐姐"
DEFAULT_NAME_OTHER = "第二个主人"
GUEST_CALL = ""


def _get(cfg: Any, key: str, default: Any = None) -> Any:
    """兼容 `Config` 对象和 dict：`_get(cfg, "bot.owners")`。"""
    try:
        value = cfg.get(key) if cfg is not None else None
    except AttributeError:
        value = None
    if value is not None:
        return value
    node: Any = cfg
    for part in str(key).split("."):
        if node is None:
            return default
        try:
            node = node.get(part) if hasattr(node, "get") else getattr(node, part, None)
        except (AttributeError, TypeError):
            return default
        if node is None:
            return default
    return node if node is not None else default


def owners(cfg: Any) -> list[int]:
    """`bot.owners`（保序、去重、剔掉非正数）。"""
    out: list[int] = []
    for item in _get(cfg, "bot.owners", []) or []:
        try:
            uid = int(item)
        except (TypeError, ValueError):
            continue
        if uid > 0 and uid not in out:
            out.append(uid)
    return out


def profiles(cfg: Any) -> dict[str, dict[str, Any]]:
    """每个人的档案：`{"100010001": {"name": "阿明", "call": "爸爸", ...}}`。

    优先级：`bot.owner_profiles` 里写死的 > 按 `bot.owners` 顺序补的默认值。
    """
    primary_name = str(_get(cfg, "bot.owner_name", "阿明") or "阿明")
    primary_call = str(_get(cfg, "bot.social.call_owner", DEFAULT_CALL_PRIMARY) or DEFAULT_CALL_PRIMARY)
    overrides = _get(cfg, "bot.owner_profiles", {}) or {}
    if not isinstance(overrides, dict):
        overrides = {}

    out: dict[str, dict[str, Any]] = {}
    for index, uid in enumerate(owners(cfg)):
        first = index == 0
        base: dict[str, Any] = {
            "uid": uid,
            "name": primary_name if first else DEFAULT_NAME_OTHER,
            "call": primary_call if first else DEFAULT_CALL_OTHER,
            "relation": "主人" if first else "第二个主人，权限和主号一样",
            "pronoun": "他" if first else "她",   # 姐姐别被写成"他"
            "primary": first,
            "weight": 1.0 if first else 0.6,      # 主动消息/动作额度按人打折
            "protect": True if first else False,  # 她那份记忆要不要做隐私保护
        }
        extra = overrides.get(str(uid)) or overrides.get(uid) or {}
        if isinstance(extra, dict):
            for key, value in extra.items():
                if value is not None:
                    base[str(key)] = value
        base["uid"] = uid
        base["primary"] = first
        out[str(uid)] = base
    return out


def lens(cfg: Any, uid: int | str | None) -> dict[str, Any]:
    """取一个人的切面；不是主人就返回"客人"。"""
    try:
        key = str(int(uid or 0))
    except (TypeError, ValueError):
        key = ""
    prof = profiles(cfg).get(key)
    if prof:
        return dict(prof)
    return {
        "uid": key,
        "name": "",
        "call": GUEST_CALL,
        "relation": "群友",
        "primary": False,
        "weight": 0.3,
        "protect": True,
        "guest": True,
    }


def is_owner(cfg: Any, uid: int | str | None) -> bool:
    try:
        return str(int(uid or 0)) in profiles(cfg)
    except (TypeError, ValueError):
        return False


def call_for(cfg: Any, uid: int | str | None, default: str = GUEST_CALL) -> str:
    """她对这个人怎么叫。"""
    return str(lens(cfg, uid).get("call") or default)


def phrase(cfg: Any, uid: int | str | None = None, *, owner_qq: int | str | None = None) -> str:
    """「阿明（爸爸）」这种全称，写提示词时用；没有名字就只给称呼。"""
    who = uid if uid is not None else owner_qq
    if who is None:
        ids = owners(cfg)
        who = ids[0] if ids else None
    info = lens(cfg, who)
    name = str(info.get("name") or "")
    call = str(info.get("call") or GUEST_CALL)
    return f"{name}（{call}）" if name else call


def name_for(cfg: Any, uid: int | str | None, default: str = "") -> str:
    return str(lens(cfg, uid).get("name") or default)


def weight_for(cfg: Any, uid: int | str | None) -> float:
    """额度系数：主号 1.0，第二个主人 0.6，客人 0.3。"""
    try:
        return max(0.0, float(lens(cfg, uid).get("weight") or 0.0))
    except (TypeError, ValueError):
        return 0.0


def view(cfg: Any) -> dict[str, Any]:
    """给 `social_context` / `identity_card` 用的形状：主干 + 每人一条。"""
    prof = profiles(cfg)
    primary = next((p for p in prof.values() if p.get("primary")), {})
    return {
        "name": str(primary.get("name") or "阿明"),
        "call": str(primary.get("call") or DEFAULT_CALL_PRIMARY),
        "owners": owners(cfg),
        "profiles": {
            uid: {"name": item.get("name"), "call": item.get("call"),
                  "relation": item.get("relation"), "pronoun": item.get("pronoun")}
            for uid, item in prof.items()
        },
    }


def panel(cfg: Any) -> dict[str, Any]:
    """控制台/自检：现在认几个主人、各自怎么叫。"""
    prof = profiles(cfg)
    return {
        "ok": True,
        "owners": owners(cfg),
        "people": [
            {
                "uid": int(uid),
                "name": item.get("name"),
                "call": item.get("call"),
                "relation": item.get("relation"),
                "primary": bool(item.get("primary")),
                "weight": item.get("weight"),
                "protect": bool(item.get("protect")),
            }
            for uid, item in prof.items()
        ],
    }
