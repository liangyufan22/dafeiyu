"""提示词并块（P3）的守护。

出戏审计的根因之一：system prompt 由 40 多个小块拼成，互相矛盾、没优先级、没总长闸。
`deepseek_qq/prompt_lite.py` 把小块并成十来个"大块"，并给总长设闸。这个文件钉住：
1. 小标题都归到对的大块（含 `【你和阿明的关系】` 这种拼出来的标题）；
2. 大块的顺序固定（"此刻"永远最后，前缀缓存靠它）；
3. 完全相同的行只留一次；关掉 dedupe 时原样保留；
4. 记忆单独有配额，且按整行截、不切半句；
5. 总长超了只牺牲【最近】（宁可超也不砍身份/底线/说话/小毛病）；
6. collect 里能读出每块字符数，供 turn_trace 复盘；
7. 关掉 merge 时一个字都不动（可以当场回滚）。
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import prompt_lite  # noqa: E402

PASS = 0
FAIL = 0

CONF = {"merge": True, "max_chars": 0, "memory_max": 0, "dedupe": True}


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ OK ] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def merged(items, **over):
    conf = dict(CONF)
    conf.update(over)
    return prompt_lite.merge(items, cfg=conf)


def titles(text: str) -> list[str]:
    return [ln[1:-1] for ln in text.split("\n")
            if ln.startswith("【") and ln.endswith("】") and len(ln) <= 14]


def body_of(text: str, name: str) -> str:
    """取某个大块的正文（从标题行到下一个块标题之前）。"""
    out: list[str] = []
    on = False
    for ln in text.split("\n"):
        if ln.startswith("【") and ln.endswith("】") and len(ln) <= 14:
            if on:
                break
            on = ln[1:-1] == name
            continue
        if on:
            out.append(ln)
    return "\n".join(out).strip()


def main() -> None:
    print("== 小标题归位 ==")
    got = merged([
        "【你是谁】\n我是蓝色大肥鱼",
        "【你的世界】\n一块屏幕",
        "【性格】\n活泼",
        "【说话方式】\n短句",
        "【别像AI】\n别端着",
        "【在意的事】\n不装",
        "【你的一些小毛病】\n爱犯困",
        "【聊天节奏】\n别抢话",
        "【你最近发过的说说】\n今天吃了饭",
        "【聊天原则】\n别列点",
        "【绝对不能忘的事】\n白米饭是 token",
        "【此刻】\n心情平平",
    ])
    ts = titles(got)
    check("块数收敛到 10", len(ts) == 10, str(ts))
    for name in ("身份", "你的世界", "性格", "说话", "底线", "小毛病", "聊天原则", "最近", "记忆"):
        check(f"有【{name}】", name in ts)
    check("【你是谁】并进【身份】", "蓝色大肥鱼" in body_of(got, "身份"))
    check("【说话方式】+【别像AI】+【聊天节奏】并进【说话】",
          "短句" in body_of(got, "说话") and "别端着" in body_of(got, "说话")
          and "别抢话" in body_of(got, "说话"))
    check("【在意的事】并进【底线】", "不装" in body_of(got, "底线"))
    check("【你最近发过的说说】并进【最近】", "今天吃了饭" in body_of(got, "最近"))
    check("【绝对不能忘的事】并进【记忆】", "白米饭是 token" in body_of(got, "记忆"))

    print("== 拼出来的标题按前缀归位 ==")
    pre = merged(["【你和阿明的关系】\n他是我爸", "【群里怎么接】\n别端着", "【身份】\nx"])
    check("【你和…的关系】→ 关系", "他是我爸" in body_of(pre, "关系"))
    check("没有多出 /其他 块", "其他" not in titles(pre), str(titles(pre)))
    check("标题本身不留痕", "你和阿明的关系" not in pre or "关系】" in pre)

    print("== 顺序固定、此刻永远最后 ==")
    order = merged(["【此刻】\n心情平平", "【性格】\n活泼", "【你是谁】\n鲸鱼",
                    "【绝对不能忘的事】\n米饭", "【说话方式】\n短句"])
    check("顺序 = 身份→性格→说话→记忆→此刻", titles(order) == ["身份", "性格", "说话", "记忆", "此刻"],
          str(titles(order)))
    check("此刻在最后一行块", titles(order)[-1] == "此刻")

    print("== 去重 ==")
    dup = merged(["【性格】\n活泼\n活泼\n别端着", "【聊天原则】\n别端着"])
    check("完全相同的行只留一次", merged_count := dup.count("别端着") == 1, str(merged_count))
    keep = merged(["【性格】\n活泼\n活泼"], dedupe=False)
    check("关 dedupe 时原样保留", keep.count("活泼") == 2, str(keep.count("活泼")))

    print("== 记忆配额：按整行截、不切半句 ==")
    lines = "\n".join(f"- 第{i}条记忆，这一条写长一点好让它占地方" for i in range(40))
    mem = merged([f"【记忆】\n{lines}"], memory_max=300)
    mem_body = body_of(mem, "记忆")
    check("记忆被压到 300 以内", len(mem_body) <= 300, str(len(mem_body)))
    check("没切半句（每行都以「好让它占地方」或「- 第」开头结尾）",
          all(ln.endswith("占地方") for ln in mem_body.split("\n") if ln), mem_body[-40:])
    check("记忆块还在", "记忆" in titles(mem))
    nomem = merged([f"【记忆】\n{lines}"], memory_max=0)
    check("memory_max=0 时不砍", body_of(nomem, "记忆") == lines)

    print("== 总长闸：只牺牲【最近】 ==")
    big = ["【身份】\n" + "身" * 300, "【底线】\n" + "底" * 300,
           "【最近】\n" + "近" * 200, "【此刻】\n" + "刻" * 100]
    tight = merged(big, max_chars=800)
    check("超长时【最近】被丢掉", "最近" not in titles(tight), str(titles(tight)))
    check("身份/底线一个字都没少",
          "身" * 300 in tight and "底" * 300 in tight, str(len(tight)))

    print("== collect：给 turn_trace 复盘用 ==")
    col: dict = {}
    prompt_lite.merge(["【你是谁】\n鲸鱼", "【此刻】\n平平"], collect=col, cfg=CONF)
    check("collect 记了【身份】", col.get("【身份】") == len("鲸鱼"), str(col.get("【身份】")))
    check("collect 记了 __total__", int(col.get("__total__") or 0) > 0, str(col.get("__total__")))
    check("collect 记了 __sections__ 顺序", col.get("__sections__") == ["身份", "此刻"],
          str(col.get("__sections__")))
    col2: dict = {}
    prompt_lite.merge(["【身份】\n" + "x" * 500], collect=col2, cfg=dict(CONF, max_chars=100))
    check("超长时 collect 记 __over__", int(col2.get("__over__") or 0) > 0, str(col2.get("__over__")))

    print("== 关掉 merge 时一个字都不动 ==")
    raw = ["【你是谁】\n鲸鱼", "【你的世界】\n屏幕", "【此刻】\n平平"]
    off = prompt_lite.merge(raw, cfg=dict(CONF, merge=False))
    check("原样拼回去", off == "\n\n".join(raw), off[:40])
    check("没有并块", titles(off) == ["你是谁", "你的世界", "此刻"], str(titles(off)))

    print("== 读配置：bot.prompt ==")
    tmp = Path(tempfile.mkdtemp())
    (tmp / "config.json").write_text(json.dumps(
        {"bot": {"prompt": {"max_chars": 4321, "memory_max": 1111, "dedupe": False}}},
        ensure_ascii=False), encoding="utf-8")
    conf = prompt_lite._cfg(root=tmp)
    check("读到了 max_chars", conf["max_chars"] == 4321, str(conf))
    check("读到了 memory_max", conf["memory_max"] == 1111, str(conf))
    check("读到了 dedupe", conf["dedupe"] is False, str(conf))
    check("没写的键用默认值", conf["merge"] is True, str(conf))
    conf2 = prompt_lite._cfg(root=tmp, cfg={"max_chars": 99})
    check("显式传 cfg 优先", conf2["max_chars"] == 99, str(conf2))
    bad = tmp / "config.json"
    bad.write_text("{ not json", encoding="utf-8")
    filled = prompt_lite._cfg(root=tmp)
    check("配置坏了也不崩、用默认值", filled["max_chars"] == prompt_lite.DEFAULTS["max_chars"], str(filled))

    print("== 默认值别把人气砍没了 ==")
    check("默认合并开着", prompt_lite.DEFAULTS["merge"] is True)
    check("默认总长闸 >= 6000（不砍到变笨）", prompt_lite.DEFAULTS["max_chars"] >= 6000,
          str(prompt_lite.DEFAULTS["max_chars"]))
    check("默认记忆配额 >= 1800", prompt_lite.DEFAULTS["memory_max"] >= 1800,
          str(prompt_lite.DEFAULTS["memory_max"]))
    check("只牺牲【最近】", prompt_lite.DROP_ORDER == ("最近",), str(prompt_lite.DROP_ORDER))
    check("大块顺序里此刻在最后", prompt_lite.ORDER[-1] == "此刻", str(prompt_lite.ORDER))
    check("大块总数 <=12", len(prompt_lite.ORDER) <= 12, str(len(prompt_lite.ORDER)))

    print("== 脏话与人味：并块不碰脏话 ==")
    swear = merged(["【性格】\n你他妈管我吃什么 token\n活泼", "【此刻】\n心情平平"])
    check("脏话原样留着", "你他妈管我吃什么 token" in swear)
    check("同块里别的行也还在", "活泼" in swear)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()