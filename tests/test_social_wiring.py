"""读空气 / 选策略 接进对话链路的守护测试（P1）。

守四件事：
1. `brain_reply._reply` 真的算了判定、真把提示塞进**用户消息**（不是 system 尾巴，
   否则会破前缀缓存）；
2. `_eq_read()` 把判定交给出口闸，`plan.allow_question` 真的生效；
3. 这两个模块都是纯规则，**一个模型调用都不许有**；
4. 配置键和子系统登记都在。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import eq_guard, eq_strategy, social_read  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  ok   {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL {name} {detail}")


def main() -> int:
    reply_src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
    group_src = (ROOT / "deepseek_qq" / "reply_group.py").read_text(encoding="utf-8")
    # 2026-11-12（P2）：出口那一段搬进了 speech_out.BrainHooks，plan 的传递在那儿
    hook_src = (ROOT / "deepseek_qq" / "speech_out.py").read_text(encoding="utf-8")
    read_src = (ROOT / "deepseek_qq" / "social_read.py").read_text(encoding="utf-8")
    strat_src = (ROOT / "deepseek_qq" / "eq_strategy.py").read_text(encoding="utf-8")

    print("[1] 接线")
    check("_reply 里算了读空气", "social_read.read_with_cfg(" in reply_src)
    check("_reply 里选了策略", "eq_strategy.choose(" in reply_src)
    _line = "query + self._turn_kb + self._turn_qzone + self._turn_hint"
    check("提示塞进用户消息", _line in reply_src or "query + self._turn_kb + self._turn_hint" in reply_src
          or "query + self._turn_hint" in reply_src)
    check("出口闸收到 plan", 'plan=getattr(self.brain, "_turn_plan", None)' in hook_src)
    check("_eq_read 带 allow_question",
          '"allow_question": plan.get("allow_question")' in reply_src + group_src)
    check("trace 留档", 'turn_trace.note("social_read"' in reply_src)

    print("[2] 纯规则（零模型调用）")
    for name, src in (("social_read", read_src), ("eq_strategy", strat_src)):
        for banned in ("llm.chat", "import llm", "from .llm", "prompt(", "openai"):
            check(f"{name} 不含 {banned}", banned not in src)

    print("[3] 判定 → 策略 → 闸 串起来")
    read = social_read.read_turn("算了，不想说了")
    plan = eq_strategy.choose(read)
    out, acts = eq_guard.guard(
        "那就不说了。要不要早点睡？", kind="chat", read=read, plan=plan,
        last_user_text="算了，不想说了",
    )
    check("关门时问句被删干净", "？" not in out and "?" not in out, repr(out))
    check("闸留下了动作记录", bool(acts), repr(acts))

    read2 = social_read.read_turn("这个报错怎么办")
    plan2 = eq_strategy.choose(read2)
    check("问办法时留一个问号额度", plan2["allow_question"] == 1, str(plan2))

    read3 = social_read.read_turn("累死了，哭了一晚上")
    plan3 = eq_strategy.choose(read3)
    check("倒苦水时不追问", plan3["allow_question"] == 0, str(plan3))
    check("倒苦水时禁建议", "给建议" in plan3["bans"], str(plan3["bans"]))

    print("[4] 配置与登记")
    for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
        data = json.loads((ROOT / name).read_text(encoding="utf-8"))
        bot = data.get("bot") or {}
        check(f"{name} 有 bot.social_read", isinstance(bot.get("social_read"), dict))
        check(f"{name} 有 bot.eq_strategy", isinstance(bot.get("eq_strategy"), dict))
    subs = json.loads(json.dumps(
        __import__("deepseek_qq.subsystems", fromlist=["SUBSYSTEMS"]).SUBSYSTEMS
    ))
    dialog = next(s for s in subs if s["key"] == "dialog")
    check("子系统登记 social_read", "social_read" in dialog["modules"])
    check("子系统登记 eq_strategy", "eq_strategy" in dialog["modules"])
    keys = __import__("deepseek_qq.subsystems", fromlist=["config_keys"]).config_keys()
    check("配置键是从代码扫出来的", "bot.social_read" in keys and "bot.eq_strategy" in keys)

    if FAILS:
        print(f"\n失败 {len(FAILS)} 项：{'、'.join(FAILS)}")
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())