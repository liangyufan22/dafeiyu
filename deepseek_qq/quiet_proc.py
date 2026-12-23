"""Windows 静默子进程：让控制台程序不再偷开窗口。

## 为什么需要这个

Windows 上，**控制台程序**（python.exe、uv.exe、cmd、nvidia-smi …）被一个**没有控制台**
的父进程创建、且没有带 ``CREATE_NO_WINDOW`` 时，系统会给它分配一个新控制台，并把
「默认终端应用」（Windows 11 默认是 Windows Terminal）弹出来——就是那个黑窗口。

2026-11-13 实测踩了两次：
- memsearch 插件用 ``uvx`` 索引记忆，uvx 再拉 ``uv.exe``，第二跳丢了标记 → 每轮对话弹一次；
- 语音工坊唤醒 ``D:\\tts\\venv-gsv\\Scripts\\python.exe``，父进程是 pythonw → 每发一条语音弹一次。

## 为什么要打补丁而不是逐点加参数

逐个给 ``subprocess.Popen`` 补 ``creationflags=`` 看着干净，但：
1. 调用点会分散在十几个文件、几十行（多行调用还容易被 grep 漏掉）；
2. 新写的代码随时会漏，漏了就是用户脸上一记弹窗；
3. ``subprocess.run/call/check_output`` 全都是内部转调 ``Popen``，逐点补纯属重复劳动。

所以这里直接替换 ``subprocess.Popen``：安装后，**全进程**任何创建子进程的调用默认都带
``CREATE_NO_WINDOW``，除非调用方明确要 ``CREATE_NEW_CONSOLE`` / ``DETACHED_PROCESS``
（那种才是"我真想要一个窗口/真要和父进程脱钩"的正当需求）。

由 ``deepseek_qq/__init__.py`` 在包导入时自动安装，任何入口都会先经过它。
"""

from __future__ import annotations

import os
import subprocess
from typing import Any

# Windows 创建标记（非 Windows 上不生效，取值仅用于跨平台 import 不炸）
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
CREATE_NEW_CONSOLE = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)

#: 调用方明确要"独立窗口/脱离父进程"的标记，出现其一就不再强行静默
_KEEP_FLAGS = CREATE_NEW_CONSOLE | DETACHED_PROCESS

_installed = False
_orig_popen = subprocess.Popen


def quiet_flags(flags: int = 0) -> int:
    """把 ``CREATE_NO_WINDOW`` 并进已有的 creationflags（幂等、跨平台安全）。

    >>> quiet_flags() & CREATE_NO_WINDOW
    134217728
    """
    if os.name != "nt":
        return flags
    return flags | CREATE_NO_WINDOW


def _patch_flags(flags: int) -> int:
    """按规则决定最终的 creationflags。

    - 调用方明确要新控制台 / 完全脱离 → 原样尊重；
    - 否则一律补上 ``CREATE_NO_WINDOW``。
    """
    if os.name != "nt":
        return flags
    if flags & _KEEP_FLAGS:
        return flags
    return flags | CREATE_NO_WINDOW


class QuietPopen(_orig_popen):  # type: ignore[misc, valid-type]
    """``subprocess.Popen`` 的静默版本：默认不给子进程开窗口。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs["creationflags"] = _patch_flags(int(kwargs.get("creationflags", 0) or 0))
        super().__init__(*args, **kwargs)


def install_quiet_subprocess() -> bool:
    """安装补丁（幂等）。返回是否处于"已启用"状态。"""
    global _installed
    if _installed:
        return True
    if os.name == "nt":
        subprocess.Popen = QuietPopen  # type: ignore[assignment]
    _installed = True
    return True


def is_installed() -> bool:
    """补丁是否已生效（测试用）。"""
    return _installed and subprocess.Popen is QuietPopen  # type: ignore[comparison-overlap]
