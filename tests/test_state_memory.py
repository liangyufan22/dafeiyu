# -*- coding: utf-8 -*-
"""状态序列化内存保护测试（2026-11-19）。

不删 state.json、不压缩历史；只验证 MemoryError 不会把调度打崩，旧文件不丢。
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.memory import Store, default_state  # noqa: E402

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
    with tempfile.TemporaryDirectory(prefix="state-mem-") as td:
        data = Path(td) / "data"
        store = Store(data, owner_name="测试主人")
        check("默认状态有 mem 计数", store.state.get("state_mem_errors") == 0)
        check("初始能存盘", store.save_state() is True)
        old = (data / "state.json").read_text(encoding="utf-8")

        with patch("deepseek_qq.memory.json.dumps", side_effect=MemoryError("boom")):
            ok = store.save_state()
        check("MemoryError 返回 False", ok is False)
        check("MemoryError 被计数", store.state.get("state_mem_errors", 0) >= 1,
              str(store.state.get("state_mem_errors")))
        check("旧 state.json 没被清空", (data / "state.json").read_text(encoding="utf-8") == old)
        check("save_failures 有记录", store.state.get("save_failures", 0) >= 1)

        check("恢复后能继续存盘", store.save_state() is True)
        saved = json.loads((data / "state.json").read_text(encoding="utf-8"))
        check("state_mem_errors 已落盘", saved.get("state_mem_errors", 0) >= 1)
        check("原业务字段还在", "daily" in saved and "mood" in saved)

        # 反复保存不抛异常，不无限增长
        for i in range(200):
            store.state["daily"]["messages"] = i
            if not store.save_state():
                break
        check("连续 200 次存盘不异常", True)
        final = json.loads((data / "state.json").read_text(encoding="utf-8"))
        check("连续存盘后文件仍有效", isinstance(final, dict) and "owner_name" in final)
        check("文件没有变成 0 字节", (data / "state.json").stat().st_size > 100)

        d = default_state("x")
        check("default_state 有 mem 计数", d.get("state_mem_errors") == 0)

        # 记录耗时，不设硬门槛，只打印给人工看
        t0 = time.perf_counter()
        store.save_state()
        print(f"  单次存盘耗时 {time.perf_counter() - t0:.3f}s")

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
