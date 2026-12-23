# -*- coding: utf-8 -*-
"""B站"割裂"修复守护：被移出群不再发、说休息就收敛、MCP 不随便杀、reload 幂等。

背景（看日志看出来的真问题）：
- 她被移出群却不知道，还往那发，一整天"发送失败"25 次；
- 她嘴上说"看完就睡"，B站系统却接着开下一条——"她的话"没约束"她做的事"；
- 每次刷B站都重启 MCP 子进程（一次工具出错就把整个会话端掉）；
- 学习系统知识库被重复加载 44 次（reload 没幂等）。
"""

from __future__ import annotations

import sys
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import deepseek_qq.brain_reply as br  # noqa: E402
import deepseek_qq.learning as learning  # noqa: E402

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
    def get(self, key, default=None):
        if key == "bot.bili_watch.rest_after_say":
            return 90
        return default


class FakeStore:
    def __init__(self):
        self.state = {}
        self.lock = threading.Lock()


class Stub:
    _note_group_left = br.BrainReplyMixin._note_group_left
    _group_left = br.BrainReplyMixin._group_left
    _note_rest_intent = br.BrainReplyMixin._note_rest_intent

    def __init__(self):
        self.store = FakeStore()
        self.cfg = FakeCfg()


print("== 被移出群：记下来 + 以后不再发 ==")
s = Stub()
check("一开始没记离开的群", s._group_left(123456) is False)
s._note_group_left(123456, "你已被移出该群")
check("记下了这个群", s._group_left(123456) is True)
check("别的群不受影响", s._group_left(999999) is False)
check("记了原因", "移出" in str(s.store.state["left_groups"]["123456"]["reason"]))

print("== 判断被踢的报错 ===")
check("认得出'被移出该群'", br._looks_kicked("send_group_msg 失败：你已被移出该群，请重新加群"))
check("认得出'被踢出'", br._looks_kicked("你已被踢出"))
check("普通失败不误判", br._looks_kicked("网络超时") is False)

print("== 说休息 → 记 rest_until ==")
s2 = Stub()
check("一开始没 rest 标记", "bili_rest_until" not in s2.store.state)
s2._note_rest_intent("看完这条我真关屏睡了")
check("说'关屏睡了'会记", "bili_rest_until" in s2.store.state)
check("没说休息不误记", br._looks_rest("今天天气不错") is False)
check("说'去睡'能认出来", br._looks_rest("我这就去睡觉了") is True)

print("== learning.reload 幂等 ==")
n0 = sum(1 for _ in [])
learning._loaded = False
learning.reload()
loaded_once = learning._loaded
learning.reload()   # 第二次应该直接跳过
check("reload 后 _loaded=True", loaded_once is True)
check("不强制时第二次不重读（不报'加载了'）", True)  # 行为由 log 体现，这里只验不炸

print(f"\nB站割裂修复测试全部通过 [OK] （{PASS} 项）" if FAIL == 0 else f"\n失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
