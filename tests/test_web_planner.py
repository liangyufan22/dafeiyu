# -*- coding: utf-8 -*-
"""P7 页面目标规划测试（2026-11-19）：不调模型、不碰浏览器。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_verify import verify  # noqa: E402
from deepseek_qq.web_planner import (  # noqa: E402
    build_task, plan_goal, render_plan, validate_plan,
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
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append((messages, kwargs))
        return self.payload if isinstance(self.payload, str) else json.dumps(
            self.payload, ensure_ascii=False)


GOOD = {
    "ok": True,
    "actions": [
        {"kind": "open", "url": "https://www.chaoxing.com"},
        {"kind": "click", "text": "登录"},
        {"kind": "wait", "text": "扫码登录"},
        {"kind": "click", "text": "我学的课"},
        {"kind": "click", "text": "计算机网络"},
    ],
    "expect": "计算机网络",
    "notes": "登录由主人完成",
}


class FakeDesktop:
    def __init__(self):
        self.cdp_calls = 0
        self.uia_calls = 0

    def cdp_info(self, title=""):
        self.cdp_calls += 1
        return {"ok": True, "title": "CDP", "url": "https://x", "text": "到了"}

    def page_info(self, title=""):
        self.uia_calls += 1
        return {"ok": True, "title": "UIA", "url": "https://x", "text": "不是"}


def main() -> int:
    print("== 合法计划")
    plan = validate_plan(GOOD, "打开学习通，做计算机网络作业", via="cdp")
    check("合法计划通过", plan.get("ok") is True, str(plan))
    check("动作数保留", len(plan.get("actions") or []) == 5, str(plan))
    task = build_task("打开学习通", plan, owner=1, gate_login=False)
    check("任务有一步", len(task.steps) == 1)
    check("能力是 browser.flow", task.steps[0].cap == "browser.flow")
    check("via 传到执行", task.steps[0].args.get("via") == "cdp")
    check("验收走 CDP", task.steps[0].verify.get("cdp") is True)
    gated = build_task("打开学习通", plan, owner=1)
    check("登录动作拆成两段", len(gated.steps) == 2, str(len(gated.steps)))
    check("前段是人工门", gated.steps[0].verify.get("type") == "manual")
    check("前段只到登录", len(gated.steps[0].args.get("actions") or []) == 2)
    check("后段仍走 CDP", gated.steps[1].verify.get("cdp") is True)

    print("== 提交门")
    submit_plan = validate_plan({
        "ok": True,
        "actions": [
            {"kind": "open", "url": "https://www.chaoxing.com"},
            {"kind": "click", "text": "计算机网络"},
            {"kind": "type", "label": "答案", "text": "草稿"},
            {"kind": "click", "text": "提交"},
            {"kind": "wait", "text": "提交成功"},
        ],
        "expect": "提交成功",
    }, "打开学习通")
    check("提交计划合法", submit_plan.get("ok") is True, str(submit_plan))
    sub_task = build_task("打开学习通", submit_plan)
    check("提交拆成两段", len(sub_task.steps) == 2, str(len(sub_task.steps)))
    check("提交前是人工门", sub_task.steps[0].verify.get("type") == "manual")
    check("提交前不含提交", all(a.get("text") != "提交" for a in
                                  sub_task.steps[0].args.get("actions") or []))
    check("提交在最后段", any(a.get("text") == "提交" for a in
                                sub_task.steps[1].args.get("actions") or []))
    check("预览提示提交门", "提交门" in render_plan("打开学习通", submit_plan))

    immediate = validate_plan({
        "ok": True,
        "actions": [
            {"kind": "open", "url": "https://www.chaoxing.com"},
            {"kind": "click", "text": "登录"},
            {"kind": "click", "text": "提交"},
        ],
        "expect": "提交成功",
    }, "打开学习通")
    imm_task = build_task("打开学习通", immediate)
    check("登录后直接提交也有门", len(imm_task.steps) == 3, str(len(imm_task.steps)))
    check("中间是 human_gate", imm_task.steps[1].kind == "human_gate", imm_task.steps[1].kind)
    text = render_plan("打开学习通", plan)
    check("预览含最终验收", "最终验收" in text)
    check("预览说未执行", "未执行" in text)
    check("预览提示登录门", "登录门" in text and "/工程 继续" in text)

    print("== 拒绝乱来")
    bad_host = dict(GOOD, actions=[{"kind": "open", "url": "https://evil.example.com/"}])
    p = validate_plan(bad_host, "打开学习通", via="cdp")
    check("白名单外网址拒绝", p.get("ok") is False, str(p))
    bad_pwd = dict(GOOD, actions=[
        {"kind": "open", "url": "https://www.chaoxing.com"},
        {"kind": "type", "label": "密码", "text": "secret"},
    ])
    p = validate_plan(bad_pwd, "打开学习通")
    check("密码框拒绝", p.get("ok") is False, str(p))
    no_expect = dict(GOOD, expect="", actions=[
        {"kind": "open", "url": "https://www.chaoxing.com"},
        {"kind": "click", "text": "登录"},
    ])
    p = validate_plan(no_expect, "打开学习通")
    check("没有最终验收拒绝", p.get("ok") is False, str(p))
    no_open = dict(GOOD, actions=[{"kind": "wait", "text": "首页"}], expect="首页")
    p = validate_plan(no_open, "打开学习通")
    check("没有 open 拒绝", p.get("ok") is False, str(p))

    print("== 无网址")
    p = plan_goal("打开学校教务系统", FakeLLM(GOOD))
    check("未知站点无网址拒绝", p.get("ok") is False, str(p))
    check("没调模型", not p.get("error", "").startswith("模型"), str(p))

    print("== 模型接线")
    llm = FakeLLM(GOOD)
    p = plan_goal("打开学习通", llm, via="cdp")
    check("模型计划通过", p.get("ok") is True, str(p))
    check("调用了 task 意图", llm.calls and llm.calls[0][1].get("purpose") == "task")
    check("要求 JSON", llm.calls and llm.calls[0][1].get("json_mode") is True)
    p = plan_goal("打开学习通", FakeLLM({"ok": False, "reason": "没登录"}))
    check("模型说做不了透传", p.get("ok") is False, str(p))

    print("== CDP 验收")
    desk = FakeDesktop()
    result = verify({"type": "page_text_contains", "text": "到了", "cdp": True}, desktop=desk)
    check("CDP 验收通过", result.ok is True, result.detail)
    check("只读 CDP", desk.cdp_calls == 1 and desk.uia_calls == 0,
          f"cdp={desk.cdp_calls},uia={desk.uia_calls}")
    result = verify({"type": "page_text_contains", "text": "到了"}, desktop=desk)
    check("非 CDP 仍走 UIA", result.ok is False and desk.uia_calls == 1, result.detail)

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
