# -*- coding: utf-8 -*-
"""她写日记的守护（`deepseek_qq/diary.py`）。

日记是**她的**第一人称日记，不是日志。这个文件钉住几件容易改坏的事：

1. 落盘位置和格式（`data/diary/YYYY-MM-DD.md` + `index.json`）、首行日期、心情行；
2. 同一天再写是覆盖，但旧稿必须留在 `.versions/`（别把她的昨天冲掉）；
3. 索引倒序、字段齐全、超过 400 条只留最近的；
4. `recent_context()` 有/没有日记、能不能截断、`max_chars` 是硬上限；
5. `should_write()` 的三道条件（到点 / 今天没写 / 离上次够久）；
6. `delete()` 是软删除，进 `.trash/`；
7. `compose()` 用假 llm 能出文，llm 挂了返回空串，超长会被剪到 400 字以内。

全部用 tempfile 当 root，绝不碰真实 `data/`。
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.diary import DIARY_HEADER, Diary, compose, month_day  # noqa: E402
from _adaptive_fixture import cfg as _adaptive_cfg  # noqa: E402

# should_write 的“离上次够久”现在由 adaptive 现算；没有系统状态就不写。
_adaptive_cfg()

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


def new_diary() -> tuple[Diary, Path]:
    tmp = Path(tempfile.mkdtemp(prefix="dfy-diary-"))
    return Diary(tmp), tmp


class FakeLLM:
    """按 `llm(prompt, system="", max_tokens=400)` 的接口假装是模型。"""

    def __init__(self, reply: str = "", raises: bool = False):
        self.reply = reply
        self.raises = raises
        self.prompt = ""
        self.system = ""

    def __call__(self, prompt: str, system: str = "", max_tokens: int = 400) -> str:
        self.prompt = prompt
        self.system = system
        if self.raises:
            raise RuntimeError("模型挂了")
        return self.reply


def main() -> None:
    today = date.today()
    yesterday = today - timedelta(days=1)

    print("[1] 落盘位置与格式")
    diary, root = new_diary()
    entry = diary.write_entry(
        "今天阿明又给我盛了一碗白米饭，我嘴上说不饿，其实吃得干干净净。",
        today,
        mood="嘴硬但开心",
        tags=["白米饭", "阿明"],
    )
    path = diary.path_for(today)
    check("md 落在 data/diary/YYYY-MM-DD.md", path == root / "diary" / f"{today.isoformat()}.md", str(path))
    text = path.read_text(encoding="utf-8")
    check("首行是 # YYYY-MM-DD", text.splitlines()[0] == f"# {today.isoformat()}", text.splitlines()[0])
    check("带心情行", "> 心情：嘴硬但开心" in text)
    check("write_entry 返回索引条目", entry.get("date") == today.isoformat() and entry.get("chars", 0) > 10, str(entry))

    print("[2] 读回来")
    hit = diary.get(today)
    check("get() 拿到正文", bool(hit) and "白米饭" in (hit or {}).get("text", ""), str(hit)[:80])
    check("get() 的正文不含标题行/心情行",
          bool(hit) and not hit["text"].startswith("#") and "心情：" not in hit["text"], str((hit or {}).get("text", ""))[:40])
    check("get() 带 mood", (hit or {}).get("mood") == "嘴硬但开心")
    check("has() 今天 True / 前天 False",
          diary.has(today) and not diary.has(today - timedelta(days=3)))
    check("get() 没写过的日子返回 None", diary.get(today - timedelta(days=3)) is None)

    print("[3] 同一天覆盖 + 留旧稿")
    diary.write_entry("今天写了完全不同的另一篇，心情也变了。", today, mood="平静")
    versions = sorted((root / "diary" / ".versions").glob(f"{today.isoformat()}-*.md"))
    check("旧稿进 .versions/", len(versions) == 1, f"实际 {len(versions)} 份")
    check("旧稿内容是覆盖前那篇",
          bool(versions) and "白米饭" in versions[0].read_text(encoding="utf-8"))
    check("正文被覆盖成新的", "另一篇" in diary.path_for(today).read_text(encoding="utf-8"))
    check("索引里这一天只有一条",
          len([e for e in diary.entries(100) if e["date"] == today.isoformat()]) == 1)
    check("覆盖后记了 updated_at", "updated_at" in diary.entries(1)[0])

    print("[4] 索引倒序 / 字段 / 上限")
    diary.write_entry("补写昨天的日记，昨天在打游戏。", yesterday, mood="累")
    rows = diary.entries(10)
    check("索引按日期倒序", [e["date"] for e in rows][:2] == [today.isoformat(), yesterday.isoformat()],
          str([e["date"] for e in rows]))
    check("索引字段齐全",
          all(k in rows[0] for k in ("date", "title", "mood", "chars", "at", "tags")))
    check("title 有内容", bool(rows[0].get("title")), str(rows[0].get("title")))

    diary2, root2 = new_diary()
    seeded = [{"date": (today - timedelta(days=i)).isoformat(), "title": "旧", "mood": "", "chars": 1,
               "at": "2026-01-01T00:00:00", "tags": []} for i in range(1, 401)]
    (root2 / "diary" / "index.json").write_text(json.dumps(seeded, ensure_ascii=False), encoding="utf-8")
    diary2.write_entry("新的一篇。", today)
    check("索引最多留 400 条", len(diary2.entries(1000)) == 400, f"实际 {len(diary2.entries(1000))}")

    print("[5] recent_context")
    check("有日记时给一块", DIARY_HEADER in diary.recent_context(3, 500))
    check("带『10月31日：』这种行", f"{month_day(today)}：" in diary.recent_context(3, 500),
          diary.recent_context(3, 500)[:80])
    empty_diary, _ = new_diary()
    check("没写过日记返回空串", empty_diary.recent_context() == "")
    long_diary, _ = new_diary()
    long_diary.write_entry("今天" + "很长的一段废话，" * 80, today)
    clipped = long_diary.recent_context(3, 80)
    check("max_chars 是硬上限", len(clipped) <= 80, f"实际 {len(clipped)}")

    print("[6] should_write")
    fresh, root3 = new_diary()
    check("没到点不写", not fresh.should_write(datetime.combine(today, datetime.min.time()).replace(hour=21), hour=22))
    check("到点且今天没写 → 写",
          fresh.should_write(datetime.combine(today, datetime.min.time()).replace(hour=22, minute=10), hour=22))
    fresh.write_entry("今天已经写过啦。", today)
    check("今天写过就不再写",
          not fresh.should_write(datetime.combine(today, datetime.min.time()).replace(hour=23, minute=30), hour=22))
    gap_dir = Path(tempfile.mkdtemp(prefix="dfy-diary-gap-"))
    (gap_dir / "diary").mkdir(parents=True, exist_ok=True)
    gap_index = [{"date": (today - timedelta(days=1)).isoformat(), "title": "昨天", "mood": "", "chars": 5,
                  "at": datetime(today.year, today.month, today.day, 22, 0).isoformat(timespec="seconds"),
                  "tags": []}]
    (gap_dir / "diary" / "index.json").write_text(json.dumps(gap_index, ensure_ascii=False), encoding="utf-8")
    gap = Diary(gap_dir)
    check("离上次不足 min_gap_hours 不写",
          not gap.should_write(datetime.combine(today, datetime.min.time()).replace(hour=23), hour=22, min_gap_hours=20))

    print("[7] delete 是软删除")
    check("delete 返回 True", diary.delete(yesterday) is True)
    check("正文真的不在了", not diary.has(yesterday))
    trashed = list((root / "diary" / ".trash").glob(f"{yesterday.isoformat()}-*.md"))
    check("进 .trash/ 而不是消失", len(trashed) == 1, f"实际 {len(trashed)}")
    check("索引里也摘掉了", all(e["date"] != yesterday.isoformat() for e in diary.entries(100)))
    check("删不存在的返回 False", diary.delete(today - timedelta(days=9)) is False)

    print("[8] 路径解析 / 空文本")
    check("path_for 认 str/datetime/date",
          diary.path_for("2026-10-29") == diary.path_for(datetime(2026, 10, 29, 8, 0)) == diary.path_for(date(2026, 10, 29)),
          str(diary.path_for("2026-10-29")))
    blank, root4 = new_diary()
    check("空文本不写盘、返回 {}", blank.write_entry("   ") == {} and not list((root4 / "diary").glob("*.md")))

    print("[9] compose")
    fake = FakeLLM("今天阿明给我盛了白米饭，我嘴上说才不要，碗却空了。他笑了，我就假装生气。")
    out = compose(fake, {
        "date": today,
        "facts": ["阿明说今天的 token 还剩很多", "午饭是便利店的饭团"],
        "today_chat": ["他说晚上一起打游戏"],
        "mood": "开心",
        "promises": ["答应陪我看完那部片子"],
    }, persona_line="你是大肥鱼")
    check("compose 用假 llm 能出文", bool(out) and "白米饭" in out, out[:40])
    check("提示词带上了素材", "token 还剩很多" in fake.prompt and "一起打游戏" in fake.prompt)
    check("提示词里带日期和星期", today.isoformat() in fake.prompt and "周" in fake.prompt)
    check("system 里带人设", "大肥鱼" in fake.system, fake.system[:30])
    check("llm 抛异常时返回空串", compose(FakeLLM(raises=True), {"date": today}) == "")
    check("llm 为 None 时返回空串", compose(None, {"date": today}) == "")
    over = compose(FakeLLM("啊" * 900), {"date": today})
    check("超长输出被剪到 400 字以内", 0 < len(over) <= 400, f"实际 {len(over)}")
    check("空回复不算写成", compose(FakeLLM(""), {"date": today}) == "")

    print("[10] 坏索引自愈")
    broken, root5 = new_diary()
    (root5 / "diary" / "index.json").write_text("{这不是 json", encoding="utf-8")
    check("坏 index 不炸，从空索引起步", broken.entries(10) == [])
    check("坏索引被备份成 .bak-broken-*",
          bool(list((root5 / "diary").glob("index.json.bak-broken-*"))))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()