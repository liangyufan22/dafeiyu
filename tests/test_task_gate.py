# -*- coding: utf-8 -*-
"""任务/玩笑门的守护测试（2026-11-18）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.task_gate import TaskGate  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


def main() -> int:
    gate = TaskGate()

    print("== [1] 明确任务")
    cases = [
        ("帮我把下载文件夹清理一下", "task", True),
        ("帮我截个屏", "task", False),
        ("整理一下桌面", "task", False),
        ("帮我把桌面文件删了", "task", True),
        ("给我备份一下项目", "task", False),
    ]
    for text, want, confirm in cases:
        d = gate.classify(text)
        check(f"{text} → {want}", d.kind == want, d.to_dict().__str__())
        check(f"{text} 确认标记", d.requires_confirm is confirm, str(d.requires_confirm))

    print("== [2] 玩笑 / 闲聊不执行")
    for text in (
        "我开玩笑的，帮我把桌面文件删了",
        "逗你的，别真做",
        "我在演，帮我清理下载",
    ):
        d = gate.classify(text)
        check(f"{text} → joke", d.kind == "joke", d.reason)
    for text in ("我困了", "今天好累", "晚安", "我想整理一下心情", "如果 C 盘红了怎么办"):
        d = gate.classify(text)
        check(f"{text} → chat", d.kind == "chat", d.reason)

    print("== [3] 认真标记覆盖玩笑")
    d = gate.classify("我不是开玩笑，我说真的，帮我把下载清理一下")
    check("认真 + 任务 → task", d.kind == "task", d.reason)

    print("== [4] 意图门 joke 是硬门")
    d = gate.classify("帮我把文件删了", {"speech_act": "joke", "is_command": True, "action": "task"})
    check("joke + is_command → joke", d.kind == "joke", d.reason)

    print("== [5] 意图门 command 放行")
    d = gate.classify("把桌面那个文件归类", {"speech_act": "command", "is_command": True, "action": "task"})
    check("command → task", d.kind == "task", d.reason)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
