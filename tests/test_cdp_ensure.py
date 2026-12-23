# -*- coding: utf-8 -*-
"""CDP 任务前保障测试：不启动真浏览器，只用假对象验分支。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_desktop import PcDesktop  # noqa: E402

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


class FakeCdp:
    def __init__(self, started=False, start_ok=True, becomes_ready=True):
        self.started = started
        self.start_ok = start_ok
        self.becomes_ready = becomes_ready
        self.start_calls = 0

    def cdp_status(self):
        if self.started or not self.start_calls:
            if self.started:
                return {"ok": True, "port": 9222}
        return {"ok": False, "error": "没开"}

    def cdp_start(self):
        self.start_calls += 1
        if not self.start_ok:
            return {"ok": False, "error": "启动失败"}
        self.started = True
        return {"ok": True, "message": "已启动"}


def main() -> int:
    print("=== CDP 任务前保障 ===")
    ready = FakeCdp(started=True)
    result = PcDesktop.cdp_ensure(ready, wait_seconds=1)
    check("已开不重复启动", result.get("ok") is True and ready.start_calls == 0, str(result))

    cold = FakeCdp(started=False)
    result = PcDesktop.cdp_ensure(cold, wait_seconds=1)
    check("没开会自动启动", result.get("ok") is True, str(result))
    check("启动只调一次", cold.start_calls == 1, str(cold.start_calls))
    check("标记 started", result.get("started") is True, str(result))

    broken = FakeCdp(started=False, start_ok=False)
    result = PcDesktop.cdp_ensure(broken, wait_seconds=1)
    check("启动失败给人话", result.get("ok") is False and "启动失败" in str(result.get("error")),
          str(result))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
