# -*- coding: utf-8 -*-
"""施工队的预算与上下文护栏：别无限读、别让 prompt 无界膨胀。

跑法：
    python tests/test_coder_limits.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.self_coder import (  # noqa: E402
    IDLE_ABORT_AFTER,
    IDLE_NUDGE_AFTER,
    WINDOW_EXCHANGES,
    SelfCoder,
)
from deepseek_qq.self_dev import SelfDev  # noqa: E402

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


class ScriptedLLM:
    """按剧本回 JSON；剧本用完了就一直重复最后一条。"""

    def __init__(self, steps: list[dict]) -> None:
        self.steps = steps
        self.calls = 0
        self.last_prompt_chars = 0

    def chat(self, messages, **kwargs):
        self.calls += 1
        self.last_prompt_chars = sum(len(m.get("content") or "") for m in messages)
        index = min(self.calls - 1, len(self.steps) - 1)
        return json.dumps(self.steps[index], ensure_ascii=False)


def build(tmp: Path) -> SelfDev:
    (tmp / "deepseek_qq").mkdir(parents=True, exist_ok=True)
    (tmp / "deepseek_qq" / "__init__.py").write_text("", encoding="utf-8")
    (tmp / "deepseek_qq" / "target.py").write_text("VALUE = 1\n" * 50, encoding="utf-8")
    cfg = FakeCfg({"bot": {"self_dev": {"enabled": True, "allow_code": True, "unrestricted": True,
                                       "max_steps": 0, "budget_seconds": 600, "tests": []}}})
    return SelfDev(tmp, None, cfg)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="coderlimits_"))
    try:
        cfg = FakeCfg({"bot": {"self_dev": {"max_steps": 0, "budget_seconds": 600, "tests": []}}})
        dev = build(tmp)

        print("== 无限读会被掐断 ==")
        read_only = [{"thought": "再看看", "action": "read", "path": "deepseek_qq/target.py"}]
        llm = ScriptedLLM(read_only)
        coder = SelfCoder(dev, llm, cfg)
        out = coder.run("改点什么")
        check("只读不写会收工", out.get("ok") is False, str(out.get("summary"))[:60])
        check("收工说明点出没动手", "没动手" in str(out.get("summary")), str(out.get("summary"))[:80])
        check(f"卡在 {IDLE_ABORT_AFTER} 步以内", llm.calls <= IDLE_ABORT_AFTER + 2, str(llm.calls))
        check("比无限读省得多（<40 步）", llm.calls < 40, str(llm.calls))

        print("== prompt 不会随步数膨胀 ==")
        llm2 = ScriptedLLM(read_only)
        coder2 = SelfCoder(dev, llm2, cfg)
        coder2.run("再改点什么")
        # 最后几轮 prompt 应该稳定在一个量级（窗口 + 摘要），不是线性增长
        check("末轮 prompt 还在可控范围（<14k 字符）", llm2.last_prompt_chars < 14_000, str(llm2.last_prompt_chars))

        print("== _push 的窗口边界 ==")
        msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "T"}]
        digest: list[str] = []
        for i in range(1, 41):
            digest.append(f"{i}.read -> ok")
            SelfCoder._push(msgs, "原始任务", digest, {"action": "read", "path": "x"}, {"ok": True})
        check("消息条数被裁住", len(msgs) <= 2 + WINDOW_EXCHANGES * 2, str(len(msgs)))
        check("system 没被裁掉", msgs[0]["role"] == "system")
        check("摘要留在任务里", "已经走过的步骤" in msgs[1]["content"])
        check("摘要只带最近 24 条", msgs[1]["content"].count("read -> ok") <= 24,
              str(msgs[1]["content"].count("read -> ok")))
        check("历史里最后一条仍是当前步", "40.read" in msgs[1]["content"])

        print("== 会写的时候照常干完 ==")
        llm3 = ScriptedLLM([
            {"thought": "写", "action": "write", "path": "deepseek_qq/newmod.py",
             "content": "def hi():\n    return 'hi'\n", "reason": "新建"},
            {"thought": "完事", "action": "done", "summary": "写好了"},
        ])
        out3 = SelfCoder(dev, llm3, cfg).run("加个模块")
        check("写成功并 done", out3.get("ok") is True and out3.get("changed"), str(out3)[:120])
        check("文件真落地", (tmp / "deepseek_qq" / "newmod.py").exists())
        # 2026-11-14 阶段三：改了文件就说 done 会被收尾闸拦下（要先跑测试），
        # 最多补 done_retries 次才放行 —— 所以不再是"两次调用就收工"。
        check("收尾闸拦过再放行", llm3.calls >= 3, str(llm3.calls))
        check("只读闸没误伤", "没动手" not in str(out3.get("summary")), str(out3.get("summary")))

        print("== 干满时间只提醒不停手（2026-11-15 阿明：一次性做完） ==")
        cfg_soft = FakeCfg({"bot": {"self_dev": {"max_steps": 0, "budget_seconds": 0,
                                                "soft_checkpoint_seconds": 0.001, "tests": []}}})
        llm4 = ScriptedLLM([
            {"thought": "写", "action": "write", "path": "deepseek_qq/softmod.py",
             "content": "def ok():\n    return 1\n", "reason": "新建"},
            {"thought": "跑测试", "action": "test"},
            {"thought": "完事", "action": "done", "summary": "写好了"},
        ])
        out4 = SelfCoder(dev, llm4, cfg_soft).run("做个小模块")
        check("超软时间也没被存档停手", not out4.get("paused"), str(out4.get("paused")))
        check("继续干到收尾（不是提前溜）", llm4.calls >= 3, str(llm4.calls))
        check("文件还是写完了", (tmp / "deepseek_qq" / "softmod.py").exists())

        print("== 验证收尾不算卡住（test/smoke 是推进） ==")
        prog_steps = [{"thought": "跑测试", "action": "test"}] * (IDLE_ABORT_AFTER + 2)
        prog_steps.append({"thought": "完事", "action": "done", "summary": "验证过了"})
        llm5 = ScriptedLLM(prog_steps)
        out5 = SelfCoder(dev, llm5, cfg).run("只管跑测试")
        check("连续跑测试不会被判卡住", llm5.calls > IDLE_ABORT_AFTER, str(llm5.calls))
        check("最后正常收尾", "没动手" not in str(out5.get("summary")), str(out5.get("summary"))[:60])

        print("== 提醒步数阈值合理 ==")
        check("提醒早于收工", IDLE_NUDGE_AFTER < IDLE_ABORT_AFTER,
              f"{IDLE_NUDGE_AFTER} vs {IDLE_ABORT_AFTER}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"施工队预算护栏测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
