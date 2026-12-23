# -*- coding: utf-8 -*-
"""外发闸的三条硬规则（2026-11-16）：凌晨不发主动、主动不带链接、醒来不补旧话。

跑法：
    python tests/test_outbound_guard.py

为什么要有：
实测 13,785 条聊天记录里，她的主动消息有 26.1% 带 B 站链接、0–6 点发了 36 条主动、
主动均长 50.9 字（比被动还长）。三条都是「出口没管住」，所以用测试钉死。
"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import adaptive  # noqa: E402
from deepseek_qq.outbound import (  # noqa: E402
    Outbound,
    _cut_short,
    _quiet_reason,
)
from _adaptive_fixture import cfg as _adaptive_cfg  # noqa: E402

# 外发闸的长度/补发时限现在由 adaptive 现算；绑定固定假状态再测。
_adaptive_cfg()
PROACTIVE_MAX_CHARS = adaptive.proactive_max_chars()
STALE_MINUTES = adaptive.stale_minutes()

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


class FakeCfg:
    def __init__(self, data: dict):
        self.data = data

    def get(self, path: str, default=None):
        cur = self.data
        for part in str(path).split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return default
        return cur


class FakeStore:
    def __init__(self, state: dict | None = None):
        self.state = state if state is not None else {}


class FakeOneBot:
    def __init__(self):
        self.sent = []

    def send_private(self, uid, text):
        self.sent.append((uid, text))


class FakeBrain:
    def __init__(self, cfg: FakeCfg, state: dict | None = None):
        self.cfg = cfg
        self.store = FakeStore(state)
        self.owner_qq = 10001
        self.onebot = FakeOneBot()
        self.sent = []

    def _send_plain(self, uid, text, proactive=False, kind=""):
        self.sent.append((uid, text, proactive, kind))
        return True

    def _send_owner_plain(self, text, kind="notice"):
        """真实 brain 有这个入口；send() 靠它决定走 _send_plain 还是 onebot。"""
        self.sent.append((self.owner_qq, text, True, kind))
        return True


def make_brain(quiet=("23:30", "08:00"), state=None) -> FakeBrain:
    cfg = FakeCfg({"bot": {"proactive": {"quiet_hours": list(quiet),
                                         "quiet_allow_if_owner_active_minutes": 20}}})
    return FakeBrain(cfg, state)


def main() -> int:
    night = datetime(2026, 11, 16, 2, 0)      # 凌晨两点
    noon = datetime(2026, 11, 16, 14, 0)      # 下午两点

    print("== 凌晨：主动一律不发（他熬夜说话也不放行） ==")
    brain = make_brain()
    ok, why = Outbound(brain).check(night, kind="proactive")
    check("凌晨两点主动被挡", not ok and "安静" in why, f"{ok} {why}")

    # 关键回归：他 1 分钟前刚说过话（熬夜），主动仍然不能发
    brain2 = make_brain(state={"last_user_at": (night - timedelta(minutes=1)).isoformat()})
    ok2, why2 = Outbound(brain2).check(night, kind="proactive")
    check("他熬夜刚说过话，主动仍被挡", not ok2, f"{ok2} {why2}")

    # 但被动（proactive=False）要放行 —— 不能"他半夜找我我不理"
    passive_reason = _quiet_reason(brain2, night, proactive=False)
    check("被动：他刚说话就放行", passive_reason == "", passive_reason)
    passive_old = _quiet_reason(brain, night, proactive=False)
    check("被动：他没说话仍算安静", passive_old == "安静时段", passive_old)

    print("== 白天：正常放行 ==")
    ok3, why3 = Outbound(make_brain()).check(noon, kind="proactive")
    check("下午两点可以发", ok3, f"{ok3} {why3}")

    print("== 主动消息带链接：拒发（不是截断） ==")
    b = make_brain()
    out = Outbound(b)
    sent = out.send("看这个 https://www.bilibili.com/video/BV1xx411c7mD 挺好玩的", kind="bili_share", now=noon)
    check("带链接不发出去", sent is False, str(sent))
    check("也没进队列（直接丢弃）", not out.pending(), str(out.queue()))
    check("brain 一条都没收到", not b.sent, str(b.sent))

    print("== 主动消息超长：截断到硬顶 ==")
    b2 = make_brain()
    long_text = "我看了个片子讲一个师傅拿胶水把裂开的唱片一点点粘回去的，手法特别像缝针，我看了半天都没缓过来"
    out2 = Outbound(b2)
    ok4 = out2.send(long_text, kind="bili_share", now=noon)
    got = b2.sent[0][1] if b2.sent else ""
    check("超长主动发出去了", ok4 is True, str(ok4))
    check(f"截断到 <= {PROACTIVE_MAX_CHARS} 字", len(got) <= PROACTIVE_MAX_CHARS, str(len(got)))
    check("截断后是原文前缀（没乱改内容）", bool(got) and long_text.startswith(got), got[:20])

    print("== 非分享型通知不受限（里程碑/提醒可以正常说） ==")
    b3 = make_brain()
    out3 = Outbound(b3)
    ok5 = out3.send("我们认识第 100 天了，这一路挺不容易的，谢谢你一直没走", kind="growth", now=noon)
    check("growth 通知允许长一些", ok5 is True and b3.sent, str(b3.sent)[:80])

    print("== 醒来补发：超过 90 分钟的旧话丢掉 ==")
    state = {"outbox": [
        {"at": (noon - timedelta(hours=2)).isoformat(), "kind": "proactive", "text": "半夜想说的旧话"},
        {"at": (noon - timedelta(minutes=10)).isoformat(), "kind": "proactive", "text": "刚才想说的新话"},
    ]}
    b4 = make_brain(state=state)
    out4 = Outbound(b4)
    flushed = out4.flush(now=noon)
    joined = " | ".join(t for _, t, _, _ in b4.sent)
    check("补发执行了", flushed is True, str(flushed))
    check("旧话被丢掉", "旧话" not in joined, joined)
    check("新话还在", "新话" in joined, joined)
    check("队列清空", not out4.pending(), str(out4.queue()))

    print("== 全部是旧话时：一条都不补 ==")
    state2 = {"outbox": [
        {"at": (noon - timedelta(hours=5)).isoformat(), "kind": "proactive", "text": "很久以前的"},
    ]}
    b5 = make_brain(state=state2)
    out5 = Outbound(b5)
    check("不补旧话", out5.flush(now=noon) is False and not b5.sent, str(b5.sent))

    print("== _cut_short 边界 ==")
    check("短句原样返回", _cut_short("在呢", 35) == "在呢")
    check("优先在句号收住", _cut_short("今天好累啊。明天再弄吧", 9) == "今天好累啊。")
    check("没有断点就硬切", len(_cut_short("一二三四五六七八九十" * 5, 10)) == 10)

    print(f"\nSTALE_MINUTES={STALE_MINUTES} PROACTIVE_MAX_CHARS={PROACTIVE_MAX_CHARS}")
    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"外发闸硬规则测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
