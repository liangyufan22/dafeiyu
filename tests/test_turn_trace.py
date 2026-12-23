# -*- coding: utf-8 -*-
"""回合追踪器（deepseek_qq/turn_trace.py）的守护测试。

它存在的意义：她每一轮回复都要能在面板里"回放"——谁说的、提示词由哪些块组成、
命中了什么记忆、花了多少 token/缓存。这里守的就是"记得准、不出错、不重复、不拖累聊天"。
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import turn_trace  # noqa: E402
from deepseek_qq.persona import build_system_prompt  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ OK ] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f"  {detail}" if detail else ""))


def section(title: str) -> None:
    print(f"\n== {title} ==")


def main() -> int:
    tmp = tempfile.TemporaryDirectory()
    base = Path(tmp.name)
    turn_trace.DATA = base / "traces"
    turn_trace.SYS_DIR = turn_trace.DATA / "sys"

    section("[1] 一轮完整记账")
    trace = turn_trace.begin("chat", user="在干嘛", speaker="阿明")
    check("begin 后有 current()", turn_trace.current() is trace)
    trace.blocks({"【你是谁】": 278, "__memory__": "白米饭是 token", "【聊天原则】": 1200})
    check("块大小记下来了", trace.data["blocks"].get("【你是谁】") == 278)
    check("记忆原文被单独收下", trace.data["memories"] == "白米饭是 token")
    check("sys_chars = 各块之和", trace.data["sys_chars"] == 278 + 1200)
    trace.set("hist_chars", 300)
    trace.llm(prompt=6714, cache_hit=4096, completion=118, model="deepseek-v4.1-flash")
    entry = trace.finish("刚关了屏躺着呢")
    check("finish 返回一条记录", isinstance(entry, dict))
    check("reply 落进记录", entry.get("reply") == "刚关了屏躺着呢")
    check("total = sys + hist", entry.get("total") == 278 + 1200 + 300)
    check("llm 用量在", (entry.get("llm") or {}).get("cache_hit") == 4096)
    check("finish 之后 current() 清空", turn_trace.current() is None)
    check("重复 finish 不再产生记录", trace.finish("又说一句") is None)

    day_file = turn_trace.DATA / f"{datetime.now():%Y-%m-%d}.jsonl"
    check("落盘文件存在", day_file.exists())
    rows = [json.loads(line) for line in day_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    check("一行一轮", len(rows) == 1)
    check("行的 tid 与返回值一致", rows[0]["tid"] == entry["tid"])

    section("[2] 没结账的那一轮会被收尾成 no_reply")
    turn_trace.begin("chat", user="第一句")
    turn_trace.begin("chat", user="第二句")   # 上一轮她压根没回
    rows = turn_trace.recent(limit=20)
    check("记录里出现 no_reply 的一轮",
          any(r.get("error") == "no_reply" and r.get("user") == "第一句" for r in rows))
    turn_trace.finish("嗯")

    section("[3] 没有 current() 时所有钩子都是空操作")
    turn_trace.finish("")  # 清干净
    turn_trace.note("x", 1)
    turn_trace.note_blocks({"a": 1})
    turn_trace.note_llm(prompt=1)
    check("无 trace 时不炸", True)
    check("无 trace 时 current() 为 None", turn_trace.current() is None)

    section("[4] 人设全文按内容去重")
    ref1 = turn_trace.note_system_prompt("你是大肥鱼。")
    ref2 = turn_trace.note_system_prompt("你是大肥鱼。")
    ref3 = turn_trace.note_system_prompt("你是大肥鱼，一条鲸鱼。")
    check("同样的内容同一个 ref", ref1 == ref2 and bool(ref1))
    check("不同内容不同 ref", ref1 != ref3)
    check("只存了一份", len(list(turn_trace.SYS_DIR.glob("*.txt"))) == 2)
    check("能读回全文", turn_trace.system_prompt(ref1) == "你是大肥鱼。")
    check("非法 ref 返回空", turn_trace.system_prompt("../../etc/passwd") == "")

    section("[5] 查询 / 过滤 / 取单条")
    for i in range(3):
        t = turn_trace.begin("group", user=f"群友第{i}句", speaker="群友")
        t.finish(f"她回第{i}句")
    rows = turn_trace.recent(limit=10)
    check("按时间倒序", rows[0]["user"] == "群友第2句")
    hit = turn_trace.recent(limit=10, q="第1句")
    check("按内容过滤", len(hit) == 1 and hit[0]["user"] == "群友第1句")
    one = turn_trace.get(rows[0]["tid"])
    check("按 tid 取单条", one is not None and one["tid"] == rows[0]["tid"])
    check("空 tid 返回 None", turn_trace.get("") is None)
    check("不存在的 tid 返回 None", turn_trace.get("20200101-000000-dead") is None)

    section("[6] 统计")
    stat = turn_trace.stats(days=1)
    check("turns 计数", stat["turns"] >= 4, str(stat))
    check("有按类型的分布", "chat" in stat["by_kind"] and "group" in stat["by_kind"])
    check("块均值有【你是谁】", "【你是谁】" in stat["blocks"])
    check("缓存率是 0~1 之间的数", 0.0 <= stat.get("cache_rate", 0.0) <= 1.0)
    check("有按天序列（控制台走势图要它）", isinstance(stat.get("by_day"), list) and len(stat["by_day"]) == 1, str(stat.get("by_day"))[:120])
    day0 = (stat.get("by_day") or [{}])[0]
    check("按天有轮数", day0.get("turns") == stat["turns"], f"{day0} vs {stat['turns']}")
    check("按天有 token 合计", isinstance(day0.get("tokens"), int) and day0["tokens"] >= 0, str(day0))
    check("按天有回答数", isinstance(day0.get("answered"), int), str(day0))
    check("平均值只算真回了的", stat.get("answered", 0) <= stat["turns"], str(stat.get("answered")))

    section("[6b] 没回的那一轮不许把闲置时间算成耗时")
    trace_before = turn_trace.begin("group")
    import time as _time
    _time.sleep(0.02)
    turn_trace.begin("chat")      # 上一轮没结账就被顶掉
    rows2 = turn_trace.recent(limit=3)
    stale = [r for r in rows2 if r.get("tid") == trace_before.tid]
    check("被顶掉的那轮落了盘", bool(stale), str(rows2)[:200])
    if stale:
        check("标了 abandoned", stale[0].get("abandoned") is True, str(stale[0])[:200])
        check("耗时记 0，不冒充长考", int(stale[0].get("ms") or 0) == 0, str(stale[0].get("ms")))
    turn_trace.finish("好")

    section("[7] 过期清理")
    old = turn_trace.DATA / f"{(datetime.now() - timedelta(days=40)):%Y-%m-%d}.jsonl"
    old.write_text('{"tid":"x"}\n', encoding="utf-8")
    orphan = turn_trace.SYS_DIR / "deadbeefdeadbeef.txt"
    orphan.write_text("没人引用了", encoding="utf-8")
    removed = turn_trace.prune(days=14)
    check("旧日文件被删", not old.exists() and removed >= 1)
    check("没人引用的人设全文被删", not orphan.exists())
    check("今天的数据还在", day_file.exists())

    section("[8] persona 会配合 collect")
    collect: dict = {}
    text = build_system_prompt({}, {}, None, datetime.now(), collect=collect)
    check("collect 填上了块", len(collect) > 5, str(list(collect)[:6]))
    check("有【聊天原则】这一块", any("聊天原则" in key for key in collect))
    # 去重（P3）会把重复行删掉，所以"块之和 >= 全文"，不是 <=
    blocks_len = sum(v for k, v in collect.items() if isinstance(v, int) and not k.startswith("__"))
    check("块字符之和 >= 全文（去重前的块更大，含分隔符）", blocks_len + 2 >= len(text),
          f"{blocks_len} vs {len(text)}")
    check("collect 记了 __total__", collect.get("__total__") == len(text), str(collect.get("__total__")))
    check("collect 记了大块顺序", isinstance(collect.get("__sections__"), list)
          and "此刻" in (collect.get("__sections__") or []), str(collect.get("__sections__")))

    section("[9] 坏的 jsonl 不影响后面")
    day_file.write_text('{"tid":"ok"}\n这不是json\n', encoding="utf-8")
    rows = turn_trace.recent(limit=10)
    check("坏行被跳过、好行还在", any(r.get("tid") == "ok" for r in rows))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    tmp.cleanup()
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())