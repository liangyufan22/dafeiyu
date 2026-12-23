# -*- coding: utf-8 -*-
"""端到端延迟回归：模型慢的时候，整轮耗时不能变成“模型时间 + 完整拟人延迟”。

用假模型（固定 2 秒）+ 假 OneBot，走真实的 _reply → _deliver 路径，临时数据目录，不联网。

    python tests/test_latency_turn.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain import Brain  # noqa: E402
from deepseek_qq.config import Config  # noqa: E402
from deepseek_qq.memory import Store  # noqa: E402
from deepseek_qq.onebot import MessageEvent, OneBotClient  # noqa: E402
from deepseek_qq.persona import load_persona  # noqa: E402

PASS = 0
FAIL = 0
MODEL_SECONDS = 2.0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


class SlowLLM:
    """模拟中转站：聊天要 2 秒，规划可配延迟，其余返回固定 JSON。"""

    monitor = None
    name = "slow"
    last_elapsed = 0.0

    def __init__(self, plan_delay: float = 0.0) -> None:
        self.calls: list[tuple[str, float]] = []
        self.plan_delay = plan_delay

    def chat(self, messages, *, purpose="chat", **kwargs):  # noqa: ANN001
        started = time.perf_counter()
        try:
            if purpose == "logic_plan":
                if self.plan_delay:
                    time.sleep(self.plan_delay)
                return json.dumps(
                    {
                        "intent": "chat",
                        "topic": "闲聊",
                        "direct_answer": "",
                        "reply_goal": "接住这句",
                        "avoid": "跑题",
                        "is_question": False,
                    },
                    ensure_ascii=False,
                )
            if purpose == "intent":
                return json.dumps({"is_command": False, "action": "none", "confidence": 1.0, "reason": ""})
            if purpose == "sticker_judge":
                return json.dumps({"send": False})
            time.sleep(MODEL_SECONDS)
            return "刚下课，风扇转着，有点闷"
        finally:
            elapsed = time.perf_counter() - started
            self.last_elapsed = elapsed
            self.calls.append((purpose, elapsed))

    def describe_image(self, *a, **k):  # pragma: no cover
        return "一张图"


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="latency-"))
    try:
        cfg = Config((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json"))
        cfg.set("bot.humanize.max_delay_seconds", 10)
        cfg.set("bot.humanize.read_delay_seconds", 2.0)
        # 关掉“偶尔慢回”和“偶尔多想一会儿”的随机项，否则测的就不是延迟扣减，而是抽奖
        cfg.set("bot.humanize.slow_reply_chance", 0.0)
        cfg.set("bot.humanize.long_think_chance", 0.0)
        # 这三个键现在是 adaptive 的 AUTO 键，cfg.set 的旧数字运行时不读；
        # 这个测试测的是延迟扣减公式，必须用主人 override 把随机项钉死。
        cfg.data.setdefault("bot", {}).setdefault("adaptive", {}).setdefault("overrides", {}).update({
            "bot.humanize.read_delay_seconds": 2.0,
            "bot.humanize.max_delay_seconds": 10.0,
            "bot.humanize.chars_per_second": 4.5,
            "bot.humanize.slow_reply_chance": 0.0,
            "bot.humanize.long_think_chance": 0.0,
            "bot.humanize.hard_cap_seconds": 10.0,
        })
        cfg.set("bot.latency.min_delay_seconds", 0.4)
        # 关掉“独立大脑模型”，否则它会按 config 里的 key 真的联网，测试就不干净了
        cfg.set("brain.enabled", False)
        # 她偶尔会自己切语音回话（voice_scene 的随机档，默认 12%）：那是真实功能、
        # 由 tests/test_voice_scene.py 守着；这里测的是耗时，不能让它来抢抽奖
        cfg.set("bot.voice.scene.enabled", False)
        persona = load_persona((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json"))
        store = Store(tmp)
        llm = SlowLLM()
        brain = Brain(cfg, persona, store, llm, OneBotClient())
        brain.owner_qq = 100010001
        brain.owner_name = "阿明"

        sent: list[str] = []

        def fake_private(user_id, text, *a, **k):
            sent.append(text)
            return {"message_id": 1}

        def fake_group(group_id, text, *a, **k):
            sent.append(text)
            return {"message_id": 2}

        # 全部走假通路，别真的打到 QQ
        brain.onebot.call = lambda action, params=None, timeout=None: {}  # type: ignore[assignment]
        brain.onebot.send_private = fake_private  # type: ignore[assignment]
        brain.onebot.send_group = fake_group  # type: ignore[assignment]
        brain.onebot.send_group_reply = fake_group  # type: ignore[assignment]
        brain.onebot.send_group_image = fake_group  # type: ignore[assignment]
        brain.onebot.send_private_image = fake_private  # type: ignore[assignment]
        brain.onebot.set_typing = lambda *a, **k: None  # type: ignore[assignment]
        brain.onebot.delete_msg = lambda *a, **k: None  # type: ignore[assignment]

        event = MessageEvent(
            user_id=brain.owner_qq, text="在吗，今天累不累啊", nickname="MX", self_id=100000000
        )
        started = time.perf_counter()
        brain._reply(event)
        total = time.perf_counter() - started

        model_time = sum(e for p, e in llm.calls if p == "chat")
        print(f"  整轮 {total:.1f} 秒（其中模型 {model_time:.1f} 秒）")
        print("  调用序列:", [(p, round(e, 1)) for p, e in llm.calls])
        check("确实发出去了一条", bool(sent), str(sent)[:60])
        check("发出的是模型产出的那句话", any("风扇" in t for t in sent), str(sent)[:60])
        # 关键：整轮不该是“模型 2 秒 + 拟人 10 秒”
        check("没有叠加完整拟人延迟（< 8 秒）", total < 8.0, f"{total:.1f}s")
        check("仍然留了一点人味（>= 2 秒）", total >= MODEL_SECONDS, f"{total:.1f}s")
        timing = store.state.get("last_turn_timing") or {}
        check("记下了本轮耗时", int(timing.get("total_ms") or 0) > 0, str(timing))
        check("模型耗时被单独记录", int(timing.get("llm_ms") or 0) >= 1500, str(timing))

        # 群聊路径同样不能叠加：模型 2 秒 + 群聊拟人延迟（已扣减）
        sent.clear()
        group_event = MessageEvent(
            user_id=100010001,
            text="这个群今天怎么这么安静啊",
            nickname="MX",
            group_id=900100014,
            self_id=100000000,
            mentioned=True,
        )
        started = time.perf_counter()
        brain._reply(group_event)
        group_total = time.perf_counter() - started
        print(f"  群聊整轮 {group_total:.1f} 秒")
        check("群聊也发了消息", bool(sent), str(sent)[:60])
        check("群聊不叠加延迟（< 10 秒）", group_total < 10.0, f"{group_total:.1f}s")

        # 大脑深想很久（20 秒）：整轮不能被它拖满，最多等 planner_wait
        brain.llm.plan_delay = 20.0  # type: ignore[attr-defined]
        sent.clear()
        slow_plan_event = MessageEvent(
            user_id=brain.owner_qq, text="你觉得我最近是不是有点太拼了", nickname="MX", self_id=100000000
        )
        started = time.perf_counter()
        brain._reply(slow_plan_event)
        slow_total = time.perf_counter() - started
        wait = float((cfg.get("bot.latency", {}) or {}).get("planner_wait_seconds", 3.5))
        print(f"  规划要 20 秒时整轮 {slow_total:.1f} 秒（等待上限 {wait} 秒）")
        check("规划再慢也只等到上限", slow_total < wait + 5.0, f"{slow_total:.1f}s")
        check("规划超时后仍然发了消息", bool(sent), str(sent)[:60])
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"整轮延迟测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
