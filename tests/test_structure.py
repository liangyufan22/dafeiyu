# -*- coding: utf-8 -*-
"""结构守护：主脑别再一次长回 46 万字符，也别让她的自更新再撞墙。

跑法：
    python tests/test_structure.py
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PKG = ROOT / "deepseek_qq"
BRAIN_BUDGET = 60_000        # brain.py 只放装配，超过这个数就是有人在往回长
MODULE_BUDGET = 400_000      # 她的整文件写上限，模块必须留在这里面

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


def main() -> int:
    print("== 体积 ==")
    brain = PKG / "brain.py"
    size = len(brain.read_text(encoding="utf-8"))
    check(f"brain.py 是装配层（{size} 字符 < {BRAIN_BUDGET}）", size < BRAIN_BUDGET, str(size))

    modules = sorted(PKG.glob("brain_*.py"))
    # 2026-11-15 第 5 批：方法还搬进了 reply/（上下文/写句子/发送）与 ticks/，查重和点名时要一起看
    scan_modules = sorted([*modules, *PKG.glob("reply/*.py"), *PKG.glob("ticks/*.py"),
                           *PKG.glob("handlers/*.py"), *PKG.glob("commands/*.py"),
                           *PKG.glob("mind_parts/*.py"), *PKG.glob("media_parts/*.py"),
                           *PKG.glob("care_parts/*.py")])
    # 面板（panels/）不参与查重：它们按 HTTP 接口命名，天然会和内部方法重名（如 _bili_audio）
    check("能力模块都拆出来了（≥8 个）", len(modules) >= 8, str(len(modules)))
    oversize = []
    for module in sorted(PKG.glob("brain_*.py")):
        chars = len(module.read_text(encoding="utf-8"))
        if chars >= MODULE_BUDGET:
            oversize.append(f"{module.name}={chars}")
    check("每个模块都能被她整文件重写（<40 万字符）", not oversize, "、".join(oversize))

    print("== 装配 ==")
    import deepseek_qq.brain as brain_mod  # noqa: E402

    mro = [c.__name__ for c in brain_mod.Brain.__mro__]
    expected = {"BrainConsts", "BrainSafetyMixin", "BrainReplyMixin", "BrainHandlersMixin",
                "BrainCommandsMixin", "BrainGroupMixin", "BrainMemoryMixin", "BrainCareMixin",
                "BrainMediaMixin", "BrainTicksMixin", "BrainMindMixin"}
    missing = expected - set(mro)
    check("Brain 装配了全部 mixin", not missing, "、".join(sorted(missing)))
    check("常量基类排在前面", mro.index("BrainConsts") < mro.index("BrainSafetyMixin"), str(mro[:4]))

    print("== 老名字还能导入（别处 import 不受影响）==")
    for name in ("clean_reply", "clean_task_reply", "compact_chat", "compute_typing_delay",
                 "human_gap", "in_quiet_hours", "parse_iso", "split_bubbles", "HELP_TEXT"):
        check(f"brain.{name} 仍可导入", hasattr(brain_mod, name))

    print("== 没有方法被搬丢或搬重 ==")
    owners: dict[str, list[str]] = {}
    for module in [brain, *scan_modules]:
        try:
            tree = ast.parse(module.read_text(encoding="utf-8"))
        except SyntaxError as exc:  # noqa: PERF203
            check(f"{module.name} 能解析", False, str(exc))
            continue
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    owners.setdefault(item.name, []).append(module.name)
    dupes = {k: v for k, v in owners.items() if len(v) > 1}
    check("没有同名方法散在多个模块", not dupes, str(list(dupes.items())[:3]))
    check("方法总数还是一大坨（≥280）", len(owners) >= 280, str(len(owners)))
    for must in ("_reply", "_deliver", "_send", "handle_message", "_handle_command",
                 "mind_tick", "run_self_build", "_handle_message_now"):
        check(f"{must} 还在（只是换了文件）", must in owners, str(owners.get(must)))

    print("== 每个模块自带说明书（她自己要能看懂）==")
    for module in [brain, *modules]:
        text = module.read_text(encoding="utf-8")
        ok = text.lstrip().startswith("# -*- coding") and '"""' in text[:400]
        check(f"{module.name} 有文件头说明", ok)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"结构守护测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
