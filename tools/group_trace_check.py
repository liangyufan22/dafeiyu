"""机器味自检（2026-11-14 C-3）。

阿明的担心是"她在群里一看就是机器"。这个工具**不靠模型**，只用群聊记录算五个硬指标，
跟人（群里其他活人）的同一批指标对比：

| 指标 | 机器味的典型表现 | 判据 |
| --- | --- | --- |
| 秒回率 | 人不会 1 秒内接话 | 与上一条消息间隔 <5 秒的比例 |
| 长文率 | 人一条只发一两句 | 单条 >60 字（且 >2 句）的比例 |
| 符号率 | 满屏 `~` `!` 和颜文字 | 每条平均 `~`/`!`/颜文字个数 |
| 整点率 | 总在 :00 / :30 开口 | 分钟 ∈ {0,30} 的比例 |
| 连发率 | 一条接一条（同一人 60 秒内 ≥3 条） | 连发次数 / 发言次数 |

输出：`data/group_trace_report.md` + 控制台 `/api/group-trace`。

用法：
    python tools/group_trace_check.py               # 全群，最近 7 天
    python tools/group_trace_check.py --days 30
    python tools/group_trace_check.py --group 900100004
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEFAULTS: dict[str, Any] = {
    "fast_seconds": 5,
    "long_chars": 60,
    "burst_window": 60,
    "burst_count": 3,
    "clock_minutes": (0, 30),
    "targets": {"fast": 0.05, "long": 0.10, "marks": 0.30, "clock": 0.02, "burst": 0.05},
}

_KAOMOJI = (
    "(｡", "(๑", "(；", "(>", "(=^", "ω", "▽", "＞", "＾", "ᵕ", "•́", "•̀", "≧", "≦",
    "ヮ", "゜", "ㅂ", "ಠ", "ᗜ", "ᓀ", "ᐢ", "✧", "♡", "♬",
)


def _rows(path: Path, since: datetime) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        ts = str(item.get("ts") or "")
        try:
            when = datetime.fromisoformat(ts)
        except ValueError:
            continue
        if when < since:
            continue
        item["_at"] = when
        out.append(item)
    out.sort(key=lambda row: row["_at"])
    return out


def _sentences(text: str) -> int:
    n = sum(text.count(ch) for ch in "。！？!?…~")
    return n or 1


def _at_of(row: dict[str, Any]) -> datetime | None:
    """行里可能已经带 `_at`（`_rows()` 解析过），也可能只有 `ts`（调用方直接给的行）。"""
    at = row.get("_at")
    if isinstance(at, datetime):
        return at
    try:
        return datetime.fromisoformat(str(row.get("ts") or ""))
    except ValueError:
        return None


def _bursts(rows: list[dict[str, Any]], cfg: dict[str, Any]) -> int:
    """连发：**同一个人**在 burst_window 秒内说了 >= burst_count 条，多出来的那几条算连发。

    以前把整个群混成一条时间线算，活人也 92%，指标直接废了——必须按人分开算。
    """
    by_who: dict[str, list[datetime]] = {}
    for row in rows:
        who = str(row.get("user_id") or row.get("name") or "?")
        at = _at_of(row)
        if at is not None:
            by_who.setdefault(who, []).append(at)
    hits = 0
    window = float(cfg["burst_window"])
    need = int(cfg["burst_count"])
    for stamps in by_who.values():
        stamps.sort()
        queue: list[datetime] = []
        for at in stamps:
            queue = [t for t in queue if (at - t).total_seconds() <= window]
            queue.append(at)
            if len(queue) >= need:
                hits += 1
    return hits


def metrics(rows: list[dict[str, Any]], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """一组消息（同一个人）的五个指标。"""
    conf = dict(DEFAULTS)
    if cfg:
        conf.update(cfg)
    total = len(rows)
    if not total:
        return {"count": 0}
    fast = long_ = clock = marks_total = burst = 0
    prev_at: datetime | None = None
    window: list[datetime] = []
    for row in rows:
        text = str(row.get("text") or "")
        at = _at_of(row)
        if at is None:
            continue
        if prev_at is not None and (at - prev_at).total_seconds() < float(conf["fast_seconds"]):
            fast += 1
        if len(text) > int(conf["long_chars"]) and _sentences(text) >= 2:
            long_ += 1
        if at.minute in tuple(conf["clock_minutes"]):
            clock += 1
        marks_total += text.count("~") + text.count("～") + text.count("!")
        marks_total += sum(1 for k in _KAOMOJI if k in text)
        prev_at = at
    burst = _bursts(rows, conf)
    return {
        "count": total,
        "fast": fast / total,
        "long": long_ / total,
        "marks": marks_total / total,
        "clock": clock / total,
        "burst": burst / total,
        "avg_chars": sum(len(str(r.get("text") or "")) for r in rows) / total,
    }


def _verdict(mine: dict[str, Any], human: dict[str, Any], conf: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """跟她自己比、更跟群里活人比，给每条一个"像不像人"的判断。"""
    conf = dict(DEFAULTS)
    if conf:
        pass
    targets = (conf.get("targets") or DEFAULTS["targets"])
    rows = []
    for key, label, unit in (
        ("fast", "秒回率", "%"), ("long", "长文率", "%"), ("marks", "符号率", "个/条"),
        ("clock", "整点率", "%"), ("burst", "连发率", "%"),
    ):
        mine_v = float(mine.get(key) or 0.0)
        human_v = float((human or {}).get(key) or 0.0)
        if unit == "%":
            shown = f"{mine_v * 100:.1f}%"
            human_shown = f"{human_v * 100:.1f}%"
        else:
            shown = f"{mine_v:.2f}"
            human_shown = f"{human_v:.2f}"
        limit = float(targets.get(key) or 0)
        # 群聊里"秒回/连发"活人本来也高，绝对门槛只能当参考；
        # 真正说明"像机器"的是**明显比同一批活人还极端**（1.5 倍）。
        worse = human_v > 0 and mine_v > human_v * 1.5
        bad = mine_v > limit and (human_v <= 0 or mine_v > human_v * 1.5)
        rows.append(
            {
                "key": key,
                "label": label,
                "mine": round(mine_v, 4),
                "human": round(human_v, 4),
                "shown": shown,
                "human_shown": human_shown,
                "target": limit,
                "over": bool(bad),
                "worse_than_human": bool(worse),
            }
        )
    return rows


def check(
    *,
    days: int = 7,
    group: str = "",
    data_dir: Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    data_dir = Path(data_dir or (ROOT / "data"))
    now = now or datetime.now()
    since = now - timedelta(days=max(1, int(days)))
    groups_dir = data_dir / "groups"
    files = sorted(groups_dir.glob("*.jsonl")) if groups_dir.exists() else []
    if group:
        files = [f for f in files if f.stem == str(group)]
    mine_rows: list[dict[str, Any]] = []
    human_rows: list[dict[str, Any]] = []
    per_group: list[dict[str, Any]] = []
    for path in files:
        rows = _rows(path, since)
        hers = [r for r in rows if str(r.get("role") or "") == "assistant"]
        theirs = [r for r in rows if str(r.get("role") or "") != "assistant"]
        mine_rows.extend(hers)
        human_rows.extend(theirs)
        if hers:
            per_group.append(
                {
                    "group": path.stem,
                    "hers": len(hers),
                    "theirs": len(theirs),
                    "metrics": {k: round(v, 4) for k, v in metrics(hers).items() if k != "count"},
                }
            )
    mine = metrics(mine_rows)
    human = metrics(human_rows)
    rows = _verdict(mine, human) if mine.get("count") else []
    over = [r for r in rows if r["over"] or r["worse_than_human"]]
    return {
        "ok": True,
        "days": int(days),
        "groups": len(files),
        "mine": mine,
        "human": human,
        "rows": rows,
        "problems": over,
        "per_group": sorted(per_group, key=lambda x: -x["hers"])[:10],
        "verdict": ("像人" if not over else f"{len(over)} 项偏机器"),
        "at": now.isoformat(timespec="seconds"),
    }


def report_text(result: dict[str, Any]) -> str:
    lines = [
        f"# 群聊机器味自检（最近 {result['days']} 天）",
        "",
        f"- 她的消息：{result['mine'].get('count', 0)} 条；群里其他人：{result['human'].get('count', 0)} 条",
        f"- 结论：**{result['verdict']}**",
        "",
        "| 指标 | 她 | 群里活人 | 目标上限 | 判定 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for row in result.get("rows") or []:
        mark = "⚠️ 偏机器" if (row["over"] or row["worse_than_human"]) else "ok"
        target = f"{row['target'] * 100:.0f}%" if row["key"] != "marks" else f"{row['target']:.2f}"
        lines.append(
            f"| {row['label']} | {row['shown']} | {row['human_shown']} | {target} | {mark} |"
        )
    if result.get("per_group"):
        lines += ["", "## 各群（她说话最多的 10 个）", "", "| 群 | 她 | 别人 | 秒回 | 长文 | 符号 | 整点 | 连发 |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for item in result["per_group"]:
            m = item["metrics"]
            lines.append(
                f"| {item['group']} | {item['hers']} | {item['theirs']} | "
                f"{m.get('fast', 0) * 100:.0f}% | {m.get('long', 0) * 100:.0f}% | "
                f"{m.get('marks', 0):.2f} | {m.get('clock', 0) * 100:.0f}% | {m.get('burst', 0) * 100:.0f}% |"
            )
    lines += [
        "",
        "改法（都在代码里，不是提示词）：秒回 → `bot.humanizer.read_delay_seconds` 抬高；",
        "长文 → `bot.bubbles.max_bubble_chars` 压小、`split_bubbles` 按句切；",
        "符号 → `persona.speech` 里禁堆标点；整点 → `moment/talk` 的时间窗加抖动；",
        "连发 → `group_cooldown_minutes` / `group_same_person_turns`。",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="群聊机器味自检")
    ap.add_argument("--days", type=int, default=7)
    ap.add_argument("--group", default="")
    ap.add_argument("--json", action="store_true", help="只打 JSON")
    ap.add_argument("--write", action="store_true", default=True, help="写 data/group_trace_report.md")
    args = ap.parse_args(argv)
    result = check(days=args.days, group=args.group)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        text = report_text(result)
        print(text)
        if args.write:
            path = ROOT / "data" / "group_trace_report.md"
            path.write_text(text + "\n", encoding="utf-8")
            print(f"\n报告 → {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
