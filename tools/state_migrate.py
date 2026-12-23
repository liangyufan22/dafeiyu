"""state.json 收敛的 dry-run 工具（2026-11-15 第 2 批）。

现在 state.json 有 ~180 个顶层键，`state["xxx"]` 散在全项目里。
计划里的目标是"≤60 个顶层键"。真要动它有两条路：

  A 物理迁移：把 `state["mood"]`、`state["machine"]`… 收进 `state["body"]["mood"]`，
    要改全项目几百处读写 —— 风险大，一旦漏一处就是"记忆悄悄丢"。
  B 逻辑收敛：文件结构不动，但**代码只通过 `state_schema.view()` 拿带命名空间的门面**，
    顶层键从此不许直接读写；新东西一律进命名空间。

这个工具不写任何东西。它只回答三个问题：
  1. 现在的 180 个键，按 `state_schema` 归到 7 个命名空间是多少、各自多大；
  2. 如果做 A（物理迁移），哪些文件的哪些行会碰到这些键（改面有多大）；
  3. 按 A 迁完，顶层键会剩多少个。

用法：
    python -X utf8 tools/state_migrate.py            # 打印报告
    python -X utf8 tools/state_migrate.py --md PATH  # 写 markdown（默认 docs/state-migration-plan.md）
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "deepseek_qq"
STATE = ROOT / "data" / "state.json"

# 物理迁移后仍然留在顶层的键：跨进程/跨模块共享的少数几个
KEEP_TOP = ["owner_qq", "schema_version"]


def _schema():
    import sys

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from deepseek_qq import state_schema

    return state_schema


def load_state() -> dict:
    if not STATE.exists():
        return {}
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def by_namespace(state: dict) -> dict[str, list[tuple[str, int]]]:
    schema = _schema()
    out: dict[str, list[tuple[str, int]]] = {}
    for key, value in state.items():
        ns = schema.namespace_of(key)
        size = len(json.dumps(value, ensure_ascii=False)) if not isinstance(value, str) else len(value)
        out.setdefault(ns, []).append((key, size))
    return out


def readers(keys: list[str]) -> list[tuple[str, int, str]]:
    """哪些文件、哪一行直接读写这些顶层键（物理迁移就要改的地方）。"""
    pats = [re.compile(r'state\[\s*[\'"]%s[\'"]\s*\]' % re.escape(k)) for k in keys]
    pats += [re.compile(r'state\.get\(\s*[\'"]%s[\'"]' % re.escape(k)) for k in keys]
    hits: list[tuple[str, int, str]] = []
    for path in sorted(PKG.rglob("*.py")):
        if "__pycache__" in path.parts:
            continue
        name = path.relative_to(PKG).as_posix()
        for no, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if any(p.search(line) for p in pats):
                hits.append((name, no, line.strip()[:110]))
    return hits


def report() -> dict:
    state = load_state()
    groups = by_namespace(state)
    keys = list(state)
    hit_lines = readers(keys)
    per_file: dict[str, int] = {}
    for name, _no, _line in hit_lines:
        per_file[name] = per_file.get(name, 0) + 1
    ns_rows = []
    for ns, items in sorted(groups.items(), key=lambda kv: -sum(s for _k, s in kv[1])):
        ns_rows.append({
            "namespace": ns,
            "keys": len(items),
            "chars": sum(s for _k, s in items),
            "biggest": sorted(items, key=lambda kv: -kv[1])[:3],
        })
    return {
        "total_keys": len(keys),
        "total_chars": sum(s for _k, s in ((k, len(json.dumps(state[k], ensure_ascii=False))) for k in keys)),
        "namespaces": ns_rows,
        "top_keys_after_migration": len(KEEP_TOP),
        "reader_lines": len(hit_lines),
        "reader_files": len(per_file),
        "per_file": sorted(per_file.items(), key=lambda kv: -kv[1])[:10],
        "sample_lines": hit_lines[:12],
    }


def to_md(data: dict) -> str:
    lines = ["# state.json 收敛方案（dry-run，2026-11-15）", "",
             "> 这份文件由 `tools/state_migrate.py` 生成，只统计不修改。", "",
             f"- 现在顶层键：**{data['total_keys']}**，合计 **{data['total_chars']:,}** 字符",
             f"- 按 7 个命名空间归口后：见下表",
             f"- 如果做物理迁移，顶层只剩 {data['top_keys_after_migration']} 个键（{', '.join(KEEP_TOP)}）",
             f"- 要动的代码：**{data['reader_lines']} 行 / {data['reader_files']} 个文件**", "",
             "## 一、按命名空间分布", "",
             "| 命名空间 | 键数 | 字符 | 最大的三个 |", "|---|---|---|---|"]
    for row in data["namespaces"]:
        big = "、".join(f"{k}({s:,})" for k, s in row["biggest"])
        lines.append(f"| {row['namespace']} | {row['keys']} | {row['chars']:,} | {big} |")
    lines += ["", "## 二、要改的文件（前 10）", "", "| 文件 | 直接读写顶层键的行数 |", "|---|---|"]
    for name, cnt in data["per_file"]:
        lines.append(f"| `deepseek_qq/{name}` | {cnt} |")
    lines += ["", "## 三、样例（前 12 行）", "", "```"]
    for name, no, line in data["sample_lines"]:
        lines.append(f"{name}:{no}  {line}")
    lines += ["```", "", "## 四、两条路", "",
              "**A 物理迁移**：`state = {\"body\": {...}, \"mind\": {...}, ...}`，改上面那 "
              f"{data['reader_lines']} 行。风险：漏一处就是读写不到（她的记忆、心情、额度都会静默丢）。"
              "做法必须是「先双读（`get_compat` 两个位置都看）→ 观测两周无异常 → 再删旧键」，"
              "并且迁移前 `cp data/state.json data/state.json.bak-<日期>`。",
              "",
              "**B 逻辑收敛**（推荐先做这个）：文件结构不动，新代码只准通过 `state_schema.view(state, ns)` 读写，"
              "老的 `state[\"xxx\"]` 逐步替换。顶层键数不变，但**新增会被按命名空间归口**，"
              "`namespace_chars_warn` 超了在 `/api/state` 上报警。等老代码换完，A 就是纯机械搬运。",
              ""]
    return "\n".join(lines)


# ---------------- 双读迁移（2026-11-15 下半段） ----------------

def _store():
    import sys

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from deepseek_qq import state_store

    return state_store


def _write_state(state, path: Path | None = None) -> Path:
    """原子写回：先写 .tmp 再 replace（半截文件比不写更糟）。"""
    import os
    import shutil
    from datetime import datetime

    target = Path(path) if path else STATE
    backup = target.with_name(f"state.json.bak-{datetime.now():%Y%m%d-%H%M%S}")
    if target.exists():
        shutil.copy2(target, backup)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, target)
    return backup


def apply_ns(namespace: str, *, yes: bool = False, path: Path | None = None) -> dict:
    """把一个命名空间的键从顶层搬进 `_ns[namespace]`。读写代码不用改（双读）。"""
    store = _store()
    schema = _schema()
    target = Path(path) if path else STATE
    state = store.load(target)
    keys = [k for k in state.flat_data() if schema.namespace_of(k) == namespace]
    size = sum(len(json.dumps(state[k], ensure_ascii=False)) for k in keys)
    if not yes:
        return {
            "ok": False,
            "dry_run": True,
            "namespace": namespace,
            "keys": len(keys),
            "chars": size,
            "sample": keys[:8],
            "note": "加 --yes 才真搬（会先备份 data/state.json）",
        }
    moved = state.move_to_namespace(namespace, keys)
    backup = _write_state(state.to_plain(), target)
    return {
        "ok": True,
        "dry_run": False,
        "namespace": namespace,
        "keys": moved["count"],
        "chars": size,
        "backup": backup.name,
        "layout": state.layout(),
    }


def revert_ns(namespace: str, *, yes: bool = False, path: Path | None = None) -> dict:
    """把一个命名空间搬回顶层（回滚）。"""
    store = _store()
    target = Path(path) if path else STATE
    state = store.load(target)
    if not yes:
        bucket = state.nested.get(namespace) or {}
        return {
            "ok": False,
            "dry_run": True,
            "namespace": namespace,
            "keys": len(bucket),
            "note": "加 --yes 才真搬回顶层（会先备份 data/state.json）",
        }
    moved = state.move_to_top(namespace)
    backup = _write_state(state.to_plain(), target)
    return {
        "ok": True,
        "dry_run": False,
        "namespace": namespace,
        "keys": moved["count"],
        "backup": backup.name,
        "layout": state.layout(),
    }


def check(path: Path | None = None) -> dict:
    """迁移自检：磁盘上每个键都能原样读出来、两套布局不打架、没放错命名空间。"""
    store = _store()
    schema = _schema()
    result = store.verify(STATE, schema=schema)
    result["readers"] = len(readers(list(_store().load(STATE).keys())))
    return result


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", nargs="?", const=str(ROOT / "docs" / "state-migration-plan.md"),
                    default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--apply-ns", metavar="NS", default=None, help="只搬一个命名空间（双读，读写代码不用改）")
    ap.add_argument("--revert-ns", metavar="NS", default=None, help="把一个命名空间搬回顶层（回滚）")
    ap.add_argument("--check", action="store_true", help="迁移自检：键是否都能原样读出来")
    ap.add_argument("--path", default=None, help="在指定 state.json 副本上操作（默认 data/state.json）")
    ap.add_argument("--yes", action="store_true", help="真写盘（不加只打印计划）")
    args = ap.parse_args()

    if args.check:
        print(json.dumps(check(args.path), ensure_ascii=False, indent=2))
        return 0
    if args.apply_ns:
        out = apply_ns(args.apply_ns, yes=args.yes, path=args.path)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] or out.get("dry_run") else 1
    if args.revert_ns:
        out = revert_ns(args.revert_ns, yes=args.yes, path=args.path)
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0 if out["ok"] or out.get("dry_run") else 1

    data = report()
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    if args.md:
        out = Path(args.md)
        out.write_text(to_md(data), encoding="utf-8")
        print(f"写好 {out}（{data['total_keys']} 键 / 要动 {data['reader_lines']} 行）")
        return 0
    print(f"顶层键 {data['total_keys']}，合计 {data['total_chars']:,} 字符")
    for row in data["namespaces"]:
        print(f"  {row['namespace']:<7} {row['keys']:>4} 键 {row['chars']:>9,} 字符")
    print(f"物理迁移要动 {data['reader_lines']} 行 / {data['reader_files']} 个文件")
    for name, cnt in data["per_file"]:
        print(f"  {name:<28} {cnt} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
