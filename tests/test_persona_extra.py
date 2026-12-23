# -*- coding: utf-8 -*-
"""2026-11-06 修「extra 整块塞进提示词、绕过三道闸」的守护测试。

要证的四件事：
1. extra 拆块之后，【此刻】仍然是最后一块（前缀缓存全靠这个）；
2. 不许冒出【其他】大块（它排末尾，会把【此刻】顶走）；
3. 拆块不等于丢信息 —— extra 里每句都还在；
4. 拆块之后闸门真的管得着它：重复的行被去重、超长时会被削。

第 1~3 条是"没改坏"，第 4 条才是这次修的目的。
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import prompt_lite  # noqa: E402
from deepseek_qq.persona import (  # noqa: E402
    _split_extra_blocks,
    build_system_prompt,
    load_persona,
)

PASS = 0
FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


def section_of(prompt: str, name: str) -> str:
    """取 prompt 里【name】那一块正文（到最后一块为止）。"""
    head = f"【{name}】"
    if head not in prompt:
        return ""
    body = prompt.split(head, 1)[1]
    for line_head in ("\n【",):
        idx = body.find(line_head)
        if idx >= 0:
            body = body[:idx]
    return body


def main() -> int:
    persona = load_persona((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json"))
    state: dict = {}
    now = datetime(2026, 11, 6, 17, 30)

    extra = (
        "对方这句话的核心：问那个东西是什么\n语用：在陈述，问题类型：问事物\n"
        "【人脑式总控·owner】\n- 注意焦点：当前说话人；被@=否\n- 这轮主要对：owner\n"
        "【这一轮先想清楚】\n- 对方这句话的意图：question\n- 这一轮目标：先接住当前这句话\n"
        "【你这时候用得上的本事】\n- 追更卡：先看看 UP 主有没有更新\n"
        "【你写过的日记】\n11-06：今天有点闷\n"
    )
    plain = build_system_prompt(persona, state, None, now, mode="chat")
    with_extra = build_system_prompt(persona, state, None, now, mode="chat", extra=extra)

    print("== [1] 拆块后结构没坏")
    check("【此刻】还在最后",
          with_extra.rstrip().rfind("【此刻】") > with_extra.rfind("【关系】"),
          with_extra[-80:])
    check("没有冒出【其他】大块", "【其他】" not in with_extra)
    check("大块顺序没被 extra 打乱",
          [n for n in prompt_lite.ORDER if f"【{n}】" in with_extra]
          == sorted([n for n in prompt_lite.ORDER if f"【{n}】" in with_extra],
                    key=prompt_lite.ORDER.index))

    print("== [2] 信息一句都不少")
    for word in ("问那个东西是什么", "被@=否", "先接住当前这句话", "追更卡", "今天有点闷"):
        check(f"含「{word}」", word in with_extra)

    print("== [3] 各归各位（不许全堆成一块）")
    check("语用结论进【关系】", "问那个东西是什么" in section_of(with_extra, "关系"))
    check("人脑总控进【关系】", "被@=否" in section_of(with_extra, "关系"))
    check("能力卡进【说话】", "追更卡" in section_of(with_extra, "说话"))
    check("日记进【记忆】", "今天有点闷" in section_of(with_extra, "记忆"))

    print("== [4] 闸门真的管得着 extra（这次修的目的）")
    # 4.1 去重：两块里写了同一行，只该留一次（以前 extra 整块塞、merge 看不见里面）
    dup_line = "- 这一轮目标：先接住当前这句话，别答非所问"
    dup_extra = (
        "【这一轮先想清楚】\n" + dup_line + "\n"
        "【补充说明】\n" + dup_line + "\n"
    )
    deduped = build_system_prompt(persona, state, None, now, mode="chat", extra=dup_extra)
    check("跨块重复的行只出现一次", deduped.count(dup_line) == 1,
          str(deduped.count(dup_line)))

    # 4.2 总长闸：塞一大段，不许无脑堆到超过 max_chars
    conf = prompt_lite._cfg()
    max_chars = int(conf.get("max_chars") or 0)
    fat = "【这一轮先想清楚】\n" + "\n".join(
        f"- 第{i}条啰嗦的补充说明，全都是重复意思的废话" for i in range(400)
    )
    fat_prompt = build_system_prompt(persona, state, None, now, mode="chat", extra=fat)
    check(f"总长不超闸（{len(fat_prompt)} ≤ {max_chars}）",
          len(fat_prompt) <= max_chars or max_chars == 0, f"max_chars={max_chars}")
    check("超长时【此刻】仍压在最末", fat_prompt.rstrip().endswith("。"), fat_prompt[-40:])
    check("不是靠砍光 extra 来过关", "第0条啰嗦的补充说明" in fat_prompt)

    print("== [5] _split_extra_blocks 本身")
    blocks = _split_extra_blocks("没标题的一段\n继续\n【有标题】\n正文")
    check("切成两块", len(blocks) == 2, str(len(blocks)))
    check("没标题的补【补充说明】", blocks[0].startswith("【补充说明】"), blocks[0][:20])
    check("有标题的原样保留", blocks[1].startswith("【有标题】"), blocks[1][:20])
    check("空输入返回空表", _split_extra_blocks("   ") == [])

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())