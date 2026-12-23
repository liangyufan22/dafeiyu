# -*- coding: utf-8 -*-
"""游戏话题护栏：她自己的旧 2048 话不能每轮被带回提示词。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import topic_guard, variety  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


def main() -> None:
    rows = [
        {"role": "user", "text": "今天2048又卡在128，气死"},
        {"role": "assistant", "text": "又开一局2048，还是卡在128，气人。"},
        {"role": "assistant", "text": "刚看完三英战吕布，真马实拍给我看难过了。"},
        {"role": "assistant", "text": "爸，晚安，要梦到我哦。"},
    ]
    kept = topic_guard.drop_game_echoes(rows)
    check("用户聊游戏的句子保留", any(r["role"] == "user" and "2048" in r["text"] for r in kept))
    check("她自己的2048旧话被拿掉",
          not any(r["role"] == "assistant" and "2048" in r["text"] for r in kept))
    check("正常生活话保留", any("三英战吕布" in r["text"] for r in kept))
    check("128个单词不被误判成游戏", not topic_guard.is_game_echo("今天背了128个单词"))
    check("2048自述会被认出", topic_guard.is_game_echo("又开一局2048"))

    now = datetime.now()
    state = {
        "say_log": [
            {"at": (now - timedelta(minutes=5)).isoformat(timespec="seconds"),
             "text": "又开一局2048，还是卡在128，气人。"},
            {"at": (now - timedelta(minutes=3)).isoformat(timespec="seconds"),
             "text": "刚看完三英战吕布，真马实拍给我看难过了。"},
        ]
    }
    hint = variety.prompt_hint(state, now)
    check("最近说过的话提示不拿2048当样本", "2048" not in hint, hint)
    check("最近说过的话提示仍保留生活话题", "三英战吕布" in hint, hint)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"游戏话题护栏测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
