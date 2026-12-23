# -*- coding: utf-8 -*-
"""加固后的行为回归：日志去重、NapCat 退避、拟人延迟、慢任务不卡调度。

跑法：
    python tests/test_robustness.py
"""

from __future__ import annotations

import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain_util import compute_typing_delay  # noqa: E402
from deepseek_qq.onebot import OneBotClient, OneBotError  # noqa: E402
from deepseek_qq.scheduler import Scheduler  # noqa: E402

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


def make_record(
    msg: str,
    level: int = logging.WARNING,
    name: str = "deepseek_qq.brain",
    args: tuple = (),
) -> logging.LogRecord:
    return logging.LogRecord(name=name, level=level, pathname="x.py", lineno=1, msg=msg, args=args, exc_info=None)


def main() -> int:
    print("== 日志去重（NapCat 掉线不再刷屏）==")
    from run import ThrottleFilter  # noqa: E402  项目根目录在同一层

    flt = ThrottleFilter(window=60)
    first = make_record("好友列表读取失败：连不上 NapCat（http://127.0.0.1:3000）：<urlopen error [WinError 10061]>")
    second = make_record("好友列表读取失败：连不上 NapCat（http://127.0.0.1:3000）：<urlopen error [WinError 10061]>")
    third = make_record("QQ 动态读取失败：连不上 NapCat（http://127.0.0.1:3000）：<urlopen error [WinError 10061]>")
    check("第一条放行", flt.filter(first) is True)
    check("同类第二条被吞", flt.filter(second) is False)
    check("不同类照常放行", flt.filter(third) is True)
    info = make_record("本轮耗时 3 秒", level=logging.INFO)
    check("INFO 不受影响", flt.filter(info) is True)
    flt.window = 0.01
    time.sleep(0.05)
    fourth = make_record("好友列表读取失败：连不上 NapCat（http://127.0.0.1:3000）：<urlopen error [WinError 10061]>")
    check("过了窗口再说一次", flt.filter(fourth) is True)
    check("合并数量写进消息", "已合并" in str(fourth.msg), str(fourth.msg))

    print("== 带参数的告警合并后不能丢参数（以前会变成字面 %s）==")
    arg_filter = ThrottleFilter(window=60)
    one = make_record("后台任务 %s 耗时 %.1f 秒", args=("记忆整理", 2.5))
    check("带参告警第一条放行", arg_filter.filter(one) is True)
    check("带参告警渲染正常", one.getMessage() == "后台任务 记忆整理 耗时 2.5 秒", one.getMessage())
    dup = make_record("后台任务 %s 耗时 %.1f 秒", args=("记忆整理", 9.9))
    check("同类带参告警被吞", arg_filter.filter(dup) is False)
    arg_filter.window = 0.01
    time.sleep(0.05)
    again = make_record("后台任务 %s 耗时 %.1f 秒", args=("记忆整理", 7.1))
    check("过窗口再放行", arg_filter.filter(again) is True)
    shown = logging.Formatter("%(message)s").format(again)
    check("合并提示在", "已合并" in shown, shown)
    check("参数没被丢掉（有任务名）", "记忆整理" in shown, shown)
    check("参数没被丢掉（有秒数）", "耗时 7.1 秒" in shown, shown)
    check("没有留下字面 %s", "%s" not in shown and "%.1f" not in shown, shown)

    print("== 同一条记录被两个 handler 各问一遍时，只能算一次 ==")
    two = ThrottleFilter(window=60)
    twice_filter = [two, two]           # 模拟控制台 + 文件两个 handler 共用一套判定
    first_round = make_record("后台任务 %s 耗时 %.1f 秒", args=("整理记忆", 3.0))
    for f in twice_filter:
        f.filter(first_round)
    second_round = make_record("后台任务 %s 耗时 %.1f 秒", args=("整理记忆", 3.0))
    verdicts = [f.filter(second_round) for f in twice_filter]
    check("两遍结论一致（都吞）", verdicts == [False, False], str(verdicts))
    check("同一轮只记一次被吞", two._suppressed == {"deepseek_qq.brain|30|后台任务 整理记忆 耗时 #.# 秒": 1},
          str(two._suppressed))
    two.window = 0.01
    time.sleep(0.05)
    third = make_record("后台任务 %s 耗时 %.1f 秒", args=("整理记忆", 8.8))
    for f in twice_filter:
        f.filter(third)
    tail = logging.Formatter("%(message)s").format(third)
    check("尾巴只有一条合并提示", tail.count("已合并") == 1, tail)
    check("合并数说的是 1 条", "已合并 1 条" in tail, tail)

    print("== NapCat 掉线退避（不再每个任务撞一次 socket）==")
    client = OneBotClient("http://127.0.0.1:59999", "", timeout=2)
    t0 = time.perf_counter()
    try:
        client.call("get_status", {})
        check("连不上要报错", False, "居然没报错")
    except OneBotError as exc:
        first_cost = time.perf_counter() - t0
        check("连不上会抛 OneBotError", "连不上" in str(exc), str(exc)[:60])
        check(f"第一次真的去连了（{first_cost*1000:.0f}ms）", first_cost > 0.05)
    check("已进入退避状态", client.offline is True)
    t0 = time.perf_counter()
    try:
        client.call("send_private_msg", {"user_id": 1, "message": "x"})
        check("退避期也要报错", False)
    except OneBotError as exc:
        cost = time.perf_counter() - t0
        check(f"退避期立刻返回（{cost*1000:.1f}ms，不再撞 socket）", cost < 0.05, f"{cost:.3f}s")
        check("错误说明是掉线中", "掉线中" in str(exc), str(exc)[:40])

    print("== 拟人延迟（原来 40 字要等 8 秒）==")
    cfg_h = {"read_delay_seconds": 0.5, "chars_per_second": 14.0, "max_delay_seconds": 3.5,
             "slow_reply_chance": 0.0, "min_delay_seconds": 0.8, "hard_cap_seconds": 6.0}
    delays = [compute_typing_delay("好" * 40, {"energy": 0.6, "valence": 0.1}, datetime(2026, 10, 27, 15, 0), cfg_h)
              for _ in range(30)]
    check(f"40 字回复延迟 ≤3.5s（中位 {sorted(delays)[15]:.1f}s）", max(delays) <= 3.6, str(max(delays)))
    check("40 字延迟中位 ≤3.5s", sorted(delays)[15] <= 3.5, str(sorted(delays)[15]))
    long_delays = [compute_typing_delay("好" * 200, {"energy": 0.6, "valence": 0.1}, datetime(2026, 10, 27, 15, 0), cfg_h)
                   for _ in range(10)]
    check("长文本也被上限兜住", max(long_delays) <= 3.6, str(max(long_delays)))

    print("== 慢任务不卡调度器 ==")
    class Stub:
        pass

    stub = Stub()
    stub._game_mode_skip = lambda name: False   # 游戏模式闸门（真身有，这里给个空实现）
    stub._last = {}
    stub._running = set()
    stub._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="test")
    ran: list[str] = []

    def slow() -> None:
        time.sleep(0.4)
        ran.append("done")

    t0 = time.perf_counter()
    Scheduler._run_bg(stub, "mind", datetime.now(), 60, slow)
    submit_cost = time.perf_counter() - t0
    check(f"提交立刻返回（{submit_cost*1000:.0f}ms）", submit_cost < 0.05, f"{submit_cost:.3f}s")
    Scheduler._run_bg(stub, "mind", datetime.now(), 0, slow)  # 上一轮还没跑完
    check("同一任务不会叠加", "mind" in stub._running)
    time.sleep(0.6)
    check("后台真的跑了", ran == ["done"], str(ran))
    check("跑完释放标记", "mind" not in stub._running)
    stub._pool.shutdown(wait=False)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"加固回归测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
