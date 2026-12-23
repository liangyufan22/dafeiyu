# -*- coding: utf-8 -*-
"""解除限制后的测试：0 = 不限，闸门必须放行。"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.self_build import BuildGate  # noqa: E402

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
    def __init__(self, mapping: dict) -> None:
        self.mapping = mapping

    def get(self, key: str, default=None):
        cur = self.mapping
        for part in key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


class FakeStore:
    def __init__(self) -> None:
        self.state: dict = {}

    def bump(self, name: str, now=None) -> None:
        self.state.setdefault("daily", {})
        self.state["daily"][name] = int(self.state["daily"].get(name, 0)) + 1


def main() -> int:
    print("== 自己接活：0 = 不限 ==")
    cfg = FakeCfg({"bot": {"self_build": {"enabled": True, "max_per_hour": 0, "max_per_day": 0}}})
    gate = BuildGate(cfg, FakeStore())
    now = datetime(2026, 10, 27, 22, 0)
    for i in range(10):
        ok, why = gate.allow(now, True)
        check(f"第 {i + 1} 次仍然放行", ok is True, why)
        gate.note(now)
    ok, why = gate.allow(now, True)
    check("一小时十次之后还是放行", ok is True, why)

    print("== 收窄仍然生效（别把开关弄坏）==")
    tight = BuildGate(FakeCfg({"bot": {"self_build": {"enabled": True, "max_per_hour": 1,
                                                      "max_per_day": 2}}}), FakeStore())
    check("第一次放行", tight.allow(now, True)[0] is True)
    tight.note(now)
    check("一小时内第二次拦住", tight.allow(now, True)[0] is False)

    print("== 别人照样不行 ==")
    check("非主人仍然拦住", gate.allow(now, False)[0] is False)

    print("== 示例配置默认安全边界 ==")
    import json
    import _adaptive_fixture

    cfg_all = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))["bot"]
    live = _adaptive_fixture.cfg("config.json")
    check("self_build 示例默认关闭", cfg_all["self_build"].get("enabled") is False)
    # 群聊频率是**故意**留上限的：不限就会刷屏（2026-10-28 晚上的真实反馈）。
    # "要不要说"由模型判断，"多久说一次"由这里兜住。
    check("群聊频率有上限（防止刷屏；具体数字跟配置走）",
          0 < int((cfg_all.get("group_rate") or {}).get("max_per_hour") or 0) <= 500,
          str(cfg_all.get("group_rate")))
    # 说说：条数交给状态投影，只保证不关死、有最小间隔
    check("说说至少能发一条",
          int(live.get("bot.moments.max_per_day")) >= 1,
          str(live.get("bot.moments.max_per_day")))
    check("说说有最小间隔",
          float(live.get("bot.moments.min_gap_hours")) > 0,
          str(live.get("bot.moments.min_gap_hours")))
    # 2026-10-29 他改口：B 站别每 20 分钟硬刷，改成"联动触发"（好奇弦+精力+间隔+每日上限）
    check("B站学习示例默认关闭", cfg_all["bili_learn"].get("enabled") is False)
    # B 站完整权限（他要"完整权限"）：白名单清空
    check("B站完整权限示例默认关闭",
          cfg_all["bili_learn"].get("full_access") is False)
    check("意识循环不限（主人偏好 override 0）",
          int(live.get("bot.mind.max_acts_per_day")) == 0,
          str(live.get("bot.mind.max_acts_per_day")))

    print("== token 限制：放宽了没有 ==")
    import json

    from deepseek_qq.llm import DEFAULT_NO_THINK

    real = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
    guard = real["bot"].get("token_guard") or {}
    budget = real["bot"].get("token_budget") or {}
    check("日消耗不限（0）或给到 1000 万以上",
          int(budget.get("daily_total") or 0) == 0
          or int(budget.get("daily_total") or 0) >= 10_000_000,
          str(budget.get("daily_total")))
    check("日熔断乘数为 0（没日预算就不该有日熔断）",
          int(guard.get("daily_hard_multiplier") or 0) == 0,
          str(guard.get("daily_hard_multiplier")))
    check("单轮 10 分钟能调 600 次以上", int(guard.get("max_calls_per_window") or 0) >= 600,
          str(guard.get("max_calls_per_window")))
    check("10 分钟窗口 token 上限 ≥100 万",
          int(guard.get("max_tokens_per_window") or 0) >= 1_000_000,
          str(guard.get("max_tokens_per_window")))
    check("每分钟 ≥15 万", int(guard.get("max_tokens_per_minute") or 0) >= 150_000,
          str(guard.get("max_tokens_per_minute")))
    check("单次调用 token 上限 ≥5 万", int(guard.get("max_total_per_call") or 0) >= 50_000,
          str(guard.get("max_total_per_call")))
    check("prompt 长度上限 ≥2 万字符", int(budget.get("max_prompt_chars") or 0) >= 20_000,
          str(budget.get("max_prompt_chars")))
    check("主脑 max_tokens ≥4000", int(real["brain"].get("max_tokens") or 0) >= 4000,
          str(real["brain"].get("max_tokens")))
    check("副脑 max_tokens ≥2400", int(real["deepseek"].get("max_tokens") or 0) >= 2400,
          str(real["deepseek"].get("max_tokens")))
    check("规划等待 ≥8 秒（别动不动本地兜底）",
          float((real["bot"].get("latency") or {}).get("planner_wait_seconds") or 0) >= 8.0,
          str((real["bot"].get("latency") or {}).get("planner_wait_seconds")))
    # 2026-10-28 他明确要求"把 token 监控关了"：允许关，但用量必须继续记账
    check("监控按他的选择关掉了", guard.get("enabled") is False, str(guard.get("enabled")))
    check("用量记账还在（usage.jsonl）", "usage.jsonl" in (ROOT / "deepseek_qq" / "llm_factory.py").read_text(encoding="utf-8"))
    check("短 JSON 任务默认不思考",
          {"people_memory", "reflect", "group_memory"} <= set(DEFAULT_NO_THINK))

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"解除限制测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
