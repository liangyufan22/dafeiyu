# -*- coding: utf-8 -*-
"""状态话术：查表 + 随机 + 禁止连续重复。

为什么查表而不是生成：
    状态只有 3-5 种。让模型每次自由写，它必然收敛到最省 token 的那一句——
    这就是「我这个写得有点问题，在修」原样发了 15 次的机制。
    查表则短、可控、不会带出"步骤/文件/回滚/只读"这些词。

用法：
    from .state_lines import pick
    send(pick("fixed"))      # -> "弄好了" / "行了" / "搞定了"（不会连续重复）
"""

from __future__ import annotations

import random

POOL: dict[str, list[str]] = {
    # 在改东西
    "fixing": ["弄着呢", "在改了", "还差点", "快好了", "卡了一下"],
    # 改完了
    "fixed": ["弄好了", "行了", "好了", "搞定了"],
    # 没弄成
    "failed": ["没弄成", "不行，换个法子", "先放着吧"],
    # 累了
    "tired": ["我眯一会儿", "眼皮打架了", "先躺一下"],
    # 刚醒
    "woke": ["醒了", "我起来了", "刚醒"],
}

_last: dict[str, str] = {}


def pick(kind: str, rng: random.Random | None = None) -> str:
    """随机选一条，但绝不和上一次同一条（IBM Watson response variations 的规范）。"""
    pool = POOL.get(kind) or ["嗯"]
    if len(pool) == 1:
        return pool[0]
    chooser = rng or random
    prev = _last.get(kind)
    candidates = [x for x in pool if x != prev] or pool
    choice = chooser.choice(candidates)
    _last[kind] = choice
    return choice


def reset() -> None:
    _last.clear()


# ---------------------------------------------------------------- 自测
if __name__ == "__main__":
    import itertools

    ok = True

    def check(name: str, cond: bool, extra: str = "") -> None:
        global ok
        print(("  PASS  " if cond else "  FAIL  ") + name + (f"  {extra}" if extra else ""))
        ok = ok and cond

    print("== 不连续重复 ==")
    reset()
    seq = [pick("fixing") for _ in range(40)]
    same = sum(1 for a, b in zip(seq, seq[1:]) if a == b)
    check("40 次里没有相邻重复", same == 0, f"相邻重复 {same} 次")

    print("== 每种都有多条可选 ==")
    for kind in POOL:
        check(f"{kind} 池子 >=2 条", len(POOL[kind]) >= 2, str(len(POOL[kind])))

    print("== 未知类型有兜底 ==")
    check("未知 kind 不崩", pick("不存在的类型") in ("嗯",))

    print("== 不带技术词 ==")
    BAD = ("步", "文件", "回滚", "只读", "程序", "代码", "日志", "模型", "重试")
    bad = [w for kind in POOL for w in POOL[kind] if any(b in w for b in BAD)]
    check("所有话术都不含技术词", not bad, str(bad))

    print("== 长度都 <= 8 字 ==")
    long = [w for kind in POOL for w in POOL[kind] if len(w) > 8]
    check("没有超过 8 字的", not long, str(long))

    print()
    print("状态话术自测：" + ("全部通过 [OK]" if ok else "有失败"))
    raise SystemExit(0 if ok else 1)
