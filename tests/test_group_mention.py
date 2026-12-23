# -*- coding: utf-8 -*-
"""群聊点名自动 @ 的回归（2026-11-18）：出口统一转换，不是单条模板补丁。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import group_mention as gm  # noqa: E402
from deepseek_qq.onebot import OneBotClient  # noqa: E402

PASS = FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


def ats(segments: list[dict]) -> list[str]:
    return [s["data"]["qq"] for s in segments if s.get("type") == "at"]


def text_of(segments: list[dict]) -> str:
    return "".join(s["data"]["text"] for s in segments if s.get("type") == "text")


PEOPLE = {
    "1001": {"qq": 1001, "names": ["望野", "望野同学"],
             "groups": {"111": {"name": "轻松望野"}}},
    "1002": {"qq": 1002, "names": ["张三"],
             "groups": {"111": {"name": "老张"}}},
    "9000": {"qq": 9000, "names": ["大肥鱼"],
             "groups": {"111": {"name": "大肥鱼"}}},
}


def main() -> int:
    print("== [1] 名字映射")
    names = gm.name_map(PEOPLE, 111, self_qq=9000)
    check("本群名片优先", names.get("轻松望野") == 1001, str(names))
    check("历史名字兜底（≥3字）", names.get("望野同学") == 1001, str(names))
    check("两字历史名不兜底（防误伤）", "望野" not in names and "张三" not in names, str(names))
    check("排除机器人自己", "大肥鱼" not in names, str(names))
    check("别的群不串", gm.name_map(PEOPLE, 999) == {}, str(gm.name_map(PEOPLE, 999)))

    print("== [2] 文本转 @ 段")
    text = "轻松望野 你是不是把我忘了…好久没听见你说话了"
    segs = gm.mentionize(text, names)
    check("名字换成 at", ats(segs) == ["1001"], str(segs))
    check("正文不再重复名字", "轻松望野" not in text_of(segs), text_of(segs))
    check("正文还读得通", text_of(segs).strip() == "你是不是把我忘了…好久没听见你说话了", text_of(segs))

    print("== [3] 边界情况")
    longest = gm.mentionize("望野和轻松望野都在", {"望野": 1001, "轻松望野": 1002})
    check("最长名字优先", ats(longest) in (["1002"], ["1001", "1002"]), str(longest))
    twice = gm.mentionize("老张，老张你说呢", {"老张": 1002})
    check("同一人只 @ 一次", ats(twice) == ["1002"], str(twice))
    already = gm.mentionize("@轻松望野 在吗", names)
    check("已有 @ 不重复", ats(already) == [], str(already))
    mine = gm.mentionize("大肥鱼我困了", {"大肥鱼": 9000}, self_qq=9000)
    check("不 @ 自己", ats(mine) == [], str(mine))
    no_name = gm.mentionize("今天好累啊", names)
    check("没点名就纯文本", ats(no_name) == [] and text_of(no_name) == "今天好累啊", str(no_name))
    two = gm.mentionize("老张和轻松望野", names)
    check("最多 @ 两个", len(ats(two)) == 2, str(two))

    print("== [4] 出口统一生效（send_group）")
    client = OneBotClient()
    sent: list[list[dict]] = []
    client._call_retry = lambda action, params, **kw: sent.append(params["message"]) or [{"message_id": 1}]
    client._prepared = lambda text, where: text  # 单测只关心消息段
    client.send_group(111, "轻松望野 你是不是把我忘了")
    check("没注入解析器时保持原样", all(s[0]["type"] == "text" for s in sent), str(sent))
    sent.clear()
    client.self_id = 9000
    client.mention_resolver = lambda gid: names
    client.send_group(111, "轻松望野 你是不是把我忘了")
    check("注入后自动带 @", ats(sent[0]) == ["1001"], str(sent))
    check("一条消息里 @ 和文本都在",
          sent[0][0]["type"] == "at" and sent[0][1]["type"] == "text", str(sent[0]))

    print("== [5] 注册表")
    src = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
    check("新模块已登记", '"group_mention"' in src)
    onebot_src = (ROOT / "deepseek_qq" / "onebot.py").read_text(encoding="utf-8")
    check("send_group 里接了转换", "gm.mentionize" in onebot_src)

    print(f"\n群聊 @ 回归：" + ("全部通过 [OK]" if not FAIL else f"{FAIL} 项失败"))
    raise SystemExit(0 if FAIL == 0 else 1)


if __name__ == "__main__":
    raise SystemExit(main())
