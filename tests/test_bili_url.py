# -*- coding: utf-8 -*-
"""bili_url（统一 BV 号/短链识别）的守护测试。"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import bili_url  # noqa: E402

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
    print("== [1] 认 BV 号")
    check("纯 BV 号", bili_url.from_text("BV1RJHV6pECP") == "BV1RJHV6pECP")
    check("夹在话里", bili_url.from_text("看看这个 BV1RJHV6pECP 挺好玩") == "BV1RJHV6pECP")
    check("小写 bv 也认", bili_url.bvid_in("bv1rjHV6pECP") .startswith("BV"))
    check("链接里的 BV", bili_url.from_text(
        "https://www.bilibili.com/video/BV1982yBYE6o/?spm_id_from=333") == "BV1982yBYE6o")
    check("没有 BV 返回空", bili_url.from_text("今天天气不错") == "")

    print("== [2] 不瞎认")
    check("BV 后面太长的不是 BV", bili_url.bvid_in("BV1RJHV6pECPxyz") != "BV1RJHV6pECPxyz")
    check("8 位旧号不再乱认", bili_url.bvid_in("BV1RJHV6p") == "")

    print("== [3] 短链识别")
    check("b23.tv 认成短链", bili_url.is_short("https://b23.tv/abcDEF"))
    check("bili2233 认成短链", bili_url.is_short("https://bili2233.cn/xyz"))
    check("普通链接不是短链", not bili_url.is_short("https://www.bilibili.com/video/BV1982yBYE6o"))
    check("short 关了就不跟跳转", bili_url.from_text("https://b23.tv/abcDEF", follow_short=False) == "")

    print("== [4] 全项目只剩一份正则")
    copies = []
    for path in (ROOT / "deepseek_qq").glob("*.py"):
        if path.name == "bili_url.py":
            continue
        text = path.read_text("utf-8")
        if re.search(r'BV\[0-9A-Za-z\]\{', text):
            copies.append(path.name)
    check("没有别的文件再自己写 BV 正则", copies == [], str(copies))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())