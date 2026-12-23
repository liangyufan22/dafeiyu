# -*- coding: utf-8 -*-
"""画画功能：计划 → 画 → 发出去。

不联网、不调真模型：llm 传 None 就走关键词兜底。
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from deepseek_qq import draw  # noqa: E402
from deepseek_qq import brain_commands as bc  # noqa: E402
from deepseek_qq import brain_handlers as bh  # noqa: E402
from deepseek_qq.onebot import MessageEvent, OneBotError  # noqa: E402

TMP = ROOT / "data" / "tmp" / "draw_test"
passed = 0
failed: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    global passed
    if ok:
        passed += 1
    else:
        failed.append(f"{name} {detail}".strip())


# ── 1. 计划：关键词兜底
plan = draw.plan_from_keywords("画一片海，海里有条胖鱼")
check("海 → 背景是海", plan["background"] == "sea", plan["background"])
kinds = [el["kind"] for el in plan["elements"]]
check("海 → 有海有沙有鱼", {"sea", "sand", "fish"} <= set(kinds), str(kinds))
check("元素不超过 7 个", len(plan["elements"]) <= 7, str(len(plan["elements"])))
check("计划里每项都有 kind/坐标", all({"kind", "x", "y"} <= set(el) for el in plan["elements"]))
check("画上的字削掉了指令腔", plan["text"] == "海", plan["text"])
check("坐标都在 0~1", all(0 <= el["x"] <= 1 and 0 <= el["y"] <= 1 for el in plan["elements"]))

night = draw.plan_from_keywords("月亮和星星", "困了")
check("夜 → 换背景", night["background"] == "night", night["background"])
check("夜 → 有月亮", "moon" in [el["kind"] for el in night["elements"]])

plain = draw.plan_from_keywords("")
check("空描述也有兜底画", plain["elements"] and plain["text"] == "", plain["text"])

# ── 2. _short_text 各种说法
for raw, want in (
    ("给我画一张雨天的海", "雨天的海"),
    ("帮我画个猫，谢谢", "猫"),
    ("画：一桌白米饭", "一桌白米饭"),
    ("想看你画画", "想看你画画"),
):
    got = draw._short_text(raw)
    check(f"短标题 {raw!r} → {want!r}", got == want, got)

check("标题太长会截断", len(draw._short_text("一" * 40)) <= 9, draw._short_text("一" * 40))

# ── 3. 计划清洗
raw = {
    "background": "不存在的背景",
    "elements": [
        {"kind": "sun"},
        {"kind": "fish", "x": 5, "y": -3, "size": 2.4},
        {"kind": "外星人", "x": 0.5, "y": 0.5},
        "乱七八糟",
    ],
    "text": "  测试  ",
}
clean = draw._clean_plan(raw)
check("怪背景回落到 day", clean["background"] == "day", clean["background"])
check("未知 kind 被丢掉", [el["kind"] for el in clean["elements"]] == ["sun", "fish"],
      str([el["kind"] for el in clean["elements"]]))
fish_el = clean["elements"][1]
check("离谱坐标被夹回范围", 0 <= fish_el["x"] <= 1 and 0 <= fish_el["y"] <= 1, str(fish_el))
check("没给坐标用默认位（鱼在水里）", abs(clean["elements"][0]["x"] - draw.DEFAULT_POS["sun"][0]) < 1e-6,
      str(clean["elements"][0]))
check("文字去掉空白", clean["text"] == "测试", clean["text"])
check("空计划返回 None（上层兜底）", draw._clean_plan(None) is None)
check("缺 elements 也是 None", draw._clean_plan({"background": "day"}) is None)

# ── 4. 真渲一张
TMP.mkdir(parents=True, exist_ok=True)
out = TMP / "one.png"
path = draw.render(plan, out, seed=7)
check("渲染落盘", Path(path).exists(), str(path))
img = Image.open(path)
check("尺寸 768x576", img.size == (768, 576), str(img.size))
check("是 RGB", img.mode == "RGB", img.mode)
colors = {color for _count, color in img.convert("RGB").getcolors(maxcolors=200000)}
check("不是纯白/纯色（真画了东西）", len(colors) > 200, str(len(colors)))

again = draw.render(plan, TMP / "two.png", seed=7)
same = Image.open(path).tobytes() == Image.open(again).tobytes()
check("同一个 seed 画出来一样", same)
other = draw.render(plan, TMP / "three.png", seed=99)
check("换 seed 画出来不一样", Image.open(path).tobytes() != Image.open(other).tobytes())

# ── 5. 每种元素都画得出来（不炸）
for kind in draw.KINDS:
    one = {"background": "day", "elements": [{"kind": kind, "x": 0.5, "y": 0.5, "size": 1.0}], "text": kind}
    try:
        draw.render(one, TMP / f"kind_{kind}.png", seed=3)
        check(f"画 {kind}", True)
    except Exception as exc:  # noqa: BLE001
        check(f"画 {kind}", False, repr(exc))

# ── 6. 三种背景都画得出来
for bg in draw.SKIES:
    try:
        draw.render({"background": bg, "elements": draw.plan_from_keywords("家")["elements"], "text": bg},
                    TMP / f"bg_{bg}.png", seed=5)
        check(f"背景 {bg}", True)
    except Exception as exc:  # noqa: BLE001
        check(f"背景 {bg}", False, repr(exc))

# ── 7. draw_picture 一条龙
result = draw.draw_picture(None, "画个下雨的小房子", TMP / "shots")
check("draw_picture 成功", result.get("ok") is True, str(result.get("error")))
check("落的是 png", str(result.get("path", "")).endswith(".png"), str(result.get("path")))
check("没有模型时用关键词", result.get("source") == "keywords", str(result.get("source")))
check("带一句说明话", "画好了" in str(result.get("caption")), str(result.get("caption")))
check("文件名带时间戳", "draw_" in Path(str(result["path"])).name, Path(str(result["path"])).name)

recent = draw.recent(TMP / "shots", limit=5)
check("recent 能列出来", len(recent) >= 1, str(len(recent)))
check("recent 有字节数", all(row["bytes"] > 0 for row in recent))


# ── 8. 模型给的计划也要能用（桩 llm）
class StubLLM:
    def __init__(self, payload: str | Exception) -> None:
        self.payload = payload
        self.calls: list[dict] = []

    def chat(self, messages, **kwargs):  # noqa: ANN001, ANN003
        self.calls.append({"messages": messages, **kwargs})
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


llm = StubLLM('{"background":"sunset","elements":[{"kind":"sea","x":0.5,"y":0.63},'
              '{"kind":"boat","x":0.66,"y":0.68},{"kind":"sun","x":0.2,"y":0.2}],"text":"晚霞"}')
plan2, source2 = draw.make_plan(llm, "海上的晚霞", "")
check("模型计划被采用", source2 == "llm", source2)
check("模型说晚霞就是晚霞", plan2["background"] == "sunset", plan2["background"])
check("调模型的 purpose 是 draw_plan", llm.calls[0].get("purpose") == "draw_plan",
      str(llm.calls[0].get("purpose")))
check("要求模型出 json", llm.calls[0].get("json_mode") is True)

fenced = StubLLM('```json\n{"background":"night","elements":[{"kind":"moon"}],"text":"夜里"}\n```')
plan3, source3 = draw.make_plan(fenced, "夜里", "")
check("围栏 json 也认", source3 == "llm" and plan3["background"] == "night", f"{source3}/{plan3}")

bad = StubLLM("我不会画")
plan4, source4 = draw.make_plan(bad, "海边", "")
check("模型说胡话就兜底", source4 == "keywords", source4)
boom = StubLLM(RuntimeError("模型挂了"))
plan5, source5 = draw.make_plan(boom, "小房子", "")
check("模型炸了也兜底", source5 == "keywords" and plan5["elements"], source5)


# ── 9. 发出去：命令 / 自然语言 / 群里
class FakeOneBot:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.private: list[tuple] = []
        self.group: list[tuple] = []

    def send_private_image(self, user_id, path):  # noqa: ANN001
        if self.fail:
            raise OneBotError("断线了")
        self.private.append((user_id, str(path)))

    def send_group_image(self, group_id, path):  # noqa: ANN001
        if self.fail:
            raise OneBotError("断线了")
        self.group.append((group_id, str(path)))
        return {"message_id": 9}


class FakeStore:
    def __init__(self) -> None:
        self.history: list[tuple] = []
        self.group_rows: list[tuple] = []

    def append_history(self, user_id, role, text, **meta):  # noqa: ANN001, ANN003
        self.history.append((user_id, role, text, meta))

    def append_group(self, group_id, role, text, **meta):  # noqa: ANN001, ANN003
        self.group_rows.append((group_id, role, text, meta))


class FakeBrain(bh.BrainHandlersMixin, bc.BrainCommandsMixin):
    def __init__(self, data_dir: Path, fail: bool = False) -> None:
        self.cfg = SimpleNamespace(data_dir=data_dir)
        self.onebot = FakeOneBot(fail=fail)
        self.store = FakeStore()
        self.persona = {"name": "大肥鱼"}
        self.llm = None
        self.owner_qq = 10001

    def _is_owner(self, user_id: int) -> bool:
        return int(user_id) == self.owner_qq

    def _remember_group_bot_msg(self, group_id: int, result) -> str:  # noqa: ANN001
        return ""

    def _save_state(self) -> None:
        return None


DRAW_DIR = TMP / "sent"
brain = FakeBrain(DRAW_DIR)
private_event = MessageEvent(user_id=10001, text="/画画 画一片海")
reply = brain._handle_command("/画画 画一片海", private_event)
check("/画画 回了话", isinstance(reply, str) and reply, str(reply))
check("/画画 真发了一张", len(brain.onebot.private) == 1, str(brain.onebot.private))
sent_path = Path(brain.onebot.private[0][1])
check("/画画 发的图存在", sent_path.exists(), str(sent_path))
check("/画画 记了历史", any("画" in row[2] for row in brain.store.history), str(brain.store.history[-1:]))
check("/画画 历史里挂了图", bool(brain.store.history[-1][3].get("image")), str(brain.store.history[-1][3]))

no_arg = brain._handle_command("/画画", MessageEvent(user_id=10001, text="/画画"))
check("/画画 不带描述也能画", len(brain.onebot.private) == 2, str(len(brain.onebot.private)))

group_event = MessageEvent(user_id=20002, text="@大肥鱼 画一座小房子", group_id=777, mentioned=True)
group_reply = brain._handle_command("/画画 一座小房子", group_event)
check("群里画发到群里", len(brain.onebot.group) == 1, str(brain.onebot.group))
check("群里也记账", len(brain.store.group_rows) == 1, str(len(brain.store.group_rows)))

# 自然语言：主人私聊说"画一张…"
natural = MessageEvent(user_id=10001, text="画一张下雨的小房子")
before = len(brain.onebot.private)
check("自然语言认出来了", brain._maybe_draw(natural) is True)
check("自然语言也发了图", len(brain.onebot.private) == before + 1, str(len(brain.onebot.private)))

check("光说'画画'不误触发（当成聊天）",
      brain._maybe_draw(MessageEvent(user_id=10001, text="我在看动画")) is False)
check("别人私聊不给她派活",
      brain._maybe_draw(MessageEvent(user_id=30003, text="画一张海")) is False)
check("群里没点她就不接",
      brain._maybe_draw(MessageEvent(user_id=30003, text="画一张海", group_id=8, mentioned=False)) is False)
check("群里点她可以",
      brain._maybe_draw(MessageEvent(user_id=30003, text="大肥鱼，画一张海", group_id=8, mentioned=True)) is True)
check("表情包不抢 /画表情 的活",
      brain._maybe_draw(MessageEvent(user_id=10001, text="画个表情包")) is False)
check("命令不抢",
      brain._maybe_draw(MessageEvent(user_id=10001, text="/画画 海")) is False)
check("超长描述不接",
      brain._maybe_draw(MessageEvent(user_id=10001, text="画" + "很" * 80)) is False)

# 发不出去时不能崩
broken = FakeBrain(TMP / "sent", fail=True)
text = broken._draw_and_send(MessageEvent(user_id=10001, text="海"), "一片海")
check("发失败只回话不崩", "发不出去" in text, text)

# 空描述会自己挑一个
empty = FakeBrain(TMP / "sent_empty")
empty_text = empty._draw_and_send(MessageEvent(user_id=10001, text=""), "")
check("没描述自己找题目", isinstance(empty_text, str) and empty_text, empty_text)

# ── 10. 一碗白米饭（她的最爱）
rice_plan = draw.plan_from_keywords("画一碗白米饭给我")
check("饭 → 画米饭", "rice" in [el["kind"] for el in rice_plan["elements"]],
      str([el["kind"] for el in rice_plan["elements"]]))
check("饭 → 标题只剩白米饭", rice_plan["text"] == "白米饭", rice_plan["text"])
check("rice 在 KINDS 里", "rice" in draw.KINDS)
check("rice 有默认位", "rice" in draw.DEFAULT_POS)
check("「我」不再被当鱼",
      "fish" not in [el["kind"] for el in draw.plan_from_keywords("我饿了")["elements"]],
      str([el["kind"] for el in draw.plan_from_keywords("我饿了")["elements"]]))
try:
    draw.render(rice_plan, TMP / "rice.png", seed=11)
    check("米饭画得出来", (TMP / "rice.png").stat().st_size > 8000,
          str((TMP / "rice.png").stat().st_size))
except Exception as exc:  # noqa: BLE001
    check("米饭画得出来", False, repr(exc))

# ── 11. 摆位收拾（_tidy）
loose = {"background": "sea", "elements": [
    {"kind": "sea", "x": 0.5, "y": 0.95, "size": 0.5},
    {"kind": "fish", "x": 0.5, "y": 0.2, "size": 2.0},
    {"kind": "boat", "x": 0.2, "y": 0.1},
], "text": ""}
tidied = draw._tidy(loose, "sea")
by_kind = {el["kind"]: el for el in tidied}
check("海不会被摆到最底下", by_kind["sea"]["y"] <= 0.9, str(by_kind["sea"]["y"]))
check("海给小了也会撑开", draw._scale(by_kind["sea"]) >= 1.35, str(by_kind["sea"]["size"]))
check("鱼不会飞在天上", by_kind["fish"]["y"] >= by_kind["sea"]["y"], str(by_kind["fish"]["y"]))
check("鱼不会大到出框", draw._scale(by_kind["fish"]) <= 1.25, str(by_kind["fish"]["size"]))
check("船停在水线上", by_kind["boat"]["y"] >= by_kind["sea"]["y"], str(by_kind["boat"]["y"]))
check("空天空会补个太阳", any(el["kind"] == "sun" for el in tidied))
check("夜里补的是月亮", any(el["kind"] == "moon" for el in draw._tidy(loose, "night")))
already = draw._tidy({"elements": [{"kind": "moon", "x": 0.3, "y": 0.2}]}, "night")
check("已经有月亮就不再加太阳",
      [el["kind"] for el in already].count("moon") == 1 and "sun" not in [el["kind"] for el in already],
      str([el["kind"] for el in already]))


# ── 南瓜（万圣节）+ 字和画对得上
plan_pk = draw.plan_from_keywords("画个南瓜", "")
kinds_pk = [el["kind"] for el in plan_pk["elements"]]
check("关键词认出了南瓜", "pumpkin" in kinds_pk, str(kinds_pk))
check("南瓜配夜景", plan_pk["background"] == "night", plan_pk["background"])
pk_path = draw.render(plan_pk, TMP / "pumpkin.png", seed=5)
check("南瓜能画出来", pk_path.exists() and pk_path.stat().st_size > 6000, str(pk_path.stat().st_size))
check("KINDS 含 pumpkin", "pumpkin" in draw.KINDS)
check("每种元素都有画手", all(k in draw.PAINTERS for k in draw.KINDS))

align_plan = {
    "background": "day",
    "text": "南瓜圆圆像太阳",
    "elements": [{"kind": "hill", "x": 0.5, "y": 0.72, "size": 1.0}],
}
draw.render(align_plan, TMP / "align.png", seed=5)
align_kinds = {el["kind"] for el in align_plan["elements"]}
check("字里提到南瓜就真画南瓜", "pumpkin" in align_kinds, str(align_kinds))
check("字里提到太阳就真有太阳", "sun" in align_kinds, str(align_kinds))
check("没提到的不硬塞猫", "cat" not in align_kinds, str(align_kinds))

dup_plan = {
    "background": "day",
    "text": "南瓜",
    "elements": [{"kind": "pumpkin", "x": 0.6, "y": 0.8, "size": 1.2},
                 {"kind": "hill", "x": 0.5, "y": 0.72, "size": 1.0}],
}
draw.render(dup_plan, TMP / "nodup.png", seed=5)
dup_cnt = [el["kind"] for el in dup_plan["elements"]].count("pumpkin")
check("已有的南瓜不重复补", dup_cnt == 1, str(dup_cnt))

print(f"PASS {passed} / FAIL {len(failed)}")
for row in failed:
    print("  ✗", row)
sys.exit(1 if failed else 0)