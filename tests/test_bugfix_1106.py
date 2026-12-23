# -*- coding: utf-8 -*-
"""2026-11-06 夜：A 区四个真 bug + B 区「记忆带出处」的守护测试。

A1 /静音 键名（写端 muted_until、读端以前是 mute_until）
A2 撤回错字后必须补发正版
A3 慢回复上限（hard_cap_seconds 要能配到 15，代码钳子不能比它小）
A4 改记忆后检索索引要失效（_save_kind/_save_journal 要 bump _text_rev）
B  记忆带出处：origin 落库、外部来源降权、提示词分块、老数据默认 owner
"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import memory_bank, memory_hub  # noqa: E402

PASS = 0
FAIL = 0
FAILED: list[str] = []


def ok(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        FAILED.append(f"{name} {detail}".strip())
        print(f"  [FAIL] {name} {detail}")


def read(rel):
    return _srchelper.combine(ROOT / rel)


class _Cfg(dict):
    """支持点号路径的配置桩（cfg.get("bot.humanize")）。"""

    def get(self, key, default=None):
        if "." not in key:
            return super().get(key, default)
        cur = self
        for part in key.split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return default
        return cur


def main():
    tmp = Path(tempfile.mkdtemp(prefix="bugfix1106-"))

    # ---------- A1 静音键 ----------
    out = read("deepseek_qq/outbound.py")
    ok("A1 读 muted_until", '"muted_until"' in out)
    ok("A1 兼容旧键", '"mute_until"' in out and "muted_until\") or" in out.replace("'", '"'))

    import deepseek_qq.outbound as ob

    class _Store:
        def __init__(self, state):
            self.state = state

    class _Brain:
        def __init__(self, state):
            self.store = _Store(state)
            self.cfg = _Cfg({"bot": {"proactive": {"quiet_hours": ["01:00", "08:00"]}}})

    class _FakeOut(ob.Outbound):
        def __init__(self, state):  # noqa: D401
            super().__init__(_Brain(state))

    now = datetime(2026, 11, 6, 23, 0)
    state = {"muted_until": (now + timedelta(hours=2)).isoformat(timespec="seconds")}
    ok("A1 静音中会被拦", _FakeOut(state).check(now, "proactive")[0] is False)

    state2 = {"muted_until": (now - timedelta(hours=2)).isoformat(timespec="seconds")}
    ok("A1 静音过期就放行", _FakeOut(state2).check(now, "proactive")[0] is True)

    # 老式键名也要认（手改过 state 的老数据）
    state3 = {"mute_until": (now + timedelta(hours=2)).isoformat(timespec="seconds")}
    ok("A1 老键名也拦得住", _FakeOut(state3).check(now, "proactive")[0] is False)

    # ---------- A2 撤回后补发 ----------
    reply = read("deepseek_qq/brain_reply.py")
    ok("A2 撤回后发了正版", re.search(r"delete_msg\([^)]*\)[\s\S]{0,900}?send_private\(event\.user_id, chunk\)", reply) is not None)
    ok("A2 typo 条件收紧", "6 < len(text) <= 20" in reply and "len(chunks) == 1" in reply)
    ok("A2 typo 排除数字链接", 'not re.search(r"\\d|https?://|/|？|\\?", text)' in reply)

    # ---------- A3 慢回复上限 ----------
    care = read("deepseek_qq/brain_care.py")
    ok("A3 代码钳子放到 20", "min(20.0" in care)
    cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
    slow_lo, slow_hi = cfg["bot"]["humanize"]["slow_reply_seconds"]
    cap = float(cfg["bot"]["humanize"]["hard_cap_seconds"])
    ok("A3 上限不小于慢回复上界", cap >= float(slow_hi), f"cap={cap} hi={slow_hi}")
    ex = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    ok("A3 示例文件也有 hard_cap_seconds", "hard_cap_seconds" in ex["bot"]["humanize"])
    ok("A3 示例与线上一致", float(ex["bot"]["humanize"]["hard_cap_seconds"]) == cap)

    # ---------- A4 索引失效 ----------
    b2 = memory_bank.MemoryBank(tmp / "idx")
    b2.add_fact("第一次记的事：今天吃了白米饭", importance=0.9, category="饭")
    hits1 = b2.recall_hits("白米饭", now=datetime.now(), limit=5)
    ok("A4 改之前搜得到", len(hits1) >= 1)
    target = b2.facts[0]["id"]
    b2.update_item("facts", target, {"text": "改过的事：今天吃了红烧鱼"})
    hits2 = b2.recall_hits("红烧鱼", now=datetime.now(), limit=5)
    ok("A4 改完能搜到新词", any("红烧鱼" in str(h.get("item", h)) for h in hits2), f"hits={len(hits2)}")
    hits3 = b2.recall_hits("白米饭", now=datetime.now(), limit=5)
    ok("A4 旧词不再命中", not any("白米饭" in str(h.get("item", h)) for h in hits3))
    src = read("deepseek_qq/memory_bank.py")
    ok("A4 _save_kind 会 bump", re.search(r"def _save_kind[\s\S]{0,400}_text_rev", src) is not None)
    ok("A4 _save_journal 会 bump", re.search(r"def _save_journal[\s\S]{0,400}_text_rev", src) is not None)
    ok("A4 索引 key 含 journal", "len(self.journal)" in src)

    # ---------- B 记忆带出处 ----------
    ok("B 有外部来源表", "EXTERNAL_ORIGINS" in src and "bili" in src)
    ok("B 有出处前缀", "def origin_tag" in src and "B 站" in src and "（{" in src)

    b3 = memory_bank.MemoryBank(tmp / "origin")
    b3.add_fact("B 站刷到的：老蒋讲楚门的世界", importance=0.8, origin="bili")
    f_id = b3.facts[-1]["id"]
    b3.add_fact("阿明说他明天要考试", importance=0.8)
    o_id = b3.facts[-1]["id"]
    by_id = {f["id"]: f for f in b3.facts}
    ok("B 外部事实带 origin", by_id[f_id].get("origin") == "bili")
    ok("B 默认 origin=owner", by_id[o_id].get("origin") == "owner")

    hit_bili = {"item": by_id[f_id], "score": 1.0}
    hit_owner = {"item": by_id[o_id], "score": 1.0}
    ok("B origin_of 认得出", memory_bank.origin_of(hit_bili) == "bili")
    ok("B 外部带前缀", memory_bank.origin_tag(hit_bili) == "（B 站）")
    ok("B 本人不带前缀", memory_bank.origin_tag(hit_owner) == "")

    ctx = b3.context_for_prompt("考试 楚门", datetime.now())
    ok("B 提示词有外部分块", "【我从外面听来的" in ctx)
    ok("B 外部分块带来源", "（B 站）" in ctx)
    own_part = ctx.split("【我从外面听来的")[0]
    ok("B 本人的话留在相关事实", "明天要考试" in own_part)
    ok("B B站听到的不进相关事实", "楚门" not in own_part)
    ok("B 老数据算本人", memory_bank.origin_of({"item": {"text": "老条目"}}) == "owner")

    # 降权：同分外部 ×0.85
    b4 = memory_bank.MemoryBank(tmp / "penalty")
    exp = memory_bank.EXTERNAL_PENALTY
    ok("B 降权系数 0.85", abs(float(exp) - 0.85) < 1e-9, f"got={exp}")

    hub = memory_hub.MemoryHub(tmp / "hub", owner_qq=100010001)
    scope = hub.owner_scope()
    hub.remember(scope, "fact", "B 站学来的：猫其实不爱喝水", importance=0.7, origin="bili")
    rows = hub.owner_scope().bank.facts
    ok("B hub.remember 透传 origin", any(r.get("origin") == "bili" for r in rows))

    ticks = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
    ok("B B站学习写 origin=bili", 'origin="bili"' in ticks)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    if FAILED:
        print("失败项：")
        for name in FAILED:
            print("  -", name)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())