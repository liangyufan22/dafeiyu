# -*- coding: utf-8 -*-
"""P9 页面读取/题目提取测试（2026-11-19）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.page_digest import digest_page, render_digest  # noqa: E402
from deepseek_qq.pc_desktop import PcDesktop  # noqa: E402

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
    raw = {
        "ok": True, "title": "计算机网络作业", "url": "https://x/assignment",
        "text": "计算机网络\n1. TCP 在哪一层？\nA. 应用层\nB. 传输层\n"
                "2. IP 地址长度？\nA. 32 位\nB. 64 位\n3. 说明三次握手。\n"
                "提交\n提交成功",
    }
    d = digest_page(raw)
    check("读取成功", d.get("ok") is True, str(d))
    check("标题保留", d.get("title") == "计算机网络作业")
    check("识别题目", d.get("question_count") == 3, str(d.get("question_count")))
    check("选项进第一题", len(d["questions"][0]["options"]) == 2, str(d["questions"][0]))
    check("正文保留", "三次握手" in d.get("text", ""))
    text = render_digest(d)
    check("渲染含标题", "计算机网络作业" in text)
    check("渲染含题号", "1." in text and "2." in text)

    check("失败页拒绝", digest_page({"ok": False, "error": "没开"}).get("ok") is False)
    check("空正文不炸", digest_page({"ok": True, "text": ""}).get("question_count") == 0)

    # 真机踩到过：两道题被压在一行，模型把答案也合成一条。
    inline = {
        "ok": True, "title": "P20 答题验收", "url": "https://x/q",
        "text": "1. TCP 三次握手的作用是什么？2. HTTP 默认端口是多少？A. 80 B. 443",
    }
    d2 = digest_page(inline)
    check("同一行两题被切开", d2.get("question_count") == 2, str(d2.get("questions")))
    check("第一题题干保留", "三次握手" in str(d2["questions"][0].get("stem")),
          str(d2["questions"][0]))
    check("第二题题干保留", "HTTP" in str(d2["questions"][1].get("stem")),
          str(d2["questions"][1]))
    check("同一行选项被切开", len(d2["questions"][1].get("options") or []) == 2,
          str(d2["questions"][1].get("options")))

    import tempfile

    class FakeDesktop:
        def __init__(self, folder: str):
            self.data_dir = folder

        def cdp_info(self, title: str = ""):
            return raw

        def _record(self, *args, **kwargs):
            return None

    with tempfile.TemporaryDirectory() as folder:
        fake = FakeDesktop(folder)
        result = PcDesktop.cdp_read(fake, "")
        check("读取方法返回成功", result.get("ok") is True, str(result))
        check("落盘路径存在", bool(result.get("path")) and Path(result["path"]).exists(),
              str(result.get("path")))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
