# -*- coding: utf-8 -*-
"""json_mode 兜底：人设里写的是「只输出 JSON」（大写），上游只认小写 json，整轮 400。

真机现场（2026-11-10 10:05）：`记忆整理失败（reflect）：HTTP 400 'messages' must contain
the word 'json' in some form`。这里守住"发出去的请求里一定有小写 json"。
"""

from __future__ import annotations

import io
import json
import sys
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.llm import DeepSeekLLM  # noqa: E402


class _Capture(Exception):
    pass


def _send(llm: DeepSeekLLM, messages, **kwargs) -> dict:
    """拦住真正的网络，把请求体截下来。"""
    captured: dict = {}

    def fake_urlopen(request, timeout=0):  # noqa: ANN001
        captured["body"] = json.loads(request.data.decode("utf-8"))
        raise _Capture("停了")

    with mock.patch.object(urllib.request, "urlopen", fake_urlopen):
        try:
            llm.chat(messages, **kwargs)
        except _Capture:
            pass
    return captured.get("body") or {}


def _llm() -> DeepSeekLLM:
    return DeepSeekLLM(
        api_key="x", base_url="http://127.0.0.1:9/v1", model="m", timeout=1, max_tokens=16
    )


class TestJsonHint(unittest.TestCase):
    def test_uppercase_JSON_gets_lowercase_hint(self):
        payload = _send(
            _llm(),
            [{"role": "system", "content": "只输出 JSON"}, {"role": "user", "content": "hi"}],
            json_mode=True,
            purpose="t",
        )
        blob = json.dumps(payload, ensure_ascii=False)
        self.assertIn("json", blob)

    def test_existing_json_not_doubled(self):
        payload = _send(
            _llm(),
            [{"role": "user", "content": "回个 json 给我"}],
            json_mode=True,
            purpose="t",
        )
        text = " ".join(str(m.get("content")) for m in payload["messages"])
        self.assertEqual(text.count("（只回 json）"), 0)

    def test_without_json_mode_no_hint(self):
        payload = _send(
            _llm(),
            [{"role": "user", "content": "你好"}],
            json_mode=False,
            purpose="t",
        )
        self.assertNotIn("response_format", payload)
        text = " ".join(str(m.get("content")) for m in payload["messages"])
        self.assertNotIn("（只回 json）", text)

    def test_source_checks_lowercase_not_lowered(self):
        src = (ROOT / "deepseek_qq" / "llm.py").read_text(encoding="utf-8")
        self.assertIn('if not any("json" in str(m.get("content") or "") for m in payload["messages"])', src)
        self.assertIn("（只回 json）", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)