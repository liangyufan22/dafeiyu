# -*- coding: utf-8 -*-
"""约定与纪念日账本的守护（`deepseek_qq/life_ledger.py`）。

这个账本决定她"记不记得答应过什么、什么时候该提那一天"，所以钉住：

1. `add()` 去重（同 kind + 近似文本返回原条并标 duplicate）；
2. `upcoming / overdue / today` 的窗口边界（含今天，含两端）；
3. 纪念日按「月-日」每年回来一次，`expire_stale` 不许动它；
4. `mark / update / find` 只改该改的，认不出的 id 返回 None、非法状态报错；
5. `context()` 只列 open、日子近的在前、空账本给空串；
6. `from_text()` 能从「约好明天打游戏」里抠出候选，但**不写账本**；
7. 坏 JSON 自愈（备份成 .bak-broken-<ts>）、`due` 解析失败不炸；
8. 每次写盘 `rev` +1，落盘是真 JSON（tmp + os.replace）。

全部用 tempfile 当 root，绝不碰真实 `data/`。
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.life_ledger import (  # noqa: E402
    CONTEXT_HEADER,
    KINDS,
    STATUS,
    Ledger,
    parse_due,
)

PASS = 0
FAIL = 0

NOW = datetime(2026, 10, 31, 20, 0, 0)


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ OK ] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def new_ledger() -> tuple[Ledger, Path]:
    tmp = Path(tempfile.mkdtemp(prefix="dfy-ledger-"))
    return Ledger(tmp), tmp


def main() -> None:
    today = "2026-10-31"
    tomorrow = "2026-11-01"

    print("[0] 常量")
    check("KINDS 三种", KINDS == ("promise", "anniversary", "plan"))
    check("STATUS 三种", STATUS == ("open", "done", "dropped"))

    print("[1] add 与去重")
    led, root = new_ledger()
    item = led.add("promise", "答应周末陪他打游戏", due=tomorrow, source="私聊")
    check("add 返回带 id/open 的条目",
          bool(item.get("id")) and item["status"] == "open" and item["kind"] == "promise", str(item))
    check("due 归一成 YYYY-MM-DD", item["due"] == tomorrow, str(item.get("due")))
    check("落盘文件是 data/life_ledger.json", (root / "life_ledger.json").exists())
    rev_before = json.loads((root / "life_ledger.json").read_text(encoding="utf-8"))["rev"]
    dup = led.add("promise", "答应周末陪他打游戏！", due=tomorrow)
    check("近似的重复文本返回原条", dup.get("id") == item.get("id") and dup.get("duplicate") is True, str(dup))
    check("重复不写盘（rev 没动）",
          json.loads((root / "life_ledger.json").read_text(encoding="utf-8"))["rev"] == rev_before,
          str(rev_before))
    check("账本里还是一条", len(led.items()) == 1, f"实际 {len(led.items())}")
    check("中文类型名也认", led.add("约定", "说好一起看跨年晚会", due="2026-12-31")["kind"] == "promise")
    check("未知类型报 ValueError", _raises(lambda: led.add("乱来", "x")))
    check("空文本不记账", led.add("plan", "   ") == {})

    print("[2] upcoming / overdue / today")
    led2, _ = new_ledger()
    led2.add("promise", "今天到期的事", due=today)
    led2.add("promise", "三天后的事", due="2026-11-03")
    led2.add("promise", "十天后的事", due="2026-11-10")
    led2.add("promise", "昨天就过的事", due="2026-10-30")
    led2.add("plan", "没有日子的计划")
    texts_up = [r["text"] for r in led2.upcoming(NOW, days=7)]
    check("upcoming 含今天也含第 7 天内", "今天到期的事" in texts_up and "三天后的事" in texts_up, str(texts_up))
    check("upcoming 不含十天后的", "十天后的事" not in texts_up, str(texts_up))
    check("upcoming 不含已过期的", "昨天就过的事" not in texts_up, str(texts_up))
    check("upcoming 不含没 due 的", "没有日子的计划" not in texts_up, str(texts_up))
    check("overdue 只抓过期的", [r["text"] for r in led2.overdue(NOW)] == ["昨天就过的事"],
          str([r["text"] for r in led2.overdue(NOW)]))
    check("today 抓今天到期的", [r["text"] for r in led2.today(NOW)] == ["今天到期的事"],
          str([r["text"] for r in led2.today(NOW)]))
    check("items(status) 能筛", len(led2.items("open")) == 5 and led2.items("done") == [])

    print("[3] 纪念日每年回来 + expire_stale 不碰它")
    led3, _ = new_ledger()
    ann = led3.add("anniversary", "第一次一起跨年", due="2025-10-31")
    stale = led3.add("promise", "很久以前答应的事", due="2026-05-01")
    fresh_one = led3.add("promise", "上个月答应的事", due="2026-10-20")
    check("纪念日按 月-日 算今天", ann["text"] in [r["text"] for r in led3.today(NOW)],
          str([r["text"] for r in led3.today(NOW)]))
    dropped = led3.expire_stale(NOW, days=60)
    check("expire_stale 只降级一条", dropped == 1, f"实际 {dropped}")
    by_id = {r["text"]: r for r in led3.items()}
    check("过期太久 → dropped", by_id[stale["text"]]["status"] == "dropped")
    check("还没到 60 天的照旧 open", by_id[fresh_one["text"]]["status"] == "open")
    check("纪念日不会被降级", by_id[ann["text"]]["status"] == "open")
    check("纪念日不算过期", all(r["text"] != ann["text"] for r in led3.overdue(NOW)),
          str([r["text"] for r in led3.overdue(NOW)]))
    check("纪念日在 context 里算的是下一次，不是『已经过了365天』",
          "（今天）纪念日" in led3.context(NOW), led3.context(NOW))

    print("[4] mark / update / find")
    led4, _ = new_ledger()
    one = led4.add("promise", "陪他去买显卡", due=tomorrow)
    done = led4.mark(one["id"], "done")
    check("mark(done) 改状态并记 done_at",
          (done or {}).get("status") == "done" and bool((done or {}).get("done_at")), str(done))
    check("mark 未知 id 返回 None", led4.mark("lb-nope", "done") is None)
    check("mark 非法状态报 ValueError", _raises(lambda: led4.mark(one["id"], "半吊子")))
    two = led4.add("plan", "周末去看海", due="2026-11-07")
    updated = led4.update(two["id"], text="周末去看海边的日落", due="2026-11-08 18:30", notes="带上相机")
    check("update 改文本和 due",
          (updated or {}).get("text") == "周末去看海边的日落"
          and (updated or {}).get("due") == "2026-11-08 18:30", str(updated))
    check("update 未知 id 返回 None", led4.update("lb-nope", text="x") is None)
    check("update 忽略不认识的字段", (led4.update(two["id"], 乱字段="x") or {}).get("text") == "周末去看海边的日落")
    check("find 认关键词", [r["text"] for r in led4.find("显卡")] == ["陪他去买显卡"],
          str([r["text"] for r in led4.find("显卡")]))
    check("find 空关键词返回空", led4.find("") == [])

    print("[5] context")
    led5, _ = new_ledger()
    check("空账本给空串", led5.context(NOW) == "")
    led5.add("promise", "陪他修电脑", due=today)
    led5.add("promise", "两天后的事", due="2026-11-02")
    led5.add("plan", "很远的事", due="2026-12-20")
    closed = led5.add("promise", "已经做完的事", due=today)
    led5.mark(closed["id"], "done")
    block = led5.context(NOW, max_items=4, days=7)
    check("context 带标题", block.startswith(CONTEXT_HEADER), block[:30])
    check("context 只列 open", "已经做完的事" not in block, block)
    check("context 日期近的在前", block.index("陪他修电脑") < block.index("两天后的事"), block)
    check("context 不含窗口外的（没写明月的远事）", "很远的事" not in block, block)
    check("context 带『今天』", "（今天）" in block, block)
    check("max_items 生效", len([ln for ln in led5.context(NOW, max_items=1).splitlines() if ln.startswith("- ")]) == 1)
    led5.add("promise", "过期没做的事", due="2026-10-20")
    # 2026-11-10 改：过期的事**不再进常驻提示词**（她不该每天把欠着的事念一遍），
    # 但 `/账本` 和 overdue() 还看得到——"从提示词里藏起来"不等于"忘掉"。
    check("过期的进不了常驻提示词", "过期没做的事" not in led5.context(NOW, days=7),
          led5.context(NOW, days=7))
    check("过期的在 overdue() 里还在", any(r.get("text") == "过期没做的事" for r in led5.overdue(NOW)),
          str(led5.overdue(NOW))[:120])

    print("[6] from_text 抽候选（不写账本）")
    led6, root6 = new_ledger()
    cands = led6.from_text("对了，约好明天一起打游戏哈，别忘咯。", NOW)
    kinds = [c["kind"] for c in cands]
    check("抽到一条 promise", kinds == ["promise"], str(cands))
    check("due 算成明天", bool(cands) and cands[0]["due"] == "2026-11-01", str(cands))
    check("文本去掉了口水话", bool(cands) and "约好明天一起打游戏" in cands[0]["text"], str(cands))
    check("候选不写账本", led6.items() == [] and not (root6 / "life_ledger.json").exists())
    anns = led6.from_text("你还记得吗，第一次一起跨年那天下了雪。", NOW)
    check("『第一次』抽成纪念日", [c["kind"] for c in anns] == ["anniversary"], str(anns))
    plans = led6.from_text("下周准备带你去吃那家牛肉面", NOW)
    check("『准备 + 下周』抽成计划", [c["kind"] for c in plans] == ["plan"], str(plans))
    check("普通寒暄抽不出东西", led6.from_text("哈哈哈今天好困啊", NOW) == [])
    check("同一个候选不重复", len(led6.from_text("约好明天打游戏。约好明天打游戏！", NOW)) == 1)
    again = led6.add("promise", cands[0]["text"], due=cands[0]["due"]) if cands else {}
    check("候选可以直接 add 进账本", bool(again.get("id")) and len(led6.items()) == 1)

    print("[7] due 解析")
    check("YYYY-MM-DD HH:MM 归一", parse_due("2026-11-08 18:30") == "2026-11-08 18:30")
    check("中文日期归一", parse_due("2026年11月8日") == "2026-11-08")
    check("明天 / 后天 / 大后天", parse_due("明天", NOW) == "2026-11-01"
          and parse_due("后天", NOW) == "2026-11-02"
          and parse_due("大后天", NOW) == "2026-11-03")
    check("下周三落在下周三", parse_due("下周三", NOW) == "2026-11-04", parse_due("下周三", NOW))
    check("乱写的 due 当没有", parse_due("啥时候都行") == "")
    check("不存在的日子当没有", parse_due("2026-02-31") == "")
    bad_due, _ = new_ledger()
    check("add 时 due 解析失败不炸", bad_due.add("plan", "随便哪天", due="看情况")["due"] == "")

    print("[8] 坏 JSON 自愈 / 原子写")
    broken, root7 = new_ledger()
    (root7 / "life_ledger.json").write_text("{坏掉的 json", encoding="utf-8")
    healed = Ledger(root7)
    check("坏文件不炸，从空账本起步", healed.items() == [])
    check("坏文件备份成 .bak-broken-*",
          bool(list(root7.glob("life_ledger.json.bak-broken-*"))))
    healed.add("promise", "自愈之后还能记", due=tomorrow)
    data = json.loads((root7 / "life_ledger.json").read_text(encoding="utf-8"))
    check("自愈后能正常写盘", data.get("items") and len(data["items"]) == 1, str(data)[:80])
    check("rev 是整数且 ≥1", isinstance(data.get("rev"), int) and data["rev"] >= 1)
    check("没有留下 .tmp", not (root7 / "life_ledger.json.tmp").exists())
    not_dict, root8 = new_ledger()
    (root8 / "life_ledger.json").write_text("[1, 2, 3]", encoding="utf-8")
    check("顶层不是 dict 也自愈", Ledger(root8).items() == [])

    print("[9] stats")
    stats = led2.stats(NOW)
    check("stats 计得清 open/overdue/today",
          stats["open"] == 5 and stats["today"] == 1 and stats["overdue"] == 1, str(stats))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    sys.exit(1 if FAIL else 0)


def _raises(fn) -> bool:
    try:
        fn()
    except Exception:  # noqa: BLE001
        return True
    return False


if __name__ == "__main__":
    main()