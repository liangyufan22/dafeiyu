# -*- coding: utf-8 -*-
"""电脑目标路由测试（P20）：不联网、不执行、只验证分类与阈值。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_goal_router import PcGoalRouter  # noqa: E402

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


def main() -> int:
    print("=== P20 电脑目标路由 ===")
    check("多步作业句进入判断", PcGoalRouter.should_consider("打开学习通完成计算机网络作业"))
    check("普通打开不进判断", not PcGoalRouter.should_consider("打开浏览器"))
    check("斜杠命令不进判断", not PcGoalRouter.should_consider("/工程 自动 打开学习通"))
    check("玩笑长度/无信号不进判断", not PcGoalRouter.should_consider("哈哈"))

    llm = FakeLLM(json.dumps({
        "kind": "complex_pc",
        "goal": "打开学习通，进入计算机网络作业并停在提交前",
        "confidence": 0.91,
        "needs_user": False,
        "question": "",
        "reason": "需要跨页面观察和填写",
    }, ensure_ascii=False))
    router = PcGoalRouter(llm)
    result = router.route("打开学习通完成计算机网络作业")
    check("识别复杂目标", result.get("kind") == "complex_pc", str(result))
    check("目标被改写", "计算机网络" in str(result.get("goal")), str(result))
    check("把握度解析", abs(float(result.get("confidence") or 0) - 0.91) < 0.01, str(result))
    check("阈值通过", router.is_complex("打开学习通完成计算机网络作业"))

    low = FakeLLM(json.dumps({
        "kind": "complex_pc", "goal": "打开网页", "confidence": 0.4,
        "needs_user": False, "question": "", "reason": "不确定",
    }, ensure_ascii=False))
    check("低把握不放行", not PcGoalRouter(low).is_complex("打开学习通完成作业"))

    simple = FakeLLM(json.dumps({
        "kind": "simple_pc", "goal": "", "confidence": 0.9,
        "needs_user": False, "question": "", "reason": "一次打开",
    }, ensure_ascii=False))
    check("简单动作不建自动工程", not PcGoalRouter(simple).is_complex("帮我打开学习通"))

    joke = FakeLLM(json.dumps({
        "kind": "complex_pc", "goal": "打开学习通", "confidence": 0.95,
        "needs_user": False, "question": "", "reason": "看似目标",
    }, ensure_ascii=False))
    router_joke = PcGoalRouter(joke)
    result = router_joke.route("帮我打开学习通", intent={"kind": "joke"})
    check("意图门判玩笑就不动电脑", result.get("kind") == "chat", str(result))
    check("判玩笑不调用模型", joke.calls == 0, str(joke.calls))

    bad = FakeLLM("不是 JSON")
    check("坏 JSON 按闲聊", PcGoalRouter(bad).route("打开学习通完成作业").get("kind") == "chat")
    broken = FakeLLM(error=RuntimeError("upstream"))
    check("模型失败按闲聊", PcGoalRouter(broken).route("打开学习通完成作业").get("kind") == "chat")
    no_model = PcGoalRouter(None).route("打开学习通完成作业")
    check("无模型按闲聊", no_model.get("kind") == "chat", str(no_model))

    # 2026-11-20 真机模型回归：它不按 schema 说话，只吐
    # {"requires_multi_step_computer_operation": true}。这种明确的多步信号
    # 必须还能落成 complex_pc，并补出草图，不能按闲聊丢掉。
    alias = FakeLLM(json.dumps({
        "requires_multi_step_computer_operation": True,
        "reason": "需要依次打开、进入课程、读题并停在提交前",
    }, ensure_ascii=False))
    alias_result = PcGoalRouter(alias).route("帮我打开学习通，进入计算机网络课程，读作业题并停在提交前")
    check("模型换字段名也认多步目标", alias_result.get("kind") == "complex_pc", str(alias_result))
    check("换字段名能给默认草图", len(alias_result.get("sketch") or []) >= 3, str(alias_result))
    check("网页目标自动标 browser", alias_result.get("browser") is True, str(alias_result))
    check("目标缺失时保留原话", "学习通" in str(alias_result.get("goal")), str(alias_result))

    alias_question = FakeLLM(json.dumps({
        "requires_multi_step_computer_operation": True, "reason": "在解释步骤",
    }, ensure_ascii=False))
    check("只是在问怎么登录不建工程",
          PcGoalRouter(alias_question).route("学习通怎么登录").get("kind") == "chat")

    # 2026-11-20 真实模型第二次回归：它直接说“做不到/chat”，但句子明明是
    # “帮我打开学习通、进入课程、读作业”。这种强动作不能跟着模型一起放弃。
    refuse = FakeLLM(json.dumps({
        "kind": "chat", "goal": "", "confidence": 0.0,
        "reason": "当前不具备直接操控学习通界面的能力",
    }, ensure_ascii=False))
    refused = PcGoalRouter(refuse).route(
        "帮我打开学习通，进入计算机网络课程，读作业题并停在提交前")
    check("模型说做不到也兜底成多步目标", refused.get("kind") == "complex_pc", str(refused))
    check("兜底目标保留原话", "学习通" in str(refused.get("goal")), str(refused))
    check("兜底给默认草图", len(refused.get("sketch") or []) >= 3, str(refused))
    check("兜底把握度过阈值", float(refused.get("confidence") or 0) >= 0.78, str(refused))
    check("单次打开学习通不强行升级",
          PcGoalRouter(refuse).route("帮我打开学习通").get("kind") == "chat")

    # 2026-11-20 真机抓到的回归：插方法时把 cmd_pc_project 的 def 吃掉，
    # 路由能识别但建不了工程。这里直接检查方法存在 + 路由能产出预览文本。
    from types import SimpleNamespace
    from deepseek_qq.brain_pc import BrainPcMixin

    check("/工程 方法还在", hasattr(BrainPcMixin, "cmd_pc_project"))
    check("/答题 方法还在", hasattr(BrainPcMixin, "cmd_pc_answer"))

    class DummyBrain(BrainPcMixin):
        owner_qq = 100010001
        llm = None

        def cmd_pc_project(self, arg="", event=None):
            return f"PREVIEW：{arg}"

    dummy = DummyBrain()
    dummy.llm = FakeLLM(json.dumps({
        "kind": "complex_pc", "goal": "打开学习通进入课程并停在提交前",
        "confidence": 0.95, "needs_user": False, "question": "", "reason": "多步",
    }, ensure_ascii=False))
    reply = dummy.pc_goal_intent("打开学习通完成计算机网络作业",
                                  SimpleNamespace(is_group=False, user_id=100010001))
    check("复杂目标能接出工程预览", reply and "PREVIEW：自动" in reply, str(reply))
    check("预览带把握度", reply and "把握 0.95" in reply, str(reply))

    dummy.llm = FakeLLM(json.dumps({
        "kind": "complex_pc",
        "goal": "打开学习通进入课程并停在提交前",
        "sketch": [
            {"title": "打开学习通", "check": "看到学习通首页"},
            {"title": "进入课程作业", "check": "URL 含 assignment"},
            {"title": "停在提交前", "check": "看到提交按钮但不点"},
        ],
        "confidence": 0.95, "needs_user": False, "browser": True,
        "question": "", "reason": "多步网页任务",
    }, ensure_ascii=False))
    reply = dummy.pc_goal_intent("打开学习通完成计算机网络作业",
                                  SimpleNamespace(is_group=False, user_id=100010001))
    check("预览带任务草图", reply and "任务草图" in reply, str(reply))
    check("草图有验收点", reply and "验收：看到学习通首页" in reply, str(reply))
    check("网页目标走 CDP 自动", reply and "自动 cdp" in reply, str(reply))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
