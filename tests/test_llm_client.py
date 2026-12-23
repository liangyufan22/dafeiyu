# -*- coding: utf-8 -*-
"""LLM 客户端单元测试：不联网，检查请求体拼装对不对。

覆盖：
- system_mode=merge：system 正文并进第一条 user（绕开丢 system 的网关）
- system_mode=system：保持原样
- thinking 关闭 / 开启的请求体差异
- json_mode 的 response_format
- 视觉消息（content 是数组）也能合并

    python tests/test_llm_client.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import llm as llm_mod  # noqa: E402
from deepseek_qq.llm import DeepSeekLLM  # noqa: E402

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


class FakeResponse:
    def __init__(self, payload: dict[str, Any]):
        self._body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None


def capture(payload_out: dict[str, Any]):
    def fake_urlopen(request, timeout=None):  # noqa: ANN001, ARG001
        payload_out.clear()
        payload_out.update(json.loads(request.data.decode("utf-8")))
        return FakeResponse(
            {
                "choices": [{"message": {"content": "好的"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
            }
        )

    return fake_urlopen


def make(**kwargs: Any) -> DeepSeekLLM:
    base = dict(api_key="k", base_url="https://example.test/v1", model="m", temperature=1.0, max_tokens=1200)
    base.update(kwargs)
    return DeepSeekLLM(**base)  # type: ignore[arg-type]


def main() -> None:
    original = llm_mod.urllib.request.urlopen
    seen: dict[str, Any] = {}
    try:
        llm_mod.urllib.request.urlopen = capture(seen)  # type: ignore[assignment]

        # 1. merge：system 并进第一条 user
        client = make(system_mode="merge")
        client.chat(
            [
                {"role": "system", "content": "你是大肥鱼，脾气有点冲。"},
                {"role": "user", "content": "在吗"},
                {"role": "assistant", "content": "在"},
                {"role": "user", "content": "今天好累"},
            ],
            purpose="chat",
        )
        msgs = seen["messages"]
        check("merge 后没有 system 角色", all(m["role"] != "system" for m in msgs), [m["role"] for m in msgs])
        check("设定并进第一条 user", "你是大肥鱼" in str(msgs[0]["content"]), str(msgs[0]["content"])[:60])
        check("原本那条 user 还在", "在吗" in str(msgs[0]["content"]))
        check("后面的历史没被改", msgs[1]["content"] == "在" and msgs[2]["content"] == "今天好累")
        check("system_mode 记录正确", client.system_mode == "merge")

        # 2. 默认 system 模式原样发
        client = make()
        client.chat([{"role": "system", "content": "设定"}, {"role": "user", "content": "在吗"}])
        check("默认保留 system 角色", seen["messages"][0]["role"] == "system")

        # 3. thinking 关闭
        client = make(thinking="disabled")
        client.chat([{"role": "user", "content": "在吗"}])
        check("关思考时带 thinking.disabled", (seen.get("thinking") or {}).get("type") == "disabled", str(seen.get("thinking")))

        client = make(thinking="auto")
        client.chat([{"role": "user", "content": "在吗"}])
        check("默认不带 thinking", "thinking" not in seen)

        # 4. json_mode
        client = make()
        client.chat([{"role": "user", "content": "输出 JSON"}], json_mode=True)
        check("json_mode 带 response_format", (seen.get("response_format") or {}).get("type") == "json_object")

        # 5. 视觉：content 是数组时也能合并
        client = make(system_mode="merge")
        client.chat(
            [
                {"role": "system", "content": "你负责看图"},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "这张图有什么"},
                        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAA"}},
                    ],
                },
            ],
            purpose="vision",
        )
        first = seen["messages"][0]["content"]
        check("视觉消息合并成数组", isinstance(first, list), type(first).__name__)
        check("视觉消息保留了图片", any(isinstance(i, dict) and i.get("type") == "image_url" for i in first))
        check("视觉消息带了设定", "你负责看图" in str(first[0].get("text", "")))

        # 6. merge 模式下超长时，带设定的第一条不能被裁掉
        client = make(system_mode="merge", max_prompt_chars=4000)
        long_history: list[dict[str, Any]] = [{"role": "system", "content": "你是大肥鱼，" + "设定" * 600}]
        for i in range(40):
            long_history.append({"role": "user" if i % 2 == 0 else "assistant", "content": "很长的历史" * 30})
        long_history.append({"role": "user", "content": "最新一句"})
        client.chat(long_history, purpose="chat")
        msgs = seen["messages"]
        check("超长时保住了设定头", any("你是大肥鱼" in str(m.get("content")) for m in msgs),
              f"{len(msgs)} 条")
        check("超长时保住了最新消息", "最新一句" in str(msgs[-1].get("content")), str(msgs[-1].get("content"))[:40])
        check("没有残留 system 角色", all(m["role"] != "system" for m in msgs))

        # 7. 推理档位：配置 → 请求体字段
        cases = [
            (dict(reasoning_effort="high"), "high"),
            (dict(reasoning_effort="medium"), "medium"),
            (dict(reasoning_effort="low"), "low"),
            (dict(thinking="disabled"), None),
            (dict(), None),
        ]
        for kwargs, want in cases:
            client = make(**kwargs)
            client.chat([{"role": "user", "content": "在吗"}])
            got = seen.get("reasoning_effort")
            if want is None:
                ok = "reasoning_effort" not in seen and (
                    (seen.get("thinking") or {}).get("type") == "disabled"
                    if kwargs.get("thinking") == "disabled" else "thinking" not in seen
                )
            else:
                ok = got == want
            check(f"推理档位 {kwargs or '默认'} -> {want}", ok, f"reasoning_effort={got} thinking={seen.get('thinking')}")

        # 8. 单次调用可以覆盖档位（短判断走 off，不排队等思考）
        client = make(reasoning_effort="high")
        client.chat([{"role": "user", "content": "在吗"}], reasoning_effort="off")
        check("单次调用可覆盖为 off", (seen.get("thinking") or {}).get("type") == "disabled", str(seen.get("thinking")))

        # 9. 小预算任务自动降级为不思考（否则思考吃光 token → 空内容 → 再重试一轮）
        client = make(reasoning_effort="high")
        client.chat([{"role": "user", "content": "看图"}], max_tokens=220)
        check("小 max_tokens 自动关思考", (seen.get("thinking") or {}).get("type") == "disabled",
              str(seen.get("thinking")))
        client = make(reasoning_effort="high")
        client.chat([{"role": "user", "content": "正常聊天"}], max_tokens=1200)
        check("预算够时保留 high", seen.get("reasoning_effort") == "high", str(seen.get("reasoning_effort")))
    finally:
        llm_mod.urllib.request.urlopen = original  # type: ignore[assignment]

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"LLM 客户端测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
