"""把某些事标成保密 / 只能私聊说（命令行版，比在 QQ 里发 /隐私 更适合批量）。

用法：
    python -X utf8 tools/mark_private.py --list
    python -X utf8 tools/mark_private.py --find 医院
    python -X utf8 tools/mark_private.py --find 医院 --level secret --dry-run
    python -X utf8 tools/mark_private.py --id f-1a2b3c --level owner

档位：public 群里能说 / owner 群里知道但不复述 / secret 谁问都不说。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import privacy_lens  # noqa: E402
from deepseek_qq import social_graph as sg  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="给记忆事实设隐私档位")
    ap.add_argument("--list", action="store_true", help="看现在各档有多少条")
    ap.add_argument("--find", default="", help="按关键词找事实")
    ap.add_argument("--id", default="", help="按事实 id 改")
    ap.add_argument("--level", default="secret", choices=["public", "owner", "secret"])
    ap.add_argument("--dry-run", action="store_true", help="只打印，不改")
    args = ap.parse_args()

    data_dir = ROOT / "data"
    graph = sg.SocialGraph(data_dir)
    try:
        if args.list or (not args.find and not args.id):
            panel = privacy_lens.panel(graph)
            print(json.dumps(panel["counts"], ensure_ascii=False))
            for item in panel["recent"][:10]:
                print(f"  [{item['privacy']}] {item['id']} {item['text'][:50]}")
            return 0

        if args.id:
            rows = graph.conn.execute("SELECT id,text,privacy FROM fact WHERE id=?", (args.id,)).fetchall()
        else:
            rows = graph.conn.execute(
                "SELECT id,text,privacy FROM fact WHERE valid_to='' AND text LIKE ? LIMIT 50",
                (f"%{args.find}%",),
            ).fetchall()
        if not rows:
            print("没找到")
            return 1
        for row in rows:
            print(f"{row['id']} [{row['privacy']}] → [{args.level}] {str(row['text'])[:60]}")
            if not args.dry_run:
                graph.conn.execute("UPDATE fact SET privacy=? WHERE id=?", (args.level, row["id"]))
        if not args.dry_run:
            graph.conn.commit()
            print(f"改了 {len(rows)} 条")
        else:
            print(f"（dry-run，未改）共 {len(rows)} 条")
        return 0
    finally:
        graph.close()


if __name__ == "__main__":
    raise SystemExit(main())
