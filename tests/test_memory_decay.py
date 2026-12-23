# -*- coding: utf-8 -*-
"""记忆衰减严格守护：必须"按真实经过的时间"衰减，不能每个 tick 复利重算。

曾经的 bug：`fresh = strength * exp(-age/stability)` 用**当前** strength 当基数，
而这个整理每 5 分钟跑一次 → 复利衰减，实测把 facts/knowledge 的 1/4 压到地板 0.2
（等于忘了），比"该忘的速度"快十几倍。

本测试钉住三条：
1. 分 12 次各衰减 2 小时 == 一次性衰减 24 小时（无复利）；
2. 重启（新 Hub 实例）后退回同一条记忆，不会"每次重启砍一刀"；
3. 回忆次数越多，衰减越慢（艾宾浩斯：稳定度随回忆次数上升）。
"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.memory_hub import MemoryHub  # noqa: E402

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


hub = MemoryHub(Path(tempfile.mkdtemp()))
T0 = datetime(2026, 10, 29, 0, 0, 0)


def make(strength=1.0, recalls=0, ts=None):
    return {
        "id": "x1",
        "text": "测试记忆",
        "strength": strength,
        "recall_count": recalls,
        "ts": (ts or T0).isoformat(timespec="seconds"),
    }


print("== 一、无复利：12 次 × 2 小时 == 1 次 × 24 小时 ==")
a = make()
for i in range(12):
    hub._decay(a, T0 + timedelta(hours=2 * (i + 1)))

b = make()
hub._decay(b, T0 + timedelta(hours=24))

check("两条路径结果一致（不分次就不能更狠）", abs(a["strength"] - b["strength"]) < 0.02,
      f"分批={a['strength']} 一次={b['strength']}")
check("衰减确实发生了（不是完全不动）", b["strength"] < 1.0, str(b["strength"]))
check("24 小时只掉一点点（不是砍到地板）", b["strength"] > 0.85, str(b["strength"]))

print("== 二、重启不退化：记忆自带 decayed_at ==")
c = make()
hub._decay(c, T0 + timedelta(hours=6))
after_first = c["strength"]
check("第一次衰减后记了 decayed_at", bool(c.get("decayed_at")), str(c.get("decayed_at")))
# 模拟"新进程"：换一个全新的 Hub（没有任何内存状态），同一个 6 小时后再衰减
hub2 = MemoryHub(Path(tempfile.mkdtemp()))
hub2._decay(c, T0 + timedelta(hours=6))   # 同一时刻，第二次调用
check("同一时刻重复衰减不会继续掉", c["strength"] == after_first,
      f"{after_first} -> {c['strength']}")
hub2._decay(c, T0 + timedelta(hours=12))
check("再过 6 小时才继续掉", c["strength"] < after_first, f"{after_first} -> {c['strength']}")

print("== 三、回忆越多越难忘 ==")
fresh = make(recalls=0)
memorized = make(recalls=10)
hub._decay(fresh, T0 + timedelta(days=1))
hub._decay(memorized, T0 + timedelta(days=1))
check("回忆多的那条掉得更少", memorized["strength"] > fresh["strength"],
      f"0次={fresh['strength']} 10次={memorized['strength']}")

print("== 四、地板与边界 ==")
floor_item = make(strength=0.2)
check("已经在地板的不再衰减", hub._decay(floor_item, T0 + timedelta(days=30)) is False)
check("地板值不被压低", floor_item["strength"] == 0.2)
zero = make()
check("时间为 0 不失真", hub._decay(zero, T0) is False or zero["strength"] == 1.0)
long_stop = make()
hub._decay(long_stop, T0 + timedelta(days=100))
check("停机很久也只按 3 天算（不会一刀砍没）", long_stop["strength"] > 0.5,
      str(long_stop["strength"]))

print(f"\n记忆衰减测试全部通过 [OK] （{PASS} 项）" if FAIL == 0 else f"\n失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
