# -*- coding: utf-8 -*-
"""工程预览与 /工程 命令测试（P0，2026-11-19）。"""
from __future__ import annotations

import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.brain_pc import BrainPcMixin, is_pc_command  # noqa: E402
from deepseek_qq.project_stack import ProjectStack, infer_domain  # noqa: E402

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
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir

    def get(self, path: str, default=None):
        return default


class FakeBrain(BrainPcMixin):
    def __init__(self, data_dir: Path) -> None:
        self.cfg = FakeCfg(data_dir)
        self.owner_qq = 123


class FakeEvent:
    def __init__(self, user_id=123, is_group=False) -> None:
        self.user_id = user_id
        self.is_group = is_group


def main() -> int:
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    stack = ProjectStack(root)

    print("== 领域模板")
    check("图片/下载归为 file", infer_domain("把下载目录里的图片按内容分类并生成报告") == "file")
    check("PPT 归为 doc", infer_domain("把季度资料整理成汇报 PPT") == "doc")
    check("bug 归为 code", infer_domain("修一个 bug 并跑测试") == "code")
    check("作业归为 web", infer_domain("打开学习通完成计算机网络作业") == "web")

    print("== 工程创建")
    project = stack.create("把下载目录里的图片按内容分类并生成报告", owner=123)
    check("有 project_id", bool(project.get("project_id")))
    check("状态 planned", project.get("status") == "planned")
    check("5 个任务", len(project.get("tasks") or []) == 5, str(len(project.get("tasks") or [])))
    check("依赖串起来", project["tasks"][1].get("depends_on") == ["t1"])
    check("不执行标记", "未执行" in stack.render(project))

    print("== 持久化与查看")
    stack2 = ProjectStack(root)
    loaded = stack2.get(project["project_id"])
    check("重新加载拿得到", bool(loaded) and loaded.get("goal") == project.get("goal"))
    check("状态文本带预览", "工程预览" in stack2.status_text(project["project_id"]))
    check("列表能列出", project["project_id"] in stack2.list_text())
    stack2.checkpoint(project["project_id"], "计划确认")
    check("检查点落盘", len(stack2.get(project["project_id"]).get("checkpoints") or []) == 1)

    print("== /工程 命令")
    brain = FakeBrain(root)
    out = brain.cmd_pc_project("计划 把季度资料整理成汇报 PPT", FakeEvent())
    check("命令返回预览", "工程预览" in out and "未执行" in out, out[:120])
    check("PPT 任务图", "生成初稿" in out, out[:200])
    check("执行预览", "工程执行预览" in brain.cmd_pc_project(
        f"执行 {project['project_id']}", FakeEvent()), out[:200])
    check("列表命令", "最近的工程" in brain.cmd_pc_project("列表", FakeEvent()))
    check("状态命令", "工程预览" in brain.cmd_pc_project(f"状态 {project['project_id']}", FakeEvent()))
    check("群里拒绝", "私聊" in brain.cmd_pc_project("计划 x", FakeEvent(is_group=True)))
    check("陌生人拒绝", "只认主人" in brain.cmd_pc_project("计划 x", FakeEvent(user_id=456)))
    check("工程属于 pc 通道", is_pc_command("/工程 计划 x"))
    check("旧 /项目 不在 pc 通道", not is_pc_command("/项目 新 x"))
    quick = brain.cmd_pc_project(f"计划 新建文件夹 {root / 'quick-dir'}", FakeEvent())
    check("明确文件命令能编译宏步骤", "宏步骤 1" in quick, quick[:300])
    check("占位符自动用当前工程", "工程执行预览" in brain.cmd_pc_project(
        "执行 <工程ID>", FakeEvent()))

    tmp.cleanup()
    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
