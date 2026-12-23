"""能力卡（Skill）机制守护。

能力卡把"给她加个能力"从改主代码变成"新建一个目录 + skill.json"。这个文件钉住八件事：
1. `skills/` 里那 3 张示例卡真能加载、字段齐全；
2. 按关键词命中/不命中（以及多命中排前面）；
3. mode 过滤（群专用卡不出现在私聊）；
4. `assemble()` 拼接与 `max_chars` 截断；
5. `create()` 原子落盘、reload 后读得到、非法 id 被拒；
6. `set_enabled()` 改完 index/命中都跟着变；
7. 坏 JSON / 顶层不是对象 / 目录不存在都不炸，只在 index 里标 broken；
8. `selftest()` 对 3 张示例都是 ok，对坏卡和空 prompt 会红。

全程只动临时目录（`tempfile` + 拷贝），**绝不改项目里的 `skills/`**。
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.skillkit import SkillKit  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

PASS = 0
FAIL = 0

EXAMPLES = {"bili-follow", "promise-keeper", "diary-habit"}


def check(name: str, ok: bool, detail: object = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ OK ] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def ids(skills: list) -> list[str]:
    return [s.id for s in skills]


def copy_skills() -> Path:
    """把真实 skills/ 里的**示例卡**拷到临时目录，随便改都不会碰真卡。

    只拷 3 张示例：她自己造的卡（`source: self`）随用随增，
    这个文件钉的是示例卡与机制，不该被她的新卡带崩。
    """
    dst = Path(tempfile.mkdtemp(prefix="dfy-skills-")) / "skills"
    dst.mkdir(parents=True)
    for sid in sorted(EXAMPLES):
        src = ROOT / "skills" / sid
        if src.is_dir():
            shutil.copytree(src, dst / sid)
    return dst
    return dst


def write_spec(folder: Path, spec: dict) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "skill.json").write_text(
        json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def prompt_of(kit: SkillKit, sid: str) -> str:
    skill = kit.get(sid)
    return skill.prompt if skill else ""


def main() -> None:
    # ---------- [1] 加载 3 张示例卡 ----------
    print("[1] 加载 skills/ 里的 3 张示例卡")
    kit = SkillKit(copy_skills())
    loaded = kit.all()
    check("加载到 3 张卡", len(loaded) == 3, ids(loaded))
    check("id 与示例目录一致", {s.id for s in loaded} == EXAMPLES, ids(loaded))
    check("没有读坏的卡", all(not s.broken for s in loaded), [s.error for s in loaded if s.broken])
    check("每张卡 prompt 都够长（>=60 字）", all(len(s.prompt) >= 60 for s in loaded),
          [len(s.prompt) for s in loaded])
    check("prompt 是第二人称（含『你』）", all("你" in s.prompt for s in loaded))
    check("prompt 里没有禁令措辞（不许/不要/禁止）",
          not any(word in s.prompt for s in loaded for word in ("不许", "不要", "禁止", "严禁", "不准")))
    check("每张卡都有触发词", all(s.keywords for s in loaded))
    check("每张卡 modes 有效", all(s.modes and set(s.modes) <= {"chat", "group"} for s in loaded))
    check("prompt 文件都在 skills/<id>/skill.json 下",
          all(s.path.name == "skill.json" and s.path.parent.name == s.id for s in loaded))
    check("get() 拿得到", kit.get("diary-habit") is not None)
    check("get() 拿不到返回 None", kit.get("没有这张") is None)
    rows = kit.index()
    need = {"id", "name", "desc", "enabled", "version", "modes", "tools"}
    check("index() 每行 7 个必备字段", all(need <= set(row) for row in rows), rows[:1])
    check("index() 与 all() 数量一致", len(rows) == len(loaded))

    # ---------- [2] 关键词命中 / 不命中 ----------
    print("[2] 按关键词命中 / 不命中")
    check("『那个UP主更新了没』命中追更", "bili-follow" in ids(kit.match("那个UP主更新了没", mode="chat")))
    check("『B站上有啥好看的』命中追更", "bili-follow" in ids(kit.match("B站上有啥好看的", mode="chat")))
    check("『UP 主』中间带空格也命中", "bili-follow" in ids(kit.match("UP 主 更新了", mode="chat")))
    check("『说好纪念日的事』命中约定", "promise-keeper" in ids(kit.match("说好纪念日的事", mode="chat")))
    check("『今天怎么样』命中日记", "diary-habit" in ids(kit.match("今天怎么样", mode="chat")))
    check("不相干的一句不命中", kit.match("今天天气不错", mode="chat") == [],
          ids(kit.match("今天天气不错", mode="chat")))
    check("空 query 不命中", kit.match("", mode="chat") == [])
    check("没有命中时 assemble 返回空串", kit.assemble("今天天气不错") == "",
          repr(kit.assemble("今天天气不错")))
    check("limit=1 只给一张", len(kit.match("追更的UP主更新了B站视频", mode="chat", limit=1)) == 1)
    check("limit=0 一张都不给", kit.match("追更", mode="chat", limit=0) == [])

    # 多个关键词命中排前面（临时目录里造两张同款卡）
    tmp = copy_skills()
    kit2 = SkillKit(tmp)
    kit2.create("weak-card", {
        "name": "弱卡", "desc": "只命中一个词",
        "when": {"keywords": ["追更"]},
        "prompt": "【弱卡】你听到追更这个词，就顺着他说一句你也在等。",
    })
    kit2.create("strong-card", {
        "name": "强卡", "desc": "命中三个词",
        "when": {"keywords": ["追更", "更新了", "UP主"]},
        "prompt": "【强卡】你听到追更、更新、UP 主这几个词，就说清你在等谁。",
    })
    ranked = ids(kit2.match("追更的UP主更新了", mode="chat", limit=3))
    check("多命中排前面（强卡在弱卡前）",
          ranked.index("strong-card") < ranked.index("weak-card"), ranked)
    check("弱卡也还在结果里", "weak-card" in ranked, ranked)
    check("示例卡按命中数不被新卡挤掉", "bili-follow" in ranked, ranked)

    # ---------- [3] mode 过滤 ----------
    print("[3] mode 过滤")
    kit2.create("group-only", {
        "name": "群专用", "desc": "只在群里出现",
        "modes": ["group"],
        "when": {"keywords": ["追更"]},
        "prompt": "【群追更】你在群里聊到追更时，只随口说一句你在等哪一部。",
    })
    check("group 模式命中群专用卡", "group-only" in ids(kit2.match("追更", mode="group")))
    check("chat 模式拿不到群专用卡", "group-only" not in ids(kit2.match("追更", mode="chat")))
    check("chat 模式的 assemble 不含群专用 prompt",
          "群追更" not in kit2.assemble("追更", mode="chat"))
    check("group 模式的 assemble 包含群专用 prompt",
          "群追更" in kit2.assemble("追更", mode="group", max_chars=4000))
    check("通用卡在 group 模式也命中", "bili-follow" in ids(kit2.match("追更", mode="group")))
    check("private 归到 chat", "diary-habit" in ids(kit2.match("今天怎么样", mode="private")))
    check("proactive 归到 chat", "diary-habit" in ids(kit2.match("今天怎么样", mode="proactive")))
    check("不认识的 mode 谁都不命中", kit2.match("追更", mode="reflect") == [],
          ids(kit2.match("追更", mode="reflect")))

    # ---------- [4] assemble 拼接与截断 ----------
    print("[4] assemble 拼接与截断")
    full = kit2.assemble("写日记", mode="chat", limit=2, max_chars=4000)
    diary_prompt = prompt_of(kit2, "diary-habit")
    lite_prompt = "【轻日记】你把今天的一件小事记成一行，写完念给他听，语气软一点就行。"
    kit2.create("diary-lite", {
        "name": "轻日记", "desc": "一句话日记",
        "when": {"keywords": ["日记"]},
        "prompt": lite_prompt,
    })
    full = kit2.assemble("写日记", mode="chat", limit=2, max_chars=4000)
    check("两张卡都拼进来", diary_prompt in full and lite_prompt in full, full[:60])
    check("段与段之间空一行", full.count("\n\n") == 1, repr(full[:40]))
    check("拼接结果没有多余首尾空白", full == full.strip())
    check("limit=1 只拼一张", full.count("\n\n") == 1 and len(kit2.assemble("写日记", limit=1, max_chars=4000)) < len(full))
    short = kit2.assemble("写日记", mode="chat", limit=2, max_chars=60)
    check("max_chars=60 时不超过 60", len(short) <= 60, f"{len(short)} {short!r}")
    check("截断处补了省略号", short.endswith("…"), short[-10:])
    tiny = kit2.assemble("写日记", mode="chat", limit=2, max_chars=20)
    check("max_chars=20 也不超预算", len(tiny) <= 20, f"{len(tiny)} {tiny!r}")
    check("一张都放不下就返回空", kit2.assemble("写日记", mode="chat", limit=2, max_chars=2) == "")
    check("默认 max_chars 是 600 以内", len(kit2.assemble("写日记")) <= 600, len(kit2.assemble("写日记")))

    # ---------- [5] create / reload / 非法 id ----------
    print("[5] create 落盘、reload 读得到、非法 id 被拒")
    tmp2 = copy_skills()
    kit3 = SkillKit(tmp2)
    spec = {
        "name": "看天气",
        "desc": "她会查今天的天气",
        "modes": ["chat"],
        "when": {"keywords": ["天气", "下雨"]},
        "prompt": "【天气】你聊到天气时，先说今天大概多少度、要不要带伞，再问他那边热不热。",
        "tools": ["weather"],
        "config": {"city": "示例城市"},
    }
    made = kit3.create("weather-chat", spec)
    check("create 返回的卡 id 对", made.id == "weather-chat", made.id)
    check("create 落了 skill.json", (tmp2 / "weather-chat" / "skill.json").is_file())
    check("没有留下 .tmp 残骸",
          not [p.name for p in (tmp2 / "weather-chat").iterdir() if p.name.endswith(".tmp")])
    fresh = SkillKit(tmp2)
    check("新开的 kit reload 读得到", fresh.get("weather-chat") is not None)
    check("新卡能命中自己的关键词", "weather-chat" in ids(fresh.match("今天天气怎么样")))
    check("落盘字段完整", fresh.get("weather-chat").keywords == ["天气", "下雨"])
    check("config 原样保留", fresh.get("weather-chat").config.get("city") == "示例城市")
    on_disk = json.loads((tmp2 / "weather-chat" / "skill.json").read_text(encoding="utf-8"))
    check("磁盘上 9 个必备字段都在",
          {"id", "name", "desc", "version", "enabled", "modes", "when", "prompt", "tools"} <= set(on_disk),
          sorted(on_disk))
    for bad in ["Bad", "a b", "中文卡", "-lead", "trail-", "", "a_b", "x" * 60]:
        rejected = False
        try:
            kit3.create(bad, spec)
        except ValueError:
            rejected = True
        check(f"非法 id 被拒：{bad!r}", rejected)
    check("被拒的 id 没落盘", not (tmp2 / "Bad").exists() and not (tmp2 / ("x" * 60)).exists())
    empty_prompt_rejected = False
    try:
        kit3.create("empty-prompt", {"name": "空", "when": {"keywords": ["x"]}})
    except ValueError:
        empty_prompt_rejected = True
    check("空 prompt 被拒", empty_prompt_rejected)
    no_keyword_rejected = False
    try:
        kit3.create("no-keyword", {"name": "没词", "prompt": "【无所谓】你随便说一句。"})
    except ValueError:
        no_keyword_rejected = True
    check("没有关键词被拒", no_keyword_rejected)
    check("被拒的卡没进 index", "empty-prompt" not in ids(kit3.all()))

    # ---------- [6] set_enabled ----------
    print("[6] set_enabled 改完 index / 命中跟着变")
    off = kit3.set_enabled("weather-chat", False)
    check("返回的卡 enabled 变 False", off.enabled is False)
    row = next(r for r in kit3.index() if r["id"] == "weather-chat")
    check("index 反映已关闭", row["enabled"] is False)
    check("关掉的卡不再命中", "weather-chat" not in ids(kit3.match("今天天气怎么样")))
    raw = json.loads((tmp2 / "weather-chat" / "skill.json").read_text(encoding="utf-8"))
    check("磁盘 enabled 写成 false", raw["enabled"] is False)
    check("别的字段没被改坏",
          raw["name"] == "看天气" and raw["when"]["keywords"] == ["天气", "下雨"] and raw["config"]["city"] == "示例城市")
    kit3.set_enabled("weather-chat", True)
    check("重新打开又能命中", "weather-chat" in ids(kit3.match("今天天气怎么样")))
    check("示例卡默认都是开的", all(r["enabled"] for r in kit3.index() if r["id"] in EXAMPLES))
    unknown_rejected = False
    try:
        kit3.set_enabled("没有这张", True)
    except KeyError:
        unknown_rejected = True
    check("改不存在的卡抛 KeyError", unknown_rejected)

    # ---------- [7] 坏 JSON 不炸 ----------
    print("[7] 坏 JSON / 怪文件都不炸")
    tmp3 = copy_skills()
    (tmp3 / "bili-follow" / "skill.json").write_text('{"id": "bili-follow", 坏掉了', encoding="utf-8")
    try:
        kit4 = SkillKit(tmp3)
        built = True
    except Exception as exc:  # noqa: BLE001 - 就是要抓"炸了"
        kit4 = None
        built = False
        print(f"        构造时抛了：{exc!r}")
    check("坏 json 不抛异常", built)
    if kit4 is not None:
        bad = kit4.get("bili-follow")
        check("坏卡被标 broken", bad is not None and bad.broken is True)
        check("坏卡带着错误原因", bool(bad and bad.error))
        row = next((r for r in kit4.index() if r["id"] == "bili-follow"), None)
        check("index 里标 broken", row is not None and row["broken"] is True)
        check("坏卡不参与命中", "bili-follow" not in ids(kit4.match("追更的UP主更新了")))
        check("坏卡不参与 assemble", "【追更】" not in kit4.assemble("追更的UP主更新了"))
        check("坏卡自检 ok=False", kit4.selftest("bili-follow")["ok"] is False)
        check("好卡不受影响（还剩 2 张）", len([s for s in kit4.all() if not s.broken]) == 2,
              ids(kit4.all()))
        (tmp3 / "odd-array").mkdir(parents=True, exist_ok=True)
        (tmp3 / "odd-array" / "skill.json").write_text("[1, 2, 3]", encoding="utf-8")
        (tmp3 / "bad-id").mkdir(parents=True, exist_ok=True)
        (tmp3 / "bad-id" / "skill.json").write_text(
            json.dumps({"id": "Bad_ID", "prompt": "x", "when": {"keywords": ["x"]}}, ensure_ascii=False),
            encoding="utf-8",
        )
        (tmp3 / "no-spec").mkdir(parents=True, exist_ok=True)
        kit4.reload()
        check("顶层是数组也标 broken", kit4.get("odd-array") is not None and kit4.get("odd-array").broken)
        check("id 非法也标 broken", kit4.get("bad-id") is not None and kit4.get("bad-id").broken)
        check("没有 skill.json 的目录直接跳过", kit4.get("no-spec") is None)
    empty_kit = SkillKit(Path(tempfile.mkdtemp(prefix="dfy-skills-empty-")) / "还没有这个目录")
    check("目录不存在也不炸", empty_kit.all() == [])
    check("空目录 index 是空列表", empty_kit.index() == [])
    check("空目录 assemble 返回空串", empty_kit.assemble("追更") == "")
    check("空目录 selftest ok=False", empty_kit.selftest()["ok"] is False)

    # ---------- [8] selftest 对 3 张示例都 ok ----------
    print("[8] selftest")
    result = kit.selftest()
    bad_checks = [c for c in result["checks"] if not c["ok"]]
    check("3 张示例 selftest 全过", result["ok"] is True, bad_checks[:3])
    check("selftest.skills == 3", result["skills"] == 3, result["skills"])
    check("checks 覆盖每张卡", {c["skill"] for c in result["checks"]} == EXAMPLES,
          {c["skill"] for c in result["checks"]})
    check("checks 条数足够（每卡 >= 12 项）", len(result["checks"]) >= 36, len(result["checks"]))
    check("每条 check 四字段齐",
          all({"skill", "check", "ok", "detail"} <= set(c) for c in result["checks"]))
    for sid in sorted(EXAMPLES):
        one = kit.selftest(sid)
        check(f"单卡自检 ok：{sid}", one["ok"] is True and one["skills"] == 1,
              [c for c in one["checks"] if not c["ok"]][:2])
    missing = kit.selftest("没有这张卡")
    check("自检不存在的卡 ok=False", missing["ok"] is False and missing["skills"] == 0)

    tmp4 = copy_skills()
    write_spec(tmp4 / "hollow", {
        "id": "hollow", "name": "空壳", "desc": "没写 prompt",
        "modes": ["chat"], "when": {"keywords": ["空"]}, "prompt": "   ",
    })
    hollow = SkillKit(tmp4).selftest("hollow")
    check("空 prompt 的卡自检会红", hollow["ok"] is False)
    check("红的原因指向 prompt",
          any((not c["ok"]) and "prompt" in c["check"] for c in hollow["checks"]),
          [c["check"] for c in hollow["checks"] if not c["ok"]])

    tmp5 = copy_skills()
    write_spec(tmp5 / "moved", {
        "id": "another-id", "name": "搬家", "desc": "id 和目录不一样",
        "modes": ["chat"], "when": {"keywords": ["搬家"]},
        "prompt": "【搬家】你记得他上次说要从这个房间搬到另一个房间。",
    })
    moved = SkillKit(tmp5)
    check("id 与目录不一致的卡能读出来", moved.get("another-id") is not None)
    check("但自检会红", moved.selftest("another-id")["ok"] is False)

    tmp6 = copy_skills()
    write_spec(tmp6 / "min-hits", {
        "id": "min-hits", "name": "两条才算", "desc": "要两个关键词",
        "modes": ["chat"], "when": {"keywords": ["日记", "今天怎么样"], "min_hits": 2},
        "prompt": "【两条日记】你听到日记和今天怎么样同时出现，才把它记成一篇。",
    })
    kit6 = SkillKit(tmp6)
    check("min_hits=2 只命中一个词时不触发",
          "min-hits" not in ids(kit6.match("写日记吧", mode="chat")))
    check("min_hits=2 命中两个词才触发",
          "min-hits" in ids(kit6.match("日记里写一句今天怎么样", mode="chat")))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()