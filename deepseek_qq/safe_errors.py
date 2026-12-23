"""异常分级的统一入口（2026-11-15 第 1 批）。

背景：这项目里 `except Exception` 有 858 处，其中紧跟着 `pass` 的静默有 199 处。
记忆整理白烧 100 万 token 13 小时、`state.json` 连丢 15 次、健康巡检 `NameError`
207 次——三次都是被静默吃掉的。所以这里把"吞异常"变成一件必须表态的事：

- `silent`：确实可以吞。但必须在原地写 `# silent-ok: <理由>`，测试会扫。
- `log`：写 `log.warning`，带模块与关键上下文（默认档）。
- `notice`：影响她的能力/记忆/钱的，除了日志还要走 `health_watch` 告诉她主人。

用法：

    from .safe_errors import guard, safe_call, note_failure

    @guard("memory.consolidate", level="notice")
    def consolidate(self): ...

    data = safe_call(self._load_json, path, default={}, level="log", where="state.load")
"""

from __future__ import annotations

import functools
import logging
import time
from typing import Any, Callable

log = logging.getLogger(__name__)

LEVELS = ("silent", "log", "notice")
DEFAULT_LEVEL = "log"

# 记一份运行期账，给控制台/自检看："哪些地方最近在悄悄出错"
_COUNTS: dict[str, int] = {}
_LAST: dict[str, str] = {}
# 同一处短时间内重复出错只打一条日志（计数照常累加），避免控制台轮询刷屏
_THROTTLE: dict[str, float] = {}
THROTTLE_SECONDS = 60.0


def _throttled(where: str) -> bool:
    """True = 这一处该打日志了（距上次超过 THROTTLE_SECONDS）。"""
    key = str(where or "unknown")[:80]
    now = time.monotonic()
    last = _THROTTLE.get(key, 0.0)
    if now - last < THROTTLE_SECONDS:
        return False
    _THROTTLE[key] = now
    return True


def _record(where: str, exc: BaseException | None = None) -> None:
    key = str(where or "unknown")[:80]
    _COUNTS[key] = _COUNTS.get(key, 0) + 1
    if exc is not None:
        _LAST[key] = f"{type(exc).__name__}: {exc}"[:200]


_CFG: dict[str, Any] = {}


def configure(cfg: Any) -> None:
    """从 config 读一次（run.py 启动时调），之后 handle() 用这里的默认档。"""
    global DEFAULT_LEVEL
    try:
        node = (cfg or {}).get("bot.safe_errors") if hasattr(cfg, "get") else None
    except Exception:  # noqa: BLE001
        node = None
    if not isinstance(node, dict):
        return
    _CFG.clear()
    _CFG.update(node)
    level = str(node.get("default_level") or DEFAULT_LEVEL)
    if level in LEVELS:
        DEFAULT_LEVEL = level


def settings() -> dict[str, Any]:
    return {"default_level": DEFAULT_LEVEL, **_CFG}


def counts() -> dict[str, int]:
    return dict(_COUNTS)


def last_errors() -> dict[str, str]:
    return dict(_LAST)


def reset() -> None:
    _COUNTS.clear()
    _LAST.clear()
    _THROTTLE.clear()


def _notify(text: str, where: str) -> None:
    """走 health_watch 私聊告诉主人。找不到就只写日志，绝不再抛。"""
    try:  # silent-ok: 上报链路本身失败不能再抛，否则吞异常的工具自己会炸
        from . import health_watch  # 延迟导入，避免循环依赖

        inst = health_watch.shared({}, None)
        if inst is not None:
            inst.report(where, False, text)
    except Exception as exc:  # noqa: BLE001
        log.debug("上报失败（%s）：%s", where, exc)


def handle(where: str, exc: BaseException, *, level: str = DEFAULT_LEVEL) -> None:
    """按档位处理一个异常。所有需要统一处置的地方都走这里。"""
    lvl = str(level or DEFAULT_LEVEL)
    if lvl not in LEVELS:
        lvl = DEFAULT_LEVEL
    _record(where, exc)
    detail = f"{type(exc).__name__}: {exc}"
    if lvl == "silent":
        log.debug("[silent] %s：%s", where, detail)
        return
    if not _throttled(where):
        log.debug("%s 又出错（已节流）：%s", where, detail)
        return
    log.warning("%s 出错：%s", where, detail)
    if lvl == "notice":
        _notify(detail, where)


def safe_call(
    fn: Callable[..., Any],
    *args: Any,
    default: Any = None,
    level: str = DEFAULT_LEVEL,
    where: str = "",
    **kwargs: Any,
) -> Any:
    """调一个函数，出错按档位处理并返回默认值。"""
    name = where or getattr(fn, "__qualname__", None) or getattr(fn, "__name__", "call")
    try:
        return fn(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001
        handle(str(name), exc, level=level)
        return default


def guard(where: str = "", *, level: str = DEFAULT_LEVEL, default: Any = None):
    """装饰器版：出错不抛，按档位处理并返回 default。"""

    def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
        name = where or getattr(fn, "__qualname__", fn.__name__)

        @functools.wraps(fn)
        def inner(*args: Any, **kwargs: Any) -> Any:
            try:
                return fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001
                handle(str(name), exc, level=level)
                return default

        return inner

    return deco


def note_failure(where: str, exc: BaseException, *, level: str = "notice") -> None:
    """给已经自己 try/except 的地方一个统一上报口（不改变控制流）。"""
    handle(where, exc, level=level)


def panel() -> dict[str, Any]:
    """给控制台：最近哪些地方在悄悄出错。"""
    top = sorted(_COUNTS.items(), key=lambda kv: -kv[1])[:12]
    return {
        "ok": True,
        "levels": list(LEVELS),
        "default_level": DEFAULT_LEVEL,
        "total": sum(_COUNTS.values()),
        "top": [{"where": k, "count": v, "last": _LAST.get(k, "")} for k, v in top],
    }
