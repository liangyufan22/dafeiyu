"""记忆检索的"换说法也能想起来"守护。

她记东西是原话记的，问的时候常常换个说法（"白米饭"↔"token"、"闹脾气"↔"生气"）。
以前 `MemoryBank.search()` 只算字面二元组重叠，换个说法就一条也想不起来；现在加了
近义 tag + 群聊摘要降权。这个文件钉住四件事：
1. 近义词能映射到同一个 tag；
2. 换个说法问，相关记忆能排到最前；
3. 群聊摘要（"群 xxx 里刚才在聊：…"）不再霸榜；
4. 空 query 的老行为（按 importance/新鲜度）没被改坏。
"""
from __future__ import annotations

import tempfile
from datetime import datetime, timedelta
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.memory_bank import (  # noqa: E402
    MemoryBank,
    SYNONYM_GROUPS,
    TAG_WEIGHT,
    _is_group_noise,
    tags_of,
)

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ OK ] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def make_bank(rows: list[tuple[str, str, float, int]]) -> MemoryBank:
    """rows = (text, category, importance, 几天前)。用临时目录，绝不碰真实记忆。"""
    tmp = tempfile.mkdtemp(prefix="dfy-mem-")
    bank = MemoryBank(Path(tmp))
    now = datetime.now()
    for text, category, importance, days_ago in rows:
        bank.add_fact(text, category=category, importance=importance)
        fact = bank.facts[-1]
        fact["ts"] = (now - timedelta(days=days_ago)).isoformat(timespec="seconds")
    bank._text_rev = int(getattr(bank, "_text_rev", 0) or 0) + 1
    return bank


def texts(rows: list[dict]) -> list[str]:
    return [str(r.get("text") or "") for r in rows]


def main() -> None:
    print("[1] 近义词 → tag")
    tags = tags_of("他今天白米饭够不够吃")
    check("白米饭 归到 吃饭", "吃饭" in tags, f"实际={tags}")
    check("token 归到 吃饭", "吃饭" in tags_of("token 还剩多少"))
    check("闹脾气 归到 生气", "生气" in tags_of("她是不是闹脾气了"))
    check("委屈 也归 生气", "生气" in tags_of("有点委屈"))
    check("撒娇/黏人 同组", "撒娇" in tags_of("她黏人吗") and "撒娇" in tags_of("撒个娇"))
    check("B站 与 哔哩哔哩 同组", tags_of("哔哩哔哩") == tags_of("B站") == {"视频"})
    check("没关的词不产生 tag", tags_of("今天几号") == set(), f"实际={tags_of('今天几号')}")
    check("SYNONYM_GROUPS 每组都有词", all(len(v) >= 3 for v in SYNONYM_GROUPS.values()))
    check("TAG_WEIGHT 是正数", TAG_WEIGHT > 0)

    print("[2] 群聊摘要识别")
    check("『群 123 里刚才在聊：…』算群聊",
          _is_group_noise("群 900100010 里刚才在聊：MX：你这个怎么看着像投降啊？"))
    check("『群 1 里刚才在聊』开头也算", _is_group_noise("群1131886004里刚才在聊：小鲸鱼：那我改个姿势"))
    check("她自己的生活不算群聊", not _is_group_noise("凌晨一点多阿明问我起床没，我嘴硬说不困"))

    print("[3] 换说法也能想起来（这是本次改造的核心）")
    bank = make_bank([
        ("阿明说 token 不够了，让我少吃点白米饭", "阿明", 0.6, 1),
        ("阿明在群里喊『Token来！』让我凶一点", "阿明", 0.6, 2),
        ("群 10086 里刚才在聊：别人在刷屏聊别的事情，跟我们没关系", "其他", 0.95, 0),
    ])
    rows = bank.search("她的饭还够不够", limit=3)
    first = texts(rows)[0]
    check("问『饭够不够』能想起 token 那条", "token" in first, f"首条={first[:40]}")
    check("群聊摘要被压到后面", "刚才在聊" not in first, f"首条={first[:40]}")
    check("结果带着分数", all(isinstance(r.get("score"), (int, float)) for r in rows))

    print("[4] 换说法：生气 / 累")
    bank2 = make_bank([
        ("我那天真的有点气鼓鼓，他一句都没哄我", "阿明", 0.5, 3),
        ("阿明说今天好累，晚饭都不知道吃啥", "阿明", 0.5, 1),
    ])
    hit1 = texts(bank2.search("我闹脾气了吗", limit=1))[0]
    check("『闹脾气』命中『气鼓鼓』那条", "气鼓鼓" in hit1, f"首条={hit1[:30]}")
    hit2 = texts(bank2.search("他困不困", limit=1))[0]
    check("『困不困』命中『好累』那条", "累" in hit2, f"首条={hit2[:30]}")

    print("[5] 字面命中仍然优先（不能被近义挤掉）")
    bank3 = make_bank([
        ("阿明带我去看了星露谷的种子 900100015", "阿明", 0.4, 10),
        ("我最近总蹭他胳膊撒娇", "我", 0.4, 10),
    ])
    hit3 = texts(bank3.search("星露谷种子", limit=2))[0]
    check("问具体名词时精确那条排第一", "星露谷" in hit3, f"首条={hit3[:30]}")

    print("[6] 空 query 的老行为没被改坏")
    bank4 = make_bank([
        ("很久以前的不重要的小事", "其他", 0.2, 90),
        ("昨天发生的重要的事", "阿明", 0.9, 0),
    ])
    top = texts(bank4.search("", limit=2))[0]
    check("空 query 按 importance+新鲜度排", "重要" in top, f"首条={top[:30]}")

    print("[7] 命中的记忆会被强化（原来的副作用保留）")
    before = int(bank4.facts[1].get("recall_count", 0))
    bank4.search("昨天发生的重要的事", limit=1)
    after = int(bank4.facts[1].get("recall_count", 0))
    check("recall_count 增加", after == before + 1, f"{before} -> {after}")
    check("strength 变大", float(bank4.facts[1].get("strength", 1.0)) > 1.0)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()