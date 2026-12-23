"""隐私审计：把"该藏却没藏"的东西揪出来，也能一键改档。

用法：
    python tools/privacy_audit.py --report                  # 一份概况（各档多少条、最近新进 secret 的）
    python tools/privacy_audit.py --scan                    # 扫出"正文带手机号/邮箱/身份证/全名"却没标 secret 的
    python tools/privacy_audit.py --redact                  # 把扫出来的这些统统一键改成 secret（可 --dry-run）
    python tools/privacy_audit.py --redact --dry-run        # 只看会改哪些，不动库

判定"该藏"的四个硬规则（跟 `deepseek_qq/privacy_lens.py` 的 `_HARD_RE` 一致）：
手机号、邮箱、身份证、真实全名。命中就说明这条事实**不该是 public / owner**。

要不要停 bot？**只读的 `--report` / `--scan` 不用**；`--redact` 会写 `data/social/graph.sqlite`，
而服务端每线程各持一条连接（WAL），写一两条不冲突，但为了稳妥建议先
`taskkill //F //PID $(cat data/bot.pid)` 再改、改完 `python tools/restart_bot_only.py`。
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import privacy_lens  # noqa: E402
from deepseek_qq.social_graph import shared  # noqa: E402


def _graph():
    return shared(ROOT / "data")


def report() -> dict:
    graph = _graph()
    conn = graph.conn
    counts: dict[str, int] = {}
    for row in conn.execute("SELECT privacy, COUNT(*) c FROM fact WHERE valid_to='' GROUP BY privacy"):
        counts[str(row["privacy"])] = int(row["c"])
    week = (datetime.now() - timedelta(days=7)).isoformat(timespec="seconds")
    recent = [
        dict(row) for row in conn.execute(
            "SELECT about,text,privacy,created_at FROM fact WHERE valid_to='' AND privacy='secret'"
            " AND created_at>=? ORDER BY created_at DESC LIMIT 10", (week,)
        )
    ]
    edges = int(conn.execute("SELECT COUNT(*) c FROM edge").fetchone()["c"])
    print(f"事实：public {counts.get('public', 0)} / owner {counts.get('owner', 0)} / secret {counts.get('secret', 0)}"
          f"（共 {sum(counts.values())} 条，边 {edges} 条）")
    print(f"最近 7 天新进 secret：{len(recent)} 条")
    for item in recent[:5]:
        print(f"  - {item['about']}：{str(item['text'])[:50]}")
    return {"counts": counts, "recent": recent}


def scan() -> list[dict]:
    graph = _graph()
    bad: list[dict] = []
    for row in graph.conn.execute(
        "SELECT id,about,text,privacy FROM fact WHERE valid_to='' AND privacy<>'secret' LIMIT 5000"
    ).fetchall():
        hit = privacy_lens.hard_hit(row["text"])
        if hit:
            bad.append({"id": row["id"], "about": row["about"], "privacy": row["privacy"],
                        "text": str(row["text"]), "hit": hit})
    if not bad:
        print("扫描完成：没有「该藏没藏」的事实。")
    else:
        print(f"扫描完成：{len(bad)} 条该标 secret 却没标：")
        for item in bad[:20]:
            print(f"  - [{item['privacy']}] {item['about']}：{item['text'][:50]}（命中 {item['hit'][:6]}…）")
    return bad


def redact(*, dry_run: bool = False) -> int:
    graph = _graph()
    bad = scan()
    if not bad:
        return 0
    if dry_run:
        print(f"[dry-run] 会把上面 {len(bad)} 条改成 secret（没动库）")
        return 0
    now = datetime.now().isoformat(timespec="seconds")
    n = 0
    for item in bad:
        try:
            graph.conn.execute("UPDATE fact SET privacy='secret', last_at=? WHERE id=?", (now, item["id"]))
            n += 1
        except Exception as exc:  # noqa: BLE001
            print(f"  改失败 {item['id']}：{exc}")
    graph.conn.commit()
    print(f"已把 {n} 条改成 secret。别忘了重启她：python tools/restart_bot_only.py")
    return n


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true")
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--redact", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.redact:
        redact(dry_run=args.dry_run)
        return 0
    if args.scan:
        scan()
        return 0
    report()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
