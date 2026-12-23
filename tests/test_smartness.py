# -*- coding: utf-8 -*-
"""她"变蠢"的回归守护：记忆不许照念、不许复读、示例必须在提示词里。

证据（2026-10-28 晚，真实聊天记录）：
- 「对了，阿明爱用「换了个新大脑」这种说法逗大肥鱼，说她变聪明了」
  → 随机挑记忆 + 兜底直接贴原文，第三人称笔记被当她的心声念出来；
- 「你先跟我说清楚」连着说了三遍 → 原地绕圈。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain_reply import BrainReplyMixin  # noqa: E402
from deepseek_qq.memory_bank import MemoryBank  # noqa: E402
from deepseek_qq.persona import build_system_prompt, load_persona  # noqa: E402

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


class Stub:
    persona = {"name": "大肥鱼"}
    _memory_to_first_person = BrainReplyMixin._memory_to_first_person


def main() -> int:
    stub = Stub()

    print("== 记忆转述：第三人称笔记要变成第一人称 ==")
    got = stub._memory_to_first_person("阿明爱用「换了个新大脑」这种说法逗大肥鱼，说她变聪明了")
    check("不再出现「大肥鱼」当第三者", "大肥鱼" not in got, got)
    check("换成了我", "我" in got, got)

    check("念笔记特征的丢掉", stub._memory_to_first_person("记忆里写着：他喜欢喝冰美式") == "")
    check("纯第三人称的丢掉", stub._memory_to_first_person("他工作很忙，他每天加班到很晚") == "")
    check("空的自认丢弃", stub._memory_to_first_person("   ") == "")
    keep = stub._memory_to_first_person("我在图书馆坐了一下午，效率还行")
    check("本来就是人话的原样留着", "图书馆" in keep, keep)

    print("== 代码：不许再随机挑记忆 + 贴原文兜底 ==")
    src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
    check("按相关度召回（不再 random.choice 全库）", "bank.search(query" in src)
    check("没有相关记忆就不说", "没有相关的就别硬凑" in src)
    check("兜底为空字符串（说不出就不发）", '""),' in src or ',\n                "",' in src)
    check("转述后还要过一遍人话闸", "_memory_to_first_person(str(followup" in src)

    print("== 提示词：示例和两条新规矩真的进去了 ==")
    # ⚠️ 人格卡在项目根（bot.persona_file 相对项目根），不是 data/persona.json：
    # 拿猜的路径调 load_persona，文件不存在时它会**当场写一份"小深"默认人格**覆盖现场。
    persona = load_persona((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json"))
    bank = MemoryBank(ROOT / "data")
    sp = build_system_prompt(persona, {"owner_name": "阿明", "owner_qq": 100010001},
                             bank, datetime(2026, 10, 28, 21, 0), query="在干嘛")
    check("有示例对话（他：今天好累）", "他：今天好累" in sp)
    check("有反例（不要：首先要注意休息）", "不要：首先要注意休息" in sp)
    check("写明记忆是第三人称笔记", "记忆是**你写的笔记**" in sp)
    check("写明别复读同一句", ("同一句话别连着说两遍" in sp) or ("同一句话不要连说两遍" in sp))
    check("提示词没膨胀太多（<2 万字符）", len(sp) < 20000, str(len(sp)))

    print("== 群聊判断仍走模型（别退回词表）==")
    judge_src = (ROOT / "deepseek_qq" / "group_judge.py").read_text(encoding="utf-8")
    check("judge 用模型", "llm.chat(" in judge_src)
    check("有缓存避免重复烧钱", "CACHE_TTL" in judge_src)

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
