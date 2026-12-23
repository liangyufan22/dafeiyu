# -*- coding: utf-8 -*-
"""「一直在重复一个东西」的回归测试（不连网、不碰真 data/）。

覆盖四件事：
1. 上游连续失败 → 熔断，不再让每条后台路径去撞（`llm.health()` / `breaker_open()`）；
2. 主动消息被外发闸挡住时**不留**假的 trace 记录（面板/回放里不再成对出现）；
3. LLM 挂掉时的兜底句轮换，不会连着说同一句；
4. 约定账本：逾期太久不再催、同一条最多催几次、兜底句不再是「喂，打算：…」、
   他说"已经给了"就把条目自动结掉。

跑：$env:PYTHONUTF8='1'; python -X utf8 tests/test_repeat_guard.py
"""

from __future__ import annotations

import random
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import brain_reply, brain_ticks, life_ledger, llm  # noqa: E402

PASS = 0
FAIL = 0


def check(ok: bool, label: str) -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ OK ] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label}")


class Cfg:
    def __init__(self, over: dict | None = None) -> None:
        self.nodes = {
            "bot.life_ledger": {"enabled": True, "context_items": 4, "context_days": 7,
                                "expire_days": 60, "max_late_days": 3, "max_reminders": 2},
        }
        for key, value in (over or {}).items():
            self.nodes[key] = value

    def get(self, key: str, default=None):
        return self.nodes.get(key, default)


class FakeBrain(brain_ticks.BrainTicksMixin, brain_reply.BrainReplyMixin):
    def __init__(self, root: Path, cfg=None) -> None:
        self.cfg = cfg or Cfg()
        self.ledger = life_ledger.Ledger(root, self.cfg)
        self.store = SimpleNamespace(state={}, history=lambda *a, **k: [], bank=None,
                                      append_history=lambda *a, **k: None)
        self.persona = {"name": "大肥鱼"}
        self.owner_qq = 10001
        self.owner_name = "阿明"
        self.sent: list[tuple] = []
        self.deferred: list[tuple] = []
        self.onebot = SimpleNamespace(send_private=lambda uid, text: True)
        self.outbound = None

    def _send_plain(self, user_id, text, proactive=False, kind=""):
        self.sent.append((user_id, text, kind))
        return True

    def _one_liner(self, guide, fallback, max_chars=60):
        return fallback

    def _save_state(self):
        pass


def make_brain(tmp: Path, cfg=None) -> FakeBrain:
    return FakeBrain(tmp, cfg)


def main() -> int:
    tmp0 = Path(tempfile.mkdtemp(prefix="repeatguard-"))

    print("== [1] 上游健康：连续失败会熔断，成功会复位 ==")
    llm.reset_health()
    check(llm.health()["breaker_open"] is False, "初始没熔断")
    for i in range(llm.BREAKER_AFTER):
        llm.note_fail(f"HTTP 502: upstream {i}")
    h = llm.health()
    check(h["fails"] == llm.BREAKER_AFTER, f"记了 {h['fails']} 次失败")
    check(h["breaker_open"] is True, "连续失败后熔断")
    check(h["breaker_seconds_left"] > 0, "剩余时间 > 0")
    check("502" in h["last_error"], "留着最后一次错误原文")
    llm.note_ok()
    check(llm.health()["fails"] == 0, "成功一次就复位")
    check(llm.health()["breaker_open"] is False, "复位后不熔断")

    print("== [2] 熔断中 chat 直接报错，不连网 ==")
    llm.reset_health()
    client = llm.DeepSeekLLM(
        api_key="sk-test", base_url="https://example.invalid/v1", model="deepseek-v4.1-flash"
    )
    for _ in range(llm.BREAKER_AFTER):
        llm.note_fail("HTTP 502: Upstream service temporarily unavailable")
    import time as _time

    started = _time.perf_counter()
    err = ""
    try:
        client.chat([{"role": "user", "content": "在吗"}])
    except llm.LLMError as exc:
        err = str(exc)
    cost = _time.perf_counter() - started
    check("熔断" in err, f"报的是熔断（{err[:40]}）")
    # 阈值放宽到 3 秒：全套 180 多个测试顺序跑时机器会被抢，1 秒会偶发误报。
    # 真正证明"没连网"的是下面的 skip_count（熔断计数器确实加了一次）。
    check(cost < 3.0, f"没去连网（{cost:.3f}s）")
    check(llm.health()["skip_count"] >= 1, "记了一次跳过")
    llm.reset_health()

    print("== [3] 主动消息被闸挡住：不发也不留假 trace ==")
    calls: list[str] = []
    # 2026-11-17：_send_plain 不再用 begin()（begin 会把当前线程正在进行的
    # 那一轮清算成 no_reply），改成直接建一条独立 Trace。这里跟着改桩。
    real_begin = brain_reply.turn_trace.begin
    real_trace = brain_reply.turn_trace.Trace
    fake_trace = lambda *a, **k: (calls.append("trace"),  # noqa: E731
                                  SimpleNamespace(set=lambda *x, **y: None,
                                                  finish=lambda *x, **y: calls.append("finish")))[1]
    brain_reply.turn_trace.begin = lambda *a, **k: (calls.append("begin"), fake_trace())[1]
    brain_reply.turn_trace.Trace = fake_trace
    try:
        brain = make_brain(tmp0 / "gate")
        brain.outbound = SimpleNamespace(
            check=lambda **k: (False, "他在睡"),
            defer=lambda text, kind="", meta=None, now=None: brain.deferred.append((text, kind)),
        )
        for name in ("_capability_safe", "_mandarin_safe", "_time_safe"):
            setattr(brain, name, lambda text, *a, **k: text)
        brain._owner_loyalty_safe = lambda text, event, *a, **k: text
        ok = brain_reply.BrainReplyMixin._send_plain(
            brain, brain.owner_qq, "睡了吗", proactive=True, kind="notice")
        check(ok is False, "被挡住返回 False")
        check(brain.deferred and brain.deferred[0][0] == "睡了吗", "话被攒进 outbox")
        check("begin" not in calls, f"没有写假 trace（calls={calls}）")

        calls.clear()
        brain.outbound = SimpleNamespace(check=lambda **k: (True, ""), defer=lambda *a, **k: None)
        sent_ok = brain_reply.BrainReplyMixin._send_plain(
            brain, brain.owner_qq, "我醒啦", proactive=True, kind="notice")
        check(sent_ok is True, "真发出去返回 True")
        check(calls == ["trace", "finish"], f"真发了才记一轮（calls={calls}）")
        check(brain.store.state.get("last_proactive_at"), "记了 last_proactive_at")
    finally:
        brain_reply.turn_trace.begin = real_begin
        brain_reply.turn_trace.Trace = real_trace

    print("== [4] 兜底句不再固定同一句 ==")
    brain = make_brain(tmp0 / "stall")
    random.seed(20261129)  # 6 选 1 的轮换是随机的；固定种子，测试才不会偶发红
    lines = [brain._stall_line() for _ in range(6)]
    check(len(set(lines)) >= 4, f"6 次里有 {len(set(lines))} 种说法")
    check(all(lines[i] != lines[i + 1] for i in range(len(lines) - 1)), "相邻两次不重复")
    check(len(brain.store.state.get("stall_lines") or []) <= 6, "只留最近几条")

    print("== [5] 账本：逾期太久不再天天催 ==")
    brain = make_brain(tmp0 / "late")
    brain.ledger.add("plan", "给他准备万圣夜的南瓜", due="2026-10-28")
    out = brain.ledger_tick(datetime(2026, 11, 4, 0, 5))
    check(out.get("reminded") == 0, "逾期 7 天：不再提醒")
    check(brain.sent == [], "一句都没发")

    print("== [6] 账本：同一条最多催 max_reminders 次 ==")
    brain = make_brain(tmp0 / "cap")
    brain.ledger.add("promise", "陪他把那个 MV 渲完", due="2026-11-04")
    day = datetime(2026, 11, 4, 9, 0)
    n1 = brain.ledger_tick(day).get("reminded")
    n2 = brain.ledger_tick(day + timedelta(days=1)).get("reminded")
    n3 = brain.ledger_tick(day + timedelta(days=2)).get("reminded")
    check((n1, n2, n3) == (1, 1, 0), f"催两次就停（{n1}/{n2}/{n3}）")
    check(len(brain.sent) == 2, f"实际只发了两条（{len(brain.sent)}）")

    print("== [7] 账本兜底句是人话 ==")
    brain = make_brain(tmp0 / "voice")
    brain.ledger.add("plan", "今天是万圣夜你有没有给爸爸准备小惊喜", due="2026-11-04")
    brain.ledger_tick(datetime(2026, 11, 4, 0, 5))
    raw = brain.sent[0][1] if brain.sent else ""
    line = raw[0] if isinstance(raw, tuple) and raw else str(raw)
    check("打算：" not in line, f"没有「打算：」这种系统腔（{line[:40]}）")
    check("记得吧？" not in line, "没有「你还记得吧？」")
    check("万圣夜" in line or "惊喜" in line, "说的是那件事本身")

    print("== [8] 他说「已经给了」→ 自动结账 ==")
    await_row = brain.store.state.get("ledger_await") or {}
    check(bool(await_row.get("id")), "提醒后记着等确认")
    before = [r for r in brain.ledger.items("open")]
    check(len(before) == 1, "此刻还是 open")
    # 这个用例是拿"假时钟"催的，而 `_ledger_ack` 用真时钟算 6 小时有效期——
    # 换个日子跑就会"过期"了。把等待时间戳拨回现在，测的才是结账逻辑本身。
    brain.store.state["ledger_await"]["at"] = datetime.now().isoformat(timespec="seconds")
    check(brain._ledger_ack("南瓜你不是已经给了吗") is True, "他说已经给了 → 结掉")
    after = brain.ledger.items("done")
    check(any(r.get("id") == await_row.get("id") for r in after), "条目标成 done")
    check("ledger_await" not in brain.store.state, "结完清掉等待标记")
    check(brain._ledger_ack("南瓜你不是已经给了吗") is False, "再说一遍不会重复结")

    print("== [9] 结账不误伤 ==")
    brain2 = make_brain(tmp0 / "ack2")
    brain2.ledger.add("promise", "周末陪他去看海", due="2026-11-04")
    check(brain2._ledger_ack("已经给了") is False, "没有等确认时不乱结")
    brain2.store.state["ledger_await"] = {
        "id": "lb-nope", "text": "x", "at": datetime.now().isoformat(timespec="seconds")}
    check(brain2._ledger_ack("今天天气不错") is False, "闲聊不算确认")
    brain2.store.state["ledger_await"] = {
        "id": "lb-nope", "text": "x",
        "at": (datetime.now() - timedelta(hours=7)).isoformat(timespec="seconds")}
    check(brain2._ledger_ack("已经给了") is False, "过了 6 小时作废")
    check("ledger_await" not in brain2.store.state, "作废后清掉")

    print("== [10] 坏配置不炸 ==")
    junk = make_brain(tmp0 / "junk", cfg=Cfg({
        "bot.life_ledger": {"enabled": True, "max_late_days": "很多", "max_reminders": None}}))
    junk.ledger.add("promise", "随便一件事", due="2026-11-04")
    try:
        junk.ledger_tick(datetime(2026, 11, 4, 9, 0))
        check(True, "配置写错也不抛异常")
    except Exception as exc:  # noqa: BLE001
        check(False, f"配置写错炸了：{type(exc).__name__}: {exc}")

    print()
    print(f"PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())