"""守护测试：控制台程序不许再偷开窗口。

对应 ``deepseek_qq/quiet_proc.py`` 的补丁。跑法::

    python -X utf8 tests/test_spawn_flags.py
    python -m pytest tests/test_spawn_flags.py -q

为什么要有这组测试
------------------
2026-11-13 连着两天，用户被 Windows Terminal 黑窗口"一直弹"折磨：
一是 memsearch 插件的 uvx→uv 第二跳丢了 CREATE_NO_WINDOW，
二是语音工坊用 pythonw 拉起 venv-gsv 的 python。
两者共同点：**父进程没有控制台，子进程是控制台程序，又没说"别开窗口"**。

只把这几处改掉是不够的——新写的代码照样会漏。所以改成给 ``subprocess.Popen``
打进程级补丁，再用测试把"补丁必须在、且不许被绕过"钉死。
"""

from __future__ import annotations

import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from deepseek_qq import quiet_proc as _win  # noqa: E402


def test_quiet_flags_adds_no_window():
    """默认调用必须带上 CREATE_NO_WINDOW。"""
    if os.name != "nt":
        assert _win.quiet_flags(0) == 0  # 非 Windows 无副作用
        return
    assert _win.quiet_flags(0) & _win.CREATE_NO_WINDOW


def test_quiet_flags_idempotent_and_keeps_others():
    """幂等：重复并标记不会污染，已有标记不丢。"""
    if os.name != "nt":
        return
    once = _win.quiet_flags(0)
    twice = _win.quiet_flags(once)
    assert once == twice
    assert _win.quiet_flags(0x00000400) & 0x00000400  # CREATE_UNICODE_ENVIRONMENT 保留


def test_explicit_new_console_is_respected():
    """调用方明确要新控制台/脱离父进程时，不许抹掉它的意图。"""
    if os.name != "nt":
        return
    assert _win._patch_flags(_win.CREATE_NEW_CONSOLE) == _win.CREATE_NEW_CONSOLE
    assert _win._patch_flags(_win.DETACHED_PROCESS) == _win.DETACHED_PROCESS
    # 没要求的才补
    assert _win._patch_flags(0) & _win.CREATE_NO_WINDOW


def test_patch_is_installed_on_package_import():
    """导入 deepseek_qq 包就得装上补丁——任何入口都先经过 __init__。"""
    assert _win.is_installed(), "补丁没装上，控制台窗口会卷土重来"
    if os.name == "nt":
        assert subprocess.Popen is _win.QuietPopen


def test_submodule_import_also_installs():
    """直接 import 子模块（不显式 import 包）也要装上。"""
    import importlib

    for name in ("deepseek_qq.tts", "deepseek_qq.asr", "deepseek_qq.voice_studio"):
        importlib.import_module(name)
    assert _win.is_installed()


def test_pipes_still_work():
    """打补丁不能弄坏管道：capture_output 必须照常拿到 stdout。"""
    out = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", "print('大肥鱼')"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert out.returncode == 0
    assert "大肥鱼" in out.stdout


def test_quiet_popen_is_a_popen():
    """子类必须仍是 Popen 的实例，否则尸检/类型检查会被误导。"""
    if os.name != "nt":
        return
    assert issubclass(_win.QuietPopen, subprocess.Popen)


def main() -> int:
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_") and callable(v)]
    failed = 0
    for fn in tests:
        try:
            fn()
            print(f"  ok   {fn.__name__}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  FAIL {fn.__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} 通过")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
