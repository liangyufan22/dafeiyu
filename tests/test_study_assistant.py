# -*- coding: utf-8 -*-
"""学习助手测试（P20）：只验证草稿生成、读页回退、落盘，不碰桌面。"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.study_assistant import (  # noqa: E402
    answer_current_page,
    answer_digest,
    read_current_page,
    render_study,
)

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


class FakeLLM:
    def __init__(self, reply=None, error=None):
        self.reply = reply
        self.error = error
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return self.reply


class FakeBridge:
    def __init__(self, cdp=None, uia=None):
        self.cdp = cdp
        self.uia = uia
        self.calls = []

    def available(self, cap):
        return cap in ("browser.cdp", "ui.page")

    def call(self, cap, args=None):
        self.calls.append((cap, dict(args or {})))
        result = self.cdp if cap == "browser.cdp" else self.uia
        return dict(result or {"ok": False, "error": f"{cap} 不可用"})


def main() -> int:
    print("=== P20 学习助手 ===")
    digest = {
        "ok": True, "title": "计算机网络作业", "url": "https://example.com/hw",
        "text": "1. TCP 三次握手的作用是什么？\n2. 下列哪个是传输层协议？A. IP B. TCP C. ARP",
        "questions": [
            {"stem": "TCP 三次握手的作用是什么？", "options": []},
            {"stem": "下列哪个是传输层协议？", "options": ["A. IP", "B. TCP", "C. ARP"]},
        ],
    }
    reply = json.dumps({
        "answers": [
            {"index": 2, "stem": "下列哪个是传输层协议？", "answer": "B. TCP",
             "confidence": 0.95, "reason": "TCP 是传输层协议"},
            {"index": 1, "stem": "TCP 三次握手的作用是什么？",
             "answer": "建立可靠连接、同步序号并确认双方收发能力",
             "confidence": 0.82, "reason": "三次握手用于连接建立"},
        ],
        "summary": "两道题都按页面内容作答",
    }, ensure_ascii=False)
    llm = FakeLLM(reply)
    result = answer_digest(digest, llm)
    check("生成两道草稿", result.get("ok") and len(result.get("answers") or []) == 2, str(result))
    check("答案按题号排序", [x["index"] for x in result["answers"]] == [1, 2], str(result))
    check("保留置信度", result["answers"][1]["confidence"] == 0.95, str(result))
    check("草稿明确不自动提交", "不自动提交" in render_study(result))

    # 题数守恒：页面明明有两个编号题，只切出一道、只答一条，必须标不一致，
    # 不能再用 max(len(questions), len(answers)) 把它抹平。
    merged = {
        "ok": True, "title": "合并题", "url": "https://example.com/q",
        "text": "1. TCP 作用？2. HTTP 端口？",
        "questions": [{"stem": "1. TCP 作用？2. HTTP 端口？", "options": []}],
        "numbered_count": 2,
    }
    merged_reply = json.dumps({
        "answers": [{"index": 1, "answer": "1. 建立连接；2. 80", "confidence": 0.9}],
        "summary": "页面仅含一道综合题",
    }, ensure_ascii=False)
    result_merged = answer_digest(merged, FakeLLM(merged_reply))
    check("合并题仍出草稿", result_merged.get("ok") is True, str(result_merged))
    check("题数不守恒被标出", result_merged.get("coverage_ok") is False, str(result_merged))
    check("警告说明漏题", any("编号题" in w for w in result_merged.get("warnings") or []),
          str(result_merged.get("warnings")))
    check("渲染不冒充完整", "题数不守恒" in render_study(result_merged), render_study(result_merged))

    text_only = {"ok": True, "title": "粘贴题", "text": "简述 OSI 七层模型", "questions": []}
    text_reply = json.dumps({
        "answers": [{"index": 1, "stem": "简述 OSI 七层模型",
                     "answer": "物理、数据链路、网络、传输、会话、表示、应用",
                     "confidence": 0.88, "reason": "按层列出"}],
        "summary": "一道简答题",
    }, ensure_ascii=False)
    result2 = answer_digest(text_only, FakeLLM(text_reply))
    check("无结构化题目也能从正文出草稿",
          result2.get("ok") and result2["answers"][0]["index"] == 1, str(result2))

    bad_reply = '{"answers":[{"index":99,"answer":"越界"},{"index":1,"answer":""}]}'
    result3 = answer_digest(digest, FakeLLM(bad_reply))
    check("坏答案被过滤", not result3.get("ok"), str(result3))
    error_llm = FakeLLM(error=RuntimeError("模型挂了"))
    check("模型失败返回错误", not answer_digest(digest, error_llm).get("ok"))
    check("无模型返回错误", not answer_digest(digest, None).get("ok"))

    bridge = FakeBridge(
        cdp={"ok": False, "error": "CDP 没开"},
        uia={"ok": True, "title": "UIA 页面", "text": "1. 选择题：HTTP 默认端口？",
             "questions": [{"stem": "HTTP 默认端口？", "options": ["80", "443"]}]},
    )
    page = read_current_page(bridge)
    check("CDP 失败回退 UIA", page.get("ok") and page.get("title") == "UIA 页面", str(page))
    check("先试 CDP 再试 UIA", [c[0] for c in bridge.calls] == ["browser.cdp", "ui.page"],
          str(bridge.calls))

    tmp = Path(tempfile.mkdtemp(prefix="study_"))
    answer_reply = json.dumps({
        "answers": [{"index": 1, "stem": "HTTP 默认端口？", "answer": "80",
                     "confidence": 0.9, "reason": "HTTP 默认 80"}],
        "summary": "一道题",
    }, ensure_ascii=False)
    full = answer_current_page(FakeBridge(uia={"ok": True, "title": "UIA 页面",
                                               "text": "1. HTTP 默认端口？",
                                               "questions": [{"stem": "HTTP 默认端口？",
                                                              "options": ["80", "443"]}]}),
                               FakeLLM(answer_reply), data_dir=tmp)
    check("读页面出草稿", full.get("ok") and full.get("answers"), str(full))
    check("草稿落盘", full.get("draft_path") and Path(full["draft_path"]).exists(), str(full))
    check("草稿含题目", "HTTP" in Path(full["draft_path"]).read_text(encoding="utf-8"))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
