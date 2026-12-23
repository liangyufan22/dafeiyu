# -*- coding: utf-8 -*-
"""群聊节奏守护：别让她一开口就刷屏。

他反馈："她现在恢复群消息好快啊一直在刷屏，之前的系统呢"——
闸门（冷却/每小时上限/同一人连说上限/读-打字延迟）代码一直在，
是我按"少点限制"把值清零了。这里把值和行为一起钉住。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain_group import BrainGroupMixin  # noqa: E402
from deepseek_qq.onebot import MessageEvent  # noqa: E402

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
    def __init__(self, data):
        self.data = data

    def get(self, key, default=None):
        cur = self.data
        for part in key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


class FakeStore:
    def __init__(self):
        self.state = {}

    def save_state(self):
        pass


class Stub:
    _group_rate_allowed = BrainGroupMixin._group_rate_allowed
    _note_group_rate = BrainGroupMixin._note_group_rate
    _group_rate_state = BrainGroupMixin._group_rate_state
    _group_pair_allowed = BrainGroupMixin._group_pair_allowed

    def __init__(self, mapping):
        self.cfg = FakeCfg(mapping)
        self.store = FakeStore()

    def _save_state(self):
        pass

    def _group_member_count(self, group_id):   # 当作大群，才走"同一人连说"闸
        return 99


def main() -> int:
    import _adaptive_fixture
    real = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))["bot"]
    live = _adaptive_fixture.cfg("config.json")

    print("== 配置：节奏参数必须是非零 ==")
    check("冷却 > 0（同一群两次开口有间隔）", float(live.get("bot.group_cooldown_minutes")) > 0,
          str(live.get("bot.group_cooldown_minutes")))
    check("同一人连说上限 > 0", int(live.get("bot.group_same_person_turns")) > 0,
          str(live.get("bot.group_same_person_turns")))
    rate = real.get("group_rate") or {}
    check("每小时有上限（不超过 500）", 0 < int(rate.get("max_per_hour") or 0) <= 500, str(rate))
    check("每天有上限（不超过 2000 且不少于每小时）",
          int(rate.get("max_per_hour") or 0) <= int(rate.get("max_per_day") or 0) <= 2000, str(rate))
    check("开口概率不高于 0.6（不是见谁都接）", float(live.get("bot.group_reply_chance")) <= 0.6,
          str(live.get("bot.group_reply_chance")))
    hz = real.get("group_humanize") or {}
    check("读消息有延迟（不是秒回）", float(live.get("bot.group_humanize.read_delay_seconds")) >= 0.5,
          str(live.get("bot.group_humanize.read_delay_seconds")))
    check("打字速度 ≤12 字/秒（别像机器人瞬间输出）",
          float(live.get("bot.group_humanize.chars_per_second")) <= 12,
          str(live.get("bot.group_humanize.chars_per_second")))
    check("气泡间隔 > 0", bool(hz.get("bubble_gap_seconds")), str(hz.get("bubble_gap_seconds")))

    print("== 每小时上限：第 9 条要拦住 ==")
    stub = Stub({"bot": {"group_rate": {"enabled": True, "max_per_hour": 8, "max_per_day": 40},
                         "group_same_person_turns": 3, "group_large_threshold": 20}})
    now = datetime(2026, 10, 28, 22, 0)
    allowed = []
    for i in range(10):
        ok = stub._group_rate_allowed(900100004, now)
        allowed.append(ok)
        if ok:
            stub._note_group_rate(900100004, now)
    check("前 8 条放行", all(allowed[:8]), str(allowed))
    check("第 9 条拦住", allowed[8] is False, str(allowed))

    print("== 同一个人连说：第 4 轮要拦住 ==")
    stub2 = Stub({"bot": {"group_rate": {"enabled": True, "max_per_hour": 99, "max_per_day": 99},
                          "group_same_person_turns": 3, "group_large_threshold": 20}})
    ev = MessageEvent(user_id=900100009, text="在吗", nickname="火队的被子",
                      group_id=900100004, self_id=100000000)

    def turn(uid):
        e = MessageEvent(user_id=uid, text="在吗", nickname="x", group_id=900100004, self_id=100000000)
        ok = stub2._group_pair_allowed(e)
        if ok:
            item = stub2.store.state.setdefault("group_pair", {}).setdefault(
                str(900100004), {"uid": uid, "count": 0, "last_at": ""})
            item["uid"] = uid
            item["count"] = int(item.get("count") or 0) + 1
            item["last_at"] = datetime.now().isoformat(timespec="seconds")
        return ok

    seq = [turn(900100009) for _ in range(5)]
    check("前 3 轮放行", all(seq[:3]), str(seq))
    check("第 4 轮对同一人拦住", seq[3] is False, str(seq))
    check("换个人又能说", turn(999) is True)

    print("== 代码接线：闸门要在回复路径里被调用 ==")
    import _srchelper
    handlers = _srchelper.combine(ROOT / "deepseek_qq" / "brain_handlers.py")
    reply = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
    check("handler 调用了频率闸", "_group_rate_allowed(" in handlers)
    check("handler 用了群冷却", "group_cooldown_minutes" in handlers)
    check("回复路径用了同一人连说闸", "_group_pair_allowed(" in handlers or "_group_pair_allowed(" in reply)
    check("群聊有读消息/打字延迟", "group_humanize" in reply)

    print("== 2026-11-20：模型判断不接，不能先记成插过话 ==")
    handlers_chat = _srchelper.combine(ROOT / "deepseek_qq" / "handlers" / "chat.py")
    allow_src = handlers_chat.split("def _group_turn_allow", 1)[-1].split(
        "def _group_turn_commit", 1
    )[0]
    check("正式聊也受群冷却，不能 25 秒连插 5 句",
          'and int(decision.get("step") or 0) < 2' not in allow_src)
    commit_src = handlers_chat.split("def _group_turn_commit", 1)[-1].split(
        "def _note_group_turn_why", 1
    )[0]
    handle_src = handlers_chat.split("def _handle_message_now", 1)[-1].split(
        "def ", 1
    )[0]
    check("允许插话时不再立刻 note_spoke", "group_turn.note_spoke" not in allow_src)
    check("真正发出后有 commit 记账", "group_turn.note_spoke" in commit_src)
    check("回复路径会调用发送后记账", "_group_turn_commit" in reply)
    check("被 @ 后的同一个人追问不再掷骰子", "engaged_reply = True" in handle_src)
    check("睡着时群聊不被一刀切拦掉", "and not event.is_group" in handle_src)
    check("追问轮仍带着“被找”标记进判断",
          "mentioned or reply_to_bot or engaged_reply" in handle_src)
    check("被 @ 追问不受小时/日上限",
          "not addressed\n                and not engaged_reply" in handle_src)
    check("入口不再用随机数替她拒 @", "_mention_worth(event)" not in handle_src)
    reply_group = _srchelper.combine(ROOT / "deepseek_qq" / "reply_group.py")
    check("被 @ 追问只放行不强制", "_group_engaged_followup" not in reply_group)
    check("别人 @ 不强制必答", "被点名或引用她" not in reply_group)

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
