# -*- coding: utf-8 -*-
"""不许"听到某个词就切模式"：睡眠/停止外发/惊喜/找书这些都改成了候选 + 模型拍板。

跑法：
    python tests/test_no_keyword_modes.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain import Brain  # noqa: E402
from deepseek_qq.brain_care import BrainCareMixin  # noqa: E402
from deepseek_qq.intent_gate import ACTIONS  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


class FakeCfg:
    def __init__(self, mapping: dict) -> None:
        self.mapping = mapping

    def get(self, key: str, default=None):
        cur = self.mapping
        for part in key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


class FakeStore:
    def __init__(self, sleeping: bool = False) -> None:
        self.state = {"sleep": {"active": sleeping, "wake_at": ""}}
        self.saved = 0

    def set_mood(self, valence, energy):
        self.state["mood"] = {"valence": valence, "energy": energy}


class FakeGate:
    """模型判断的替身：直接给结论。"""

    def __init__(self, verdict: dict) -> None:
        self.verdict = verdict
        self.calls = 0

    def classify(self, text: str) -> dict:
        self.calls += 1
        return dict(self.verdict)


class Stub:
    """只装睡眠判定需要的东西。"""

    def __init__(self, verdict: dict, sleeping: bool = False, chat_trigger: bool = True) -> None:
        self.owner_qq = 10001
        self.cfg = FakeCfg({"bot": {"sleep": {"chat_trigger": chat_trigger, "min_confidence": 0.8}}})
        self.store = FakeStore(sleeping)
        self.intent_gate = FakeGate(verdict)
        self.sent: list[str] = []
        self.SLEEP_MENTION = BrainCareMixin.SLEEP_MENTION
        self.events: list[str] = []

    def _is_owner(self, uid) -> bool:
        return int(uid) == self.owner_qq

    def _sleep_active(self, now=None) -> bool:
        return bool((self.store.state.get("sleep") or {}).get("active"))

    def _wake_sleep(self, reason: str, now=None) -> None:
        self.store.state["sleep"] = {"active": False}
        self.events.append(f"wake:{reason}")

    def _enter_sleep(self, reason: str, now=None, hours=None, nap=False) -> None:
        self.store.state["sleep"] = {"active": True}
        self.events.append(f"sleep:{reason}")

    def _send(self, event, text, record=False, voice=False) -> None:
        self.sent.append(text)


class Ev:
    def __init__(self, text: str, is_private: bool = True, user_id: int = 10001) -> None:
        self.text = text
        self.is_private = is_private
        self.is_group = not is_private
        self.user_id = user_id
        self.group_id = None


# 桩借用真身的判断逻辑（只有 intent_gate 是假的）
Stub._sleep_verdict = BrainCareMixin._sleep_verdict
Stub._sleep_threshold = BrainCareMixin._sleep_threshold


def sleep_case(verdict: dict, text: str, sleeping=False, chat_trigger=True):
    stub = Stub(verdict, sleeping=sleeping, chat_trigger=chat_trigger)
    handled = Brain._sleep_nag(stub, Ev(text))
    return stub, handled


def main() -> int:
    print("== 睡眠：他只说自己在睡，不能让她睡 ==")
    stub, handled = sleep_case(
        {"is_command": False, "action": "none", "speech_act": "statement",
         "addressed_to": "owner", "confidence": 0.9},
        "我去睡觉了，晚安",
    )
    check("陈述自己要睡 → 不接管消息", handled is False)
    check("陈述自己要睡 → 没进睡眠", not stub.events, str(stub.events))

    print("== 睡眠：模型判断是命令且在对她说，才睡 ==")
    stub, handled = sleep_case(
        {"is_command": True, "action": "sleep", "speech_act": "command",
         "addressed_to": "bot", "confidence": 0.92},
        "你也早点睡吧，去睡",
    )
    check("明确让她睡 → 接管", handled is True)
    check("真的进睡眠了", stub.events and stub.events[0].startswith("sleep:"), str(stub.events))
    check("回了晚安", any("晚安" in s for s in stub.sent), str(stub.sent))

    print("== 睡眠：光有关键词不够 ==")
    stub, handled = sleep_case(
        {"is_command": True, "action": "sleep", "speech_act": "command",
         "addressed_to": "bot", "confidence": 0.45},
        "睡觉",
    )
    check("置信度不够 → 不睡", handled is False and not stub.events, f"{handled} {stub.events}")

    stub, handled = sleep_case(
        {"is_command": True, "action": "sleep", "speech_act": "command",
         "addressed_to": "third", "confidence": 0.95},
        "让小狗去睡觉",
    )
    check("说的是别人 → 不睡", handled is False and not stub.events, f"{handled} {stub.events}")

    stub, handled = sleep_case(
        {"is_command": True, "action": "sleep", "speech_act": "emotion",
         "addressed_to": "bot", "confidence": 0.95},
        "睡得好困啊",
    )
    check("情绪表达 → 不睡", handled is False and not stub.events, f"{handled} {stub.events}")

    print("== 睡眠：开关能彻底关掉 ==")
    stub, handled = sleep_case(
        {"is_command": True, "action": "sleep", "speech_act": "command",
         "addressed_to": "bot", "confidence": 0.99},
        "去睡吧", chat_trigger=False,
    )
    check("chat_trigger=false → 不睡", handled is False and not stub.events, f"{handled} {stub.events}")

    print("== 睡着时：只有叫她起来才醒 ==")
    stub, handled = sleep_case(
        {"is_command": True, "action": "wake", "speech_act": "command",
         "addressed_to": "bot", "confidence": 0.9},
        "醒醒，起床了", sleeping=True,
    )
    check("叫她起来 → 醒", any(e.startswith("wake:") for e in stub.events), str(stub.events))
    check("睡着时消息不往下走", handled is True)

    stub, handled = sleep_case(
        {"is_command": False, "action": "none", "speech_act": "statement",
         "addressed_to": "owner", "confidence": 0.9},
        "我醒了", sleeping=True,
    )
    check("他自己醒了 → 她继续睡", not any(e.startswith("wake:") for e in stub.events), str(stub.events))

    print("== 其它动作：裸词不再触发（要有明确请求句式）==")
    from deepseek_qq.brain import Brain as B  # noqa: E402

    stub2 = Stub({})
    for text, action in (
        ("我今天看到一个惊喜", None),
        ("给我弄个惊喜", "surprise"),
        ("这个截图我发你了", None),
        ("帮我截个屏", "screenshot"),
        ("我昨天看到本书荒得慌", None),
        ("帮我找本书看", None),  # 书架功能已删，不该再有这个动作
        ("知识库这个东西挺好", None),
        ("你的知识库有啥", "knowledge_list"),
        ("看点有意思的东西", None),  # 刷网页找乐子那套已删
    ):
        parsed = B._parse_simple_action(stub2, text) or {}
        got = parsed.get("action")
        check(f"「{text}」→ {action}", got == action, f"实际得到 {got}")

    print("== 意图门新增了 quiet（别打扰我）==")
    check("ACTIONS 里有 quiet", "quiet" in ACTIONS, str(ACTIONS))

    print("== 安慰 / 狂暴没被动 ==")
    import _srchelper
    src_care = _srchelper.combine(ROOT / "deepseek_qq" / "brain_care.py")
    src_safety = (ROOT / "deepseek_qq" / "brain_safety.py").read_text(encoding="utf-8")
    check("安慰系统还在", "_comfort_target" in src_care and "_comfort_reply" in src_care)
    check("狂暴模式还在", "_rage_prompt" in src_safety and "_rage_guard" in src_safety)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"固定词句激活测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
