# -*- coding: utf-8 -*-
"""WB-02 补丁回归：默认 L1 自动，但显式“预览”仍保留计划/确认链路。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.brain_pc import BrainPcMixin  # noqa: E402
from deepseek_qq.pc_fileops import PcFileOps  # noqa: E402
from deepseek_qq.pc_journal import PcJournal  # noqa: E402
from deepseek_qq.pc_policy import PcPolicy  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ok] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


class Cfg:
    def __init__(self, roots):
        self._d = {"bot.pc": {"enabled": True, "allow_l1": True, "allow_l2": False, "roots": roots}}

    def get(self, key, default=None):
        return self._d.get(key, default)


class Brain(BrainPcMixin):
    def __init__(self, ops):
        self.pc_fileops = ops
        self.pc_policy = ops.policy
        self.store = SimpleNamespace(state={})

    def _save_state(self):
        return None


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pc_preview_", dir=ROOT.parent) as td:
        base = Path(td)
        desktop, downloads, documents, project = (
            base / "Desktop", base / "Downloads", base / "Documents", base / "Project")
        for d in (desktop, downloads, documents, project):
            d.mkdir()
        (desktop / "a.txt").write_text("a", encoding="utf-8")
        (downloads / "d.pdf").write_bytes(b"pdf")

        cfg = Cfg({
            "desktop": str(desktop),
            "downloads": str(downloads),
            "documents": str(documents),
            "project": str(project),
        })
        policy = PcPolicy(cfg, project_root=project)
        ops = PcFileOps(policy, PcJournal(base / "data"), base / "data")
        brain = Brain(ops)

        # 1) 显式预览：只出计划，不动文件，留下 pending
        text = brain.cmd_pc_tidy_desktop("预览")
        pending = brain._pending_pc()
        check("预览返回计划", "预演" in text and "/确认电脑" in text, text[:120])
        check("预览未移动文件", (desktop / "a.txt").exists())
        check("预览留下 pending", isinstance(pending, dict) and pending.get("kind") == "organize")

        # 2) /确认电脑 消费 pending 并执行
        confirm = brain.cmd_pc_confirm()
        check("确认后执行", bool(confirm) and not (desktop / "a.txt").exists(), str(confirm))
        check("确认后 pending 清空", brain._pending_pc() is None)

        # 3) 预览 + /取消电脑：文件不动
        (desktop / "b.txt").write_text("b", encoding="utf-8")
        text = brain.cmd_pc_tidy_desktop("预览")
        check("再次预览", bool(text))
        cancel = brain.cmd_pc_cancel()
        check("取消后文件不动", (desktop / "b.txt").exists(), str(cancel))
        check("取消后 pending 清空", brain._pending_pc() is None)

        # 4) 默认无参数：自动执行，不出确认卡
        (desktop / "c.txt").write_text("c", encoding="utf-8")
        auto = brain.cmd_pc_tidy_desktop("")
        check("默认自动执行", "收拾完了" in auto and not (desktop / "c.txt").exists(), auto[:120])
        check("默认不留下 pending", brain._pending_pc() is None)

        # 5) 下载目录同样支持预览
        dl = brain.cmd_pc_tidy_downloads("预览")
        check("下载预览返回计划", "预演" in dl, dl[:120])
        check("下载预览未移动", (downloads / "d.pdf").exists())
        brain.cmd_pc_cancel()

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
