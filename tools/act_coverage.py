"""动作总线覆盖率（2026-11-15 第 7 批验收用）。

验收标准里有一条 `act_bus 覆盖率 >=90%`，但"覆盖率"得先有分母。
这里把"她自己会动手做的事"逐个点名（动词 → 实现位置），
再用 AST 看那个函数体里有没有 `emit(`，最后算比例。

不算进来的：纯读的系统巡检（mood/machine/health/调度）——
那些不是"她做的事"，是维持运转的底层。

用法：
    python -X utf8 tools/act_coverage.py
    python -X utf8 tools/act_coverage.py --json
"""

from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "deepseek_qq"

# 动词 → [(文件, 函数名, 说明), ...]
ACTION_POINTS: dict[str, list[tuple[str, str, str]]] = {
    "edit_code": [("self_coder.py", "_emit_outcome", "她自己改代码（一轮施工的结局）")],
    "write_test": [("self_dev.py", "write", "写文件（tests/ 下的算写测试）")],
    "run_tests": [("self_dev.py", "run_tests", "跑她自己的测试")],
    "restart": [("brain_mind.py", "restart_self", "她自己重启进程")],
    "learn": [("brain_ticks.py", "_bili_learn_by_query", "学一条B站视频")],
    "draw": [("brain_handlers.py", "_run_simple_action", "画画并发出去")],
    # play 已随 2026-12-09「删除自动玩游戏」一起下线（play_tick 不存在了），别再挂条目。
    "touch_qzone": [("brain_ticks.py", "qzone_read_tick", "上空间看看")],
    "search": [("brain_handlers.py", "_run_skill", "联网查东西（技能里的 web_search）")],
    "write_memory": [("brain_mind.py", "_note_act_result", "施工结果回写记忆")],
    "write_diary": [("brain_ticks.py", "diary_tick", "写日记")],
    "send_message": [("brain_mind.py", "proactive_tick", "主动找他说话")],
}


def _candidates(rel: str) -> list[Path]:
    """实现可能在原文件，也可能在第 4/6 批拆出去的包里（ticks/、panels/）。"""
    path = PKG / rel
    out = [path]
    if path.name == "brain_ticks.py":
        out += sorted((PKG / "ticks").glob("*.py"))
    if path.name == "server.py":
        out += sorted((PKG / "panels").glob("*.py"))
    if path.name == "brain_handlers.py":
        out += sorted((PKG / "handlers").glob("*.py"))
    if path.name == "brain_reply.py":
        out += sorted((PKG / "reply").glob("*.py"))
    if path.name == "brain_mind.py":
        out += sorted((PKG / "mind_parts").glob("*.py"))
    if path.name == "brain_commands.py":
        out += sorted((PKG / "commands").glob("*.py"))
    return [p for p in out if p.exists()]


def _func_src(rel: str, name: str) -> str | None:
    for path in _candidates(rel):
        got = _one_func(path, name)
        if got:
            return got
    return None


def _one_func(path: Path, name: str) -> str | None:
    try:
        src = path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(src)
    except SyntaxError:
        return None
    lines = src.splitlines()
    found = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            found = "\n".join(lines[node.lineno - 1: (node.end_lineno or node.lineno)])
            break
    return found


def report() -> dict:
    rows = []
    covered_verbs = set()
    total = 0
    covered = 0
    for verb, points in ACTION_POINTS.items():
        ok_any = False
        for rel, func, desc in points:
            total += 1
            src = _func_src(rel, func)
            if src is None:
                rows.append({"verb": verb, "file": rel, "func": func, "desc": desc,
                             "status": "missing", "covered": False})
                continue
            # 也认 self_dev 里那个薄包装 _emit_bus(...)
            hit = ("emit(" in src) or ("_emit_bus(" in src)
            covered += 1 if hit else 0
            ok_any = ok_any or hit
            rows.append({"verb": verb, "file": rel, "func": func, "desc": desc,
                         "status": "emit" if hit else "silent", "covered": hit})
        if ok_any:
            covered_verbs.add(verb)
    return {
        "ok": total > 0,
        "verbs": len(ACTION_POINTS),
        "verbs_covered": len(covered_verbs),
        "points": total,
        "points_covered": covered,
        "rate": round(100.0 * covered / total, 1) if total else 0.0,
        "uncovered_verbs": sorted(set(ACTION_POINTS) - covered_verbs),
        "rows": rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    data = report()
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print(f"动词 {data['verbs']} 个 / 动作点 {data['points']} 个")
    print(f"覆盖 {data['points_covered']}/{data['points']} = {data['rate']}%")
    if data["uncovered_verbs"]:
        print("整条没记账的动词：" + "、".join(data["uncovered_verbs"]))
    for row in data["rows"]:
        mark = {"emit": "✓", "silent": "✗", "missing": "?"}[row["status"]]
        print(f"  {mark} {row['verb']:<13} {row['file']}:{row['func']}  — {row['desc']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
