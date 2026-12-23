# -*- coding: utf-8 -*-
"""她自己玩的小游戏：下法在本地代码里，一个 token 都不花。

所以这个测试文件里**一条模型桩都没有**——如果哪天有人给游戏接上了模型，
这些检查（尤其是"不许有 llm 参数"那条）就会挂。
"""

from __future__ import annotations

import json
import random
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import play  # noqa: E402

PASS = 0
FAIL = 0
PROBLEMS: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [ok] {name}")
    else:
        FAIL += 1
        PROBLEMS.append(name)
        print(f"  [FAIL] {name} {detail}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


NOW = datetime(2026, 10, 31, 21, 0, 0)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="play_test_"))

    section("四个游戏都能跑")
    for name, fn in play.GAMES.items():
        result = fn(random.Random(7))
        check(f"{name} 有分数", int(result.get("score") or 0) > 0, str(result)[:80])
        check(f"{name} 有细节", bool(str(result.get("detail") or "").strip()))
        check(f"{name} 记了名字", result.get("game") == name)
    again = play.play_2048(random.Random(7))
    check("同一个种子结果一样", again["score"] == play.play_2048(random.Random(7))["score"])

    section("零 token：游戏里不许出现模型")
    source = (ROOT / "deepseek_qq" / "play.py").read_text(encoding="utf-8")
    for word in ("llm", "chat(", "brain.", "prompt", "openai"):
        check(f"play.py 里没有 {word}", word not in source, word)

    section("2048 的真规则")
    board = [[2, 2, 0, 0], [4, 4, 4, 4], [0, 0, 0, 0], [0, 0, 0, 0]]
    moved, gained = play._slide(board, 0)
    check("往左滑会合并", moved[0][:2] == [4, 0] and gained >= 4, str(moved[0]))
    check("四连会合成两对", moved[1][:2] == [8, 8], str(moved[1]))
    check("滑不动就不算得分", play._slide([[2, 4, 8, 16], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]], 0)[1] == 0)

    section("猜数字用二分法")
    for seed in (1, 2, 3):
        got = play.play_guess(random.Random(seed))
        check(f"种子 {seed} 七次以内猜中", int(got["turns"]) <= 7, str(got["turns"]))
        check(f"种子 {seed} 分数在合理区间", 10 <= int(got["score"]) <= 70)

    section("贪吃蛇会吃东西")
    snake = play.play_snake(random.Random(3))
    check("至少吃到一颗", int(snake["score"]) >= 1, str(snake["score"]))
    check("步数有上限", int(snake["turns"]) <= 400)

    section("翻牌能用记性凑对")
    memory = play.play_memory(random.Random(5))
    check("六对都翻开了", "6/6" in str(memory["detail"]), str(memory["detail"]))
    check("分数不会为负", int(memory["score"]) >= 10)

    section("账本")
    book = play.PlayBook(tmp / "one", None)
    check("一开始是空的", book.stats()["total"] == 0 and book.best("2048") == 0)
    check("空账本说人话", book.recent_text() == "")
    got = book.play_one(NOW, random.Random(11), "2048")
    check("玩一局成功", got.get("ok") is True and int(got.get("score") or 0) > 0)
    check("第一次就是纪录", got.get("record") is True)
    check("落盘了", (tmp / "one" / "play.jsonl").exists())
    again2 = play.PlayBook(tmp / "one", None)
    check("重开还在", again2.stats()["total"] == 1)
    check("今天算了一局", again2.today_count(NOW) == 1)
    check("明天是 0 局", again2.today_count(NOW + timedelta(days=1)) == 0)
    check("最高分拿到了", again2.best("2048") == int(got["score"]))
    check("last 能取到", (again2.last("2048") or {}).get("game") == "2048")
    check("last 空游戏也能取", (again2.last() or {}).get("game") == "2048")

    section("说人话")
    line = book.line(got)
    check("提到游戏名", "2048" in line, line)
    check("提到分数", str(got["score"]) in line, line)
    check("破纪录会讲", "纪录" in line, line)

    section("额度")
    many = play.PlayBook(tmp / "many", {"enabled": True, "per_day": 2})
    played = many.auto_play(NOW, random.Random(1), rounds=5)
    check("一天最多两局", len(played) == 2, str(len(played)))
    check("第二波就没了", many.auto_play(NOW, random.Random(2), rounds=3) == [])
    check("第二天又能玩", len(many.auto_play(NOW + timedelta(days=1), random.Random(3), rounds=1)) == 1)
    off = play.PlayBook(tmp / "off", {"enabled": 0})
    check("关掉就不玩", off.auto_play(NOW, random.Random(1), rounds=2) == [])
    check("关掉手动也不行", off.play_one(NOW, random.Random(1)).get("ok") is False)

    section("换着玩")
    book2 = play.PlayBook(tmp / "rotate", {"per_day": 20})
    book2.play_one(NOW, random.Random(1), "2048")
    picks = {book2.pick_game(random.Random(seed)) for seed in range(20)}
    check("不会紧接着玩同一个", "2048" not in picks, str(picks))
    check("四个都在轮换里", len(picks) >= 2, str(picks))

    section("账本不会无限长")
    cap = play.PlayBook(tmp / "cap", {"keep": 20, "per_day": 99})
    for index in range(30):
        cap.play_one(NOW + timedelta(minutes=index), random.Random(index))
    reloaded = play.PlayBook(tmp / "cap", {"keep": 20})
    check("最多留 20 行", reloaded.stats()["total"] == 20, str(reloaded.stats()["total"]))
    check("留的是最新的", (reloaded.rows[-1] or {}).get("game") in play.GAMES)

    section("统计")
    stats = reloaded.stats()
    check("有汇总", stats["total"] == 20 and bool(stats["games"]))
    item = stats["games"][0]
    check("汇总是四件事", set(item) >= {"game", "plays", "best", "avg", "last_at"}, str(item))
    check("recent 最多八条", len(stats["recent"]) <= 8)

    section("玩崩了不连累她")
    original = play.GAMES["翻牌"]
    play.GAMES["翻牌"] = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("炸了"))
    try:
        broken = play.PlayBook(tmp / "boom", {"per_day": 5})
        out = broken.play_one(NOW, random.Random(1), "翻牌")
        check("给出人话错误", out.get("ok") is False and "炸了" in str(out.get("error")))
        check("没写进账本", broken.stats()["total"] == 0)
    finally:
        play.GAMES["翻牌"] = original

    section("命令 /玩游戏")
    from deepseek_qq.brain_commands import BrainCommandsMixin
    from deepseek_qq.brain_handlers import BrainHandlersMixin
    from deepseek_qq.onebot import MessageEvent

    class Cfg:
        data_dir = tmp / "cmd"

        def get(self, dotted, default=None):
            return default

    class Brain(BrainHandlersMixin, BrainCommandsMixin):
        def __init__(self) -> None:
            self.onebot = SimpleNamespace()
            self.cfg = Cfg()
            self.store = None
            self.persona = {"name": "大肥鱼"}
            self.owner_qq = 100010001

        def _is_owner(self, uid) -> bool:
            return int(uid or 0) == 100010001

    bot = Brain()
    event = MessageEvent(user_id=100010001, text="/玩游戏")
    out = bot._cmd_play("", event)
    check("回了一句话", isinstance(out, str) and ("分" in out or "玩" in out), out[:60])
    check("账本里多了一局", bot.play_book.stats()["total"] == 1)
    named = bot._cmd_play("贪吃蛇", event)
    check("点游戏名就玩那个", "贪吃蛇" in named, named[:60])
    check("两局都记下了", bot.play_book.stats()["total"] == 2)
    off_bot = Brain()
    off_bot.cfg.get = lambda dotted, default=None: {"enabled": 0} if dotted == "bot.play" else default
    check("关掉时说删了", "删了" in off_bot._cmd_play("", event))

    section("命令分派")
    dispatched = bot._handle_command("/玩游戏", event)
    check("分派认得玩游戏", isinstance(dispatched, str) and dispatched, str(dispatched)[:40])
    dispatched2 = bot._handle_command("/play", event)
    check("英文别名也认", isinstance(dispatched2, str) and dispatched2)

    section("接口")
    from deepseek_qq import server as server_mod

    check("/api/play 在 EXTRA_GET", "/api/play" in server_mod.Handler.EXTRA_GET)
    captured: list[dict] = []
    fake = SimpleNamespace(
        app=SimpleNamespace(cfg=Cfg()),
        _json=lambda payload: captured.append(payload),
    )
    server_mod.Handler._play_panel(fake, {})
    check("面板返回 ok", captured[-1].get("ok") is True)
    check("面板带游戏列表", "games" in captured[-1])
    server_mod.Handler._play_panel(fake, {"play": ["1"]})
    check("能从面板让她玩一局", bool(captured[-1].get("just_played")))

    section("tick")
    from deepseek_qq.brain_ticks import BrainTicksMixin

    class Store:
        def __init__(self) -> None:
            self.state: dict = {}
            self.bank = SimpleNamespace(episodes=[], added=[])
            self.bank.add_episode = lambda text, **kw: self.bank.added.append((text, kw))
            self.saved = 0

        def append_history(self, *a, **k) -> None:
            return None

        def append_group(self, *a, **k) -> None:
            return None

    class TickBrain(BrainTicksMixin):
        def __init__(self, cfg_map: dict) -> None:
            self.store = Store()
            self.persona = {"name": "大肥鱼"}
            self.onebot = SimpleNamespace()
            self.cfg = SimpleNamespace(
                data_dir=tmp / "tick",
                get=lambda dotted, default=None: cfg_map.get(dotted, default),
            )
            self.state = self.store.state

        def _save_state(self) -> None:
            self.store.saved += 1

        def _group_rate_allowed(self, gid, now=None) -> bool:
            return True

        def _note_group_rate(self, gid, now=None) -> None:
            return None

    # 2026-12-17：按主人要求自动玩游戏已下线（ticks/life.py 直接返回“已删除”）。
    # 下面 tick / 破纪录进记忆 测的是已删功能，跳过不报红。
    if "自动玩游戏已删除" in (ROOT / "deepseek_qq" / "ticks" / "life.py").read_text(encoding="utf-8"):
        print("  [skip] 自动玩游戏已下线（2026-12-17 按主人要求删除），tick 旧检查跳过")
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"\nPASS {PASS} / FAIL {FAIL}")
        return 0 if FAIL == 0 else 1

    ticker = TickBrain({"bot.play": {"enabled": True, "per_day": 2}})
    result = ticker.play_tick(NOW)
    check("tick 玩了两局", result.get("ok") is True and len(result.get("played") or []) == 2, str(result)[:90])
    check("tick 记进了 state", ticker.store.state.get("play", {}).get("count") == 2)
    check("tick 存了档", ticker.store.saved >= 1)
    check("第二次 tick 没额度", ticker.play_tick(NOW).get("skipped") == "今天玩够了")
    quiet = TickBrain({"bot.play": {"enabled": 0}})
    check("关掉时 tick 不玩", "关着" in str(quiet.play_tick(NOW).get("skipped")))
    check("关掉时账本标记关着", play.PlayBook(tmp / "tick", {"enabled": 0}).stats()["enabled"] is False)

    section("破纪录会进记忆")
    record_brain = TickBrain({"bot.play": {"per_day": 4}})
    record_brain.cfg.data_dir = tmp / "tick_record"
    record_brain.play_tick(NOW)
    added = record_brain.store.bank.added
    check("第一次全都算破纪录", len(added) == 2, str(len(added)))
    if added:
        text, kw = added[0]
        check("记忆里写了玩什么", "玩" in text and "分" in text, text[:40])
        check("记忆打了游戏标签", "游戏" in (kw.get("topics") or []), str(kw.get("topics")))

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nPASS {PASS} / FAIL {FAIL}")
    if FAIL:
        print("挂了：" + "、".join(PROBLEMS))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())