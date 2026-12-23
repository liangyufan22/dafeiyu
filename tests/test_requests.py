# -*- coding: utf-8 -*-
"""好友申请 / 请她进群 / 别人申请入群——三类请求必须分清楚。

2026-10-31 的现场：她是一个群的管理员，有人申请加入那个群，QQ 把它当
`request_type=group`（sub_type=add）报上来，她当成"有人请我进群"，
而 `group_invite_auto_accept` 是开着的 ⇒ 她直接把卖广告的放进了群，
还跟阿明说"有个群邀请我进去了"。这个文件钉住：

1. 申请入群（sub_type=add）**永不自动同意**，必须等阿明 `/同意 序号`；
2. 请她进群（sub_type=invite）才轮到 `group_invite_auto_accept`；
3. 验证语带广告味的一律要人点头，就算开了 `group_join_auto_accept` 也不放；
4. 给阿明的通知/清单要把三类分开写清楚（谁加我 / 谁申请进群 / 请我进哪个群）；
5. 待处理有多条时必须点名序号，不许默认动最后一条（以前就是这样误放的）；
6. 放行 / 拒绝时 sub_type 要传对（入群申请是 "add"）。

跑：$env:PYTHONUTF8='1'; python -X utf8 tests/test_requests.py
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import brain_commands, brain_handlers  # noqa: E402
from deepseek_qq.brain_handlers import _spam_hint  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, ok: bool, detail: object = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ OK ] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {detail}")


class Cfg:
    def __init__(self, over: dict | None = None) -> None:
        self.nodes = {
            "bot.request_notice_cooldown_minutes": 0,
            "bot.group_invite_auto_accept": True,
            "bot.friend_auto_accept": False,
        }
        self.nodes.update(over or {})

    def get(self, key: str, default=None):
        return self.nodes.get(key, default)


class FakeOneBot:
    def __init__(self) -> None:
        self.friend_calls: list[tuple] = []
        self.group_calls: list[tuple] = []
        self.private: list[tuple] = []

    def set_friend_add_request(self, flag, approve=True):
        self.friend_calls.append((flag, approve))
        return {}

    def set_group_add_request(self, flag, approve=True, sub_type="invite"):
        self.group_calls.append((flag, approve, sub_type))
        return {}

    def send_private(self, user, text):
        self.private.append((user, text))
        return {}


class FakeBrain(brain_handlers.BrainHandlersMixin, brain_commands.BrainCommandsMixin):
    def __init__(self, cfg: Cfg | None = None) -> None:
        self.cfg = cfg or Cfg()
        self.store = SimpleNamespace(
            state={},
            append_history=lambda *a, **k: None,
            bank=SimpleNamespace(stats=lambda: {}),
        )
        self.onebot = FakeOneBot()
        self.persona = {"name": "大肥鱼"}
        self.owner_qq = 10001
        self.owner_name = "阿明"
        self.saved = 0
        self.greeted: list[int] = []

    # 主脑里的真实现是写盘 + 记历史，这里只要不炸
    def _save_state(self) -> None:
        self.saved += 1

    def _schedule_group_greet(self, group_id: int) -> None:
        self.greeted.append(int(group_id))


def req(**over) -> dict:
    base = {
        "request_type": "group",
        "sub_type": "add",
        "flag": "flag-1",
        "user_id": 900100003,
        "group_id": 900100001,
        "comment": "",
    }
    base.update(over)
    return base


def main() -> None:
    print("[1] 申请入群（sub_type=add）绝不自动同意，哪怕群邀请自动同意开着")
    brain = FakeBrain()
    brain._handle_request(req(comment="想进群看看"))
    auto_n = len(list(brain.store.state.get("request_auto") or []))
    check("没有自动调 set_group_add_request", brain.onebot.group_calls == [], brain.onebot.group_calls)
    check("没有记进自动放行名单", auto_n == 0, auto_n)
    pending = list(brain.store.state.get("pending_requests") or [])
    check("进了待处理", len(pending) == 1, pending)
    check("kind 记成 join", pending and pending[0].get("kind") == "join", pending[:1])
    sent = brain.onebot.private[-1][1]
    check("通知里写的是『申请加入群』", "申请加入群" in sent, sent)
    check("通知里没有『请我进群』", "请我进群" not in sent, sent)
    check("通知里带了群号", "900100001" in sent, sent)
    check("通知里带了申请人 QQ", "900100003" in sent, sent)
    check("通知里要求带序号", "序号" in sent, sent)

    print("\n[2] 请她进群（sub_type=invite）才走自动同意")
    brain2 = FakeBrain()
    brain2._handle_request(req(sub_type="invite", flag="flag-inv", user_id=2222))
    check("自动同意调的是 invite", brain2.onebot.group_calls == [("flag-inv", True, "invite")], brain2.onebot.group_calls)
    check("进门打招呼了", brain2.greeted == [900100001], brain2.greeted)
    check("没往待处理里塞", not (brain2.store.state.get("pending_requests") or []) or
          all(i.get("kind") != "join" for i in brain2.store.state.get("pending_requests") or []))
    sent2 = brain2.onebot.private[-1][1]
    check("通知说的是『请我进群』", "请我进群" in sent2, sent2)

    print("\n[3] 广告味的验证语：一律要人点头，就算开了 group_join_auto_accept")
    brain3 = FakeBrain(Cfg({"bot.group_join_auto_accept": True}))
    brain3._handle_request(req(flag="flag-ad", user_id=900100011, comment="做推广加微信 x123 日结"))
    check("一个都没自动放", brain3.onebot.group_calls == [], brain3.onebot.group_calls)
    sent3 = brain3.onebot.private[-1][1]
    check("通知里点了『像卖广告』", "卖广告" in sent3, sent3)
    pending3 = list(brain3.store.state.get("pending_requests") or [])
    check("还是进了待处理", len(pending3) == 1 and pending3[0].get("user_id") == 900100011, pending3)

    print("\n[4] 开了 group_join_auto_accept、验证语干净：才允许自动放（但仍记账）")
    brain4 = FakeBrain(Cfg({"bot.group_join_auto_accept": True}))
    brain4._handle_request(req(flag="flag-ok", user_id=5555, comment="我是群友的朋友"))
    check("自动同意调的是 add", brain4.onebot.group_calls == [("flag-ok", True, "add")], brain4.onebot.group_calls)
    auto4 = list(brain4.store.state.get("request_auto") or [])
    check("记下了放进来的是谁", auto4 and auto4[-1].get("user_id") == 5555, auto4)
    sent4 = brain4.onebot.private[-1][1]
    check("通知里说清放了谁", "5555" in sent4 and "放进了群" in sent4, sent4)

    print("\n[5] 认不出的 sub_type 一律当申请入群（宁可不自动）")
    brain5 = FakeBrain()
    brain5._handle_request(req(sub_type="", flag="flag-x", user_id=7777))
    check("没自动放", brain5.onebot.group_calls == [], brain5.onebot.group_calls)
    check("待处理里 kind=join",
          (brain5.store.state.get("pending_requests") or [{}])[0].get("kind") == "join",
          brain5.store.state.get("pending_requests"))

    print("\n[6] 好友申请照旧：auto 关着就等点头，auto 开着才自动同意")
    brain6 = FakeBrain(Cfg({"bot.friend_auto_accept": False}))
    brain6._handle_request({"request_type": "friend", "flag": "f-1", "user_id": 8888, "comment": "你好"})
    check("没自动加好友", brain6.onebot.friend_calls == [], brain6.onebot.friend_calls)
    check("待处理里是 friend",
          (brain6.store.state.get("pending_requests") or [{}])[0].get("kind") in (None, "friend"))
    check("通知说的是『加我』", "加我" in brain6.onebot.private[-1][1], brain6.onebot.private[-1][1])
    brain6b = FakeBrain(Cfg({"bot.friend_auto_accept": True}))
    brain6b._handle_request({"request_type": "friend", "flag": "f-2", "user_id": 9999, "comment": ""})
    check("自动加了", brain6b.onebot.friend_calls == [("f-2", True)], brain6b.onebot.friend_calls)

    print("\n[7] 多条待处理时必须点名序号，不许默认动最后一条")
    brain7 = FakeBrain()
    brain7._handle_request(req(flag="a1", user_id=1001, comment="申请进群"))
    brain7._handle_request(req(flag="a2", user_id=1002, comment="申请进群"))
    check("两条都在", len(brain7.store.state["pending_requests"]) == 2)
    out = brain7._handle_pending(True, "")
    check("没序号时不放行", brain7.onebot.group_calls == [], brain7.onebot.group_calls)
    check("提示要序号", "序号" in out, out)
    check("两条还在待处理", len(brain7.store.state["pending_requests"]) == 2)
    out2 = brain7._handle_pending(True, "1")
    check("带序号才动", brain7.onebot.group_calls == [("a1", True, "add")], brain7.onebot.group_calls)
    check("回执说清是谁", "1001" in out2 and "加入群" in out2, out2)
    check("另一条还在", [i.get("user_id") for i in brain7.store.state["pending_requests"]] == [1002])

    print("\n[8] 只有一条时不用序号也能动（别让阿明多打字）")
    brain8 = FakeBrain()
    brain8._handle_request(req(flag="only", user_id=2002, comment=""))
    out8 = brain8._handle_pending(False, "")
    check("直接拒了", brain8.onebot.group_calls == [("only", False, "add")], brain8.onebot.group_calls)
    check("回执说拒绝了", out8.startswith("拒绝了"), out8)

    print("\n[9] 请我进群那条：同意时 sub_type=invite，回执说『我进群』")
    brain9 = FakeBrain()
    brain9._handle_request(req(sub_type="invite", flag="inv-9", user_id=3003, group_id=1234567))
    # invite 自动同意开着，所以先把那条塞回待处理，模拟开关关掉时的样子
    brain9.onebot.group_calls.clear()
    brain9.store.state["pending_requests"] = [
        {"type": "group", "kind": "invite", "flag": "inv-9", "group_id": 1234567,
         "user_id": 3003, "comment": "", "sub_type": "invite"}
    ]
    out9 = brain9._handle_pending(True, "")
    check("走 invite", brain9.onebot.group_calls == [("inv-9", True, "invite")], brain9.onebot.group_calls)
    check("回执说『我进群』", "我进群" in out9, out9)

    print("\n[10] 老数据（只有 type=group，没有 kind）也能兜住")
    brain10 = FakeBrain()
    brain10.store.state["pending_requests"] = [
        {"type": "group", "flag": "old-1", "group_id": 555, "user_id": 4004,
         "comment": "", "sub_type": "invite"}
    ]
    check("推成 invite", brain10._pending_kind(brain10.store.state["pending_requests"][0]) == "invite")
    old_join = {"type": "group", "flag": "old-2", "group_id": 556, "user_id": 4005, "comment": ""}
    check("没 sub_type 的推成 join", brain10._pending_kind(old_join) == "join")

    print("\n[11] /待同意 清单把三类分开写")
    brain11 = FakeBrain()
    brain11.store.state["pending_requests"] = [
        {"type": "friend", "flag": "1", "user_id": 5001, "comment": "我是阿明朋友"},
        {"type": "group", "kind": "join", "flag": "2", "group_id": 900100001, "user_id": 5002,
         "comment": "推广加微信", "sub_type": "add"},
        {"type": "group", "kind": "invite", "flag": "3", "group_id": 777777, "user_id": 5003,
         "comment": "", "sub_type": "invite"},
    ]
    brain11.store.state["request_auto"] = [
        {"kind": "join", "group_id": 900100001, "user_id": 5009, "at": "2026-10-31T07:36:31"}
    ]
    text = brain11._handle_command("/待同意", None)
    check("有『加好友』", "加好友 5001" in text, text)
    check("有『申请加入群』", "5002 申请加入群 900100001" in text, text)
    check("申请入群那行带广告提示", "卖广告" in text, text)
    check("有『请我进群』", "请我进群 777777" in text, text)
    check("说明请我进群≠放人进来", "不是放人进来" in text, text)
    check("回顾自动放进来过谁", "5009" in text, text)

    print("\n[12] 广告词识别本身")
    for case, want in (
        ("加微信领福利", True),
        ("做推广，日结", True),
        ("https://t.me/xxx", True),
        ("我是隔壁群的", False),
        ("", False),
    ):
        got = bool(_spam_hint(case))
        check(f"「{case}」→ {'可疑' if want else '正常'}", got == want, _spam_hint(case))

    print("\n[13] 序号越界 / 不是数字：不许就近动别的条")
    brain13 = FakeBrain()
    brain13._handle_request(req(flag="b1", user_id=6001, comment=""))
    brain13._handle_request(req(flag="b2", user_id=6002, comment=""))
    out13 = brain13._handle_pending(True, "9")
    check("越界不动手", brain13.onebot.group_calls == [], brain13.onebot.group_calls)
    check("越界提示范围", "1~2" in out13, out13)
    check("两条还在", len(brain13.store.state["pending_requests"]) == 2)
    out13b = brain13._handle_pending(True, "第一个")
    check("非数字不动手", brain13.onebot.group_calls == [], brain13.onebot.group_calls)
    check("非数字给格式", "得是数字" in out13b, out13b)

    print("\n[14] 群邀请没带群号：不许回「我进去了」")
    brain14 = FakeBrain()
    brain14._handle_request(req(sub_type="invite", flag="inv-php", user_id=7001, group_id=0))
    check("没调同意", brain14.onebot.group_calls == [], brain14.onebot.group_calls)
    sent14 = brain14.onebot.private[-1][1]
    check("没说自己已经进去", "我进去了" not in sent14, sent14)
    pending14 = list(brain14.store.state.get("pending_requests") or [])
    check("但当待处理留着", len(pending14) == 1 and pending14[0].get("kind") == "invite", pending14)

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()