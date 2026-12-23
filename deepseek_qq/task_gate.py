# -*- coding: utf-8 -*-
"""任务 / 玩笑门（2026-11-18，v0.2 第一刀）。

为什么要有这一层：
- `intent_gate` 负责判断"这是不是命令"，但它不强制排除 `speech_act=joke`；
  模型偶尔会一边标 joke 一边给 `is_command=true`，于是一句玩笑也能进执行链。
- `dialogue_planner` 里的 `intent=joke` 只影响"怎么回"，不影响"做不做"。
- 这里补一个**确定性兜底**：先看明确的玩笑标记，再看任务动词 + 祈使语气，
  最后才参考模型给的 intent。它不替代 `intent_gate`，只在它前面加一道硬门。

边界：
- 只做分类，不执行任何动作；
- 规则优先，模型 intent 只作为证据之一；
- 不确定时返回 `chat`，宁可不动；
- 明确玩笑永远不执行，除非同一句里有"我说真的 / 不是开玩笑"。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from . import adaptive

# 明确的"我在演 / 别当真"标记。不要把“如果 / 假如”放进来：
# “如果 C 盘红了怎么办”是正经问题，不是玩笑。
JOKE_MARKERS = (
    "开玩笑", "逗你", "逗你的", "我逗你", "别当真", "不是真的",
    "我在演", "演一下", "玩梗", "口嗨", "说说而已",
    "别真", "别执行", "别做", "不要真", "别真做", "不是让你真",
)

SERIOUS_MARKERS = (
    "我说真的", "认真的", "不是开玩笑", "别当玩笑", "真的要做",
    "马上做", "现在做", "必须做", "真的帮我", "真去做", "立刻做",
)

# 任务动词。只用来判断“像不像一件事”，不决定权限。
TASK_VERBS = (
    "整理", "清理", "备份", "归档", "移动", "复制", "删除", "删掉", "删",
    "压缩", "解压", "重命名", "改名", "搜索", "查找", "找一下", "找文件",
    "打开", "关闭", "关掉", "截图", "截屏", "截", "检查", "体检", "修复",
    "安装", "卸载", "运行", "执行", "写", "做", "翻译", "总结",
    "查", "发", "传", "打印", "下载", "上传", "扫描", "分析", "对比",
    "新建", "保存", "分类", "清理掉", "腾出",
)

IMPERATIVE = (
    "帮我", "给我", "替我", "你去", "你把", "请你", "请帮", "麻烦",
    "现在", "马上", "立刻", "赶紧", "把", "去把", "帮忙",
)

QUESTION = ("吗", "呢", "怎么", "为什么", "能不能", "可不可以", "要不要",
            "是不是", "有没有", "？", "?")

SELF_STATE = (
    "我睡", "我困", "我要睡", "我醒了", "我在忙", "我没空",
    "我在打游戏", "我在写代码", "我在看视频", "我吃", "我饿",
)

EMOTION = (
    "累", "困", "烦", "难过", "开心", "生气", "焦虑", "难受",
    "崩", "无语", "无聊", "委屈", "害怕", "紧张",
)

# 这些动作有后果，后续执行层要额外确认。这里只打标，不执行。
L2_VERBS = (
    "删除", "删掉", "删", "清空", "清理", "清理掉", "关闭", "关掉", "卸载", "发送", "发群",
    "发给他", "发给她", "打字", "点击", "按键", "重启", "关机",
    "永久", "格式化",
)


@dataclass
class TaskDecision:
    """一句话的分类结果。"""

    kind: str = "chat"              # task / joke / chat
    confidence: float = 0.5
    reason: str = ""
    requires_confirm: bool = False
    matched: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "confidence": round(float(self.confidence), 2),
            "reason": self.reason,
            "requires_confirm": bool(self.requires_confirm),
            "matched": list(self.matched),
        }


class TaskGate:
    """确定性任务门：规则优先，模型 intent 只做证据。"""

    def __init__(self, threshold: float | None = None):
        self.threshold = adaptive.confidence_threshold("task") if threshold is None else float(threshold)

    @staticmethod
    def _norm(text: str) -> str:
        return re.sub(r"\s+", "", str(text or "")).strip()

    @staticmethod
    def _hit(text: str, words: tuple[str, ...]) -> list[str]:
        return [w for w in words if w and w in text]

    @staticmethod
    def _starts_with_verb(text: str, verbs: tuple[str, ...]) -> bool:
        # “整理一下桌面”这种没有“帮我”也算任务；“我想整理心情”不算。
        if text.startswith(("我想", "我要", "我打算", "我准备", "我计划", "我想去", "我准备去")):
            return False
        for verb in verbs:
            if text.startswith(verb):
                return True
            if re.match(rf"^[把将]?.{{0,6}}{re.escape(verb)}", text):
                return True
        return False

    def classify(self, text: str, intent: dict[str, Any] | None = None) -> TaskDecision:
        raw = str(text or "").strip()
        t = self._norm(raw)
        if not t:
            return TaskDecision("chat", 1.0, "空话", False, [])

        joke = self._hit(t, JOKE_MARKERS)
        serious = self._hit(t, SERIOUS_MARKERS)
        verbs = self._hit(t, TASK_VERBS)
        imperative = self._hit(t, IMPERATIVE)
        question = self._hit(t, QUESTION)
        self_state = self._hit(t, SELF_STATE)
        emotion = self._hit(t, EMOTION)
        l2 = self._hit(t, L2_VERBS)

        # 1) 同一句里“我说真的/不是开玩笑”可以覆盖玩笑标记。
        if serious and (verbs or imperative):
            return TaskDecision(
                "task", 0.92, "同一句有认真标记：" + "/".join(serious[:2]),
                bool(l2), serious + verbs[:2],
            )

        # 2) 明确玩笑标记，永远不执行。
        if joke:
            return TaskDecision(
                "joke", 0.95, "明确玩笑标记：" + "/".join(joke[:2]),
                False, joke + verbs[:2],
            )

        # 3) 模型已经判成 joke：硬门覆盖 is_command，防止“joke + true”漏过去。
        intent = intent if isinstance(intent, dict) else {}
        speech_act = str(intent.get("speech_act") or "").strip().lower()
        if speech_act == "joke":
            return TaskDecision("joke", 0.88, "意图门判为 joke", False, ["speech_act=joke"])

        # 4) 自己的状态 / 情绪，不是任务。
        if self_state and not imperative:
            return TaskDecision("chat", 0.9, "在说自己的状态：" + "/".join(self_state[:2]), False, self_state)
        if emotion and not imperative and not verbs:
            return TaskDecision("chat", 0.82, "在表达情绪：" + "/".join(emotion[:2]), False, emotion)

        # 5) 模型说这是命令，且不是玩笑：按任务处理。
        if intent.get("is_command") and str(intent.get("action") or "none") != "none":
            return TaskDecision(
                "task", 0.84, "意图门判为命令：" + str(intent.get("action") or ""),
                bool(l2), ["intent=command"],
            )

        # 6) 确定性规则：任务动词 + 祈使语气，或者句首就是动词。
        if verbs and imperative:
            return TaskDecision(
                "task", 0.78, "有任务动词 + 祈使语气：" + "/".join(verbs[:3]),
                bool(l2), verbs[:3] + imperative[:2],
            )
        if verbs and self._starts_with_verb(t, TASK_VERBS):
            return TaskDecision(
                "task", 0.74, "句首是任务动词：" + verbs[0],
                bool(l2), verbs[:3],
            )

        # 7) 纯提问 / 纯闲聊：不执行。
        if question:
            return TaskDecision("chat", 0.7, "问句，没看到明确祈使", False, question[:2])
        if verbs:
            return TaskDecision("chat", 0.55, "有动词但不像在指挥我", False, verbs[:2])
        return TaskDecision("chat", 0.6, "没看到任务信号", False, [])
