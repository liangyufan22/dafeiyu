# -*- coding: utf-8 -*-
"""自适应设置层：239 个 auto 键必须是“活”的，不许漏出固定值/字符串。

跑法：python -X utf8 tests/test_adaptive_layer.py
"""
from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT))

from _adaptive_fixture import cfg  # noqa: E402
from deepseek_qq import adaptive  # noqa: E402
from deepseek_qq.auto_settings import AUTO_KEYS  # noqa: E402

PASS = 0
FAIL = 0


def check(ok: bool, label: str, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {label}")
    else:
        FAIL += 1
        print(f"  FAIL  {label}{('  —— ' + detail) if detail else ''}")


def _raw_value(key: str) -> object:
    node: object = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return "__missing__"
        node = node[part]
    return node


print("[1] 配置里 239 个行为键都是字面量 auto")
check(len(AUTO_KEYS) == 239, f"AUTO_KEYS = {len(AUTO_KEYS)} 个")
bad = [k for k in AUTO_KEYS if _raw_value(k) != "auto"]
check(not bad, "config.json 的 auto 键没有漏成数字", str(bad[:5]))

print("\n[2] 全部 239 个键在真实状态下都能投影出数值，不许返回 'auto'/None")
c = cfg()
bad = []
for key in AUTO_KEYS:
    value = c.get(key)
    if value is None or isinstance(value, str):
        bad.append((key, value))
check(not bad, "239 个键全部投影成非字符串数值", str(bad[:6]))

print("\n[3] 状态变了，行为值必须跟着变")
key = "bot.proactive.min_gap_minutes"
before = float(c.get(key))
store = adaptive._store
store.state["human"]["energy"] = 0.10
store.state["human"]["social_battery"] = 0.05
store.state["human"]["stress"] = 0.90
adaptive._SIG_CACHE.clear()
after = float(c.get(key))
check(after != before, f"同一键随状态变化（{before:.2f} → {after:.2f}）")

print("\n[4] 主人明确偏好 override 优先于动态投影")
c.data["bot"]["adaptive"]["overrides"][key] = 42
check(c.get(key) == 42, "override 生效")
c.data["bot"]["adaptive"]["overrides"].pop(key, None)
check(c.get(key) != 42, "移除 override 后回到动态投影")

print("\n[5] 投影失败按 do_nothing，不拿旧数字兜底")
check(adaptive.failure_value(key) == 0, "单键失败 → 0")
check(adaptive.failure_value("bot.proactive") == {}, "整段失败 → 空 dict")
check(adaptive.failure_value("bot.port") is None, "非 auto 键 → None")

print("\n[6] 全量扫描：除主人 override 外，所有键都必须随状态变化")
s = adaptive._store
base = {
    "energy": 0.10, "social_battery": 0.05, "stress": 0.90, "relationship_depth": 0.05,
}
s.state["human"].update(base)
s.state["mood"] = {"valence": -0.8, "energy": 0.1}
s.state["drives"]["levels"] = {
    "affiliation": 0.05, "curiosity": 0.05, "expression": 0.05, "competence": 0.05, "rest": 0.95,
}
s.state["last_user_at"] = (datetime.datetime.now() - datetime.timedelta(hours=30)).isoformat(timespec="seconds")
s.state["soc"]["group_engaged"] = {}
s.state["prompt_stats"] = {"total": 1000}
s.state["unanswered_proactive"] = 5
adaptive._SIG_CACHE.clear()
low = {k: c.get(k) for k in AUTO_KEYS}
s.state["human"].update({
    "energy": 0.95, "social_battery": 0.90, "stress": 0.02, "relationship_depth": 0.95,
})
s.state["mood"] = {"valence": 0.8, "energy": 0.95}
s.state["drives"]["levels"] = {
    "affiliation": 0.95, "curiosity": 0.95, "expression": 0.90, "competence": 0.90, "rest": 0.1,
}
s.state["last_user_at"] = datetime.datetime.now().isoformat(timespec="seconds")
s.state["soc"]["group_engaged"] = {
    str(i): datetime.datetime.now().isoformat(timespec="seconds") for i in range(6)
}
s.state["prompt_stats"] = {"total": 60000}
s.state["unanswered_proactive"] = 0
adaptive._SIG_CACHE.clear()
high = {k: c.get(k) for k in AUTO_KEYS}
same = {k for k in AUTO_KEYS if low[k] == high[k]}
overrides = set((c.data.get("bot", {}).get("adaptive", {}).get("overrides", {}) or {}).keys())
unexpected = sorted(same - overrides)
check(not unexpected, f"{len(AUTO_KEYS)} 个键全量扫过，只有 {len(same)} 个 override 保持不变", str(unexpected[:6]))

print()
print(f"PASS {PASS} / FAIL {FAIL}")
sys.exit(1 if FAIL else 0)
