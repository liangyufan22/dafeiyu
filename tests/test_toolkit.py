# -*- coding: utf-8 -*-
"""真实工具链测试（P12）：不联网、不碰本机桌面。"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.toolkit import ToolKit  # noqa: E402
from deepseek_qq.tool_loop import ToolLoop  # noqa: E402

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


class FakeDesktop:
    def __init__(self):
        self.calls = []


class FakeBridge:
    def __init__(self):
        self.calls = []
        self.ok = {"file.list", "ui.screenshot"}

    def available(self, cap):
        return cap in self.ok

    def call(self, cap, args=None):
        self.calls.append((cap, dict(args or {})))
        return {"ok": True, "message": f"执行了 {cap}", "echo": args}


class FakeWeb:
    def search(self, query, count=5):
        return [{"title": f"结果 {query}", "url": "https://example.com/a"}]

    def fetch(self, url, max_chars=4000):
        return {"title": "示例", "text": "正文" * 10, "url": url}

    def image_search(self, query, count=8):
        return ["https://example.com/a.png"]


class FakeScope:
    def search(self, query, limit=8):
        return [{"text": f"记忆 {query}", "score": 0.9}]


class FakeView:
    def search(self, query, limit=8):
        return FakeScope().search(query, limit)


class FakeMemory:
    def owner_scope(self):
        return object()

    def view(self, scope):
        return FakeView()


class FakeDraw:
    def draw_picture(self, llm, subject, out_dir, *, mood="", seed=None):
        return {"ok": True, "path": str(Path(out_dir) / "draw_demo.png"), "caption": subject}


class FakeLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(messages)
        return self.replies.pop(0)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="toolkit_"))
    bridge = FakeBridge()
    bridge.ok.add("sys.shell")
    tk = ToolKit(pc_bridge=bridge, web_module=FakeWeb(), memory_hub=FakeMemory(),
                 draw_module=FakeDraw(), llm=object(), data_dir=tmp)
    names = tk.names()
    check("注册了电脑工具", "file.list" in names)
    check("注册了联网工具", "web.search" in names)
    check("注册了记忆工具", "memory.recall" in names)
    check("注册了画画工具", "draw.picture" in names)
    check("注册了时间工具", "time.now" in names)
    check("注册了答题草稿工具", "study.answer" in names)
    check("catalog 有说明", "web.search" in tk.catalog_text(full=False))

    r = tk.call("web.search", {"query": "昇腾"})
    check("web.search 执行", r.get("ok") and r.get("results"), str(r))
    r = tk.call("web.search", {})
    check("缺参数被拦", not r.get("ok") and "query" in str(r.get("error")), str(r))
    r = tk.call("no.such.tool", {})
    check("未知工具被拦", not r.get("ok") and "未知" in str(r.get("error")), str(r))

    r = tk.call("file.list", {"path": "C:/Users/x"})
    check("PC 工具委托给 PcBridge", r.get("ok") and bridge.calls, str(r))
    check("PcBridge 收到正确能力", bridge.calls[-1][0] == "file.list")

    r = tk.call("sys.shell", {"command": "echo hi", "confirmed": True})
    check("高权限工具强制排队确认", r.get("ok") and bridge.calls[-1][1].get("confirmed") is False,
          str(bridge.calls[-1]))

    r = tk.call("memory.recall", {"query": "考试"})
    check("记忆检索", r.get("ok") and r.get("results"), str(r))
    r = tk.call("draw.picture", {"subject": "海边的猫"})
    check("画画返回路径", r.get("ok") and "draw_demo" in str(r.get("path")), str(r))

    study_llm = FakeLLM([json.dumps({
        "answers": [{"index": 1, "stem": "HTTP 默认端口", "answer": "80",
                     "confidence": 0.9, "reason": "HTTP 默认 80"}],
        "summary": "一道题",
    }, ensure_ascii=False)])
    tk_study = ToolKit(pc_bridge=bridge, llm=study_llm, data_dir=tmp)
    r = tk_study.call("study.answer", {"text": "1. HTTP 默认端口是多少？A 80 B 443"})
    check("答题草稿工具执行", r.get("ok") and "答题草稿" in str(r.get("message")), str(r))
    check("答题草稿保留答案", r.get("answers") and r["answers"][0]["answer"] == "80", str(r))

    audit = tmp / "tools.jsonl"
    check("审计落盘", audit.exists() and len(audit.read_text(encoding="utf-8").splitlines()) >= 5,
          str(audit))
    check("审计不含查询原文以外的秘密", "password" not in audit.read_text(encoding="utf-8").lower())

    llm = FakeLLM([
        json.dumps({"tool": "web.search", "args": {"query": "昇腾"}}),
        json.dumps({"final": "搜到了 1 条，标题是结果 昇腾"}),
    ])
    report = ToolLoop(tk, llm, max_steps=4).run("搜一下昇腾")
    check("工具循环完成", report.ok and report.status == "done", str(report))
    check("工具循环调用了 web.search", report.calls and report.calls[0]["tool"] == "web.search",
          str(report.calls))
    check("工具循环有最终答复", "搜到了" in report.final, report.final)

    llm = FakeLLM([json.dumps({"ask": "需要你登录后再继续"})])
    report = ToolLoop(tk, llm, max_steps=2).run("打开学习通")
    check("遇到登录门停住", report.status == "waiting_user" and "登录" in report.ask, str(report))

    llm = FakeLLM([json.dumps({"final": "直接答"})])
    report = ToolLoop(tk, llm, max_steps=2).run("你好")
    check("直接 final 不调工具", report.status == "done" and not report.calls, str(report))

    # 2026-11-19 真机验收补的回归：工具回执必须走 pc 出口，不能被“甩路径”闸
    # 把 C:\... 删空、最后整条丢掉。
    from deepseek_qq.brain_pc import is_pc_command
    check("/工具 被电脑出口识别", is_pc_command("/工具 调用 file.list {}"))
    check("/工具 任务 被电脑出口识别", is_pc_command("/工具 任务 读桌面"))
    check("/答题 被电脑出口识别", is_pc_command("/答题 计算机网络"))
    from deepseek_qq import speech_out
    r = speech_out.run("【工具回执】\nC:\\Users\\x\\Desktop\n3 个文件",
                       None, channel="pc")
    check("pc 出口保留路径", not r.dropped and "C:\\Users" in r.text, str(r.text))
    rendered = tk.render_result({
        "ok": True, "path": "C:/Users/x/Desktop", "count": 2,
        "entries": [
            {"name": "作业.docx", "path": "C:/Users/x/Desktop/作业.docx", "is_dir": False, "size": 1200},
            {"name": "图片", "path": "C:/Users/x/Desktop/图片", "is_dir": True, "size": 0},
        ],
    }, limit=500)
    check("目录结果列出文件名", "作业.docx" in rendered and "图片" in rendered, rendered)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
