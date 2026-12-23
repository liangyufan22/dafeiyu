# -*- coding: utf-8 -*-
"""睡醒补接 / 好友私聊不再被睡过去 —— 守护测试（阿明 2026-10-31 m01604）。

他要的：她进入睡眠模式后现在收不到好友发的信息；希望她醒来后能"看情况判断回不回"。

原来三个真问题，这个文件全部钉住：
1. `CatchUp.record` 用 `rows[-200:]` 按时间截断，群里一刷屏就把好友私聊整条挤掉
   ⇒ 现在私聊优先保留（每人 12 条），群聊只占剩余空位（每群 6 条）；
2. `_catch_up_worth` 对好友私聊要求"问句/在吗/情绪词"才进模型，随口一句「在干嘛呢」
   直接被丢掉 ⇒ 现在好友私聊一律交模型判断，只拦广告/纯表情；
3. `catch_up_tick` 只取前 8 组且顺序不定，私聊可能排在群聊后面被挤掉
   ⇒ `groups()` 私聊排前，取前 10 组，提示词写明"私聊优先、黏人语气"。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ panels/ 一起拼进来
import sys
import types
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import catch_up as catch_up_mod  # noqa: E402
from deepseek_qq.brain_ticks import BrainTicksMixin  # noqa: E402
from deepseek_qq.catch_up import CatchUp  # noqa: E402

PASS = 0
FAIL = 0
OWNER = 100010001


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakeStore:
    def __init__(self) -> None:
        self.state: dict = {}
        self.saved = 0

    def save_state(self) -> None:
        self.saved += 1


class FakeBrain(BrainTicksMixin):
    """只借用 `_catch_up_worth`，不初始化真正的 Brain（那要 LLM/OneBot）。"""

    def __init__(self) -> None:
        self.store = FakeStore()
        self.owner_qq = OWNER


def event(uid: int = 111, text: str = "在干嘛呢", gid: int = 0, mid: str = "",
          mentioned: bool = False, reply_id: str = "", name: str = "小满"):
    return types.SimpleNamespace(
        user_id=uid, text=text, group_id=gid or None, message_id=mid,
        mentioned=mentioned, reply_id=reply_id, nickname=name,
    )


def at(seconds_ago: float) -> str:
    return (datetime.now() - timedelta(seconds=seconds_ago)).isoformat(timespec="seconds")


print("\n[1] 容量常量：私聊优先的配额写在模块里")
check("MAX_TOTAL 200", catch_up_mod.MAX_TOTAL == 200)
check("PER_PRIVATE_KEY 12", catch_up_mod.PER_PRIVATE_KEY == 12)
check("PER_GROUP_KEY 6", catch_up_mod.PER_GROUP_KEY == 6)

print("\n[2] record 基本行为")
store = FakeStore()
cu = CatchUp(store)
cu.record(event(text="/去睡", mid="m1"))
check("斜杠命令不记", cu.status()["pending"] == 0)
cu.record(event(text="   ", mid="m2"))
check("空文本不记", cu.status()["pending"] == 0)
cu.record(event(text="在吗", mid="m3"))
cu.record(event(text="在吗", mid="m3"))
check("同 message_id 去重", cu.status()["pending"] == 1)
cu.record(event(text="x" * 500, mid="m4"))
check("正文截到 300 字", len(cu.data["pending"][-1]["text"]) == 300)
check("记了 reason", all("reason" in r for r in cu.data["pending"]))
check("记了 kind=private", cu.data["pending"][-1]["kind"] == "private")
cu.record(event(text="群里说话", gid=999, mid="m5"))
check("群聊 kind=group", cu.data["pending"][-1]["kind"] == "group")
check("key 带群号", cu.data["pending"][-1]["key"] == f"g999:111")
check("私聊 key 是 p<uin>", cu.data["pending"][0]["key"] == "p111")

print("\n[3] 群聊刷屏不能把好友私聊挤掉（本次核心回归）")
store2 = FakeStore()
cu2 = CatchUp(store2)
for i in range(5):
    cu2.record(event(uid=222, text=f"好友第{i}句", mid=f"p{i}"))
for i in range(400):
    cu2.record(event(uid=300 + (i % 7), text=f"群碎话{i}", gid=1000 + (i % 3), mid=f"g{i}"))
rows = cu2.data["pending"]
priv = [r for r in rows if r["kind"] == "private"]
check("私聊 5 条全在", len(priv) == 5, f"实际 {len(priv)}")
check("群聊总量没超过 200-私聊", len(rows) <= 200, f"实际 {len(rows)}")
group_keys = {r["key"] for r in rows if r["kind"] == "group"}
per_key_max = max((sum(1 for r in rows if r["key"] == k) for k in group_keys), default=0)
check("每个群每人最多 6 条", per_key_max <= catch_up_mod.PER_GROUP_KEY, f"实际最多 {per_key_max}")
check("私聊内容没丢", priv[-1]["text"] == "好友第4句")

print("\n[4] 单对象配额")
store3 = FakeStore()
cu3 = CatchUp(store3)
for i in range(30):
    cu3.record(event(uid=333, text=f"好友{i}", mid=f"a{i}"))
check("好友只留最近 12 条", sum(1 for r in cu3.data["pending"] if r["key"] == "p333") == 12)
check("留的是最近的", cu3.data["pending"][-1]["text"] == "好友29")
for i in range(30):
    cu3.record(event(uid=444, text=f"群{i}", gid=555, mid=f"b{i}"))
check("同一个群只留 6 条", sum(1 for r in cu3.data["pending"] if r["key"] == "g555:444") == 6)

print("\n[5] groups()：私聊排前面、messages 是字符串、rows 是原始字典")
g = cu2.groups()
check("有归并结果", bool(g))
check("第一组是私聊", g[0]["kind"] == "private")
check("私聊后面才轮到群", all(x["kind"] == "private" for x in g[:1]))
check("messages 是字符串", all(isinstance(m, str) for m in g[0]["messages"]))
check("rows 是字典（_catch_up_worth 要用）",
      all(isinstance(r, dict) for r in g[0]["rows"]))
check("有 last_at", bool(g[0]["last_at"]))

store4 = FakeStore()
cu4 = CatchUp(store4)
for i, secs in enumerate((500, 100, 300)):
    cu4.record(event(uid=666, text=f"第{i}句", mid=f"c{i}"))
    cu4.data["pending"][-1]["at"] = at(secs)
cu4.record(event(uid=777, text="@大肥鱼", gid=888, mid="c9", mentioned=True))
gg = cu4.groups()
mentioned_group = next((x for x in gg if x["kind"] == "group"), {})
check("mentioned 会并到组上", mentioned_group.get("mentioned") is True, str(mentioned_group.get("mentioned")))
check("私聊仍排在 @ 的群前面", gg[0]["kind"] == "private")

print("\n[6] due()：醒来 90 秒后才补，进程重启也不会永远等不到")
store5 = FakeStore()
cu5 = CatchUp(store5)
now = datetime.now()
check("没积压就 False", cu5.due(now) is False)
cu5.record(event(text="刚发的", mid="d1"))
check("刚醒不算 due", cu5.due(now, delay_seconds=90) is False)
cu5.note_wake(now - timedelta(seconds=200))
check("过了 90 秒就 due", cu5.due(now, delay_seconds=90) is True)
cu5.record(event(text="太老了", mid="d2"))
cu5.data["pending"][-1]["at"] = (now - timedelta(hours=30)).isoformat(timespec="seconds")
cu5.note_wake(now - timedelta(seconds=200))
cu5.due(now, delay_seconds=90, max_age_hours=18)
check("超过 18 小时的旧积压被丢掉",
      all(r["text"] != "太老了" for r in cu5.data["pending"]))

store6 = FakeStore()
cu6 = CatchUp(store6)
cu6.record(event(text="重启前留下的", mid="e1"))
cu6.data["pending"][-1]["at"] = (now - timedelta(seconds=400)).isoformat(timespec="seconds")
check("没有 wake_at 时用最老一条做起点（重启可补）", cu6.due(now, delay_seconds=90) is True)

print("\n[7] _catch_up_worth：好友私聊一律进模型，群聊克制")
brain = FakeBrain()

def worth(text="在干嘛呢", uid=111, gid=0, mentioned=False, reply_id="", rows=None):
    item = {"kind": "group" if gid else "private", "user_id": uid,
            "group_id": gid or None, "name": "某人", "mentioned": mentioned,
            "messages": [text], "rows": rows or [{"user_id": uid, "reply_id": reply_id}]}
    return brain._catch_up_worth(item)

check("主人私聊必进", worth(uid=OWNER) is True)
check("好友随口一句「在干嘛呢」也进（原来被丢）", worth("在干嘛呢") is True)
check("好友抱怨也进", worth("今天真的好烦") is True)
check("好友只说一件小事也进", worth("刚吃完饭") is True)
check("纯表情占位不进", worth("[图片]") is False)
check("只有问号不进", worth("?") is False)
check("只有标点不进", worth("。。。") is False)
check("广告不进", worth("刷单日结 加微信") is False)
check("被 @ 的私聊一定进", worth("[图片]", mentioned=True) is True)
check("群里普通唠嗑不进", worth("哈哈哈哈哈", uid=222, gid=999) is False)
check("群里 @ 她进", worth("@大肥鱼 在吗", uid=222, gid=999, mentioned=True) is True)
check("群里主人在说话进", worth("我回来了", uid=OWNER, gid=999) is True)

brain.store.state["group_bot_msgs"] = {"999": ["424242"]}
check("群里引用她的消息进", worth("你说得对", uid=222, gid=999, reply_id="424242") is True)

print("\n[8] 源码钉桩：提示词与取数")
src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
check("提示词写明私聊优先", "私聊优先" in src)
check("提示词写明她黏人", "你本来就黏人" in src)
check("提示词允许回闲聊", "单纯找你说话 → 都可以回一句短的" in src)
check("提示词禁止客服腔", "别写「收到」" in src)
check("取前 10 组（原来是 8）", "groups[:10]" in src)
check("旧的关键词表已删掉", "理我" not in src and "睡了么" not in src)
check("私聊优先保留逻辑在 catch_up", "_trim" in (ROOT / "deepseek_qq" / "catch_up.py").read_text(encoding="utf-8"))
check("补回历史只补进过模型的对象", "for kept_group in groups" in src)
check("status 里有 private 计数", "private" in (ROOT / "deepseek_qq" / "catch_up.py").read_text(encoding="utf-8"))

print(f"\n==== PASS {PASS} / FAIL {FAIL} ====")
sys.exit(1 if FAIL else 0)