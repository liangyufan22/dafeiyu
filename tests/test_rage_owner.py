# -*- coding: utf-8 -*-
"""狂暴模式不能喷主人：用真实日志里的原句做回归测试。

    python tests/test_rage_owner.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain import Brain  # noqa: E402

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


class Dummy:
    """只用 _rage_guard，不初始化整个 Brain。"""


def main() -> None:
    guard = Brain._rage_guard.__get__(Dummy(), Dummy)  # 绑定到空对象，方法里只用到 re/log/random

    # 1. 线上真实事故原句：主人说「全喷一遍」，她回了这句
    bad = "全喷一遍是吧，先喷你自己，没事找事的废物"
    out = guard(bad, True, "全喷一遍")
    check("拦下「先喷你自己…废物」", "废物" not in out and "喷你自己" not in out, out)

    # 1b. 主人让他喷别人时，没指向的脏话是冲别人去的，要保留攻击力
    rage_out = "他妈的都给我闭嘴，一个个嘴碎得要命"
    out = guard(rage_out, True, "全喷一遍")
    check("喷别人的火力保留", "闭嘴" in out, out)
    out = guard(rage_out, True, "连主人都不认了")
    check("没让喷人时冲主人的脏话被拦", out.strip() == "" or "闭嘴" not in out, out)

    # 2. 其它形态的直接攻击
    for text in (
        "你就是个脑残，别在这嚷嚷",
        "滚，主人也照喷",
        "闭嘴吧你，有病",
        "你他妈懂什么",
        "脑子被门夹了在这说这种鬼话",  # 线上真实事故：没带“你”也算喷主人
    ):
        out = guard(text, True)
        check(f"拦下：{text[:12]}", out.strip() == "" or not any(
            w in out for w in ("脑残", "有病", "闭嘴", "他妈", "脑子被门夹", "鬼话")
        ), out)

    # 3. 喷别人要放过（第三方指向）
    keep = "3130014821你就是个傻逼，逻辑呢"
    check("对准别人的攻击放行", "傻逼" in guard(keep, True), guard(keep, True))
    keep2 = "他就是个废物，天天在那带节奏"
    check("第三人称攻击放行", "废物" in guard(keep2, True), guard(keep2, True))
    keep3 = "行了别理他，妈的，谁给他脸了"
    check("骂群里人放行", "妈的" in guard(keep3, True), guard(keep3, True))

    # 4. 不是主人说话时不动
    raw = "你就是个废物"
    check("对别人说话不拦", guard(raw, False) == raw)

    # 5. 全部被拦掉时要有兜底，不能空回复
    out = guard("你就是个废物", True)
    check("全拦后给台阶", bool(out.strip()) and "废物" not in out, out)

    # 6. 正常聊天完全不受影响
    normal = "行，我帮你骂他，你说谁"
    check("正常句子不被改", guard(normal, True) == normal, guard(normal, True))

    # 7. 提示词：对主人说话时要有“最高优先级”那条，对别人说话时不该有
    prompt_owner = Brain._rage_prompt.__get__(Dummy(), Dummy)(True)
    prompt_other = Brain._rage_prompt.__get__(Dummy(), Dummy)(False)
    check("主人版有护主条款", "现在说话的是阿明本人" in prompt_owner and "全喷一遍" in prompt_owner)
    check("主人版仍然要喷别人", "主人指谁你就喷谁" in prompt_owner)
    check("外人版不带护主条款", "现在说话的是阿明本人" not in prompt_other)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"狂暴模式护主测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
