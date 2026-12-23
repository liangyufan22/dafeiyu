# -*- coding: utf-8 -*-
"""主动聊天「会带话题、按好感度挑人、每天 20 个人」的回归测试。

阿明 11-06（m10612）：她主动找人老是追着旧事不放，要能自己带话题、分享兴趣、
像正常人聊天；每天主动找 20 人；好感度越高越愿意主动找他；要跟现有系统协调。

守住：
1. 由头顺序 = 手边的分享 > 新话题 > 记忆引子；「上次没回的话头」默认不用；
2. 好感度高的人排在前面（同样的由头、同样久没说话）；
3. 每天 20 个人、同一人不重复、连着两次没回就停；
4. 一天 20 条最容易同一句发给好几个人 —— 发送前必须过去重闸；
5. 控制台能看到「手边能拿去聊的」。

跑：$env:PYTHONUTF8='1'; python -X utf8 tests/test_initiative_lead_1106.py
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ panels/ 一起拼进来
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.friend_initiative import DEFAULTS, FriendInitiative  # noqa: E402

PASS = 0
FAIL = 0
NOW = datetime(2026, 11, 6, 20, 0, 0)


def check(ok: bool, label: str) -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  ok  {label}")
    else:
        FAIL += 1
        print(f"  FAIL {label}")


class Cfg(dict):
    def get(self, key, default=None):  # noqa: A003 - 点号路径
        node = self
        for part in str(key).split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node


class FakeAttitudes:
    """只给 get(qq) -> {"warmth": …}，够用了。"""

    def __init__(self, table=None):
        self.table = {int(k): dict(v) for k, v in (table or {}).items()}

    def get(self, qq, *a, **k):
        return self.table.get(int(qq))


class FakeStore:
    def __init__(self, history=None, state=None, history_dir=None):
        self._history = history or {}
        self.state = state or {}
        self.history_dir = Path(history_dir) if history_dir else None

    def history(self, qq, limit=18):
        return list(self._history.get(int(qq), []))[-limit:]

    def history_count(self, qq):
        return len(self._history.get(int(qq), []))


def _msgs(n: int, *, last_role: str = "user", last_text: str = "嗯嗯") -> list[dict]:
    """造 n 条历史；最后一条的角色/内容可控。"""
    base = datetime(2026, 11, 4, 12, 0, 0)
    rows = []
    for i in range(n):
        role = "user" if i % 2 == 0 else "assistant"
        rows.append({"role": role, "text": f"第{i}句", "ts": (base + timedelta(minutes=i)).isoformat(timespec="seconds")})
    if rows:
        rows[-1]["role"] = last_role
        rows[-1]["text"] = last_text
    return rows


def make(tmp: Path, *, people=None, state=None, attitudes=None, cfg=None, history=None, files=None) -> FriendInitiative:
    """建一个能跑的 FriendInitiative：历史落盘 + plans 空。"""
    hist_txt = history or {}
    for qq, rows in hist_txt.items():
        path = tmp / "history" / f"{qq}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        import json

        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    for name, body in (files or {}).items():
        p = tmp / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    store = FakeStore(history=hist_txt, state=state if state is not None else {}, history_dir=tmp / "history")
    return FriendInitiative(
        tmp,
        cfg if cfg is not None else Cfg({}),
        plans=None,
        people=None,
        hub=None,
        store=store,
        attitudes=attitudes,
    )


print("== [1] 默认就是每天 20 个人、不再按天计的老节奏 ==")
check(DEFAULTS["per_day"] == 20, "默认 per_day = 20 个人")
check(float(DEFAULTS["min_gap_hours"]) <= 1.0, "出手间隔压到 1 小时以内（才排得下 20 个人）")
check(DEFAULTS["per_friend_days"] <= 1, "同一个人 1 天（就是当天不重复）")
check(DEFAULTS["follow_unfinished"] is False, "「追上次没接完的话头」默认关掉")
check("warmth_weight" in DEFAULTS and DEFAULTS["warmth_weight"] > 0, "好感度有权重")

print("== [2] 由头优先「手边的分享」，而不是追旧事 ==")
with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    state = {
        "bili_learn_log": [
            {"title": "B站一个讲咖啡的视频", "summary": "说手冲水温 92 度最好", "at": (NOW - timedelta(hours=3)).isoformat(timespec="seconds")},
        ],
        "mind": {"thoughts": ["想说说今天看到的云"]},
    }
    # 历史最后一句是她的问句 —— 旧逻辑会当成「没接完的话头」追着问
    fi = make(tmp, state=state, history={222: _msgs(6, last_role="assistant", last_text="你今天累不累啊？")})
    cands = fi.candidates(NOW, top=5)
    check(len(cands) == 1, "有一个候选")
    if cands:
        c = cands[0]
        check(c["reason"] == "share", f"由头是 share（实际 {c['reason']}）")
        check("咖啡" in c["detail"], f"分享的内容是真素材：{c['detail'][:24]}")
    # 打开 follow_unfinished 也不会抢在 share 前面
    fi2 = make(tmp, state=state, cfg=Cfg({"bot": {"friend_initiative": {"follow_unfinished": True}}}),
               history={222: _msgs(6, last_role="assistant", last_text="你今天累不累啊？")})
    c2 = fi2.candidates(NOW, top=5)
    check(bool(c2) and c2[0]["reason"] == "share", "就算开了追旧头，手边有分享也优先分享")

print("== [3] 追旧话题：默认关，开了才出现 ==")
with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    hist = {333: _msgs(8, last_role="assistant", last_text="那你后来去了没有？")}
    fi = make(tmp, history=hist)
    check(not fi.candidates(NOW, top=5), "默认不追——只剩旧话头时，她宁可不发")
    fi2 = make(tmp, history=hist, cfg=Cfg({"bot": {"friend_initiative": {"follow_unfinished": True}}}))
    got = fi2.candidates(NOW, top=5)
    check(bool(got) and got[0]["reason"] == "unfinished", "开了才追旧话头")

print("== [4] 好感度参与排序：同样由头，好感高的排前面 ==")
with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    state = {"bili_learn_log": [{"title": "一条测试视频", "summary": "讲了个挺有意思的事", "at": (NOW - timedelta(hours=2)).isoformat(timespec="seconds")}]}
    hist = {444: _msgs(6), 555: _msgs(6)}
    att = FakeAttitudes({444: {"warmth": 0.95}, 555: {"warmth": 0.2}})
    fi = make(tmp, state=state, history=hist, attitudes=att)
    cands = fi.candidates(NOW, top=8)
    check(len(cands) == 2, "两个候选都出来了")
    if len(cands) == 2:
        check(cands[0]["qq"] == 444, f"好感高的排前面（实际 {cands[0]['qq']}）")
        check(cands[0]["warmth"] > cands[1]["warmth"], "候选里带着好感度，前端能显示")
    # 不传 attitudes 也能用构造时给的那份
    fi2 = make(tmp, state=state, history=hist, attitudes=att)
    check(fi2.candidates(NOW, top=1)[0]["qq"] == 444, "构造时挂上的好感度会被用上")

print("== [5] 玩游戏的素材也能拿去聊 ==")
with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    play = "\n".join([
        '{"at":"%s","game":"2048","score":5268,"text":"最大块 512"}' % (NOW - timedelta(hours=5)).isoformat(timespec="seconds"),
    ]) + "\n"
    fi = make(tmp, files={"play.jsonl": play}, history={666: _msgs(6)})
    box = fi._share_box(NOW)  # noqa: SLF001 - 测的就是它
    check(any("2048" in b for b in box), f"素材箱里有游戏：{box}")
    check(all(len(b) <= 240 for b in box), "素材不超字数上限")

print("== [6] 一天 20 个人：频次闸放得下，骚扰闸还在 ==")
with tempfile.TemporaryDirectory() as d:
    tmp = Path(d)
    state = {"bili_learn_log": [{"title": "测试", "summary": "有意思的事很多很多", "at": (NOW - timedelta(hours=2)).isoformat(timespec="seconds")}]}
    hist = {7000 + i: _msgs(6) for i in range(25)}
    fi = make(tmp, state=state, history=hist)
    fi.mark_sent(7000, "甲", "share", NOW - timedelta(minutes=30))  # 刚找过一个人
    got = fi.candidates(NOW, top=30)
    check(len(got) <= 25, f"候选数量正常（{len(got)}）")
    check(all(c["qq"] != 7000 for c in got), "刚找过的人这次不再找他")
    # 连着两次没回的人被挡
    fi.mark_sent(7001, "乙", "share", NOW - timedelta(days=2))
    fi.mark_sent(7001, "乙", "share", NOW - timedelta(days=1))
    got2 = fi.candidates(NOW, top=30)
    check(all(c["qq"] != 7001 for c in got2), "连着两次没回的人被挡在候选外")
    check(int(fi.settings()["per_day"]) == 20, "配置里 per_day 就是 20")

print("== [7] 接线：发送前过去重闸、候选带好感度、控制台有素材箱 ==")
ticks = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
check("attitudes=self.attitudes" in ticks, "调度里把好感度传进候选")
check("variety.dup_of" in ticks, "发之前过去重闸（一天 20 条最容易撞句）")
check("scope=f\"dm:{qq}\"" in ticks or "dm:{qq}" in ticks, "去重按私聊分开记账")
check("不许追他上次没回的话头" in ticks, "提示词里明说不许追旧事")
check("一次最多一个问句" in ticks, "提示词里管住追问")
check("先抛出你自己这边的东西" in ticks, "提示词里要求她先给话题")

brain = (ROOT / "deepseek_qq" / "brain.py").read_text(encoding="utf-8")
check("self.attitudes" in brain and "FriendInitiative(" in brain, "Brain 里真把好感度传进去了")

server = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
check('"share"' in server, "面板接口回了 share 素材箱")

web = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
check('id="fiShare"' in web, "控制台有「手边能拿去聊的」区块")
check("好感权重" in web, "控制台能看见好感权重")
check("好感 ${" in web or "好感 " in web, "候选行显示好感度")

cfg_json = (ROOT / "config.example.json").read_text(encoding="utf-8")
check('"per_day": "auto"' in cfg_json, "示例配置里 per_day 交给自适应")
check('"follow_unfinished": false' in cfg_json, "示例配置里默认不追旧话题")

print("== [8] 发出去的必须是人话，不能是个「OK」 ==")
# 真事：11-06 19:58 她用 share 由头找李雨菡，发出去的是「OK」——生成时最后一句用户消息
# 只有「（发一条日常消息）」，模型把它当指令回了个确认。两处一起修：
# ① 由头贴着最后一句用户消息出现；② 整句只有应答词就重写一次，还这样就别发。
sys.path.insert(0, str(ROOT))
from deepseek_qq.brain_ticks import _ACK_ONLY, _is_ack_only  # noqa: E402

check(_is_ack_only("OK") and _is_ack_only("好的。") and _is_ack_only("嗯嗯"), "应答词认得出来")
check(_is_ack_only("收到啦") and _is_ack_only("明白"), "应答词认得出来（更多）")
check(not _is_ack_only("今晚吃啥了呀"), "正常一句话不算应答词")
check(not _is_ack_only("OK 那你说"), "以应答词开头但后面有话 → 不算")
check(not _is_ack_only(""), "空串不算（交给上层判空）")
check("ok" in _ACK_ONLY, "白名单里带 ok")

ticks2 = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
check("extra_in_user: bool = False" in ticks2, "写消息支持把由头放进用户那一句")
check("extra_in_user=True" in ticks2, "她主动找人时用这条新路")
check("现在就把这句话发过去" in ticks2, "最后一句明确让她直接说、别回答提示")
check("_is_ack_only(text)" in ticks2, "发送前拦住纯应答词")
check("重写一次" in ticks2, "只回 OK 会重写一次")
check('extra="" if extra_in_user else extra' in ticks2, "由头不会同时塞进 system 里重复一遍")

print("== [9] 给好友的话不能把她对阿明的称呼漏过去 ==")
from deepseek_qq.brain_ticks import _guest_terms_in, _strip_guest_terms  # noqa: E402

check(_guest_terms_in("爸，鱼刚刷到个短片"), "开头的「爸，」认得出来")
check(_guest_terms_in("爸爸——今天没睡好"), "「爸爸」认得出来")
check(_guest_terms_in("主人你看这个"), "「主人」认得出来")
check(not _guest_terms_in("今晚吃啥了呀"), "正常话不误判")
check(not _guest_terms_in("爸比的鱼"), "「爸比」这种不误判")
check(_strip_guest_terms("爸，鱼刚刷到个短片") == "鱼刚刷到个短片", "剥掉开头称呼")
check(_strip_guest_terms("爸爸——今天没睡好") == "今天没睡好", "剥掉称呼与破折号")
check(not _guest_terms_in(_strip_guest_terms("爸爸——今天没睡好")), "剥完就干净了")
check(_guest_terms_in("我主人呢") and _strip_guest_terms("我主人呢") == "我他呢", "句子中间的称呼换成「他」")

check("_strip_guest_terms(text, name)" in ticks2, "重试循环里真的会先剥称呼")
check("已剥掉称呼" in ticks2, "剥掉会记一笔日志")

print()
print(f"PASS {PASS} / FAIL {FAIL}")
sys.exit(1 if FAIL else 0)