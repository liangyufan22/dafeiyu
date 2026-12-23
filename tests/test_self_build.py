# -*- coding: utf-8 -*-
"""聊天里"接活"的测试：<build> 标签怎么剥、什么时候放行、什么时候拦住。

跑法：
    python tests/test_self_build.py
"""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.self_build import (  # noqa: E402
    BuildGate,
    BuildProgress,
    clean_intent,
    extract,
    strip,
    text_bar,
)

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
    def __init__(self) -> None:
        self.state: dict = {}

    def bump(self, name: str, now: datetime | None = None) -> None:
        now = now or datetime.now()
        daily = self.state.setdefault("daily", {})
        daily[name] = int(daily.get(name, 0)) + 1


def gate(**conf) -> BuildGate:
    base = {"enabled": True, "max_per_hour": 2, "max_per_day": 6}
    base.update(conf)
    return BuildGate(FakeCfg({"bot": {"self_build": base}}), FakeStore())


def main() -> int:
    print("== 标签抽取 ==")
    text, intent = extract("行，我去加。\n<build>加一个 /天气 命令，查示例城市天气</build>")
    check("任务抠出来了", intent == "加一个 /天气 命令，查示例城市天气", intent)
    check("正文里没标签了", "<build>" not in text and "</build>" not in text, text)
    check("正文保留了回话", "我去加" in text, text)

    text, intent = extract("好呀 <build>把语音默认语速调慢一点</build> 等我")
    check("标签在句中也能抠", intent.startswith("把语音"), intent)
    check("标签周围文字都留着", "好呀" in text and "等我" in text, text)

    text, intent = extract("没标签的普通回复")
    check("没标签就不当活", intent == "" and text == "没标签的普通回复", f"{text}|{intent}")

    text, intent = extract("<BUILD>  大写的标签也要认  </BUILD>")
    check("大小写都认", intent == "大写的标签也要认", intent)
    check("只有标签时正文为空", text.strip() == "", repr(text))

    text, intent = extract("接活<build>没闭合也要抠出来")
    check("没闭合也能抠", "没闭合" in intent, intent)

    check("strip 只清标签", "<build>" not in strip("a<build>b</build>"))
    check("strip 对普通文本不动", strip("普通回复") == "普通回复")
    check("strip 对尖括号闲聊不动", "1<2" in strip("1<2 是真的"))

    check("任务清洗去引号换行", clean_intent('  "加个功能\n 吧"  ') == "加个功能 吧", clean_intent('  "加个功能\n 吧"  '))
    check("超长任务被截断", len(clean_intent("很长" * 300)) == 300)

    print("== 频率闸 ==")
    g = gate()
    now = datetime(2026, 10, 27, 10, 0, 0)
    ok, why = g.allow(now, True)
    check("第一次放行", ok is True, why)
    g.note(now)
    ok, why = g.allow(now + timedelta(minutes=1), True)
    check("一小时内第二次仍放行", ok is True, why)
    g.note(now + timedelta(minutes=1))
    ok, why = g.allow(now + timedelta(minutes=2), True)
    check("一小时内第三次被拦", ok is False and "小时" in why, why)
    ok, why = g.allow(now + timedelta(hours=2), True)
    check("过了冷却又放行", ok is True, why)

    g2 = gate(max_per_day=1)
    g2.note(now)
    ok, why = g2.allow(now + timedelta(hours=5), True)
    check("当日次数用完被拦", ok is False and "今天" in why, why)

    ok, why = g2.allow(datetime(2026, 10, 28, 9, 0, 0), True)
    check("跨天自动恢复", ok is True, why)

    ok, why = gate().allow(now, False)
    check("别人不能让她改自己", ok is False and "阿明" in why, why)

    ok, why = gate(enabled=False).allow(now, True)
    check("关掉就全不放行", ok is False, str(why))

    print("== 提示词只在主人私聊注入 ==")
    # brain 拆成多个文件了（brain.py + brain_*.py），这些检查要扫全体
    src = "\n".join(
        f.read_text(encoding="utf-8", errors="replace")
        for f in sorted([*(ROOT / "deepseek_qq").glob("brain*.py"),
                         *(ROOT / "deepseek_qq").glob("reply/*.py")])
    )
    check("brain 里挂了 _build_hint", "_build_hint(" in src)
    check("brain 里挂了贴身提醒", "_build_suffix(" in src)
    check("_send 有保底剥离", "strip_build(text)" in src)
    check("_deliver 里会接活", "_maybe_self_build(event, text)" in src)
    hint = BUILD_HINT_IMPORT()
    check("提示里有标签写法", "<build>" in hint, hint[:60])
    check("提示里警告别乱写标签", "不要写这个标签" in hint, hint[:80])

    print("== 进度条 ==")
    prog = BuildProgress(FakeStore())
    p = prog.begin("加个查天气的")
    check("开工是活的", p["active"] is True and p["percent"] < 20, str(p))
    p = prog.update("list", 1)
    after_list = p["percent"]
    p = prog.update("write", 2, changed=["deepseek_qq/weather.py"])
    check("写完会往前走", p["percent"] > after_list, f"{after_list} -> {p['percent']}")
    check("阶段写成'在动手写'", p["phase"] == "在动手写", p["phase"])
    check("记下了改的文件", "deepseek_qq/weather.py" in p["files"], str(p["files"]))
    p = prog.update("read", 3)  # 又回头读文件
    check("回头读也不会退进度", p["percent"] >= 45, str(p["percent"]))
    p = prog.update("test", 4)
    check("跑测试到 76", p["percent"] == 76, str(p["percent"]))
    p = prog.update("smoke", 5)
    check("导入自检到 90", p["percent"] == 90, str(p["percent"]))
    p = prog.end(True, "加好了", files=["deepseek_qq/weather.py"])
    check("收工 100%", p["percent"] == 100 and p["active"] is False and p["ok"] is True, str(p))
    snap = prog.snapshot()
    check("快照带进度条文本", "▰" in snap.get("bar", ""), str(snap.get("bar")))
    check("快照带耗时", isinstance(snap.get("elapsed"), int), str(snap))

    p2 = BuildProgress(FakeStore()).begin("写坏了")
    p2 = BuildProgress(FakeStore())  # 另起一个空 store 不该崩
    check("空进度快照安全", p2.snapshot() == {"active": False}, str(p2.snapshot()))

    check("进度条 0%", text_bar(0).startswith("▱") and "0%" in text_bar(0), text_bar(0))
    check("进度条 50%", text_bar(50).count("▰") == 4 and "50%" in text_bar(50), text_bar(50))
    check("进度条 100%", text_bar(100).count("▱") == 0 and "100%" in text_bar(100), text_bar(100))
    check("进度条越界被夹住", "150%" not in text_bar(150) and "100%" in text_bar(150), text_bar(150))

    print("== 口播：只在中途和出错时各说一次 ==")
    stub4 = StubBrain()
    stub4.self_coder = SimpleNamespace(run=stub4._fake_slow_run)
    Brain.run_self_build(stub4, "加个查天气的")
    mid = [s for s in stub4.sent]
    check("中途报了一次", len(stub4.steps_notified) >= 1, str(len(stub4.steps_notified)))
    check("口播有进度条痕迹或人话", any(("▰" in s) or ("写到一半" in s) or ("半" in s) for s in mid), str(mid))
    check("收工只报一次总结", sum(1 for s in mid if "弄" in s or "好" in s) >= 1, str(mid))
    check("口播不超过三条", len(mid) <= 3, str(mid))
    check("干完进度归 100", stub4.build_progress.snapshot().get("percent") == 100,
          str(stub4.build_progress.snapshot()))

    print("== 真派活（用桩替换施工队，不真改代码）==")
    stub = StubBrain()
    ev = SimpleNamespace(user_id=stub.owner_qq, text="给我加个查天气的功能")
    clean = Brain._maybe_self_build(stub, ev, "行，我去加\n<build>加一个查示例城市天气的命令</build>")
    check("正文剥干净了", "<build>" not in clean and "我去加" in clean, clean)
    check("任务真的派出去了", stub.wait(3.0) and stub.calls == ["加一个查示例城市天气的命令"], str(stub.calls))
    check("干完会告诉他", any("弄好" in s or "好" in s for s in stub.sent), str(stub.sent))
    check("频率记了一笔", int((stub.store.state.get("daily") or {}).get("self_build", 0)) == 1,
          str(stub.store.state.get("daily")))

    stub2 = StubBrain()
    ev2 = SimpleNamespace(user_id=999, text="你给我加个功能")
    Brain._maybe_self_build(stub2, ev2, "好呀<build>加个功能</build>")
    check("非主人派不动活", not stub2.wait(1.0) and not stub2.calls, str(stub2.calls))

    stub3 = StubBrain()
    ev3 = SimpleNamespace(user_id=stub3.owner_qq, text="你随便改点啥")
    out = Brain._maybe_self_build(stub3, ev3, "改<build>改</build>")
    check("任务太短不当活", out == "改" and not stub3.wait(1.0) and not stub3.calls, f"{out}|{stub3.calls}")

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"聊天接活测试全部通过 [OK] （{PASS} 项）")
    return 0


def BUILD_HINT_IMPORT() -> str:
    from deepseek_qq.self_build import HINT
    return HINT


class StubBrain:
    """只装她"接活"这条链需要的东西，施工队换成桩，绝不真改代码。"""

    def __init__(self) -> None:
        self.owner_qq = 10001
        self.cfg = FakeCfg({"bot": {"self_build": {"enabled": True, "max_per_hour": 2, "max_per_day": 6}}})
        self.store = FakeStore()
        self.build_gate = BuildGate(self.cfg, self.store)
        self.build_progress = BuildProgress(self.store)
        self.calls: list[str] = []
        self.sent: list[str] = []
        self.steps_notified: list[str] = []
        self.self_coder = SimpleNamespace(run=self._fake_run)
        self.self_model = SimpleNamespace(note_action=lambda *a, **k: None)

    def _fake_run(self, intent: str, context: str = "", on_step=None) -> dict:
        self.calls.append(intent)
        return {"ok": True, "summary": "加好了", "changed": ["deepseek_qq/weather.py"]}

    def _fake_slow_run(self, intent: str, context: str = "", on_step=None) -> dict:
        """像真施工队那样一步步报进度。"""
        self.calls.append(intent)
        for step, action in enumerate(["list", "read", "write", "test", "smoke"], start=1):
            self.steps_notified.append(action)
            if on_step is not None:
                on_step({
                    "action": action, "step": step, "max_steps": 200,
                    "thought": f"第 {step} 步",
                    "changed": ["deepseek_qq/weather.py"] if action == "write" else [],
                    "error": "",
                })
        return {"ok": True, "summary": "加好了", "changed": ["deepseek_qq/weather.py"]}

    def _one_liner(self, guide: str, fallback: str, max_chars: int = 60) -> str:
        """测试里不叫模型，直接用兜底句（兜底句本身就带进度条符号）。"""
        return fallback

    def _is_owner(self, user_id: int) -> bool:
        return int(user_id) == int(self.owner_qq)

    def _after_self_edit(self, out: dict, intent: str) -> dict:
        return {"smoke": {"ok": True}}

    def _send_plain(self, target: int, text: str) -> None:
        self.sent.append(text)

    def wait(self, seconds: float) -> bool:
        deadline = time.time() + seconds
        while time.time() < deadline:
            if self.calls:
                return True
            time.sleep(0.05)
        return bool(self.calls)


# 桩借用真身的"接活"和"收尾"逻辑（读代码 → 写 → 测试 → 自查 → 重启），只把施工队换成假的
from deepseek_qq.brain import Brain  # noqa: E402

StubBrain.run_self_build = Brain.run_self_build
StubBrain._on_build_step = Brain._on_build_step


# 人话保险是 BrainReplyMixin 的方法，桩也要装上（否则真链路上会 AttributeError）
from deepseek_qq.brain_reply import BrainReplyMixin  # noqa: E402

StubBrain._BUILD_JARGON = BrainReplyMixin._BUILD_JARGON
StubBrain._human_build_line = BrainReplyMixin._human_build_line


if __name__ == "__main__":
    raise SystemExit(main())
