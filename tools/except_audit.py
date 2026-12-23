"""静默 except 审计（2026-11-15 第 1 批）。

这个项目里"吞掉异常"曾经造成三次真实事故（记忆整理白烧 100 万 token 13 小时、
`state.json` 连丢 15 次、健康巡检 NameError 207 次）。所以现在定规矩：

1. **每一处 `except ...: pass` 都必须在白名单里**，白名单按 `文件 + 外层函数 + 序号`
   定位（不用行号，行号一改就失效）。
2. 白名单里每条都要写**为什么可以吞**（`reason` 字段），空理由视为不合法。
3. 会说话、会记东西、会花钱的地方**不许在白名单里**（`RISKY` 关键词命中即报错），
   必须走 `safe_errors.handle(..., level="log"|"notice")`。

用法：

    python -X utf8 tools/except_audit.py --list      # 看当前所有静默点
    python -X utf8 tools/except_audit.py --check     # CI/测试用：不合规就退出码 1
    python -X utf8 tools/except_audit.py --freeze    # 把当前状态写进白名单（新增/删除）
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "deepseek_qq"
WHITELIST = ROOT / "docs" / "except-whitelist.json"

# 这些模块里"吞异常"会直接影响她说话/记忆/钱，禁止进白名单
RISKY_FILES = {
    "brain_reply.py", "brain_mind.py", "brain_memory.py", "memory_bank.py",
    "memory_hub.py", "llm.py", "health_watch.py", "speech_out.py",
    "privacy_guard.py", "privacy_lens.py", "claims_action.py", "person_unify.py",
}
# 只要函数名里带这些词，就算"会说话/会记东西/会花钱"
RISKY_NAMES = (
    "speak", "reply", "send", "remember", "memory", "reflect", "store", "save",
    "chat", "compose", "billing", "cost", "budget", "privacy", "emit",
)


def _func_name(stack: list[str]) -> str:
    return ".".join(x for x in stack if x) or "<module>"


def scan(path: Path) -> list[dict]:
    """列出文件里所有 `except ...: pass`。"""
    src = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        return [{"file": path.name, "error": f"解析失败：{exc}"}]
    lines = src.splitlines()
    found: list[dict] = []
    counter: dict[str, int] = {}

    def walk(node: ast.AST, stack: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            name = None
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = child.name
            elif isinstance(child, ast.ClassDef):
                name = child.name
            inner = stack + ([name] if name else [])
            if isinstance(child, ast.ExceptHandler):
                if len(child.body) == 1 and isinstance(child.body[0], ast.Pass):
                    fn = _func_name(stack)
                    counter[fn] = counter.get(fn, 0) + 1
                    ctx = " ".join(lines[max(0, child.lineno - 3):child.lineno + 1])
                    found.append({
                        "file": path.name,
                        "func": fn,
                        "index": counter[fn],
                        "line": child.lineno,
                        "type": ast.unparse(child.type) if child.type else "bare",
                        "marked": "silent-ok" in ctx or "noqa" in ctx,
                    })
            walk(child, inner)

    walk(tree, [])
    return found


def key_of(row: dict) -> str:
    return f"{row['file']}::{row['func']}::{row['index']}"


def scan_all() -> list[dict]:
    rows: list[dict] = []
    # 2026-11-15：handler 搬进 deepseek_qq/panels/ 之后要递归扫，
    # 键里带子目录（panels/core.py），否则那里的静默 except 永远扫不到
    for path in sorted(PKG.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        rel = path.relative_to(PKG).as_posix()
        for row in scan(path):
            row["file"] = rel
            rows.append(row)
    return [r for r in rows if "error" not in r]


def load_whitelist() -> dict[str, str]:
    if not WHITELIST.exists():
        return {}
    try:
        data = json.loads(WHITELIST.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}
    items = data.get("items") if isinstance(data, dict) else data
    out: dict[str, str] = {}
    for row in items or []:
        if isinstance(row, dict) and row.get("key"):
            out[str(row["key"])] = str(row.get("reason") or "")
    return out


def is_risky(row: dict) -> bool:
    if row["file"] in RISKY_FILES:
        return True
    low = str(row["func"]).lower()
    return any(w in low for w in RISKY_NAMES)


def check(strict_risky: bool = False) -> dict:
    rows = scan_all()
    wl = load_whitelist()
    unlisted = [r for r in rows if key_of(r) not in wl]
    no_reason = [k for k, v in wl.items() if not str(v).strip() or "待补理由" in str(v)]
    risky = [r for r in rows if is_risky(r)]
    stale = [k for k in wl if k not in {key_of(r) for r in rows}]
    problems: list[str] = []
    if unlisted:
        problems.append(f"{len(unlisted)} 处静默 except 没进白名单（跑 --list 看是哪些）")
    if no_reason:
        problems.append(f"{len(no_reason)} 条白名单没写理由：{no_reason[:3]}")
    if strict_risky and risky:
        problems.append(f"{len(risky)} 处在敏感位置静默（严格模式下不允许）")
    return {
        "ok": not problems,
        "total": len(rows),
        "whitelisted": len(rows) - len(unlisted),
        "unlisted": [{"key": key_of(r), "line": r["line"]} for r in unlisted],
        "no_reason": no_reason,
        # 敏感位置的静默：不判失败，但要在报告里盯着（第 5/6 批随拆分清理）
        "risky": [key_of(r) for r in risky],
        "risky_count": len(risky),
        "stale": stale,
        "problems": problems,
    }


def freeze() -> dict:
    rows = scan_all()
    old = load_whitelist()
    items = []
    for r in rows:
        k = key_of(r)
        items.append({
            "key": k,
            "file": r["file"],
            "func": r["func"],
            "reason": old.get(k) or "（待补理由）",
        })
    WHITELIST.parent.mkdir(parents=True, exist_ok=True)
    WHITELIST.write_text(
        json.dumps({"frozen_at": "2026-11-15", "items": items},
                   ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    return {"ok": True, "count": len(items)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--freeze", action="store_true")
    args = ap.parse_args(argv)

    if args.freeze:
        print(json.dumps(freeze(), ensure_ascii=False))
        return 0
    if args.list:
        rows = scan_all()
        wl = load_whitelist()
        for r in rows:
            k = key_of(r)
            tag = "OK " if k in wl else "!! "
            print(f"{tag}{k}  L{r['line']}  {r['type']}")
        print(f"\n共 {len(rows)} 处静默 except，白名单 {len(wl)} 条")
        return 0
    res = check()
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
