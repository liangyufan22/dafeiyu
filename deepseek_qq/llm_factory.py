# -*- coding: utf-8 -*-
"""所有模型实例都从这一处建 —— 上游只有一个来源。

以前是三套：

| 用途 | 读的配置 | 有没有计入用量/监控 |
| --- | --- | --- |
| 主聊天（`self.llm`） | `deepseek.*` | 有 |
| 规划/思考（`self.brain_llm`） | `brain.*`（自己一份 key/base/model） | 没有 |
| B 站学习（`self._learn_llm()`） | `deepseek.*`，但另建实例、连 usage_path 都没给 | 没有 |

结果是：同一个她，三条上游各配各的，B 站那边烧的 token 连账单里都看不见。
现在统一成 **以大肥鱼主配置（`deepseek.*`）为准**：apikey、base_url、model 都从这里取，
`brain.*` 只能覆盖"这次要多少 token / 想不想思考"这类调用参数，改不了上游。

用法：
    from .llm_factory import build
    llm = build(cfg, purpose="chat", temperature=1.05)
"""

from __future__ import annotations

from typing import Any

import logging

log = logging.getLogger(__name__)

# 大肥鱼的主配置：上游认它
PRIMARY = "deepseek"


def endpoint(cfg: Any) -> dict[str, str]:
    """上游三元组：api_key / base_url / model。以 `deepseek.*` 为准。"""
    def _s(value: Any) -> str:
        return str(value or "").strip()

    api_key = _s(cfg.get("deepseek.api_key"))
    if not api_key:
        # 主配置空着才退回脑子那份（老配置兼容），绝不反过来
        api_key = _s(cfg.get("brain.api_key"))
    base_url = _s(cfg.get("deepseek.base_url")) or _s(cfg.get("brain.base_url")) \
        or "https://api.deepseek.com"
    model = _s(cfg.get("deepseek.model")) or _s(cfg.get("brain.model")) or "deepseek-chat"
    return {"api_key": api_key, "base_url": base_url, "model": model}


def build(
    cfg: Any,
    *,
    purpose: str = "chat",
    temperature: float | None = None,
    max_tokens: int | None = None,
    timeout: int | None = None,
    thinking: str | None = None,
    system_mode: str | None = None,
    reasoning_effort: str | None = None,
) -> Any:
    """按主配置建一个模型实例。每个用途一个实例（线程安全），但上游完全相同。"""
    from .llm import DeepSeekLLM

    ep = endpoint(cfg)
    deep = cfg.get("deepseek", {}) or {}
    llm = DeepSeekLLM(
        api_key=ep["api_key"],
        base_url=ep["base_url"],
        model=ep["model"],
        temperature=float(temperature if temperature is not None
                          else deep.get("temperature", 1.05)),
        max_tokens=int(max_tokens if max_tokens is not None
                       else deep.get("max_tokens", 1400)),
        timeout=int(timeout if timeout is not None else deep.get("timeout", 90)),
        usage_path=cfg.data_dir / "usage.jsonl",
        daily_token_budget=int(cfg.get("bot.token_budget.daily_total", 0) or 0),
        max_prompt_chars=int(cfg.get("bot.token_budget.max_prompt_chars", 24000) or 24000),
        thinking=str(thinking if thinking is not None else deep.get("thinking", "auto")),
        system_mode=str(system_mode if system_mode is not None
                        else deep.get("system_mode", "system")),
        reasoning_effort=str(reasoning_effort if reasoning_effort is not None
                             else deep.get("reasoning_effort", "")),
        fallback_models=list(deep.get("fallback_models") or []),
    )
    log.info("模型[%s] 走 %s @ %s", purpose, ep["model"], ep["base_url"])
    return llm


def instances(brain: Any) -> list[Any]:
    """她手上所有模型实例：主聊天、规划/思考、B 站学习。"""
    out = [
        getattr(brain, "llm", None),
        getattr(brain, "brain_llm", None),
        getattr(brain, "_learn_llm_cache", None),
    ]
    seen: list[Any] = []
    for item in out:
        if item is not None and not any(item is other for other in seen):
            seen.append(item)
    return seen


def apply(brain: Any, *, api_key: str | None = None,
          base_url: str | None = None, model: str | None = None) -> int:
    """把新的上游同步写到所有实例上（面板改完立刻生效，不用重启）。"""
    count = 0
    for llm in instances(brain):
        if api_key:
            llm.api_key = api_key
        if base_url:
            llm.base_url = base_url
        if model:
            llm.model = model
        count += 1
    if count:
        log.info("上游已同步到 %s 个模型实例：%s", count, model or base_url or "key")
    return count
