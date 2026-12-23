# -*- coding: utf-8 -*-
"""她主动让鱼塘刷一轮的测试：闸门、命令、意识循环动作。"""

from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain_memory import BrainMemoryMixin  # noqa: E402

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


class FakeStore:
    def __init__(self) -> None:
        self.state: dict = {"daily": {}}
        self.saved = 0

    def bump(self, name: str, now=None) -> None:
        self.state["daily"][name] = int(self.state["daily"].get(name, 0)) + 1

    def save(self) -> None:
        self.saved += 1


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


class Stub:
    owner_qq = 10001

    def __init__(self, run_per_day: int = 3, gap: int = 60) -> None:
        self.cfg = FakeCfg({"bot": {"bili_pond": {"enabled": True, "run_per_day": run_per_day,
                                                  "run_min_gap_minutes": gap,
                                                  "run_timeout_seconds": 5}}})
        self.store = FakeStore()
        self.sent: list[str] = []
        self.rounds = 0
        self.bili_pond = self

    # —— 假装自己是鱼塘客户端
    def available(self) -> bool:
        return True

    def run_round(self, reason: str = "", timeout: float = 0) -> dict:
        self.rounds += 1
        return {"ok": True, "elapsed": 12, "stage": "写报告"}

    def sync_into_memory(self, bank) -> dict:
        return {"knowledge": 2, "journal": 1, "skipped": 0}

    def latest_report(self, limit: int = 6000) -> str:
        return ("# 鱼塘 · 今天\n\n### BV1Qz421y7dh\n\n"
                "**脚架给多少后坐力和据枪？**\n- UP：某UP ｜ 播放 123\n\n"
                "为什么值得：实测后坐力有 0.5 倍固定加成。\n")

    # 说话那一侧：这里不带模型，走她的兜底句
    def _learn_llm(self):
        return None

    def _bili_voice_ctx(self, topic: str = "") -> dict:
        return {"topic": topic, "owner_name": "阿明"}

    # —— 脑子那一侧
    def _save_state(self) -> None:
        self.store.save()

    def _send_plain(self, target: int, text: str, proactive: bool = False, kind: str = "") -> None:
        self.sent.append(text)

    def _send_owner_plain(self, text: str) -> bool:
        """主动跟主人说一句（走外发闸的那个入口）。"""
        self.sent.append(text)
        return True


Stub.pond_run = BrainMemoryMixin.pond_run
Stub._pond_run_left = BrainMemoryMixin._pond_run_left
Stub._pond_run_and_report = BrainMemoryMixin._pond_run_and_report
Stub._pond_voice_line = BrainMemoryMixin._pond_voice_line


def main() -> int:
    print("== 能不能刷、刷完有没有记账 ==")
    stub = Stub()
    out = stub.pond_run("测试", wait=True)
    check("能刷起来", out.get("ok") is True, str(out))
    check("真的跑了一轮", stub.rounds == 1, str(stub.rounds))
    check("刷完同步了记忆", (out.get("synced") or {}).get("knowledge") == 2, str(out.get("synced")))
    check("跟他汇报了", bool(stub.sent), str(stub.sent))
    line = stub.sent[0] if stub.sent else ""
    check("汇报是她的话，不是机器通报",
          "秒）" not in line and "新记了" not in line, line)
    check("汇报里有她自己的口气", ("我" in line) or ("刷完一轮" in line), line)
    check("汇报里带那一条的链接", "bilibili.com/video/BV1Qz421y7dh" in line, line)
    check("第一句不超 70 字", len(line.splitlines()[0]) <= 70, f"{len(line.splitlines()[0])} {line}")
    check("记了当天次数", stub.store.state["daily"].get("pond_run") == 1, str(stub.store.state["daily"]))

    print("== 间隔闸门 ==")
    again = stub.pond_run("再来一轮", wait=True)
    check("刚刷过就被拦住", again.get("ok") is False and "分钟" in str(again.get("reason")),
          str(again))
    forced = stub.pond_run("他让刷的", force=True, wait=True)
    check("他开口就能越过间隔", forced.get("ok") is True, str(forced))

    print("== 每天上限（留给她自己克制）==")
    tight = Stub(run_per_day=1, gap=0)
    check("第一轮可以", tight.pond_run("x", wait=True).get("ok") is True)
    blocked = tight.pond_run("再来", wait=True)
    check("到上限就停", blocked.get("ok") is False and "刷够" in str(blocked.get("reason")),
          str(blocked))
    unlimited = Stub(run_per_day=0, gap=0)
    for _ in range(3):
        unlimited.pond_run("无限", wait=True)
    check("0 = 不限", unlimited.pond_run("再来", wait=True).get("ok") is True, str(unlimited.rounds))

    print("== 命令与意识循环挂上了 ==")
    cmds = (ROOT / "deepseek_qq" / "brain_commands.py").read_text(encoding="utf-8")
    check("/鱼塘 跑一轮", "跑一轮" in cmds)
    check("/鱼塘 进度", "进度" in cmds)
    mind = (ROOT / "deepseek_qq" / "mind.py").read_text(encoding="utf-8")
    check("意识循环有 pond 动作", 'if do == "pond"' in mind)
    mind_do = (ROOT / "deepseek_qq" / "brain_mind.py").read_text(encoding="utf-8")
    check("mind_tick 会执行 pond", 'elif do == "pond"' in mind_do)
    pond = (ROOT / "deepseek_qq" / "bili_pond.py").read_text(encoding="utf-8")
    check("有 run_round", "def run_round" in pond)
    check("有 dsh 宿主发现", "def dsh_base" in pond)
    check("探测认内容不认状态码", '"home" in data and "config" in data' in pond)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"鱼塘主动刷一轮测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
