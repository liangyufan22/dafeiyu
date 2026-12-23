# -*- coding: utf-8 -*-
"""台词层测试（2026-11-19，Track A）。

角色卡不动；只验证“每轮给的样本/口头禅有预算”，以及鱼八股体检。
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import voice_profile as vp  # noqa: E402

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


def main() -> int:
    card = json.loads(((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json")).read_text(encoding="utf-8"))
    speech = card.get("speech") or {}
    check("角色卡口头禅仍是 23 条（没改鱼）", len(speech.get("catchphrases") or []) >= 20,
          str(len(speech.get("catchphrases") or [])))
    check("角色卡样例仍是 3 条（没改鱼）", len(speech.get("samples") or []) >= 3,
          str(len(speech.get("samples") or [])))

    now = datetime(2026, 11, 19, 12, 0)
    text = vp.render_speech(speech, {"chat": {"count": 100}}, now)
    check("口头禅只给 6 条", text.count("、") >= 5, text)
    # 用“常用语气”那一行核对：整包 23 条不可能全出现
    catch_line = next((ln for ln in text.splitlines() if ln.startswith("常用语气：")), "")
    present = [c for c in (speech.get("catchphrases") or []) if c in catch_line]
    check("没有整包塞口头禅", len(present) <= vp.CATCH_LIMIT, str(present))
    check("样例只给 1 条", len([s for s in (speech.get("samples") or []) if s in text]) <= 1, text)
    check("保留口吻参考标题", "口吻参考" in text, text)
    check("保留节奏规则", "说话的节奏：" in text, text)
    check("有反八股清单", "别把鱼味做成八股" in text, text)
    check("反八股包含三件套", "先接住—再撒娇—再反问" in text, text)
    check("反八股包含不是而是", "不是…而是" in text, text)
    check("长度不再像硬指标", "允许半句、3 字、长一句" in text, text)

    # 不同轮次给不同样本：至少两个日期不完全一样
    text2 = vp.render_speech(speech, {"chat": {"count": 101}}, datetime(2026, 11, 20, 13, 0))
    check("轮换不是每轮原样", text2 != text, "same")

    issues = vp.lint("不是我不想理你，而是鱼在忙。抱一下嘛，爸爸——鱼想你了。")
    check("抓到不是而是", "binary_contrast" in issues, str(issues))
    check("撒娇三件套不再当病", "catchphrase_stack" not in issues, str(issues))
    issues2 = vp.lint("诶嘿嘿……才没有很开心，就是尾巴不小心摇了两下")
    check("抓到样例复读", "sample_echo" in issues2, str(issues2))
    check("抓到身体小动作", "body_tic" in issues2, str(issues2))
    issues3 = vp.lint("首先要注意休息，其次可以听点音乐，希望能帮到你。")
    check("抓到 AI 模板", "ai_template" in issues3, str(issues3))
    check("正常一句话不误报", vp.lint("行，那我先吃口饭，等会儿再弄。") == [],
          str(vp.lint("行，那我先吃口饭，等会儿再弄。")))

    # 2026-11-20 Track B：GitHub 中文 35 条 + stop-slop + humanizer 的“删包装”原则。
    sample = "说实话，不是鱼不想理你，而是鱼在忙。抱一下嘛，爸爸——鱼想你了。"
    out = vp.repair(sample)
    check("删假坦诚", "说实话" not in out, out)
    check("鱼式不是而是只留肯定半句", "不是鱼不想" not in out and "鱼在忙" in out, out)
    check("撒娇三件套保留", "抱一下嘛" in out and "鱼想你了" in out, out)
    check("改写后体检清零", vp.lint(out) == [], str(vp.lint(out)))

    comfort = "我完全理解你的感受，这很正常，先抱抱你。允许自己难过一会儿，记得好好休息。"
    soft = vp.repair(comfort)
    check("通用安慰套话不出现",
          all(x not in soft for x in ("我完全理解", "这很正常", "先抱抱你", "允许自己难过", "记得好好休息")),
          soft)
    check("换成鱼式短反应",
          "鱼懂" in soft and "这不奇怪" in soft and "过来，抱一下" in soft, soft)
    check("安慰句改写后也清零", vp.lint(soft) == [], str(vp.lint(soft)))
    edge = vp.repair("我理解你的意思，你愿意的话，可以跟我说说")
    check("理解你的意思不切坏、不留断头逗号",
          "鱼明白你的意思" in edge and not edge.startswith("，"), edge)
    check("问句缺问号会被补上", vp.repair("你记得吧") == "你记得吧？"
          and "question_missing" in vp.lint("你记得吧"), repr(vp.repair("你记得吧")))
    _qs = ["你在干嘛呀", "怎么了", "你在哪", "你说呢", "真的假的"]
    check("常见问句都补问号", all(vp.repair(q) == q + "？" for q in _qs),
          repr([vp.repair(q) for q in _qs]))
    check("请求句不硬加问号", vp.repair("你管管我嘛") == "你管管我嘛",
          repr(vp.repair("你管管我嘛")))

    jargon = "说白了，底层逻辑就是对齐颗粒度，形成闭环。"
    plain = vp.repair(jargon)
    check("AI 黑话换成具体说法", "底层逻辑" not in plain and "颗粒度" not in plain, plain)
    check("保留句子骨架但去掉包装", plain == "原因就是把口径对上，收个尾。", plain)

    fishy = "鱼觉得这个很重要，鱼也说过，鱼还是那句话。"
    fixed = vp.repair(fishy)
    check("自称鱼只留两次", len(vp._FISH_PRONOUN.findall(fixed)) <= 2, fixed)
    check("第三次鱼变我", "我还是那句话" in fixed, fixed)

    noun_fish = "鱼缸里的鱼在游，鱼在鱼缸里。"
    check("鱼缸/鱼尾这类名词不误改", vp.repair(noun_fish) == noun_fish, vp.repair(noun_fish))

    quoted = "他说“底层逻辑要闭环”，我没听懂。"
    check("引号里的黑话不动", vp.repair(quoted) == quoted, vp.repair(quoted))

    check("正面样本进提示", "正面样本" in text and "先回具体那件事" in text, text)
    check("正面样本只给 2 条",
          len([b for b in vp.VOICE_BEATS if b in text]) <= 2, text)

    import random
    from deepseek_qq import outlet_polish as op
    shipped = op.polish(sample, rng=random.Random(0))
    check("气泡出口削掉假坦诚", "说实话" not in shipped, shipped)
    check("气泡出口保留撒娇三件套", "抱一下嘛" in shipped and "鱼想你了" in shipped, shipped)

    # 2026-11-22：词表抓不到“先接住—再解释—再反问”，加结构发现 + 第二遍模型改写。
    formula = "嗯，（扁了扁嘴）想过，所以我一直在等你下车那句。没回我，我就自己瞎想了一堆 你人是站着的吧，现在能好好说句到家了没？"
    check("结构层认出三件套", vp.needs_style_rewrite(formula), formula)
    check("结构层进 lint", "formula_stack" in vp.lint(formula), str(vp.lint(formula)))
    check("自然短句不误报", not vp.needs_style_rewrite("行，那我先吃口饭，等会儿再弄。"))
    check("带链接不硬改", not vp.needs_style_rewrite("看这个 https://example.com 嗯，（笑）你说呢？"))

    # 2026-11-23：主动消息专属模板「姐姐～ + 汇报 + 你最近忙啥 + 蹭蹭」。
    proactive_bad = "姐姐～鱼刚看完那个修车视频，你最近在忙啥呀，蹭蹭 (´-ω-`)"
    check("主动模板能被认出", vp.needs_proactive_rewrite(proactive_bad), proactive_bad)
    check("普通回话不按主动模板判", not vp.needs_style_rewrite(proactive_bad),
          str(vp.needs_style_rewrite(proactive_bad)))
    stripped = vp.strip_proactive_template(proactive_bad)
    check("确定性拆掉姐姐/忙啥/蹭蹭",
          stripped == "鱼刚看完那个修车视频", repr(stripped))
    check("只剩骨架时不算话",
          vp.strip_proactive_template("姐姐～你最近在忙啥呀，蹭蹭") == "")
    check("短骨架也认",
          vp.needs_proactive_rewrite("姐姐～蹭蹭"))
    check("没模型也不把纯模板放回去",
          vp.style_rewrite("姐姐～你最近在忙啥呀，蹭蹭", None, proactive=True) == "")
    check("只剩称呼和尾巴时按人防复读也不发",
          vp.vary_for_user("姐姐～蹭蹭", ["姐姐～蹭蹭", "姐姐～蹭蹭"]) == "")
    check("空开场认出来",
          vp.is_generic_proactive("姐姐～在吗？"))
    check("主人称呼也算前缀",
          vp.is_generic_proactive("主人～在吗？"))
    check("有由头不算空开场",
          not vp.is_generic_proactive("刚看完修车视频，那个师傅手一直在抖。"))
    check("无模型也能拆主动模板",
          vp.style_rewrite(proactive_bad, None, proactive=True) == stripped,
          repr(vp.style_rewrite(proactive_bad, None, proactive=True)))
    natural_proactive = "姐姐，刚看到窗外的云，想给你看一眼"
    check("自然主动消息不误拆", not vp.needs_proactive_rewrite(natural_proactive),
          natural_proactive)
    check("同一个人连续两次姐姐开头会拆",
          vp.vary_for_user("姐姐～鱼刚看完修车视频", [
              "姐姐～鱼刚看完一个片子", "姐姐～鱼刚听人唱歌",
          ]) == "鱼刚看完修车视频",
          repr(vp.vary_for_user("姐姐～鱼刚看完修车视频", [
              "姐姐～鱼刚看完一个片子", "姐姐～鱼刚听人唱歌",
          ])))
    check("同一个人连续两次蹭蹭尾巴会拆",
          vp.vary_for_user("鱼刚看完修车视频，蹭蹭", [
              "姐姐～鱼刚看完一个片子，蹭蹭", "姐姐～鱼刚听人唱歌，蹭蹭",
          ]) == "鱼刚看完修车视频",
          repr(vp.vary_for_user("鱼刚看完修车视频，蹭蹭", [
              "姐姐～鱼刚看完一个片子，蹭蹭", "姐姐～鱼刚听人唱歌，蹭蹭",
          ])))
    check("整句重复直接不发",
          vp.vary_for_user("姐姐～鱼刚看完修车视频，蹭蹭", [
              "姐姐～鱼刚看完修车视频，蹭蹭",
          ]) == "",
          repr(vp.vary_for_user("姐姐～鱼刚看完修车视频，蹭蹭", [
              "姐姐～鱼刚看完修车视频，蹭蹭",
          ])))
    check("没有历史不硬拆", vp.vary_for_user("姐姐～鱼刚看完修车视频", []) == "姐姐～鱼刚看完修车视频")

    persona_src = (ROOT / "deepseek_qq" / "persona.py").read_text(encoding="utf-8")
    check("主动提示词不默认问在干嘛", "不要默认用“你在干嘛" in persona_src, "persona.py")
    check("黏人设定不把在干嘛当开场", "不把“你在干嘛”当开场" in persona_src, "persona.py")

    class _FakeLLM:
        def __init__(self, payload=None, fail=False):
            self.payload = payload
            self.fail = fail
            self.calls = []

        def chat(self, messages, **kwargs):
            self.calls.append((messages, kwargs))
            if self.fail:
                raise RuntimeError("boom")
            return self.payload

    fake = _FakeLLM(json.dumps({"need_rewrite": True, "text": "想过。你到家了没？"}, ensure_ascii=False))
    styled = vp.style_rewrite(formula, fake, context="他说刚到学校")
    check("结构改写走模型", styled == "想过。你到家了没？", styled)
    check("只调用一次", len(fake.calls) == 1, str(len(fake.calls)))
    check("没结构不调用模型", vp.style_rewrite("行，那我先吃口饭。", fake) == "行，那我先吃口饭。"
          and len(fake.calls) == 1)
    bad = _FakeLLM(fail=True)
    check("模型失败保留原话", vp.style_rewrite(formula, bad, context="") == formula)
    no_need = _FakeLLM(json.dumps({"need_rewrite": False, "text": "别改"}, ensure_ascii=False))
    check("模型判断不是八股就原样", vp.style_rewrite(formula, no_need, context="") == formula)

    class _SeqLLM:
        def __init__(self):
            self.calls = 0

        def chat(self, messages, **kwargs):
            self.calls += 1
            if self.calls == 1:
                return json.dumps({"need_rewrite": True, "text": "嗯，（叹气）我就是嘴笨，你到家了没？我一直在等你。"}, ensure_ascii=False)
            return json.dumps({"need_rewrite": True, "text": "想过。到家了没？"}, ensure_ascii=False)

    seq = _SeqLLM()
    check("第一版还带八股会再改一遍",
          vp.style_rewrite(formula, seq, context="") == "想过。到家了没？" and seq.calls == 2,
          str(seq.calls))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
