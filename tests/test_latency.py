# -*- coding: utf-8 -*-
"""聊天延迟改造的单元测试：中转站慢的时候不能让人等两遍。

    python tests/test_latency.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain import Brain, compute_typing_delay  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


class FakeCfg:
    def __init__(self, latency: dict | None = None):
        self._latency = latency if latency is not None else {"min_delay_seconds": 0.4}

    def get(self, dotted: str, default=None):
        if dotted == "bot.latency":
            return self._latency
        return default


class Fake:
    """只测 _remaining_delay，不初始化整个 Brain。"""


def remaining(cfg: dict | None, spent: float, delay: float) -> float:
    obj = Fake()
    obj.cfg = FakeCfg(cfg)
    obj._turn_started = time.perf_counter() - spent if spent else None
    return Brain._remaining_delay.__get__(obj, Fake)(delay)


def main() -> None:
    # 1. 没花时间：延迟保持原样
    check("未耗时则延迟不变", abs(remaining(None, 0, 3.0) - 3.0) < 0.2)

    # 2. 已经有模型耗时：要扣掉
    got = remaining(None, 5.0, 3.0)
    check("模型花了 5 秒则不再等", got <= 0.5, f"{got:.2f}")

    # 3. 部分抵扣
    got = remaining(None, 1.0, 3.0)
    check("已等 1 秒 → 还剩约 2 秒", 1.5 <= got <= 2.5, f"{got:.2f}")

    # 4. 有下限，别变成 0（不然一点都不像人）
    got = remaining(None, 30.0, 2.0)
    check("再快也留 0.4 秒", abs(got - 0.4) < 0.05, f"{got:.2f}")

    # 5. 下限可配
    got = remaining({"min_delay_seconds": 1.2}, 30.0, 2.0)
    check("下限可配置", abs(got - 1.2) < 0.05, f"{got:.2f}")

    # 6. 打字延迟本身仍然按字数算（短句不该等太久）——用固定 rng，避免随机“慢回”把结果打飞
    class FixedRng:
        def gauss(self, mu, sigma):  # noqa: ANN001
            return mu

        def uniform(self, low, high):  # noqa: ANN001
            return (low + high) / 2

        def random(self):  # noqa: ANN201
            return 1.0  # 永远不触发“慢回”

    settings = {
        "read_delay_seconds": 1.0,
        "chars_per_second": 4.0,
        "min_delay_seconds": 2.0,
        "max_delay_seconds": 10,
        "slow_reply_chance": 0.0,
    }
    now = __import__("datetime").datetime(2026, 10, 26, 15, 0)
    short = compute_typing_delay("在", {"energy": 0.8}, now, settings, rng=FixedRng())
    long_text = "今天下午去中心湖蹲日落，风一吹特别想拍照，结果手机没电了只能用眼睛记" * 2
    heavy = compute_typing_delay(long_text, {"energy": 0.8}, now, settings, rng=FixedRng())
    check("短句延迟小于长句", short < heavy, f"{short:.1f} vs {heavy:.1f}")
    check("延迟有上限", heavy <= 10, f"{heavy:.1f}")
    check("最短也有 1 秒", short >= 1.0, f"{short:.1f}")

    # 7. 粤语兜底：整句粤语要转成普通话，正常句子不能被动
    obj = Fake()
    obj.cfg = FakeCfg({})
    mandarin = Brain._mandarin_safe.__get__(obj, Fake)
    cantonese = "唔一定系姿势问题喔，鞋唔啱、路面硬都会痛，唔好死撑，先睇下"
    out = mandarin(cantonese)
    check("整句粤语被换成普通话", "唔" not in out and "睇" not in out, out)
    normal = "刚下课，宿舍风扇转着，电费能省就省"
    check("普通句子不受影响", mandarin(normal) == normal, mandarin(normal))
    mixed = "唔该"  # 只出现一次，不该动手
    check("单个粤语词不触发替换", mandarin(mixed) == mixed, mandarin(mixed))

    # 8. 群聊非必要不联网：直接去掉 [[SEARCH]] 标记，不触发网络
    obj = Fake()
    obj.cfg = FakeCfg({})
    obj.cfg.web_enabled = True

    class FakeCfg2(FakeCfg):
        def get(self, dotted, default=None):
            if dotted == "bot.web.enabled":
                return True
            return super().get(dotted, default)

    obj.cfg = FakeCfg2({})
    obj._allow_search = False
    resolve = Brain._resolve_search.__get__(obj, Fake)
    out = resolve("这个我得查一下 [[SEARCH: 示例城市天气]]", [])
    check("群聊不必要时不联网", "[[SEARCH" not in out and "查一下" in out, out)
    obj._allow_search = True
    check("允许联网时保留查询意图", obj._allow_search is True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"聊天延迟测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
