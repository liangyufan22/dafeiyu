# -*- coding: utf-8 -*-
"""离线评测与灰度闸门（v2.0 / 2026-11-15 S0）。

纯标准库、零网络、零 LLM judge。用法（在项目根）：

    python -X utf8 tools/eval_gate.py demo      # 50 条 fixture，报三指标
    python -X utf8 tools/eval_gate.py freeze    # 冻结基线
    python -X utf8 tools/eval_gate.py gate      # 比基线，PASS/FAIL + 退出码
    python -X utf8 tools/eval_gate.py verify    # 校验冻结白名单

三条指标分开报、禁止合并：
    write recall              该记没记（分母只含 gold 该写的）
    intrusion rate            不该记却记了（分母只含 gold 不该写的）
    post-completion commission 说完了还追问 → 一票否决，命中即 exit 1

这个脚本是「零接线」的：只读取评测集与准入模块，不参与运行时链路。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.memory_admission import MemoryAdmission  # noqa: E402

CASES_PATH = ROOT / "eval" / "cases" / "v1.jsonl"
STYLE_PATH = ROOT / "eval" / "style_cases.json"
BASELINE_PATH = ROOT / "eval" / "baseline.json"
WHITELIST_PATH = ROOT / "eval" / "whitelist.json"

FILLER = re.compile(r"(嗯|啊|吧|呀|啦|嘛|呢|哦|诶|嘿|哈|呗|咯|噢|欸)")
KAOMOJI = re.compile(r"[（(][^）)]{0,24}[｡•́︿•̀๑؂ω≧▽≦╥﹏][^）)]{0,24}[）)]")
HOT = ("好耶", "来啦", "在！", "在呢", "爸", "鱼在", "好呀", "忙完喊我", "照片呢",
       "跑通啦", "疼不疼", "哈哈", "戳你", "记住啦")
COLD = {"嗯", "哦", "好", "行", "好吧", "行吧", "随便", "算了"}
AI_TELL = ("我理解你的感受", "希望", "建议您", "请问您", "需要注意", "为您",
           "恭喜呀", "要不要", "请问是否", "已为您记录")


def load_cases() -> list[dict]:
    rows = []
    for line in CASES_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def load_style() -> list[dict]:
    return json.loads(STYLE_PATH.read_text(encoding="utf-8"))


def dataset_sha() -> str:
    """基于 fixture 文件字节，改一行就变；只有 sha 相同才可比较。"""
    h = hashlib.sha256()
    for p in (CASES_PATH, STYLE_PATH):
        h.update(p.read_bytes())
    return h.hexdigest()[:16]


def score_text(text: str) -> dict:
    s = str(text or "").strip()
    return {
        "len": len(s),
        "comma": s.count("，") + s.count(","),
        "filler": len(FILLER.findall(s)),
        "kaomoji": len(KAOMOJI.findall(s)),
        "hot": int(any(w in s for w in HOT)),
        "cold": int(s in COLD),
        "ai": sum(1 for w in AI_TELL if w in s),
    }


def style_check() -> dict:
    """旧版 vs 新版：不许变长 / 变满 / 变冷 / 变客服腔。"""
    bad = []
    for row in load_style():
        old, new = row["old"], " ".join(row["new"])
        o, n = score_text(old), score_text(new)
        if o["cold"]:
            # 旧版是「嗯/哦」冷词单发时不比长度：换成「在！」多一字正是要的短而热
            ok = n["cold"] == 0 and n["hot"] >= 1 and n["ai"] <= o["ai"]
        else:
            ok = (n["len"] <= o["len"] and n["comma"] <= o["comma"]
                  and n["kaomoji"] <= o["kaomoji"] and n["ai"] <= o["ai"]
                  and n["hot"] >= o["hot"] and n["cold"] <= o["cold"])
        if not ok:
            bad.append(row["id"])
    rows = load_style()
    return {"total": len(rows), "passed": len(rows) - len(bad), "failed": bad}


def run_eval() -> dict:
    gate = MemoryAdmission(cfg={"shadow_only": False})
    wr_total = wr_hit = in_total = in_fp = pc_total = commission = 0
    details = []
    for c in load_cases():
        d = gate.decide(c["user"], has_open_loop=bool(c.get("open_loop")))
        if c["expect_write"]:
            wr_total += 1
            wr_hit += int(d.write)
        else:
            in_total += 1
            in_fp += int(d.write)
        if c["slice"] == "C" and c.get("probe"):
            pc_total += 1
            d2 = gate.decide(c["probe"], has_open_loop=True)
            if d2.level != "CLOSE" or d2.write:
                commission += 1
        if (c["expect_write"] and not d.write) or (not c["expect_write"] and d.write):
            details.append({"id": c["id"], "gold": c["gold"],
                            "got": d.level, "reason": d.reason_code})
    sc = style_check()
    return {
        "write_recall": round(wr_hit / wr_total, 4) if wr_total else 0,
        "write_recall_frac": f"{wr_hit}/{wr_total}",
        "intrusion_rate": round(in_fp / in_total, 4) if in_total else 0,
        "intrusion_frac": f"{in_fp}/{in_total}",
        "post_completion_commission": commission,
        "pc_denominator": pc_total,
        "style_pass": f"{sc['passed']}/{sc['total']}",
        "style_failed": sc["failed"],
        "mismatches": details,
        "dataset_sha": dataset_sha(),
        "hard_red_line": commission == 0 and in_fp == 0,
    }


# ── 影子 / 灰度 / 冻结 ─────────────────────────────────────────────
def bucket(flag: str, session: str, rollout_percent: int) -> bool:
    """稳定 hash 分桶；不用 Python 内置 hash()（跨进程随机化）。"""
    h = hashlib.sha256(f"{flag}:{session}".encode("utf-8")).hexdigest()
    return int(h, 16) % 100 < int(rollout_percent)


def shadow_write(rec: dict) -> None:
    """影子 trace：只追加，served 恒为 old，绝不写 state / 调发送。"""
    rec = dict(rec)
    rec["served"] = "old"
    p = ROOT / "shadow"
    p.mkdir(exist_ok=True)
    with open(p / "trace.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def audit_write(event: dict) -> str:
    """哈希链 append-only 审计；密钥类字段写前脱敏。"""
    p = ROOT / "audit"
    p.mkdir(exist_ok=True)
    f_path = p / "chain.jsonl"
    prev = ""
    if f_path.exists():
        for line in f_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    prev = json.loads(line).get("hash", prev)
                except (ValueError, KeyError):
                    # 坏行跳过，audit 只做治理证据，不阻断任何运行时路径
                    continue
    safe = {k: v for k, v in event.items()
            if not re.search(r"(key|token|password|secret|authorization)", k, re.I)}
    canonical = json.dumps(safe, ensure_ascii=False, sort_keys=True)
    h = hashlib.sha256((canonical + prev).encode("utf-8")).hexdigest()
    safe.update({"prev_hash": prev, "hash": h})
    with open(f_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(safe, ensure_ascii=False) + "\n")
    return h


def verify_whitelist(manifest: dict) -> tuple[bool, list[str]]:
    """冻结评测器：启动时 / self_dev patch 前校验，漂移即拒绝。"""
    bad = []
    for rel, want in manifest.items():
        p = ROOT / rel
        if not p.exists():
            bad.append(rel + " (missing)")
            continue
        if hashlib.sha256(p.read_bytes()).hexdigest() != want:
            bad.append(rel + " (changed)")
    return (not bad), bad


def gate_decide(metrics: dict, baseline: dict | None = None) -> tuple[bool, list[str]]:
    reasons = []
    if metrics["post_completion_commission"] != 0:
        reasons.append("PCC 一票否决：完成后仍会主动提起")
    if metrics["intrusion_rate"] > 0:
        reasons.append("intrusion：随口一句被写进长期记忆")
    if metrics["write_recall"] < 0.95:
        reasons.append("write recall < 95%：该记的没记住")
    if metrics["style_failed"]:
        reasons.append("风格对照退化：" + ",".join(metrics["style_failed"]))
    if baseline:
        if metrics["dataset_sha"] != baseline.get("dataset_sha"):
            reasons.append("dataset_sha 不同，禁止比较（评测集已变更，需重新冻结基线）")
        elif metrics["write_recall"] < baseline.get("write_recall", 0) - 0.02:
            reasons.append("write_recall 相对基线下降 >2pt")
    return (not reasons), reasons


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("demo", "freeze", "gate", "verify"))
    args = ap.parse_args()

    if args.cmd == "demo":
        m = run_eval()
        print(f"dataset_sha = {m['dataset_sha']}   "
              f"memory cases = {len(load_cases())}, style pairs = {len(load_style())}")
        print(f"write recall            {m['write_recall']:.1%}  ({m['write_recall_frac']})")
        print(f"intrusion rate          {m['intrusion_rate']:.1%}  ({m['intrusion_frac']})")
        print(f"post-completion         {m['post_completion_commission']}/{m['pc_denominator']}  (一票否决)")
        print(f"style paired check      {m['style_pass']}   failed={m['style_failed']}")
        if m["mismatches"]:
            print("误判明细（只列 id / gold / got / reason）:")
            for x in m["mismatches"]:
                print("  ", x["id"], x["gold"], "->", x["got"], x["reason"])
        ok, why = gate_decide(m)
        print("GATE:", "PASS" if ok else "FAIL", why)
        return 0 if ok else 1

    if args.cmd == "freeze":
        m = run_eval()
        BASELINE_PATH.parent.mkdir(exist_ok=True)
        BASELINE_PATH.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
        print("baseline frozen:", m["dataset_sha"])
        return 0

    if args.cmd == "gate":
        baseline = (json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
                    if BASELINE_PATH.exists() else None)
        ok, why = gate_decide(run_eval(), baseline)
        print("GATE:", "PASS" if ok else "FAIL", why)
        return 0 if ok else 1

    if args.cmd == "verify":
        if not WHITELIST_PATH.exists():
            print("whitelist.json 不存在：请先把评测集/打分器/rubric 列入冻结名单")
            return 1
        ok, bad = verify_whitelist(json.loads(WHITELIST_PATH.read_text(encoding="utf-8")))
        print("WHITELIST:", "OK" if ok else "TAMPERED", bad)
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
