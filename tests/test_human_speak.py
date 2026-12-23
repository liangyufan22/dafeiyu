"""系统话的人话层（P1）的守护。

审计里她最丢人的两类：
- 施工腔直发：「我自己改了一处：控制台 /api/config 白名单…（20261024_215458_366）。已经备份、编译…」
- 拿机况答人际问题、念 ID/路径/字节。

`deepseek_qq/humanize.py` 是系统事件的统一出口：先套人话模板，再清残留 ID/路径/字节，
最后过一遍出戏闸。这个文件钉住：模板都在、字段缺了不崩、技术渣子清干净、脏话不被误伤。
（注意：`tests/test_humanize.py` 是旧的"拟人节奏"测试，管的是分气泡，别混。）
"""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import humanize, voice_guard as vg  # noqa: E402

vg._log_hit = lambda *a, **k: None  # type: ignore[assignment]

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


JARGON_WORDS = ("/api", "白名单", "字节", "日志", "分支", "提交", "接口", "配置项",
                "20261024", "_215458", "deepseek_qq", "data/", ".py")


def lean(text: str) -> None:
    """一句话里不许有技术渣子。"""
    for w in JARGON_WORDS:
        check(f"「{w}」没漏出去：{text[:18]}…", w not in text, text)


def main() -> None:
    print("== 模板都在 ==")
    for kind in ("self_edit", "self_edit_failed", "proposal", "rollback", "learned",
                 "follow", "reminder", "bot_blocked", "group_invite", "sticker",
                 "catch_up", "done"):
        check(f"有 {kind} 模板", kind in humanize.TEMPLATES, str(list(humanize.TEMPLATES)))

    print("== 自己改自己：说人话、不提路径不提字节 ==")
    line = humanize.event(
        "self_edit",
        summary="把「记忆找东西」改得会认近义词了（deepseek_qq/memory_bank.py 改了 34 行，备份在 data/self_dev/backups/）",
    )
    check("开头是人话", line.startswith("我刚给自己动了个小手术"), line)
    check("说了已经生效", "生效" in line, line)
    check("没有文件路径", "deepseek_qq" not in line and "data/" not in line and ".py" not in line, line)
    check("没有行数/字节", "34 行" not in line and "字节" not in line, line)
    lean(line)
    fail_line = humanize.event("self_edit_failed")
    check("失败也说得像人话", "没改成" in fail_line or "退回去" in fail_line, fail_line)
    lean(fail_line)

    print("== 念 ID / 路径 / 字节：全清 ==")
    dirty = "改好了（20261024_215458_366），文件 C:\\Users\\x\\deepseek_qq\\server.py 写了 875 字节"
    clean = humanize.plain(dirty)
    check("清了时间戳 ID", "20261024" not in clean, clean)
    check("清了路径", "server.py" not in clean and "C:\\" not in clean, clean)
    check("清了字节数", "875" not in clean and "字节" not in clean, clean)
    check("剩下的是人话", bool(clean.strip()), clean)
    snake = humanize.plain("我改了 _maybe_interject_memory 这个函数")
    check("清了下划线函数名", "_maybe_interject_memory" not in snake, snake)
    check("不留空括号", "（）" not in humanize.plain("改好了（）"), humanize.plain("改好了（）"))

    print("== 词替换：技术词→人话（意思不丢）==")
    cases = [
        "我把 /api/config 的白名单改了",
        "接口参数改了",
        "重构了一遍",
        "修了个 bug",
        "日志里报错",
    ]
    banned = {"我把 /api/config 的白名单改了": ("/api", "白名单"),
              "接口参数改了": ("接口", "参数"),
              "重构了一遍": ("重构",),
              "修了个 bug": ("bug",),
              "日志里报错": ("日志",)}
    for raw in cases:
        out = humanize.plain(raw)
        check(f"替换：{raw}", all(w not in out for w in banned[raw]), out)
    check("替换后还读得通", "控制台的设置" in humanize.plain("我把 /api/config 的白名单改了"),
          humanize.plain("我把 /api/config 的白名单改了"))

    print("== scrub：最后一道保险 ==")
    out = humanize.scrub("我自己改了一处：控制台 /api/config 白名单（20261024_215458_366）。已经备份、编译、跑过测试，重启后生效。")
    check("施工句整句被摘掉", "/api" not in out and "编译" not in out, out)
    check("还有话说（不空）", bool(out.strip()), out)
    check("空输入不炸", humanize.scrub("") == "")
    check("纯正常话原样通过", humanize.scrub("今天好热啊") == "今天好热啊", humanize.scrub("今天好热啊"))
    check("脏话一个字都不动", "你他妈管我吃什么token" in humanize.scrub("你他妈管我吃什么token"),
          humanize.scrub("你他妈管我吃什么token"))

    print("== 事件字段缺了不崩 ==")
    for kind in humanize.TEMPLATES:
        line = humanize.event(kind)
        check(f"{kind} 缺字段也不抛", isinstance(line, str), line[:30])
    check("未知事件不炸", isinstance(humanize.event("不存在的类型"), str))
    check("未知事件带 text 就回 text", humanize.event("不存在的类型", text="兜底的话") == "兜底的话")

    print("== 提醒 / 追更 / 群 / 表情包的口气 ==")
    rem = humanize.event("reminder")
    check("提醒以「到点了」开头", rem.startswith("到点了"), rem)
    fol = humanize.event("follow", up="某某UP", title="一条视频")
    check("追更有 UP 和标题", "某某UP" in fol and "一条视频" in fol, fol)
    blocked = humanize.event("bot_blocked", name="某某")
    check("拦了机器人也说得客气", "某某" in blocked and "挡" in blocked, blocked)
    inv = humanize.event("group_invite", gid="900100001")
    check("群邀请带群号（群号是阿明要看的）", "900100001" in inv, inv)
    st = humanize.event("sticker", count=12)
    check("表情包说张数", "12" in st, st)
    cu = humanize.event("catch_up", count=6)
    check("补消息说条数", "6" in cu, cu)

    print("== 数据安全：模板里不许出现技术词 ==")
    body = " ".join(humanize.TEMPLATES.values())
    for w in ("/api", "json", "None", "null", "bytes", "{}", "log"):
        check(f"模板里没有 {w}", w not in body, w)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()