"""接线守护：她主动开口时"手上得有料、不许报天气"这条线不能断。

对应 2026-11-07 阿明的两句话：
  「她老是说她现在的状态，还有天气这些」
  「基于B方案，给我一整套详细的方案」（P0/P1/P2 全落地）

这个文件守的是**接线**（不是 talk_material 自己的逻辑，那在 test_talk_material.py）：
1. 提示词里不再常驻天气，且明确要把话题落在"真接触过的具体事"上；
2. `_build_context()` 真的把由头塞进去、并且不再塞天气；
3. 出口两道闸（锚点 24h / 同一件事 24h）真的接在两条主动路径上；
4. 他回话时真的记了账（哪类由头他爱接）。
"""

from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import subsystems as S
from deepseek_qq import time_system  # noqa: E402
from deepseek_qq.persona import build_system_prompt, load_persona  # noqa: E402

PASS = 0
FAIL = 0
NOW = datetime(2026, 11, 7, 21, 0, 0)


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


def _src(rel: str) -> str:
    return __import__("_srchelper").combine(ROOT / "deepseek_qq" / rel)


def main() -> int:
    persona = load_persona((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json"))
    state = {"owner_name": "阿明", "owner_qq": 100010001}

    print("== 提示词不再常驻天气 ==")
    sp = build_system_prompt(persona, state, None, NOW, query="在干嘛")
    check("没有【今天】那块里的「天气：」", "天气：" not in sp)
    check("没有再写「不要每句都报天气」这种带关键词的否定句", "不要每句都报天气" not in sp)
    check("日期还在（背景没丢）", "2026年11月07日" in sp or "2026-11-07" in sp)

    print("== 真问到天气时才临时给 ==")
    state_w = dict(state, environment={"weather": {"text": "晴间多云", "temp": 25.2}})
    asked = build_system_prompt(persona, state_w, None, NOW, query="今天示例城市天气怎么样")
    # 注意：prompt_lite 会把小标题并进大块，所以只认"天气内容"，不认标题字面
    check("问到天气时给了真天气", "晴间多云" in asked, asked[-200:])
    check("没问就一个字都不给", "晴间多云" not in
          build_system_prompt(persona, state_w, None, NOW, query="在干嘛"))
    check("没查到天气时不硬编", "晴间多云" not in
          build_system_prompt(persona, state, None, NOW, query="今天天气怎么样"))

    print("== 时间只给一行背景 ==")
    hint = time_system.hint(NOW)
    check("时间提示里有钟点", "21:00" in hint)
    check("不再写「这个点通常困/刚下课」", "这个点通常" not in hint and "刚下课" not in hint)
    check("不再写「不要每条都主动汇报时间」", "不要每条都" not in hint)
    check("很短（≤60 字）", len(hint) <= 60, str(len(hint)))

    print("== 她自己想事情时：由头进上下文，天气不进 ==")
    mind_src = _src("mind.py")
    ctx_start = mind_src.index("def _build_context(")
    ctx_end = mind_src.index("def _owner_qq(")
    ctx = mind_src[ctx_start:ctx_end]
    check("_build_context 收了 talk_material 的由头", "talk_material.collect(" in ctx)
    check("挑完塞进 parts", "prompt_block(" in ctx)
    check("_build_context 里不再有示例城市天气", "示例城市天气" not in ctx)
    check("SYSTEM 要求落在具体的事上", "你今天真的接触过这些" in mind_src)
    check("SYSTEM 明令不许拿天气/状态当开场", "不许拿" in mind_src and "当开场" in mind_src)

    print("== 两条主动路径都过出口闸 ==")
    bm = _src("brain_mind.py")
    check("有 _proactive_dedupe", "def _proactive_dedupe(" in bm)
    check("mind_tick 那条路过了闸", "text = self._proactive_dedupe(text, now)" in bm)
    check("proactive_tick 那条路过了闸", "message = self._proactive_dedupe(message, now)" in bm)
    check("撞了就重写一次", "def _rewrite_proactive(" in bm)
    check("重写还撞就不发", "这次不发" in bm or "这次先不说" in bm)
    check("两条路都把由头塞进提示词", bm.count("_material_cards(") >= 2)
    check("两条路都记账", bm.count("_note_talk_material(") >= 3)

    print("== 出口闸的两把锁真的在 variety 里 ==")
    var = _src("variety.py")
    check("锚点 24h 冷却", "def anchor_used(" in var)
    check("同一件事 24h 冷却", "def topic_conflict(" in var)
    check("note 能记 anchor/kind/topics", all(k in var for k in ('"anchor"', '"kind"', '"topics"')))

    print("== 他回话了要记账（哪类由头他爱接）==")
    bh = _src("brain_handlers.py")
    check("主人回话时记了 note_owner_reply", "talk_material.note_owner_reply(" in bh)
    check("记账失败不许影响回复", bh.count("note_owner_reply(") == 1 and "except Exception" in bh)

    print("== 群友/好友那条线共用同一批素材 ==")
    fi = _src("friend_initiative.py")
    check("_share_box 改走 talk_material", "talk_material.collect(" in fi)
    check("取不到还能退回心里冒出来的念头", "thoughts" in fi.split("def _share_box(")[1][:2000])

    print("== 配置与控制台都有入口 ==")
    cfg_txt = ((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8")
    check("config.json 有 bot.talk_material", '"talk_material"' in cfg_txt)
    check("config.example.json 也有", '"talk_material"' in (ROOT / "config.example.json").read_text(encoding="utf-8"))
    srv = _src("server.py")
    check("/api/talk-material 登记进 EXTRA_GET", '"/api/talk-material",' in srv)
    check("有对应的处理函数", "def _talk_material_panel(" in srv)

    print("== 子系统表里有它 ==")
    sub = _src("subsystems.py")
    check("talk_material 已登记", '"talk_material"' in sub)
    check("voice_topics 已登记", '"voice_topics"' in sub)
    check("配置段已登记", "bot.talk_material" in S.config_keys())

    print("== 素材不许编（用原文）==")
    tmsrc = _src("talk_material.py")
    check("talk_material 不调模型", not re.search(r"\bllm\.|chat\(|prompt_openai", tmsrc))
    check("卡片带 anchor（供去重）", "anchor" in tmsrc)
    check("有 private 标记（私密素材不外流）", "private" in tmsrc)

    print()
    print(f"通过 {PASS} 项，失败 {FAIL} 项")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())