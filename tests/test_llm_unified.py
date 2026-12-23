# -*- coding: utf-8 -*-
"""统一上游的测试：聊天 / 规划 / B站学习，必须跑在同一个模型、同一个 key 上。

以前的坑：三处各建各的 LLM，`brain.*` 和 B 站那份还有自己的 key/base，
而且没接 usage_path 和监控 —— 同一句话烧的钱记不到一本账上。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import llm_factory  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakeCfg:
    def __init__(self, mapping: dict, data_dir: Path) -> None:
        self.mapping = mapping
        self.data_dir = data_dir

    def get(self, key: str, default=None):
        cur = self.mapping
        for part in key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


class FakeLLM:
    def __init__(self, **kwargs) -> None:
        self.api_key = kwargs.get("api_key")
        self.base_url = kwargs.get("base_url")
        self.model = kwargs.get("model")
        self.monitor = None


def main() -> int:
    tmp = Path(__import__("tempfile").mkdtemp())
    cfg = FakeCfg({
        "deepseek": {
            "api_key": "test-key-for-unit",
            "base_url": "https://api.example.com/v1",
            "model": "deepseek-v4.1-flash",
            "temperature": 1.05,
            "max_tokens": 2400,
            "timeout": 90,
            "thinking": "auto",
            "system_mode": "merge",
            "reasoning_effort": "medium",
        },
        "brain": {"enabled": True, "max_tokens": 4000, "timeout": 90},
        "bot": {"token_budget": {"daily_total": 0, "max_prompt_chars": 32000},
                "bili_learn": {"max_tokens": 1400}},
    }, tmp)

    print("== 上游只有一个来源 ==")
    ep = llm_factory.endpoint(cfg)
    check("api_key 取 deepseek.*", ep["api_key"] == "test-key-for-unit", ep["api_key"][:6])
    check("base_url 取 deepseek.*", ep["base_url"] == "https://api.example.com/v1", ep["base_url"])
    check("model 取 deepseek.*", ep["model"] == "deepseek-v4.1-flash", ep["model"])

    fallback = FakeCfg({"deepseek": {}, "brain": {"api_key": "sk-brain", "model": "m2"},
                        "bot": {"token_budget": {}}}, tmp)
    ep2 = llm_factory.endpoint(fallback)
    check("主配置空着才退回脑子那份", ep2["api_key"] == "sk-brain", ep2["api_key"])

    print("== 三个用途都从同一处建 ==")
    made = {}
    for purpose in ("chat", "brain", "bili_learn"):
        llm = llm_factory.build(cfg, purpose=purpose, max_tokens=1200)
        made[purpose] = llm
    for purpose, llm in made.items():
        check(f"{purpose} 用的是主 key", llm.api_key == ep["api_key"])
        check(f"{purpose} 用的是主 base_url", llm.base_url == ep["base_url"])
        check(f"{purpose} 用的是主 model", llm.model == ep["model"])
        check(f"{purpose} 计进同一份用量", str(llm.usage_path).endswith("usage.jsonl"), str(llm.usage_path))
    check("三个是不同实例（防并发串包）",
          len({id(x) for x in made.values()}) == 3)
    check("日预算跟随 bot.token_budget（0 = 不限）", made["chat"].daily_token_budget == 0)
    check("prompt 上限跟随配置", made["chat"].max_prompt_chars == 32000)

    print("== 改上游要改到所有实例 ==")
    class FakeBrain:
        def __init__(self) -> None:
            self.llm = FakeLLM(api_key="old", base_url="https://old", model="old-model")
            self.brain_llm = FakeLLM(api_key="old", base_url="https://old", model="old-model")
            self._learn_llm_cache = FakeLLM(api_key="old", base_url="https://old", model="old-model")

    brain = FakeBrain()
    got = llm_factory.instances(brain)
    check("三个实例都找得到", len(got) == 3, str(len(got)))
    n = llm_factory.apply(brain, api_key="sk-new", base_url="https://new/v1", model="new-model")
    check("apply 写到了 3 个实例", n == 3, str(n))
    check("主聊天换了", brain.llm.model == "new-model" and brain.llm.api_key == "sk-new")
    check("规划换了", brain.brain_llm.model == "new-model")
    check("B站学习也换了", brain._learn_llm_cache.model == "new-model")

    brain_no_learn = FakeBrain()
    brain_no_learn._learn_llm_cache = None
    check("没有 B站实例也不炸", llm_factory.apply(brain_no_learn, model="m3") == 2)

    print("== 真实配置：脑子那份不再存上游 ==")
    real = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
    rb = real.get("brain") or {}
    for key in ("api_key", "base_url", "model"):
        check(f"brain.{key} 不再单独配", key not in rb, str(rb.get(key))[:20])
    check("brain.follows_primary 标着跟随", rb.get("follows_primary") is True)
    # 2026-11-17：密钥抽到 .env 了，`Config` 会把它们合并回 deepseek.*。
    # 只断言"加载器拿到 key"，不要求它躺在 config.json 里。
    from deepseek_qq.config import Config
    loaded = Config((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json"))
    check("主配置有 deepseek.api_key 字段（密钥可放 .env）",
          "api_key" in (loaded.data.get("deepseek") or {}))
    check("brain 仍保留自己的 max_tokens", int(rb.get("max_tokens") or 0) >= 2000, str(rb.get("max_tokens")))
    check("B站学习有自己的 max_tokens", int(((real.get("bot") or {}).get("bili_learn") or {}).get("max_tokens") or 0) > 0)

    print("== 代码里没有第二处自建模型 ==")
    import re

    for name in ("run.py", "deepseek_qq/brain_mind.py", "deepseek_qq/brain_ticks.py",
                 "deepseek_qq/server.py"):
        src = _srchelper.combine(ROOT / name)
        hit = re.search(r"DeepSeekLLM\(", src)
        check(f"{name} 不再直接 new 模型", hit is None, hit.group(0) if hit else "")
    for name in ("run.py", "deepseek_qq/brain_mind.py", "deepseek_qq/brain_ticks.py"):
        src = _srchelper.combine(ROOT / name)
        check(f"{name} 走 llm_factory", "llm_factory" in src)

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
