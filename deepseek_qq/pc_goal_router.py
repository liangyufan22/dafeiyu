# -*- coding: utf-8 -*-
"""P20 电脑目标路由（2026-11-20）。

为什么加这一层：
- `task_gate` 能判断“是不是任务”，但判断不了“值不值得开一个长任务”；
- `pc_procedures.compile_goal` 只会确定性单步/少量复合；
- `ToolLoop` 最多 8 步，适合一次对话里的短链，不适合“打开学习通、
  进课程、读作业、逐题填写、停在提交门”这种要观察页面再决策的目标。

这一层只在**明确像复杂电脑目标**的句子上调用模型，做一次轻量分类：
    complex_pc：需要多步观察/决策，应该建 /工程 自动 预览；
    simple_pc：一次动作，交给原工具链；
    chat：闲聊/玩笑/提问，不动电脑。

安全边界：
- 只分类，不执行、不生成网址、不绕过权限；
- 不确定时返回 chat，宁可不动；
- 模型失败/输出坏 JSON 时也返回 chat；
- 真正的执行仍走 AgentRuntime → PcBridge → PcPolicy/PcJournal。
"""

from __future__ import annotations

import re
from typing import Any

from .llm import parse_json
from . import adaptive

# 只有出现这些“多步/页面/作业/先再”信号才值得多调一次模型。
# 单次“打开浏览器/截图/读文件”不进来，避免每条消息都多等几秒。
_CUES = re.compile(
    r"(作业|学习通|网课|课程|上课|登录|填写|填表|提交|交卷|"
    r"先.+再|然后|接着|一步步|自动|流程|整个|全程|"
    r"打开.+(?:并|然后|完成|做完|弄好|搞定)|"
    r"帮我.+(?:完成|做完|弄好|搞定|处理完)|"
    r"把.+(?:整理|归档|做完|弄完|处理|填完)|"
    r"完成.+(?:作业|任务|报告|表格))",
    re.I,
)

# 模型偶尔不按 schema 说话，但这句话本身已经是明确的多步动作。
# 只在“要她动手”的强信号上兜底，避免把“学习通怎么登录”这种提问也拖进工程。
_STRONG_ACTION = re.compile(
    r"(?:帮我|替我|给我|你去|去把|把).{0,16}"
    r"(?:完成|做完|做|读|填|交|生成|整理|弄|搞)"
    r"|(?:打开|进入|登录).{0,30}(?:学习通|网课|课程|作业|题库)"
    r".{0,30}(?:作业|题|完成|读|填|交)",
    re.I,
)

_WEB_HINT = re.compile(r"(学习通|网课|网页|网站|浏览器|课程|作业|题库|线上)", re.I)

_SYSTEM = """你是大肥鱼的电脑目标路由器。你只做分类，不执行任何动作。

判断阿明这句话属于哪一类：
1. complex_pc：需要在电脑上跨多个步骤完成，通常要打开网页/应用、观察页面、
   点按/输入、处理登录/提交门，或者要“先做A再做B、检查结果”；
2. simple_pc：一次就能完成的动作，例如打开一个应用、截图、读一个文件、
   列目录、单个复制/移动；
3. chat：闲聊、提问、情绪、玩笑，或者只是说说而已，不是现在让她动手。

只输出 JSON：
{
  "kind": "complex_pc|simple_pc|chat",
  "goal": "如果 complex_pc，用一句话改写成一个清晰目标；否则空字符串",
  "sketch": [
    {"title": "3-8 个宏步骤，每步一句", "check": "这一步做完看什么证据"}
  ],
  "confidence": 0.0-1.0,
  "needs_user": true/false,
  "browser": true/false,
  "question": "如果缺关键信息，问一句；否则空字符串",
  "reason": "一句话"
}

关键规则：
- 明确玩笑、反问、假设、情绪表达一律 chat；
- “打开学习通完成计算机网络作业”“把下载里的文档整理到 文档/2026 并生成清单”
  这类多步目标是 complex_pc；
- “打开浏览器”“截个图”“读一下这个文件”是 simple_pc；
- 登录、扫码、验证码、支付/提交确认不是拒绝理由；运行时会停在人工门让阿明接手，
  只要她是在要求“帮她做”，照样判 complex_pc；
- 只有阿明在问“怎么登录/能不能/要不要”、明确说“先别动”，或只是假设，才是 chat；
- 缺课程链接/入口时 needs_user=true、question 问入口，但 kind 仍可 complex_pc，browser=true；
- complex_pc 必须给 3-8 步草图；草图只是预览，执行中允许改，不要写死网址/答案；
- 需要网页/浏览器才能完成的 complex_pc，browser=true；纯本地文件整理 browser=false；
- 不要编造网址、账号、答案；confidence 不确定就低于 0.7，让确定性层不要冒进。
"""


class PcGoalRouter:
    """轻量 LLM 分类器；不执行动作，不持有权限。"""

    def __init__(self, llm: Any = None, threshold: float | None = None):
        self.llm = llm
        self.threshold = adaptive.confidence_threshold("pc") if threshold is None else float(threshold)

    @staticmethod
    def should_consider(text: str) -> bool:
        raw = str(text or "").strip()
        if not raw or len(raw) < 4 or len(raw) > 240:
            return False
        if raw.startswith(("/", "／")):
            return False
        return bool(_CUES.search(raw))

    def _fallback(self, reason: str) -> dict[str, Any]:
        return {"kind": "chat", "goal": "", "sketch": [], "confidence": 0.0,
                "needs_user": False, "question": "", "reason": reason}

    @staticmethod
    def _normalize_sketch(raw: Any) -> list[dict[str, str]]:
        if not isinstance(raw, list):
            return []
        rows: list[dict[str, str]] = []
        for item in raw[:8]:
            if isinstance(item, str):
                title, check = item.strip(), ""
            elif isinstance(item, dict):
                title = str(item.get("title") or item.get("step") or "").strip()
                check = str(item.get("check") or item.get("done_when") or "").strip()
            else:
                continue
            if title:
                rows.append({"title": title[:120], "check": check[:160]})
        return rows

    @staticmethod
    def _strong_action(raw: str) -> bool:
        text = str(raw or "").strip()
        # “怎么/如何/能不能/要不要”这种是提问，不是让她现在动手。
        if re.search(r"(怎么|如何|能不能|可不可以|要不要|是不是|吗|呢|？|\?)", text):
            if not re.search(r"(帮我|替我|给我|你去|去把)", text):
                return False
        return bool(_STRONG_ACTION.search(text))

    @staticmethod
    def _default_sketch(raw: str, browser: bool) -> list[dict[str, str]]:
        if browser:
            return [
                {"title": "打开目标页面或应用", "check": "看到目标首页/窗口"},
                {"title": "处理登录并进入目标", "check": "看到课程或作业列表"},
                {"title": "定位作业题", "check": "题号和题干都能读到"},
                {"title": "逐题生成答案草稿", "check": "草稿覆盖每题，题数守恒"},
                {"title": "停在提交前等确认", "check": "看到提交按钮但不点"},
            ]
        return [
            {"title": "打开目标文件夹", "check": "看到待处理文件"},
            {"title": "盘点要处理的文件", "check": "列出文件名和数量"},
            {"title": "执行整理/归档", "check": "目标位置出现结果"},
            {"title": "核对结果", "check": "数量/内容与预期一致"},
            {"title": "生成清单或汇报", "check": "清单落盘并能打开"},
        ]

    @staticmethod
    def _alt_complex(data: dict[str, Any], raw: str) -> bool:
        """兼容模型自造字段：只说“这是多步电脑任务”也算数。"""
        flag_keys = {
            "is_multi_step_computer_task",
            "requires_multi_step_computer_operation",
            "requires_multi_step_computer_task",
            "multi_step_computer_task",
            "requires_computer_operation",
            "requires_computer_use",
            "needs_computer_use",
        }
        for key in flag_keys:
            if data.get(key) is True:
                return True
        # 模型每次都能换一个新字段名：只要布尔值为 true，字段名里同时出现
        # “多步/电脑操作/computer use”这类信号，就按多步目标兜底。
        for key, value in data.items():
            if value is not True:
                continue
            flat = re.sub(r"[^a-z]", "", str(key).lower())
            if ("multistep" in flat or "computeroperation" in flat
                    or "computeruse" in flat or "computertask" in flat):
                return True
        steps = data.get("steps_detected") or data.get("steps") or data.get("plan")
        if isinstance(steps, list) and len(steps) >= 3:
            return PcGoalRouter._strong_action(raw) or bool(_CUES.search(raw))
        return False

    @staticmethod
    def _force_eligible(raw: str) -> bool:
        """强动作 + 具体对象：模型说不做也不能把明确目标丢掉。"""
        if not PcGoalRouter._strong_action(raw):
            return False
        return bool(re.search(
            r"(学习通|网课|课程|作业|题库|题|文档|文件|表格|表单|填表|整理|归档)",
            str(raw or ""),
            re.I,
        ))

    def _forced(self, raw: str, reason: str) -> dict[str, Any]:
        browser = bool(_WEB_HINT.search(raw))
        return {
            "kind": "complex_pc",
            "goal": raw[:240],
            "sketch": self._default_sketch(raw, browser),
            "browser": browser,
            "confidence": 0.82,
            "needs_user": False,
            "question": "",
            "reason": reason[:160],
        }

    def route(self, text: str, *, intent: Any = None) -> dict[str, Any]:
        raw = str(text or "").strip()
        if not self.should_consider(raw):
            return self._fallback("没有复杂电脑目标信号")
        if self.llm is None:
            return self._fallback("模型没接上")
        # 意图门已经判成玩笑/非任务时，不再开电脑任务。
        if isinstance(intent, dict):
            if str(intent.get("speech_act") or "").lower() == "joke":
                return self._fallback("意图门判为玩笑")
            if intent.get("kind") == "joke":
                return self._fallback("任务门判为玩笑")
        # 明确“帮我打开学习通/进入课程/读作业”这类句子，模型说不做也不能丢。
        force = self._force_eligible(raw)
        try:
            prompt = (
                f"阿明的话：{raw}\n"
                "只判断这是不是需要多步电脑操作的目标；不要执行，不要补网址。"
            )
            reply = self.llm.chat(
                [{"role": "system", "content": _SYSTEM},
                 {"role": "user", "content": prompt}],
                purpose="pc_goal_route",
                json_mode=True,
                temperature=0.1,
                max_tokens=800,
                reasoning_effort="off",
            )
            data = parse_json(reply)
        except Exception:  # noqa: BLE001
            return self._fallback("模型调用失败，按闲聊处理")
        if not isinstance(data, dict) or not data:
            return self._fallback("模型没有吐出 JSON")
        kind = str(data.get("kind") or "chat").strip().lower()
        alt_complex = self._alt_complex(data, raw)
        if kind not in ("complex_pc", "simple_pc", "chat"):
            kind = "complex_pc" if (alt_complex or force) else "chat"
        elif kind == "chat" and (alt_complex or force) and self._strong_action(raw):
            # 模型自造了字段、或嘴上说做不到，但目标明明是“要她动手”。
            kind = "complex_pc"
        elif kind != "complex_pc" and force:
            # 模型判成 simple/chat，但这句已经强到可以直接建多步预览。
            return self._forced(raw, "模型未判多步，但动作信号强，按复杂目标兜底")
        try:
            confidence = float(data.get("confidence") or 0)
        except (TypeError, ValueError):
            confidence = 0.0
        confidence = max(0.0, min(1.0, confidence))
        if kind == "complex_pc" and alt_complex and confidence <= 0:
            confidence = 0.86
        goal = str(data.get("goal") or "").strip()
        if kind == "complex_pc" and not goal:
            if alt_complex or self._strong_action(raw):
                goal = raw[:240]
                confidence = max(confidence, 0.82)
            else:
                kind = "chat"
        browser = False
        if kind == "complex_pc":
            browser = bool(data.get("browser")) or bool(_WEB_HINT.search(raw))
        steps_raw = data.get("sketch") or data.get("steps_detected") or data.get("steps")
        sketch = self._normalize_sketch(steps_raw) if kind == "complex_pc" else []
        if kind == "complex_pc" and not sketch:
            sketch = self._default_sketch(raw, browser)
        needs_user = bool(data.get("needs_user"))
        if kind == "complex_pc" and not needs_user:
            requires = " ".join(str(x) for x in (data.get("requires") or []))
            if "登录" in requires or "验证码" in requires or "确认" in requires:
                needs_user = True
        question = str(data.get("question") or "")[:160]
        if kind == "complex_pc" and needs_user and not question:
            question = "登录/验证码和最终提交我会停下来等你确认。"
        return {
            "kind": kind,
            "goal": goal[:240],
            "sketch": sketch,
            "browser": browser,
            "confidence": round(confidence, 2),
            "needs_user": needs_user,
            "question": question,
            "reason": str(data.get("reason") or "")[:160],
        }

    def is_complex(self, text: str, *, intent: Any = None) -> bool:
        result = self.route(text, intent=intent)
        return (result.get("kind") == "complex_pc"
                and float(result.get("confidence") or 0) >= self.threshold
                and bool(result.get("goal")))
