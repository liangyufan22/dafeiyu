# -*- coding: utf-8 -*-
"""P1 执行器测试（2026-11-19）：不碰真实桌面，只用假桥。"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.goal_runner import ProjectRunner, render_report  # noqa: E402
from deepseek_qq.goal_stack import GoalTask, MacroStep  # noqa: E402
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


class FakeBridge:
    def __init__(self, *, fail_caps: set[str] | None = None):
        self.calls: list[tuple[str, dict]] = []
        self.fail_caps = set(fail_caps or set())

    def call(self, cap: str, args: dict) -> dict:
        self.calls.append((cap, args))
        if cap in self.fail_caps:
            return {"ok": False, "error": "假桥故意失败"}
        if cap == "file.mkdir":
            Path(args["path"]).mkdir(parents=False, exist_ok=False)
            return {"ok": True, "path": args["path"]}
        return {"ok": True, "message": "假的，但算成功"}


class FakeVerifier:
    def __init__(self):
        self.calls = 0

    def __call__(self, spec, base_dir=None):
        from deepseek_qq.pc_verify import verify
        self.calls += 1
        return verify(spec, base_dir=base_dir)


def make_task(task_id: str, path: Path, *, depends_on=None, gate=False) -> GoalTask:
    steps = []
    if gate:
        steps.append({"id": "s1", "title": "登录确认", "kind": "human_gate"})
    else:
        steps.append({
            "id": "s1", "title": "建目录", "cap": "file.mkdir",
            "args": {"path": str(path)},
            "verify": {"type": "exists", "path": str(path)},
        })
    return GoalTask(
        task_id=task_id, title=task_id, goal=task_id,
        depends_on=list(depends_on or []),
        steps=[MacroStep.from_dict(x) for x in steps],
        success_criteria=[{"type": "exists", "path": str(path)}],
    )


def main() -> int:
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    stack = ProjectStack(root)
    bridge = FakeBridge()
    verifier = FakeVerifier()
    runner = ProjectRunner(stack, bridge, base_dir=root, verifier=verifier)

    print("== 未确认只预览")
    p = stack.create("测试工程", tasks=[make_task("t1", root / "a")])
    before = len(bridge.calls)
    out = runner.run(p["project_id"], confirmed=False)
    check("预览状态", out["status"] == "preview", out["status"])
    check("预览不动手", len(bridge.calls) == before)
    check("预览含未执行", "未执行" in out["message"])

    print("== 确认后执行并验收")
    out = runner.run(p["project_id"], confirmed=True)
    check("执行成功", out["ok"] is True, str(out))
    check("建目录被调", bridge.calls and bridge.calls[0][0] == "file.mkdir")
    check("验收被调", verifier.calls >= 1)
    saved = stack.get(p["project_id"])
    check("任务 done", saved["tasks"][0]["status"] == "done", saved["tasks"][0]["status"])
    check("工程 done", saved["status"] == "done", saved["status"])
    check("报告可读", "工程执行" in render_report(out))

    print("== 依赖/多任务")
    p2 = stack.create("依赖测试", tasks=[
        make_task("t1", root / "b"),
        make_task("t2", root / "c", depends_on=["t1"]),
    ])
    out = runner.run(p2["project_id"], confirmed=True)
    check("两个任务都跑", out["ok"] and len(out["ran"]) == 2, str(out.get("ran")))
    check("顺序正确", len(bridge.calls) >= 2)

    print("== 人工门不硬闯")
    p3 = stack.create("人工门", tasks=[make_task("t1", root / "d", gate=True)])
    out = runner.run(p3["project_id"], confirmed=True)
    check("停在 waiting_user", out["status"] == "waiting_user", out["status"])
    saved = stack.get(p3["project_id"])
    check("任务等待", saved["tasks"][0]["status"] == "waiting_user")
    check("工程等待", saved["status"] == "waiting_user")

    print("== 人工门可显式续跑")
    gate_file = root / "gatefile"
    gate_file.write_text("ok", encoding="utf-8")
    p3b = stack.create("人工门续跑", tasks=[GoalTask(
        task_id="t1", title="人工门续跑", goal="g",
        steps=[MacroStep.from_dict({"id": "s1", "title": "登录确认", "kind": "human_gate"})],
        success_criteria=[{"type": "exists", "path": str(gate_file)}],
    )])
    out = runner.run(p3b["project_id"], confirmed=True)
    check("先等待", out["status"] == "waiting_user", out["status"])
    out = runner.run(p3b["project_id"], confirmed=True, resume=True)
    check("续跑后完成", out["status"] == "done", str(out))
    check("续跑不重做门", len(bridge.calls) == 3, str(len(bridge.calls)))

    print("== 人工验收续跑不重做动作")
    p3c = stack.create("人工验收", tasks=[GoalTask(
        task_id="t1", title="人工验收", goal="g",
        steps=[MacroStep.from_dict({
            "id": "s1", "title": "建目录", "cap": "file.mkdir",
            "args": {"path": str(root / "manual-dir")},
            "verify": {"type": "manual", "detail": "主人看一眼"},
        })],
        success_criteria=[{"type": "exists", "path": str(root / "manual-dir")}],
    )])
    before = len(bridge.calls)
    out = runner.run(p3c["project_id"], confirmed=True)
    check("动作后等待人工验收", out["status"] == "waiting_user", out["status"])
    out = runner.run(p3c["project_id"], confirmed=True, resume=True)
    check("续跑后完成", out["status"] == "done", str(out))
    check("续跑不重做动作", len(bridge.calls) == before + 1, str(len(bridge.calls)))

    print("== 任务级人工验收续跑")
    p3d = stack.create("任务级人工验收", tasks=[GoalTask(
        task_id="t1", title="任务级人工验收", goal="g",
        steps=[MacroStep.from_dict({
            "id": "s1", "title": "建目录", "cap": "file.mkdir",
            "args": {"path": str(root / "criteria-dir")},
            "verify": {"type": "exists", "path": str(root / "criteria-dir")},
        })],
        success_criteria=[{"type": "manual", "detail": "主人看任务产物"}],
    )])
    before = len(bridge.calls)
    out = runner.run(p3d["project_id"], confirmed=True)
    check("任务级人工验收等待", out["status"] == "waiting_user", out["status"])
    out = runner.run(p3d["project_id"], confirmed=True, resume=True)
    check("任务级人工验收续跑完成", out["status"] == "done", str(out))
    check("任务级续跑不重做动作", len(bridge.calls) == before + 1, str(len(bridge.calls)))

    print("== 没有宏步骤不猜")
    p4 = stack.create("空计划", tasks=[GoalTask(task_id="t1", title="空", goal="空")])
    before = len(bridge.calls)
    out = runner.run(p4["project_id"], confirmed=True)
    check("停在 waiting_user", out["status"] == "waiting_user", out["status"])
    check("没有调用桥", len(bridge.calls) == before)

    print("== 动作失败即停")
    bad = FakeBridge(fail_caps={"file.mkdir"})
    runner_bad = ProjectRunner(stack, bad, base_dir=root, verifier=verifier)
    p5 = stack.create("失败测试", tasks=[make_task("t1", root / "e")])
    out = runner_bad.run(p5["project_id"], confirmed=True)
    check("状态 failed", out["status"] == "failed", out["status"])
    saved = stack.get(p5["project_id"])
    check("任务 failed", saved["tasks"][0]["status"] == "failed")
    check("只调一次", len(bad.calls) == 1, str(len(bad.calls)))

    print("== 验收失败不算成功")
    p6 = stack.create("验收失败", tasks=[GoalTask(
        task_id="t1", title="验收失败", goal="x",
        steps=[MacroStep.from_dict({
            "id": "s1", "title": "建目录", "cap": "file.mkdir",
            "args": {"path": str(root / "f")},
            "verify": {"type": "exists", "path": str(root / "不存在")},
        })],
        success_criteria=[{"type": "exists", "path": str(root / "不存在")}],
    )])
    out = ProjectRunner(stack, FakeBridge(), base_dir=root, verifier=verifier).run(
        p6["project_id"], confirmed=True)
    check("验收失败 -> failed", out["status"] == "failed", out["status"])
    check("步骤失败", stack.get(p6["project_id"])["tasks"][0]["steps"][0]["status"] == "failed")

    print("== 动作数上限 -> paused")
    p7 = stack.create("预算测试", tasks=[
        make_task("t1", root / "g"), make_task("t2", root / "h", depends_on=["t1"]),
    ])
    out = ProjectRunner(stack, FakeBridge(), base_dir=root, verifier=verifier).run(
        p7["project_id"], confirmed=True, max_steps=1)
    check("到上限暂停", out["status"] == "paused", out["status"])
    check("工程 paused", stack.get(p7["project_id"])["status"] == "paused")

    print("== 锁")
    lock = ProjectRunner(stack, FakeBridge(), base_dir=root, verifier=verifier)
    # 直接占用锁文件，再跑必须 busy。
    (stack.dir / ".run.lock").write_text("busy", encoding="utf-8")
    out = lock.run(p["project_id"], confirmed=True)
    check("锁占用返回 busy", out["status"] == "busy", out["status"])
    (stack.dir / ".run.lock").unlink()

    tmp.cleanup()
    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
