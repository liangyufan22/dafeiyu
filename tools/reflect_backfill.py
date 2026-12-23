"""把某个主人的历史聊天补整理进他自己的记忆库（一次性工具）。

背景：`reflect_if_due()` 只读 `self.owner_qq`（主号 100010001）的历史、只写主库，
所以第二个主人（100020002 姐姐）聊了 245 行，记忆库里一条都没有。

用法：
    python -X utf8 tools/reflect_backfill.py --dry-run          # 只看会做什么
    python -X utf8 tools/reflect_backfill.py --owner 100020002 # 真跑
    python -X utf8 tools/reflect_backfill.py --owner 100020002 --chunk 40 --limit 20
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import owner_lens  # noqa: E402
from deepseek_qq.config import Config  # noqa: E402
from deepseek_qq.llm import LLMError, parse_json  # noqa: E402
from deepseek_qq.llm_factory import build as build_llm  # noqa: E402
from deepseek_qq.memory_hub import MemoryHub  # noqa: E402

SCHEMA = (
    "只输出 JSON，格式：\n"
    '{"episode":"这段对话发生了什么，2-3 句，保留时间、事件、情绪等关键细节",'
    '"topics":["关键词"],'
    '"facts":[{"text":"关于这个人的原子事实，具体、未来有用","category":"偏好|事件|计划|人物|习惯|边界|工作|其他","importance":0.8}],'
    '"profile":{"工作":"……","作息":"……"},'
    '"core":["重要到以后绝对不能忘的事，没有就空数组"],'
    '"journal":"用第一人称写一句今天的日记"'
    "}\n"
    "规则：只写这段对话里有依据的新信息；不猜测、不复述已经记住的事；"
    "事实要原子化（一条只说一件事）；没把握就留空。"
)


def read_history(path: Path, limit: int = 0) -> list[dict]:
    rows: list[dict] = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        rows.append({"role": str(item.get("role") or "user"), "text": text, "ts": str(item.get("ts") or "")})
    if limit > 0:
        rows = rows[-limit:]
    return rows


def transcript_of(rows: list[dict], name: str) -> str:
    return "\n".join(
        f"{'我' if r['role'] == 'assistant' else name}：{r['text'][:120]}" for r in rows
    )


def digest_of(bank) -> str:
    lines: list[str] = []
    try:
        for item in list(bank.facts or [])[-12:]:
            lines.append(f"- {str(item.get('text') or '')[:80]}")
    except Exception:  # noqa: BLE001
        pass
    return "\n".join(lines) or "（还没记过什么）"


def apply_data(bank, data: dict, cfg) -> dict:
    """把一份整理结果写进某个库。跟 brain_mind.reflect_if_due 的落库方式一致。"""
    got = {"episode": 0, "facts": 0, "profile": 0, "core": 0, "journal": 0}
    episode = str(data.get("episode") or "").strip()
    if episode:
        try:
            bank.add_episode(episode, topics=data.get("topics") or [], importance=0.65)
            got["episode"] = 1
        except Exception:  # noqa: BLE001
            pass
    for item in (data.get("facts") or [])[:6]:
        try:
            if isinstance(item, str):
                ok = bank.add_fact(item, importance=0.6)
            elif isinstance(item, dict):
                text = str(item.get("text") or "").strip()
                if not text:
                    continue
                ok = bank.add_fact(
                    text,
                    category=str(item.get("category") or "其他"),
                    importance=float(item.get("importance") or 0.6),
                )
            else:
                continue
            got["facts"] += 1 if ok else 0
        except Exception:  # noqa: BLE001
            continue
    try:
        if bank.update_profile(data.get("profile") or {}):
            got["profile"] = 1
    except Exception:  # noqa: BLE001
        pass
    for text in (data.get("core") or [])[:2]:
        if isinstance(text, str) and text.strip():
            try:
                bank.add_core(text, reason="补整理历史时标记为重要")
                got["core"] += 1
            except Exception:  # noqa: BLE001
                pass
    journal = str(data.get("journal") or "").strip()
    if journal:
        try:
            got["journal"] = 1 if bank.add_journal(journal) else 0
        except Exception:  # noqa: BLE001
            pass
    return got


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--owner", type=int, action="append", default=None, help="要补整理的主人 QQ，可重复")
    ap.add_argument("--chunk", type=int, default=40, help="每次喂多少条对话")
    ap.add_argument("--limit", type=int, default=0, help="只看最近 N 条（0 = 全部）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cfg = Config(ROOT / "config.json")
    ids = [int(q) for q in (cfg.get("bot.owners") or [])]
    hub = MemoryHub(ROOT / "data", ids[0] if ids else 0)
    targets = args.owner or [int(q) for q in (cfg.get("bot.owners") or [])[1:]]
    if not targets:
        print("没有第二个主人可整理")
        return 0

    llm = None if args.dry_run else build_llm(cfg, purpose="reflect")
    total_calls = 0
    for qq in targets:
        path = ROOT / "data" / "history" / f"{qq}.jsonl"
        rows = read_history(path, args.limit)
        name = owner_lens.name_for(cfg, qq, "他") or "他"
        print(f"\n== {qq} {name} == 历史 {len(rows)} 条（{path.name}）")
        if not rows:
            continue
        bank = hub.owner_scope(qq).bank
        try:
            before_facts = len(bank.facts or [])
        except Exception:  # noqa: BLE001
            before_facts = 0
        step = max(10, int(args.chunk))
        for start in range(0, len(rows), step):
            part = rows[start:start + step]
            transcript = transcript_of(part, name)
            head = f"这是你们从 {part[0]['ts'][:16]} 到 {part[-1]['ts'][:16]} 的对话"
            if args.dry_run:
                print(f"  - [{start + 1}-{start + len(part)}] {len(transcript)} 字，会整理成 episode/facts/profile")
                continue
            system = f"你在把跟{name}的聊天整理进自己的长期记忆。\n{SCHEMA}"
            user = f"{head}，请整理进长期记忆：\n\n{transcript}\n\n已经记住的事（不要重复）：\n{digest_of(bank)}"
            try:
                raw = llm.chat(
                    [{"role": "system", "content": system}, {"role": "user", "content": user}],
                    purpose="reflect_backfill",
                    json_mode=True,
                    temperature=0.6,
                    max_tokens=1400,
                )
            except LLMError as exc:
                print(f"  ! [{start + 1}] 模型失败：{exc}")
                continue
            total_calls += 1
            data = parse_json(raw)
            if not data:
                print(f"  ! [{start + 1}] 不是可解析 JSON（{len(raw or '')} 字），跳过")
                continue
            got = apply_data(bank, data, cfg)
            print(f"  + [{start + 1}-{start + len(part)}] {got}")
        if not args.dry_run:
            try:
                after_facts = len(bank.facts or [])
                print(f"  合计：facts {before_facts} → {after_facts}，模型调用 {total_calls} 次")
            except Exception:  # noqa: BLE001
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
