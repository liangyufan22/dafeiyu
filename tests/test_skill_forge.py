# -*- coding: utf-8 -*-
"""能力卡自造通路测试：草稿 → 自检 → 挂上/撤掉。

这条线的风险不是"写不出卡"，而是**挂上一张半成品**——她会照着一段坏提示词瞎做。
所以重点守三件事：没自检不许 enabled、自检不过要真的删掉、造卡失败不许影响聊天。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import skillkit  # noqa: E402
from deepseek_qq.skill_forge import SkillForge  # noqa: E402
from deepseek_qq.skillkit import SkillKit  # noqa: E402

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


GOOD = {
    "id": "weather-tip",
    "name": "出门提醒",
    "desc": "他问天气时提醒他带伞",
    "keywords": ["会不会下雨", "带伞", "天气怎么样"],
    "min_hits": 1,
    "modes": ["chat"],
    "prompt": "他问天气的时候，你先看他说的是哪天，再告诉他会不会下雨；要是可能下雨，就顺口提一句带伞，别唠叨第二遍。",
}

BAD = {
    "id": "vague-thing",
    "name": "什么都行",
    "desc": "太泛的卡",
    "keywords": ["功能"],
    "prompt": "帮忙看看。",
}


class FakeLLM:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls: list[dict] = []

    def chat(self, messages, **kwargs):
        self.calls.append({"messages": messages, "kwargs": kwargs})
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def make(tmp: Path) -> tuple[SkillKit, SkillForge]:
    kit = SkillKit(tmp / "skills")
    forge = SkillForge(kit, cfg=None, root=tmp)
    return kit, forge


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="skill_forge_"))

    print("\n一、草稿：落盘但不挂载")
    kit, forge = make(tmp / "draft")
    made = forge.draft(GOOD)
    check("草稿要 ok", made.get("ok") is True, str(made)[:120])
    check("id 对", made.get("id") == "weather-tip", str(made))
    card = kit.get("weather-tip")
    check("卡存在", card is not None)
    check("草稿是关着的", card is not None and card.enabled is False)
    check("草稿不参与拼装", kit.assemble("会不会下雨") == "", repr(kit.assemble("会不会下雨")))
    check("落盘文件在", (tmp / "draft" / "skills" / "weather-tip" / "skill.json").exists())
    data = json.loads((tmp / "draft" / "skills" / "weather-tip" / "skill.json").read_text(encoding="utf-8"))
    check("config 标了来源", (data.get("config") or {}).get("source") == "self", str(data.get("config")))
    check("config 记了为什么", bool((data.get("config") or {}).get("why")))
    check("自己造的卡能被认出来", [s.id for s in forge.mine()] == ["weather-tip"], str(forge.mine()))

    print("\n二、自检 + 挂上")
    report = forge.selftest("weather-tip")
    check("自检通过", report.get("ok") is True, str(forge.failed(report)))
    check("自检带 check 明细", len(report.get("checks") or []) >= 10, str(len(report.get("checks") or [])))
    check("有『能被一句话命中』这条", any(c["check"] == "能被一句话命中" for c in report["checks"]))
    pub = forge.publish("weather-tip")
    check("挂上要 ok", pub.get("ok") is True, str(pub)[:140])
    check("挂上后 enabled", kit.get("weather-tip").enabled is True)
    block = kit.assemble("明天会不会下雨啊")
    check("现在能拼出来", "带伞" in block, repr(block)[:80])

    print("\n三、烂卡：自检不过 + 自动撤掉")
    kit2, forge2 = make(tmp / "bad")
    bad = forge2.draft(BAD)
    check("烂卡也能写落成草稿", bad.get("ok") is True, str(bad)[:120])
    rep = forge2.selftest("vague-thing")
    check("自检不通过", rep.get("ok") is False)
    failed = forge2.failed(rep)
    check("指出了关键词太少", any("关键词" in f for f in failed), str(failed))
    check("指出了关键词太泛", any("大词" in f for f in failed), str(failed))
    check("指出了 prompt 太短", any("prompt 长度" in f for f in failed), str(failed))
    pub = forge2.publish("vague-thing")
    check("没过不许挂", pub.get("ok") is False, str(pub)[:120])
    check("还是关着的", kit2.get("vague-thing").enabled is False)
    back = forge2.rollback("vague-thing", why="自检没过")
    check("撤掉草稿", back.get("ok") is True and back.get("removed") is True, str(back))
    check("目录被删了", not (tmp / "bad" / "skills" / "vague-thing").exists())
    check("kit 里也没了", kit2.get("vague-thing") is None)

    print("\n四、id 冲突 / 上限")
    kit3, forge3 = make(tmp / "clash")
    # 先放一张不是我造的卡（相当于手写的那三张内置卡），占住 id
    kit3.create("bili-follow", {
        "id": "bili-follow", "name": "B站追更", "desc": "手写的",
        "keywords": ["追更", "更新了"], "prompt": "他说追更的时候，看看他追的 UP 主有没有新视频，有就顺口说一句。",
    })
    clash = forge3.draft({"id": "bili-follow", "name": "x", "keywords": ["a", "b", "c"], "prompt": "x" * 60})
    check("占别人 id 要拒", clash.get("ok") is False, str(clash)[:120])
    check("手写卡没被我造的覆盖", "追更" in (kit3.get("bili-follow").prompt or ""))
    forge3.cfg = SimpleNamespace(get=lambda key, default=None: {"max_cards": 2} if key == "bot.skillkit.forge" else default)
    check("上限读得到", forge3.max_cards() == 2, str(forge3.max_cards()))
    for i in range(3):
        forge3.draft({
            "id": f"cap-{i}", "name": f"卡{i}", "keywords": ["甲", "乙", "丙"],
            "prompt": "他提到甲的时候，先确认是哪个甲，再说乙和丙的关系，别下结论。" + "嗯" * (i + 1),
        })
    check("超过上限就拒", forge3.draft({
        "id": "cap-x", "name": "多出来的", "keywords": ["丁", "戊", "己"], "prompt": "x" * 60,
    }).get("ok") is False, str(len(forge3.mine())))

    print("\n五、一步到位 forge()")
    kit5, forge5 = make(tmp / "forge")
    llm = FakeLLM(json.dumps(GOOD, ensure_ascii=False))
    out = forge5.forge(llm, "他问天气的时候提醒我带伞")
    check("forge 成功", out.get("ok") is True, str(out)[:160])
    check("prompt 三次调用参数对", llm.calls and llm.calls[0]["kwargs"].get("json_mode") is True, str(llm.calls[:1])[:120])
    check("挂上了", kit5.get("weather-tip").enabled is True)
    check("记录写了一条", forge5.attempts()[0].get("ok") is True, str(forge5.attempts()[:1]))
    check("记录里带原话", "天气" in (forge5.attempts()[0].get("description") or ""))

    bad_llm = FakeLLM(json.dumps(BAD, ensure_ascii=False))
    kit6, forge6 = make(tmp / "forge_bad")
    out = forge6.forge(bad_llm, "随便加个啥")
    check("烂卡 forge 失败", out.get("ok") is False, str(out)[:160])
    check("失败带 failed 列表", isinstance(out.get("failed"), list) and out["failed"], str(out)[:160])
    check("烂卡没留在盘上", kit6.get("vague-thing") is None)
    check("记录写的是失败", forge6.attempts()[0].get("ok") is False, str(forge6.attempts()[:1]))

    kit7, forge7 = make(tmp / "forge_nojson")
    out = forge7.forge(FakeLLM("我想想啊，这个卡应该叫天气提醒"), "天气")
    check("模型不吐 JSON 就放弃", out.get("ok") is False and "JSON" in (out.get("error") or ""), str(out)[:140])
    check("没造出半张卡", forge7.mine() == [])

    kit8, forge8 = make(tmp / "forge_boom")
    out = forge8.forge(FakeLLM(RuntimeError("中转站 502")), "天气")
    check("模型炸了也不抛", out.get("ok") is False, str(out)[:140])
    check("炸了也留记录", bool(forge8.attempts()))

    print("\n六、JSON 抠取（模型爱夹带解释）")
    kit9, forge9 = make(tmp / "fence")
    wrapped = "好的，这是卡：\n```json\n" + json.dumps(GOOD, ensure_ascii=False) + "\n```\n需要我再改吗？"
    out = forge9.forge(FakeLLM(wrapped), "天气")
    check("夹带也能抠出来", out.get("ok") is True, str(out)[:140])

    print("\n七、接进她的自我加功能（_forge_skill）")
    from deepseek_qq.brain_handlers import BrainHandlersMixin
    tmp7 = Path(tempfile.mkdtemp(prefix="forge_wire_"))
    old_kit = skillkit._DEFAULT_KIT
    try:
        skillkit._DEFAULT_KIT = SkillKit(tmp7 / "skills")
        stub = SimpleNamespace(
            cfg=SimpleNamespace(get=lambda key, default=None: default),
            llm=FakeLLM(json.dumps(GOOD, ensure_ascii=False)),
        )
        out = BrainHandlersMixin._forge_skill(stub, "他问天气提醒带伞")
        check("stub 也能造出卡", out.get("ok") is True, str(out)[:140])
        check("真挂进默认 kit", skillkit._DEFAULT_KIT.get("weather-tip") is not None)
        bad_stub = SimpleNamespace(
            cfg=SimpleNamespace(get=lambda key, default=None: default),
            llm=FakeLLM("不会"),
        )
        out2 = BrainHandlersMixin._forge_skill(bad_stub, "随便")
        check("造不出来只回错误不抛", out2.get("ok") is False, str(out2)[:120])
    finally:
        skillkit._DEFAULT_KIT = old_kit

    print("\n八、造卡开关")
    kit10, forge10 = make(tmp / "off")
    forge10.cfg = SimpleNamespace(get=lambda key, default=None: {"enabled": False} if key == "bot.skillkit.forge" else default)
    check("开关关着就不造", forge10.enabled() is False)
    out = forge10.forge(FakeLLM(json.dumps(GOOD)), "天气")
    check("关着时 forge 直接拒", out.get("ok") is False and "开关" in (out.get("error") or ""), str(out)[:120])

    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(tmp7, ignore_errors=True)

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())