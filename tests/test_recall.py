# -*- coding: utf-8 -*-
"""说错能当场改口：撤回簿 + 触发判定 + 权限/时间窗/额度闸。

这条功能的底线是"别把人当傻子也别人被耍"：
- 只能是**她自己**刚说的话（按 message_id，不猜）；
- 过时的不撤（默认 45 秒），别装作没说过的旧话；
- 每小时有额度，别人拿"撤回"当玩具也没用；
- 只有主人，或者她刚才回的那个人能触发；
- 撤了要留痕（data/recall_log.jsonl），不是抹掉。
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import recall  # noqa: E402
from deepseek_qq.brain_reply import BrainReplyMixin  # noqa: E402
from deepseek_qq.onebot import MessageEvent  # noqa: E402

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


class FakeOneBot:
    def __init__(self, boom: int = 0) -> None:
        self.deleted: list[int] = []
        self.boom = boom

    def delete_msg(self, message_id: int) -> object:
        if self.boom:
            raise RuntimeError(f"撤不了 {message_id}")
        self.deleted.append(int(message_id))
        return {"status": "ok"}


class FakeBrain(BrainReplyMixin):
    def __init__(self, book: recall.RecallBook, bot: FakeOneBot) -> None:
        self.recall_book = book
        self.onebot = bot
        self.cfg = SimpleNamespace(get=lambda dotted, default=None: default)

    def _is_owner(self, user_id: int) -> bool:
        return int(user_id or 0) == OWNER


def event(text: str, *, user_id: int = OWNER, group_id: int = 0) -> MessageEvent:
    return MessageEvent(
        user_id=int(user_id),
        text=text,
        group_id=(int(group_id) or None),
        nickname="阿明",
        message_id="999",
        self_id=10000,
    )


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="recall_"))

    # ── 1. 判定：什么话算"你说错了"
    print("[1] 触发判定")
    yes = ["你编的吧", "你是不是在编", "说错了吧", "你重说", "刚才那句撤回", "记错了吧", "别瞎说"]
    for s in yes:
        check(f"认得出：{s}", recall.wants_recall(s))
    no = [
        "/撤回",  # 命令走命令分派
        "／撤回",
        "怎么撤回消息",
        "撤回功能怎么用",
        "这个群的撤回设置挺奇怪",
        "今天天气不错，出去走走，顺便把那个事情也办一下再回来，别忘了带上你的伞和外套哦",  # 太长
        "",
        "嗯嗯",
    ]
    for s in no:
        check(f"不当成纠正：{s[:16]}", not recall.wants_recall(s))

    # ── 2. 撤回簿：记账/时间窗/取用
    print("[2] 撤回簿")
    book = recall.RecallBook(tmp, {"enabled": True, "window": 45, "max_per_hour": 3, "log": True})
    key = recall.key_for(user_id=OWNER)
    check("空簿回 None", book.last(key) is None)
    book.remember(key, ["1001", "1002"], "我画好了南瓜", to=OWNER)
    row = book.last(key)
    check("记得住刚发的", bool(row) and row["ids"] == ["1001", "1002"], repr(row))
    check("记了收件人", row and row["to"] == OWNER)
    check("没 id 不记", (book.remember(key, [], "空") or book.last(key)["text"]) == "我画好了南瓜")

    old = recall.RecallBook(tmp / "old", {"window": 5})
    old.remember(key, ["9"], "旧话", to=OWNER)
    rows = old.data["keys"][key]
    rows[-1]["ts"] = time.time() - 120
    old._save()
    check("超时的撤不到", old.last(key) is None)

    book.remember(key, ["1003"], "第二句", to=OWNER)
    check("拿到的还是最新那条", book.last(key)["ids"] == ["1003"])
    book.drop(key)
    check("drop 后回到上一条", book.last(key)["ids"] == ["1001", "1002"])

    keep = recall.RecallBook(tmp / "keep", {"keep": 3})
    for i in range(8):
        keep.remember(key, [str(2000 + i)], f"第{i}句")
    check("只留最近 keep 条", len(keep.data["keys"][key]) == 3, str(len(keep.data["keys"][key])))

    # ── 3. 额度
    print("[3] 每小时额度")
    budget = recall.RecallBook(tmp / "bud", {"max_per_hour": 2})
    check("第一次给", budget.spend("private:1"))
    check("第二次给", budget.spend("private:1"))
    check("第三次不给", not budget.spend("private:1"))
    check("别的会话还有额度", budget.spend("private:2"))
    hourly = {"private:9": [time.time() - 7200] * 5}
    check("一小时前的不算数", recall.RecallBook(tmp / "bud2", {"max_per_hour": 2}).spend("private:9", hourly))
    zeroed = recall.RecallBook(tmp / "bud3", {"max_per_hour": 0})
    check("额度 0 = 谁也别想撤", not zeroed.spend("private:1"))

    # ── 4. 走一遍 _maybe_recall
    print("[4] 真的撤回并改口")
    bot = FakeOneBot()
    b = FakeBrain(recall.RecallBook(tmp / "run", {"enabled": True, "window": 45, "max_per_hour": 3}), bot)
    book2 = b.recall_book
    book2.remember("private:100010001", ["777"], "喏，万圣小南瓜画得歪歪的", to=OWNER)
    ev = event("你编的吧")
    handled = b._maybe_recall(ev)
    check("不吞掉这条消息（还要接着说）", handled is False)
    check("真撤了那条", bot.deleted == [777], str(bot.deleted))
    check("她这一轮的输入里带了改口提示", "撤回来了" in ev.text and "你编的吧" in ev.text, ev.text)
    check("提示里不让她解释机制", "不要解释" in ev.text)
    check("撤过的不会再撤一次", b._maybe_recall(event("再说一遍")) is False and bot.deleted == [777])

    # ── 5. 闸：时间窗/权限/额度/关掉
    print("[5] 各种不该撤的情况")
    b2 = FakeBrain(recall.RecallBook(tmp / "gate", {"window": 45, "max_per_hour": 2}), FakeOneBot())
    b2.recall_book.remember("group:900100001", ["888"], "群里那句", to=555)
    ev_g = event("你编的吧", user_id=666, group_id=900100001)
    check("旁人不能让她撤别人那句话", b2._maybe_recall(ev_g) is False and b2.onebot.deleted == [])
    ev_owner = event("你编的吧", user_id=OWNER, group_id=900100001)
    check("主人可以", b2._maybe_recall(ev_owner) is False and b2.onebot.deleted == [888])
    check("主人触发后输入被改写", "撤回来了" in ev_owner.text)

    b3 = FakeBrain(recall.RecallBook(tmp / "gate2", {"window": 45}), FakeOneBot())
    b3.recall_book.remember("private:100010001", ["889"], "第三句", to=OWNER)
    rows = b3.recall_book.data["keys"]["private:100010001"]
    rows[-1]["ts"] = time.time() - 600
    b3.recall_book._save()
    ev_old = event("你编的吧")
    check("过时的不撤", b3._maybe_recall(ev_old) is False and b3.onebot.deleted == [])
    check("过时的也不改口", "撤回来了" not in ev_old.text)

    b4 = FakeBrain(recall.RecallBook(tmp / "gate3", {"max_per_hour": 1}), FakeOneBot())
    for i in range(3):
        b4.recall_book.remember("private:100010001", [str(900 + i)], "错话")
    b4._maybe_recall(event("你编的吧"))
    b4.recall_book.remember("private:100010001", ["999"], "又错了")
    b4._maybe_recall(event("又编了吧"))
    check("额度用满就不再撤", len(b4.onebot.deleted) == 1, str(b4.onebot.deleted))

    b5 = FakeBrain(recall.RecallBook(tmp / "off", {"enabled": False}), FakeOneBot())
    b5.recall_book.remember("private:100010001", ["1"], "错话")
    ev_off = event("你编的吧")
    check("关掉就完全不动", b5._maybe_recall(ev_off) is False and b5.onebot.deleted == [])
    check("关掉不改原文", "撤回来了" not in ev_off.text)

    b6 = FakeBrain(recall.RecallBook(tmp / "none", {}), FakeOneBot())
    ev_none = event("你编的吧")
    check("簿里没东西就当没这回事", b6._maybe_recall(ev_none) is False and b6.onebot.deleted == [])

    b7 = FakeBrain(recall.RecallBook(tmp / "boom", {}), FakeOneBot(boom=1))
    b7.recall_book.remember("private:100010001", ["42"], "错话")
    ev_boom = event("你编的吧")
    b7._maybe_recall(ev_boom)
    check("撤不动也不崩", "撤回来了" not in ev_boom.text)

    # ── 6. 留痕
    print("[6] 留痕与读数")
    log_path = tmp / "run" / "recall_log.jsonl"
    check("写了日志文件", log_path.exists())
    line = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
    check("日志里有她撤回的原话", "南瓜" in line["text"], repr(line))
    check("日志里有触发原因", "编" in line["why"], repr(line))
    check("日志里记了 message_id", line["ids"] == ["777"])
    st = b.recall_book.stats()
    check("stats 有 today", st["today"] == 1, repr(st))
    check("stats 有 last", bool(st["last"]) and "南瓜" in st["last"]["text"])
    check("stats 有窗口与额度", st["window"] == 45.0 and st["max_per_hour"] == 3)
    b.recall_book.remember("private:100010001", ["778"], "第二句还留着", to=OWNER)
    check("recent 能列出来", any("第二句" in r["text"] for r in b.recall_book.recent()))

    # ── 7. 存盘
    print("[7] 重启后还认得")
    again = recall.RecallBook(tmp / "run", {"window": 45})
    check("记忆还在", again.last("private:100010001") is not None)
    check("hits 落盘", again.stats()["hits"] == 1)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())