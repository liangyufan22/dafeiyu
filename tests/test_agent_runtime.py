# -*- coding: utf-8 -*-
"""P10 通用任务运行时测试（2026-11-19）。"""
from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.agent_runtime import AgentRuntime, JobStore  # noqa: E402
from deepseek_qq.brain_pc import BrainPcMixin  # noqa: E402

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
        self.text = "学习通首页"
        self.url = "https://www.chaoxing.com"

    def cdp_info(self, title: str = ""):
        return {"ok": True, "title": "学习通", "url": self.url, "text": self.text}

    def page_info(self, title: str = ""):
        return self.cdp_info(title)

    def inspect(self):
        return {"ok": True, "active": "浏览器", "windows": ["浏览器"]}

    def cdp_open(self, url: str):
        self.url = url
        self.text = "学习通"
        return {"ok": True, "title": "学习通", "url": url}


class FakeBridge:
    def __init__(self, desktop: FakeDesktop):
        self.desktop = desktop
        self.calls = []

    def available(self, cap: str) -> bool:
        return cap in {"browser.cdp", "browser.open", "file.list"}

    def call(self, cap: str, args: dict):
        self.calls.append((cap, dict(args)))
        if cap == "browser.cdp":
            action = args.get("action")
            if action == "open":
                self.desktop.text = "登录页 请扫码登录"
                return {"ok": True, "title": "登录页", "url": args.get("url")}
            if action == "click":
                text = str(args.get("text") or "")
                if text == "登录":
                    self.desktop.text = "登录页 请扫码登录"
                    return {"ok": True, "message": "点到了"}
                if text == "提交":
                    self.desktop.text = "提交成功"
                    return {"ok": True, "message": "点到了"}
                return {"ok": False, "error": "找不到元素"}
        return {"ok": False, "error": f"不认识 {cap}"}


class FakeLLM:
    def __init__(self, decisions):
        self.decisions = list(decisions)
        self.calls = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        if not self.decisions:
            return json.dumps({"ask": True, "reason": "没有更多决策"})
        return json.dumps(self.decisions.pop(0))


def main() -> int:
    decisions = [
        {"action": "browser.cdp", "args": {"action": "open", "url": "https://www.chaoxing.com"},
         "expect": "登录页"},
        {"action": "browser.cdp", "args": {"action": "click", "text": "登录"},
         "expect": "扫码"},
        {"action": "browser.cdp", "args": {"action": "click", "text": "提交"},
         "expect": "提交成功"},
        {"done": True, "expect": "提交成功"},
    ]
    with tempfile.TemporaryDirectory() as folder:
        store = JobStore(folder)
        desktop = FakeDesktop()
        bridge = FakeBridge(desktop)
        llm = FakeLLM(decisions)
        runtime = AgentRuntime(store, bridge, desktop, llm, sleep=0)
        job = runtime.start("打开学习通完成计算机网络作业", mode="cdp")
        preview = runtime.preview(job)
        check("预览不执行", not bridge.calls, str(bridge.calls))
        check("预览有循环说明", "观察" in preview and "门" in preview)

        first = runtime.run(job["job_id"], confirmed=True)
        check("登录门停住", first.get("status") == "waiting_user", str(first))
        check("登录前已打开页面", len(bridge.calls) == 2, str(bridge.calls))
        check("门是登录", "登录" in str(first.get("message")), str(first.get("message")))

        second = runtime.run(job["job_id"], confirmed=True, resume=True)
        check("提交门停住", second.get("status") == "waiting_user", str(second))
        check("提交未执行", len(bridge.calls) == 2, str(bridge.calls))
        check("门是提交", "提交" in str(second.get("message")), str(second.get("message")))

        third = runtime.run(job["job_id"], confirmed=True, resume=True)
        check("提交后完成", third.get("status") == "done", str(third))
        check("提交执行一次", len(bridge.calls) == 3, str(bridge.calls))
        check("页面验收出现", "提交成功" in desktop.text)
        check("历史有证据", len(store.get(job["job_id"]).get("history") or []) == 3)

        # 模型说完成但没给验收文字：必须人工确认，不能自己判成功。
        no_expect_decisions = [{"done": True}]
        with tempfile.TemporaryDirectory() as folder2:
            s2 = JobStore(folder2)
            d2 = FakeDesktop()
            b2 = FakeBridge(d2)
            r2 = AgentRuntime(s2, b2, d2, FakeLLM(no_expect_decisions), sleep=0)
            j2 = r2.start("打开学习通", mode="cdp")
            out = r2.run(j2["job_id"], confirmed=True)
            check("没 expect 不判完成", out.get("status") == "waiting_user", str(out))
            out2 = r2.run(j2["job_id"], confirmed=True, resume=True)
            check("人工确认后才完成", out2.get("status") == "done", str(out2))

        # 结构化验收：不靠 expect 文字，靠地址/正文断言；完成时同样必须过。
        structured = [
            {"action": "browser.cdp",
             "args": {"action": "open", "url": "https://www.chaoxing.com"},
             "verify": {"type": "page_url_contains", "text": "chaoxing.com"}},
            {"done": True,
             "verify": {"type": "all", "checks": [
                 {"type": "page_url_contains", "text": "chaoxing.com"},
                 {"type": "page_text_contains", "text": "登录页"},
             ]}},
        ]
        with tempfile.TemporaryDirectory() as folder4:
            s4 = JobStore(folder4)
            d4 = FakeDesktop()
            b4 = FakeBridge(d4)
            r4 = AgentRuntime(s4, b4, d4, FakeLLM(structured), sleep=0)
            j4 = r4.start("打开学习通", mode="cdp")
            out4 = r4.run(j4["job_id"], confirmed=True)
            check("结构化验收完成", out4.get("status") == "done", str(out4))
            check("完成证据来自 pc_verify", (s4.get(j4["job_id"]) or {}).get("verified_by") == "pc_verify",
                  str((s4.get(j4["job_id"]) or {}).get("verified_by")))

        # 卡死检测：同一动作 + 同一页面连续三次，必须停下来，不能无限烧模型。
        stuck_decisions = [
            {"action": "browser.cdp", "args": {"action": "open", "url": "https://www.chaoxing.com"},
             "why": "重复打开"},
        ] * 4
        with tempfile.TemporaryDirectory() as folder5:
            s5 = JobStore(folder5)
            d5 = FakeDesktop()
            b5 = FakeBridge(d5)
            r5 = AgentRuntime(s5, b5, d5, FakeLLM(stuck_decisions), sleep=0)
            j5 = r5.start("打开学习通", mode="auto")
            out5 = r5.run(j5["job_id"], confirmed=True)
            check("重复动作会停下", out5.get("status") == "waiting_user", str(out5))
            check("停下原因是卡死", "重复" in str(out5.get("message")), str(out5.get("message")))

        # 任务草图进入任务档案和预览，运行时也能看到。
        with tempfile.TemporaryDirectory() as folder6:
            s6 = JobStore(folder6)
            r6 = AgentRuntime(s6, FakeBridge(FakeDesktop()), FakeDesktop(), FakeLLM([]), sleep=0)
            j6 = r6.start("打开学习通完成作业", mode="cdp", sketch=[
                {"title": "打开学习通", "check": "看到学习通首页"},
                {"title": "进入作业页", "check": "URL 含 assignment"},
            ])
            check("草图写入任务", len(j6.get("sketch") or []) == 2, str(j6.get("sketch")))
            check("草图进入预览", "任务草图" in r6.preview(j6), r6.preview(j6)[:200])

        # 从 /工程 自动 命令入口走一遍，确认不是只存在于单元测试里。
        class Cfg:
            def __init__(self, folder):
                self.data_dir = folder

            def get(self, key, default=None):
                return self.data_dir

        class FakeBrain(BrainPcMixin):
            def __init__(self, folder):
                self.cfg = Cfg(folder)
                self.pc_desktop = FakeDesktop()
                self.pc_fileops = None
                self.llm = FakeLLM([
                    {"action": "browser.cdp",
                     "args": {"action": "open", "url": "https://www.chaoxing.com"},
                     "expect": "学习通"},
                    {"done": True, "expect": "学习通"},
                ])
                self.owner_qq = 0
                self.root_dir = folder

        with tempfile.TemporaryDirectory() as folder3:
            brain = FakeBrain(folder3)
            created = brain.cmd_pc_project("自动 打开学习通")
            check("入口能建任务", "自动任务预览" in created, created[:200])
            match = re.search(r"job-\d{8}-\d{6}-[0-9a-f]{6}", created)
            check("返回任务 ID", bool(match), created[-80:])
            if match:
                result = brain.cmd_pc_project("自动确认 " + match.group(0))
                check("入口能跑完", "状态：done" in result, result[:200])

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
