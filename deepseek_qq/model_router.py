# -*- coding: utf-8 -*-
"""P11 模型路由（2026-11-19）。

不是换模型，而是让同一个 LLM 客户端按任务阶段选“便宜/稳妥”参数：
- 常规单步点击/读取：低温度、短输出、不思考；
- 失败恢复/规划：允许更长输出和思考；
- 视觉/OCR：交给原 LLM 的 vision 路径，不在这个 router 里伪造。

这样不引入第二条上游通道，也不改变现有 DeepSeekLLM 的连接/预算/审计。
"""

from __future__ import annotations

from typing import Any


class ModelRouter:
    """包一层 chat；调用方仍拿字符串，失败仍抛原异常。"""

    def __init__(self, llm: Any, cfg: Any = None):
        self.llm = llm
        self.cfg = cfg
        self.stats = {"fast": 0, "strong": 0, "vision": 0}

    def _node(self) -> dict[str, Any]:
        try:
            node = self.cfg.get("bot.pc.router", {}) or {}
        except (AttributeError, TypeError):
            node = {}
        return node if isinstance(node, dict) else {}

    def choose(self, purpose: str, observation: dict[str, Any] | None = None,
               *, failed: bool = False) -> dict[str, Any]:
        """返回路由参数；不直接调模型，方便测试。"""
        node = self._node()
        if failed or purpose in ("task_recover", "task_plan"):
            self.stats["strong"] += 1
            return {"route": "strong", "max_tokens": int(node.get("strong_tokens") or 900),
                    "temperature": 0.15, "reasoning_effort": "low"}
        if purpose in ("vision", "ocr"):
            self.stats["vision"] += 1
            return {"route": "vision", "max_tokens": int(node.get("vision_tokens") or 500),
                    "temperature": 0.2, "reasoning_effort": "off"}
        self.stats["fast"] += 1
        return {"route": "fast", "max_tokens": int(node.get("fast_tokens") or 420),
                "temperature": 0.1, "reasoning_effort": "off"}

    def chat(self, messages: list[dict[str, str]], *, purpose: str = "task",
             observation: dict[str, Any] | None = None, failed: bool = False,
             **kwargs: Any) -> str:
        picked = self.choose(purpose, observation, failed=failed)
        kwargs.setdefault("max_tokens", picked["max_tokens"])
        kwargs.setdefault("temperature", picked["temperature"])
        kwargs.setdefault("reasoning_effort", picked["reasoning_effort"])
        return self.llm.chat(messages, purpose=purpose, **kwargs)

    def compact(self, text: str, *, limit: int = 1800) -> str:
        """观察压缩：保留开头、结尾和含数字/按钮/错误词的行。"""
        raw = str(text or "")
        if len(raw) <= limit:
            return raw
        rows = raw.splitlines()
        keep = []
        keywords = ("错误", "失败", "提交", "登录", "验证码", "下一步", "确定", "取消",
                    "按钮", "输入", "error", "submit", "login", "captcha")
        for line in rows:
            if len(keep) >= 12:
                break
            if any(word.casefold() in line.casefold() for word in keywords):
                keep.append(line[:220])
        head = raw[:max(200, limit // 3)]
        tail = raw[-max(200, limit // 3):]
        middle = "\n".join(keep)
        return (head + "\n……（中间省略）……\n" + middle + "\n……（尾部）……\n" + tail)[:limit]

    def status(self) -> dict[str, Any]:
        return dict(self.stats)
