# -*- coding: utf-8 -*-
"""游戏模式测试。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.game_mode import GameMode  # noqa: E402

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


class FakeStore:
    def __init__(self) -> None:
        self.state: dict = {}
        self.saved = 0

    def save(self) -> None:
        self.saved += 1


class FakeCfg:
    def __init__(self, mapping: dict) -> None:
        self.mapping = mapping

    def get(self, key: str, default=None):
        cur = self.mapping
        for part in key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


class FakePond:
    def __init__(self, base: str = "") -> None:
        self.base = base
        self.calls = 0

    def dsh_base(self) -> str:
        self.calls += 1
        return self.base


def make(**conf) -> GameMode:
    base = {"enabled": True, "auto_detect": True, "max_hours": 6, "lower_priority": False,
            "pause_pond": True, "auto_off_misses": 3,
            "game_hints": ["steam", "三角洲", "valorant"]}
    base.update(conf)
    return GameMode(FakeStore(), FakeCfg({"bot": {"game_mode": base}}), pond=FakePond())


def main() -> int:
    print("== 开关 ==")
    gm = make()
    check("默认是关的", gm.active() is False)
    st = gm.on("测试")
    check("能开", st["active"] is True, str(st))
    check("记了开始时间", bool(st["started_at"]), str(st))
    check("开着时再开不重复", gm.on("再来")["already"] is True)
    off = gm.off("测试")
    check("能关", off["active"] is False, str(off))
    check("关的时候不重复", gm.off("再关")["already"] is True)

    print("== 调度让路 ==")
    gm2 = make()
    check("没开时 mind 照跑", gm2.skip_task("mind") is False)
    gm2.on("打游戏")
    for task in ("mind", "reflect", "memory_router", "bili_learn", "bili_pond", "group_memory"):
        check(f"开着时 {task} 跳过", gm2.skip_task(task) is True)
    check("轻任务照跑（sleep）", gm2.skip_task("sleep") is False)

    print("== 自动侦测 ==")
    gm3 = make()
    check("看到 steam 自动开", gm3.auto_detect("Steam - 三角洲行动") is True)
    check("状态标成自动", gm3.status()["auto"] is True)
    check("切出去一次不退", gm3.auto_detect("记事本 - 无标题") is True)
    then_off = [gm3.auto_detect("记事本 - 无标题") for _ in range(3)]
    check("连续三次不像游戏才退", then_off[-1] is False, str(then_off))
    check("回到游戏又开", gm3.auto_detect("VALORANT") is True)

    gm4 = make(auto_detect=False)
    check("关掉自动侦测就不动", gm4.auto_detect("Steam") is False)

    print("== 超时兜底 ==")
    gm5 = make(max_hours=1)
    gm5.on("忘了关")
    gm5._state()["started_at"] = (datetime.now() - timedelta(hours=2)).isoformat(timespec="seconds")
    check("超时自动恢复", gm5.active() is False)

    print("== 会去暂停鱼塘 ==")
    gm6 = make()
    pond = gm6.pond
    gm6.on("打游戏")
    check("试过去连 DSH", pond.calls > 0, str(pond.calls))
    check("连不上也不崩（状态还是开着）", gm6.active() is True, str(gm6._state()))
    # 给一个真地址（连不上）：仍然不该抛
    gm7 = make()
    gm7.pond = FakePond("http://127.0.0.1:9")
    gm7.on("打游戏")
    check("鱼塘地址无效也不影响开关", gm7.active() is True)
    gm7.off("收工")
    check("关的时候也不崩", gm7.active() is False)

    print("== 接线 ==")
    sched = (ROOT / "deepseek_qq" / "scheduler.py").read_text(encoding="utf-8")
    check("调度里有跳过", "_game_mode_skip" in sched)
    check("排了 game_mode tick", '"game_mode"' in sched)
    reply = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
    check("对话里认游戏模式", "gaming" in reply)
    cmds = (ROOT / "deepseek_qq" / "brain_commands.py").read_text(encoding="utf-8")
    check("有 /游戏模式", '"游戏模式"' in cmds)
    server = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
    check("有 /api/game-mode", "/api/game-mode" in server)
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    check("控制台有卡片", "游戏模式" in html and "gameModeBtn" in html)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"游戏模式测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
