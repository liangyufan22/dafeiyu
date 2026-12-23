# -*- coding: utf-8 -*-
"""子系统注册表的守护测试：112 个模块必须各有归属，命令表不许写不存在的命令。

这套测试管的是「整合」这件事本身：
- 有人加了新模块却没登记 → [1] 红；
- 登记了但文件被删 → [1] 红；
- 子系统 key 重复 / 没写目的 → [2] 红；
- 登记的命令在代码里根本不存在（说明书会骗人）→ [4] 红。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import subsystems as S  # noqa: E402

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
    print("== [1] 覆盖：每个模块都有归属")
    cov = S.coverage()
    check(f"模块数 {cov['modules']} > 100", cov["modules"] > 100)
    check("没有未登记的模块", not cov["unregistered"], str(cov["unregistered"]))
    check("没有登记了却缺文件的模块", not cov["missing"], str(cov["missing"]))
    check("没有重复登记", not cov["duplicated"], str(cov["duplicated"]))
    check("coverage_ok", cov["ok"] is True)

    print("== [2] 结构：key/title/purpose/modules 都得有")
    keys = S.keys()
    check("key 唯一", len(keys) == len(set(keys)), str(keys))
    check("子系统 ≥ 8 个", len(keys) >= 8, str(len(keys)))
    for item in S.all():
        check(f"{item['key']} 有标题和目的",
              bool(item.get("title")) and len(str(item.get("purpose") or "")) > 6)
        check(f"{item['key']} 至少一个模块", len(item.get("modules") or []) > 0)

    print("== [3] 查询接口")
    check("get('memory') 拿得到", (S.get("memory") or {}).get("key") == "memory")
    check("modules_of('memory') 有 memory_bank",
          "memory_bank" in S.modules_of("memory"), str(S.modules_of("memory")))
    check("owner_of('memory_bank') == memory", S.owner_of("memory_bank") == "memory")
    check("owner_of('deepseek_qq.onebot') == kernel", S.owner_of("deepseek_qq.onebot") == "kernel")
    check("陌生模块返回空", S.owner_of("not_a_module") == "")
    check("get 未知 key 返回 None", S.get("nope") is None)

    print("== [4] 命令表：登记的命令必须真的在代码里")
    src_all = "\n".join(
        p.read_text("utf-8", errors="replace") for p in (ROOT / "deepseek_qq").glob("*.py")
    )
    missing = []
    for item in S.all():
        for cmd in item.get("commands", []):
            word = str(cmd).lstrip("/").split(" ")[0]
            if not word:
                continue
            if word not in src_all:
                missing.append(f"{item['key']}:{word}")
            else:
                # 还得真是一个命令词（出现在 command in (...) 那样的元组里）
                if f'"{word}"' not in src_all and f"'{word}'" not in src_all:
                    missing.append(f"{item['key']}:{word}(没当命令词用)")
    check("没有凭空写出来的命令", not missing, str(missing[:8]))

    print("== [5] 体检接口")
    h = S.health()
    check("items 数量对得上", len(h["items"]) == len(S.all()), str(len(h["items"])))
    check("默认没有 error", h["ok"] is True, str([i for i in h["items"] if i["status"] == "error"]))
    check("每项都有状态", all(i["status"] in ("ok", "warn", "error") for i in h["items"]))

    print("== [6] 总览与 markdown")
    ov = S.overview()
    check("overview 带 count", ov["count"] == len(S.all()))
    check("overview 每项有 modules 列表", all(isinstance(i["modules"], list) for i in ov["items"]))
    md = S.to_markdown()
    check("markdown 含每个标题", all(s["title"] in md for s in S.all()))
    check("markdown 含子系统目录标题", "子系统目录" in md)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())