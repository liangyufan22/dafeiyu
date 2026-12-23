"""Windows 防休眠：让机器人在挂着时不会被系统挂起。"""

from __future__ import annotations

import ctypes
import logging
import sys

log = logging.getLogger(__name__)

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002


def keep_awake(include_display: bool = False) -> bool:
    if sys.platform != "win32":
        return False
    flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED
    if include_display:
        flags |= ES_DISPLAY_REQUIRED
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
        log.info("已开启防休眠（显示器%s）", "也保持" if include_display else "可关闭")
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("防休眠设置失败：%s", exc)
        return False


