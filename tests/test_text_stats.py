# -*- coding: utf-8 -*-
"""text_stats 测试：多句文本、无标点文本、空输入。

    python tests/test_text_stats.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.text_stats import stats  # noqa: E402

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


def main() -> int:
    # 1. 普通多句文本
    r = stats("你好。今天天气不错！要不要出去走走？")
    check("多句 chars", r["chars"] == 15, str(r))
    check("多句 sentences", r["sentences"] == 3, str(r))
    check("多句 avg_len", r["avg_len"] == 5.0, str(r))

    # 2. 无标点但有内容（算一句）
    r = stats("大肥鱼在写代码")
    check("无标点 chars", r["chars"] == 7, str(r))
    check("无标点 sentences", r["sentences"] == 1, str(r))
    check("无标点 avg_len", r["avg_len"] == 7.0, str(r))

    # 3. 空输入与非字符串输入
    for text in ("", "   ", None, 123):
        r = stats(text)  # type: ignore[arg-type]
        check(f"空/非法输入 {text!r}", r == {"chars": 0, "sentences": 0, "avg_len": 0.0}, str(r))

    # 附：数字和字母不算中文字数
    r = stats("abc123。中文")
    check("数字字母不计", r["chars"] == 2, str(r))

    print()
    if FAIL:
        print(f"FAILED  pass={PASS} fail={FAIL}")
        return 1
    print(f"OK  pass={PASS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
