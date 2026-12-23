# -*- coding: utf-8 -*-
"""P7 /工程 计划接线测试（2026-11-19）：用假模型和假桌面，不动真浏览器。"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.brain_pc import BrainPcMixin  # noqa: E402
from deepseek_qq.project_stack import ProjectStack  # noqa: E402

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


class FakeCfg:
    def __init__(self, data_dir):
        self.data_dir = data_dir

    def get(self, path, default=None):
        return default


class FakeBrain(BrainPcMixin):
    def __init__(self, data_dir, llm=None, desktop=None):
        self.cfg = FakeCfg(data_dir)
        self.owner_qq = 123
        self.llm = llm
        self.pc_desktop = desktop


class FakeEvent:
    def __init__(self, user_id=123, is_group=False):
        self.user_id = user_id
        self.is_group = is_group


class FakeLLM:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def chat(self, messages, **kwargs):
        self.calls.append(kwargs)
        return json.dumps(self.payload, ensure_ascii=False)


class FakeDesktop:
    def __init__(self):
        self.cdp = 0
        self.uia = 0

    def page_info(self, title=""):
        self.uia += 1
        return {"ok": True, "title": "默认浏览器", "url": "https://www.chaoxing.com",
                "text": "登录"}

    def cdp_info(self, title=""):
        self.cdp += 1
        return {"ok": True, "title": "CDP 浏览器", "url": "https://www.chaoxing.com",
                "text": "登录"}


GOOD = {
    "ok": True,
    "actions": [
        {"kind": "open", "url": "https://www.chaoxing.com"},
        {"kind": "click", "text": "登录"},
        {"kind": "wait", "text": "扫码登录"},
        {"kind": "click", "text": "我学的课"},
    ],
    "expect": "扫码登录",
}


def main() -> int:
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)

    print("== /工程 计划 自动规划")
    desk = FakeDesktop()
    brain = FakeBrain(root, FakeLLM(GOOD), desk)
    out = brain.cmd_pc_project("计划 打开学习通", FakeEvent())
    check("返回页面计划", "页面计划" in out and "未执行" in out, out[:200])
    check("不伪造 5 个任务", "任务：1 个" in out, out[:200])
    check("最终验收可见", "最终验收" in out and "扫码登录" in out, out[:200])
    check("读了当前页面", desk.uia == 1 and desk.cdp == 0, f"uia={desk.uia}")

    project = ProjectStack(root).current()
    check("工程落盘", bool(project), str(project)[:120])
    task = (project or {}).get("tasks", [{}])[0]
    steps = task.get("steps") or []
    check("拆出登录门", len(steps) == 2, str(len(steps)))
    check("两步都用 browser.flow", all(s.get("cap") == "browser.flow" for s in steps),
          str([s.get("cap") for s in steps]))
    check("前段人工门", (steps[0].get("verify") or {}).get("type") == "manual")
    check("前段动作到登录", len((steps[0].get("args") or {}).get("actions") or []) == 2)
    check("默认 UIA 验收", not (steps[-1].get("verify") or {}).get("cdp"))

    print("== CDP 模式")
    desk2 = FakeDesktop()
    brain2 = FakeBrain(root, FakeLLM(GOOD), desk2)
    out = brain2.cmd_pc_project("计划 CDP 打开学习通", FakeEvent())
    check("CDP 计划生成", "页面计划" in out, out[:160])
    check("读了 CDP 页面", desk2.cdp == 1 and desk2.uia == 0, f"cdp={desk2.cdp}")
    project2 = ProjectStack(root).current()
    steps2 = ((project2 or {}).get("tasks", [{}])[0].get("steps") or [])
    check("via=cdp 落盘", all((s.get("args") or {}).get("via") == "cdp" for s in steps2))
    check("后段验收 cdp 落盘", (steps2[-1].get("verify") or {}).get("cdp") is True)

    print("== 没有模型")
    brain3 = FakeBrain(root, None, FakeDesktop())
    out = brain3.cmd_pc_project("计划 打开学习通", FakeEvent())
    check("明确说模型没接上", "模型没接上" in out, out[:200])

    tmp.cleanup()
    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
