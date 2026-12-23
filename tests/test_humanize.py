"""拟人节奏的纯函数测试：分气泡、延迟范围、心情/深夜影响。"""

from __future__ import annotations

import random
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.brain import compute_typing_delay, split_bubbles  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("  PASS  " if ok else "  FAIL  ") + name + (f"  [{detail}]" if detail and not ok else ""))
        if not ok:
            failures.append(name)

    short = "行吧"
    check("短句不拆", split_bubbles(short) == [short])

    long_text = "刚看完一个讲深海鱼的片子，一千米以下基本没光。那些鱼长得一个比一个随便，牙倒是很认真！你说它们晚上睡不睡"
    parts = split_bubbles(long_text)
    check("长句会拆气泡", 2 <= len(parts) <= 3, str(parts))
    check("拆完内容不丢", "".join(parts).replace(" ", "") == long_text.replace(" ", ""), str(parts))

    settings = {
        "read_delay_seconds": 1.2,
        "chars_per_second": 4.5,
        "min_delay_seconds": 2,
        "max_delay_seconds": 30,
        "slow_reply_chance": 0.0,
        "slow_reply_seconds": [45, 180],
    }
    mood = {"valence": 0.2, "energy": 0.7}
    now = datetime(2026, 10, 24, 15, 0)
    rng = random.Random(7)
    normal = compute_typing_delay("今天上班累死了，不想动", mood, now, settings, rng)
    check("普通延迟在范围里", 2 <= normal <= 30, str(normal))

    slow_settings = dict(settings, slow_reply_chance=1.0)
    slow = compute_typing_delay("嗯", mood, now, slow_settings, random.Random(1))
    check("偶尔会慢回", 45 <= slow <= 180, str(slow))

    low = compute_typing_delay(
        "今天上班累死了，不想动", {"valence": 0, "energy": 0.2}, now, settings, random.Random(7)
    )
    check("心情低会慢一点", low >= normal, f"{low} vs {normal}")

    night = compute_typing_delay(
        "今天上班累死了，不想动", mood, datetime(2026, 10, 24, 2, 0), settings, random.Random(7)
    )
    check("深夜会慢一点", night >= normal, f"{night} vs {normal}")

    check("延迟有上限", night <= 300)

    if failures:
        print("\n失败项：" + "、".join(failures))
        return 1
    print("\n拟人节奏测试全部通过 [OK]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
