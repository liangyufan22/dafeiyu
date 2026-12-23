# -*- coding: utf-8 -*-
"""隔离区到期清理测试（2026-11-19）。

不永久删除：预览只列，确认后才调用系统回收站；不自动跑。
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_fileops import PcFileOps  # noqa: E402
from deepseek_qq.pc_journal import PcJournal  # noqa: E402
from deepseek_qq.pc_policy import PcPolicy  # noqa: E402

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
    def __init__(self, allow_l2=True):
        self.allow_l2 = allow_l2

    def get(self, path: str, default=None):
        if path == "bot.pc":
            return {"enabled": True, "allow_l1": True, "allow_l2": self.allow_l2,
                    "allow_l3": False, "allow_l4": False}
        return default


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="pc-trash-", dir=ROOT.parent) as td:
        base = Path(td)
        home = base / "home"
        downloads = home / "Downloads"
        data = base / "data"
        downloads.mkdir(parents=True)
        (downloads / "old.txt").write_text("old", encoding="utf-8")
        policy = PcPolicy(FakeCfg(), project_root=base / "project", data_dir=data)
        policy._defaults = {"downloads": downloads, "desktop": home / "Desktop"}
        ops = PcFileOps(policy, PcJournal(data), data)

        check("清理能力登记", "file.trash_clean" in __import__(
            "deepseek_qq.pc_registry", fromlist=["CAPS"]).CAPS)
        check("还没隔离时没有到期项", ops.expired_trash(days=7).get("count") == 0,
              str(ops.expired_trash(days=7)))
        moved = ops.trash(downloads / "old.txt")
        check("隔离成功", moved.get("ok") is True, str(moved))
        check("隔离后清单存在", ops._manifest_path(moved["task_id"]).exists())
        # 把清单创建时间改到 8 天前，模拟“满 7 天”
        mpath = ops._manifest_path(moved["task_id"])
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        manifest["created_at"] = (__import__("datetime").datetime.now()
                                  - __import__("datetime").timedelta(days=8)).isoformat(timespec="seconds")
        mpath.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
        check("按 7 天预览能看到", ops.expired_trash(days=7).get("count") == 1,
              str(ops.expired_trash(days=7)))
        preview = ops.render_expired_trash(ops.expired_trash(days=7))
        check("预览不删除文件", Path(moved["dst"]).exists())
        check("预览提示确认", "确认" in preview, preview)

        no_confirm = ops.clean_expired_trash(confirmed=False, days=7)
        check("没确认不清理", no_confirm.get("need_confirm") is True, str(no_confirm))
        check("没确认文件还在", Path(moved["dst"]).exists())

        with patch("send2trash.send2trash") as fake:
            result = ops.clean_expired_trash(confirmed=True, days=7)
        check("确认后执行", result.get("ok") is True, str(result))
        check("调用系统回收站", fake.called)
        check("清理计数", result.get("cleaned") == 1, str(result))
        check("清单标记 cleaned", json.loads(
            ops._manifest_path(moved["task_id"]).read_text(encoding="utf-8")
        ).get("status") == "cleaned")

        # L2 关闭时拒绝清理
        off_policy = PcPolicy(FakeCfg(allow_l2=False), project_root=base)
        off_policy._defaults = {"downloads": downloads, "desktop": home / "Desktop"}
        off = PcFileOps(off_policy, PcJournal(data), data)
        check("L2 关闭拒绝清理", off.clean_expired_trash(confirmed=True, days=0).get("ok") is False)

        # 命令层预览/确认解析
        class FakeBrain:
            pc_fileops = ops
            pc_policy = policy

            def _pc_ops(self):
                return ops, ""

            def _pc_set_undo(self, task_id):
                pass

        from deepseek_qq.brain_pc import BrainPcMixin
        brain = BrainPcMixin.__new__(BrainPcMixin)
        brain.pc_fileops = ops
        brain.pc_policy = policy
        brain.store = type("Store", (), {"state": {}})()
        brain._save_state = lambda: None
        text = brain.cmd_pc_trash("清理 预览")
        check("命令层预览", "到期" in text or "没有到期" in text, text[:100])
        text2 = brain.cmd_pc_trash("清理 确认")
        check("命令层确认", "清完" in text2 or "没成" in text2, text2[:100])
        placeholder = brain.cmd_pc_trash("下载/<一个临时文件>")
        check("占位符给真实文件名提示", "占位符" in placeholder and "真实文件名" in placeholder,
              placeholder[:120])
        missing = brain.cmd_pc_trash("下载/这个文件不存在.txt")
        check("不存在文件不误报目录", "找不到这个文件" in missing and "目录不接" not in missing,
              missing[:120])

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
