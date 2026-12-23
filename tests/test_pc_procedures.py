# -*- coding: utf-8 -*-
"""P1 轻量规划器测试（2026-11-19）：只编译高确定性文件命令。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_procedures import compile_goal, preview  # noqa: E402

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


class FakeOps:
    def resolve(self, text):
        return f"C:/fake/{text.strip()}"


def main() -> int:
    ops = FakeOps()

    print("== 高确定性文件命令")
    mk = compile_goal("新建文件夹 下载/报告", fileops=ops)
    check("新建文件夹有一步", len(mk) == 1 and len(mk[0].steps) == 1)
    check("cap 是 mkdir", mk[0].steps[0].cap == "file.mkdir")
    check("验收是 is_dir", mk[0].steps[0].verify["type"] == "is_dir")
    check("路径走 resolve", "fake" in mk[0].steps[0].args["path"]
          and "报告" in mk[0].steps[0].args["path"])

    wr = compile_goal("新建文件 桌面/笔记.txt 内容：大肥鱼测试", fileops=ops)
    check("新建文件 cap", wr and wr[0].steps[0].cap == "file.write", str(wr))
    check("新建文件内容", wr and wr[0].steps[0].args["text"] == "大肥鱼测试", str(wr))
    check("新建文件验收含文本", wr and wr[0].steps[0].verify["checks"][1]["type"] == "file_equals")
    wr_empty = compile_goal("写文件 桌面/空.txt", fileops=ops)
    check("空文件 cap", wr_empty and wr_empty[0].steps[0].cap == "file.write", str(wr_empty))
    check("空文件验收 0 字节", wr_empty and wr_empty[0].steps[0].verify["checks"][1]["type"] == "size_max")
    check("新建文件夹不被写文件抢", compile_goal("新建文件夹 桌面/目录", fileops=ops)[0].steps[0].cap == "file.mkdir")

    rn = compile_goal("重命名 桌面/a.txt 为 b.txt", fileops=ops)
    check("重命名 cap", rn and rn[0].steps[0].cap == "file.rename", str(rn))
    check("重命名新名字", rn and rn[0].steps[0].args["new_name"] == "b.txt", str(rn))
    check("重命名验收定位新路径", rn and rn[0].steps[0].verify["checks"][0]["path"].endswith("b.txt"),
          str(rn))

    ap = compile_goal("追加文件 桌面/笔记.txt 内容：第二段", fileops=ops)
    check("追加文件 cap", ap and ap[0].steps[0].cap == "file.append", str(ap))
    check("追加文件内容", ap and ap[0].steps[0].args["text"] == "第二段", str(ap))
    check("追加文件验收含文本", ap and ap[0].steps[0].verify["checks"][1]["type"] == "file_contains")
    check("空追加不生成", compile_goal("追加文件 桌面/笔记.txt 内容：", fileops=ops) == [])

    ow = compile_goal("覆盖文件 桌面/笔记.txt 内容：新全文", fileops=ops)
    check("覆盖文件 cap", ow and ow[0].steps[0].cap == "file.overwrite", str(ow))
    check("覆盖文件内容", ow and ow[0].steps[0].args["text"] == "新全文", str(ow))
    check("覆盖文件验收用精确文本", ow and ow[0].steps[0].verify["checks"][1]["type"] == "file_equals")

    cp = compile_goal("复制 桌面/a.txt 到 文档/b.txt", fileops=ops)
    check("复制 cap", cp[0].steps[0].cap == "file.copy")
    check("复制验收", cp[0].steps[0].verify["checks"][0]["type"] == "is_file")

    mv = compile_goal("移动 a 到 b", fileops=ops)
    check("移动验收含源不存在", mv[0].steps[0].verify["checks"][1]["type"] == "not_exists")

    ar = compile_goal("压缩 文档 到 备份.zip", fileops=ops)
    check("压缩 cap", ar[0].steps[0].cap == "file.archive")

    tr = compile_goal("隔离 下载/临时文件.txt", fileops=ops)
    check("隔离 cap", tr[0].steps[0].cap == "file.trash")

    org = compile_goal("整理下载", fileops=ops)
    check("整理用复合动作", org[0].steps[0].cap == "file.organize_execute")
    check("整理要人工验收", org[0].steps[0].verify["type"] == "manual")

    print("== 网页打开")
    web = compile_goal("打开网址 https://mooc.example.edu/course/1", fileops=ops)
    check("网址生成一步", len(web) == 1 and len(web[0].steps) == 1, str(web))
    check("打开网页 cap", web[0].steps[0].cap == "browser.open")
    check("验收用页面地址", web[0].steps[0].verify["type"] == "page_url_contains")
    check("验收 host 正确", web[0].steps[0].verify["text"] == "mooc.example.edu")
    check("非 http 不生成", compile_goal("打开网址 file:///C:/a.txt", fileops=ops) == [])

    print("== 不认识的不要猜")
    check("学习通作业不生成", compile_goal("打开学习通帮我完成计算机网络作业", fileops=ops) == [])
    check("空目标不生成", compile_goal("", fileops=ops) == [])
    check("无路径复制不生成", compile_goal("复制一下", fileops=ops) == [])
    check("压缩非 zip 不生成", compile_goal("压缩 a 到 b.rar", fileops=ops) == [])

    print("== 预览")
    text = preview(mk)
    check("预览有规划结果", "规划结果" in text)
    check("预览有步骤", "file.mkdir" in text)
    check("空规划有提示", "不猜" in preview([]))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
