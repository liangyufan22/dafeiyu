# -*- coding: utf-8 -*-
"""模型路由回归。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.model_router import ModelRouter  # noqa: E402

PASS = 0
FAIL = 0


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ok] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f"：{detail}" if detail else ""))


class FakeLLM:
    def __init__(self):
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(kwargs)
        return "{}"


def main():
    llm = FakeLLM()
    router = ModelRouter(llm)
    fast = router.choose("task")
    check("普通任务走 fast", fast["route"] == "fast")
    check("fast 有 max_tokens", fast["max_tokens"] > 0)
    recover = router.choose("task", failed=True)
    check("失败走 strong", recover["route"] == "strong")
    check("strong 温度更低", recover["temperature"] <= 0.2)
    vision = router.choose("vision")
    check("视觉走 vision", vision["route"] == "vision")
    router.chat([{"role": "user", "content": "hi"}], purpose="task")
    got = llm.calls[-1]
    check("chat 真的传了路由参数", got.get("max_tokens") == fast["max_tokens"] and
          got.get("temperature") == fast["temperature"], str(got))
    text = "开头\n错误: 登录失败\n" + "中间\n" * 200 + "结尾"
    compact = router.compact(text, limit=300)
    check("长观察被压短", len(compact) <= 300, str(len(compact)))
    check("压缩保留错误行", "登录失败" in compact)
    check("统计有计数", router.status()["fast"] >= 1, str(router.status()))

    print(f"PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
