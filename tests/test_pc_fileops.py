# -*- coding: utf-8 -*-
"""文件管家 v0.2 第一段测试：白名单、预演、移动、撤销、拒绝路径。"""

from __future__ import annotations

import sys
import tempfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_fileops import PcFileOps  # noqa: E402
from deepseek_qq.pc_journal import PcJournal  # noqa: E402
from deepseek_qq.pc_policy import PcPolicy  # noqa: E402
from deepseek_qq.brain_pc import BrainPcMixin  # noqa: E402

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
    def __init__(self, data_dir: Path, roots: dict[str, str], allow_l1: bool = True,
                 allow_l2: bool = False):
        self.data_dir = data_dir
        self._d = {
            "bot.pc": {"enabled": True, "allow_l1": allow_l1, "allow_l2": allow_l2, "roots": roots},
        }

    def get(self, key: str, default=None):
        return self._d.get(key, default)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="pc_fileops_", dir=ROOT / "data") as td, \
            tempfile.TemporaryDirectory(prefix="pc_outside_", dir=ROOT.parent) as od:
        base = Path(td)
        outside = Path(od)
        desktop = base / "Desktop"
        downloads = base / "Downloads"
        documents = base / "Documents"
        project = base / "Project"
        for d in (desktop, downloads, documents, project):
            d.mkdir()
        (desktop / "a.jpg").write_bytes(b"jpg-data")
        (desktop / "b.txt").write_text("hello", encoding="utf-8")
        (desktop / "setup.exe").write_bytes(b"exe-data")
        (desktop / "folder").mkdir()
        (desktop / "folder" / "inner.txt").write_text("inner", encoding="utf-8")
        (desktop / "shortcut.lnk").write_bytes(b"lnk")
        (desktop / ".hidden").write_text("hidden", encoding="utf-8")
        (downloads / "report.docx").write_bytes(b"doc")
        (documents / "note.md").write_text("note", encoding="utf-8")
        (documents / "arch").mkdir()
        (documents / "arch" / "a.txt").write_text("a", encoding="utf-8")
        (documents / "arch" / "nested").mkdir()
        (documents / "arch" / "nested" / "b.log").write_text("b", encoding="utf-8")
        (project / "code.py").write_text("print(1)", encoding="utf-8")
        (outside / "escape.txt").write_text("no", encoding="utf-8")
        (desktop / ".env").write_text("SECRET=1", encoding="utf-8")

        cfg = Cfg(base, {
            "desktop": str(desktop),
            "downloads": str(downloads),
            "documents": str(documents),
            "project": str(project),
        }, allow_l1=True)
        policy = PcPolicy(cfg, project_root=project)
        journal = PcJournal(base)
        ops = PcFileOps(policy, journal, base)

        # L0：列目录、搜索、hash、白名单
        check("桌面在白名单", policy.check_path(desktop)[0])
        check("外部路径被拒", not policy.check_path(outside / "escape.txt")[0])
        check("敏感 .env 被拒", not policy.check_path(desktop / ".env")[0])
        listed = ops.list_dir("desktop")
        check("列目录 ok", listed.get("ok") is True, str(listed))
        check("列目录有 a.jpg", any(x["name"] == "a.jpg" for x in listed.get("entries", [])))
        check("列目录不列 .env", all(x["name"] != ".env" for x in listed.get("entries", [])))
        found = ops.search("report")
        check("搜索命中 report.docx", found.get("count") == 1, str(found))
        check("搜索不读内容", all("content" not in x for x in found.get("hits", [])))
        digest = ops.hash_file("desktop/b.txt")
        check("hash 有值", digest.get("ok") is True and len(digest.get("sha256", "")) == 64, str(digest))
        read_ok = ops.read_text("documents/note.md")
        check("读文本 ok", read_ok.get("ok") is True and "note" in read_ok.get("text", ""), str(read_ok))
        read_binary = ops.read_text("downloads/report.docx")
        check("不读二进制/非文本", read_binary.get("ok") is False, str(read_binary))
        read_secret = ops.read_text("desktop/.env")
        check("读文件也拒绝敏感路径", read_secret.get("ok") is False and "敏感" in read_secret.get("error", ""), str(read_secret))

        # L1：隔离自动执行，不确认，可撤销
        preview_trash = ops.preview_trash("desktop/setup.exe")
        check("隔离现在是 L1 自动", preview_trash.get("ok") is True and preview_trash.get("retention_days") == 7, str(preview_trash))
        trashed = ops.trash("desktop/setup.exe")
        check("隔离移走源文件", trashed.get("ok") is True and not (desktop / "setup.exe").exists(), str(trashed))
        check("隔离在 trash 里", bool(list((base / "pc" / "trash").rglob("setup.exe"))), str(trashed))
        trash_undo = ops.undo(trashed.get("task_id", ""))
        check("隔离可撤销", trash_undo.get("ok") is True and (desktop / "setup.exe").exists(), str(trash_undo))

        # L1：目录压 zip，可撤销
        zipped = ops.archive("documents/arch", "documents/arch.zip")
        check("压缩目录 ok", zipped.get("ok") is True and (documents / "arch.zip").exists(), str(zipped))
        with zipfile.ZipFile(documents / "arch.zip") as zf:
            names = zf.namelist()
        check("zip 里有嵌套文件", "arch/a.txt" in names and "arch/nested/b.log" in names, str(names))
        zip_undo = ops.undo(zipped.get("task_id", ""))
        check("压缩可撤销", zip_undo.get("ok") is True and not (documents / "arch.zip").exists(), str(zip_undo))
        (documents / "arch.zip").write_bytes(b"existing")
        check("压缩目标不覆盖", ops.archive("documents/arch", "documents/arch.zip").get("ok") is False, "")
        (documents / "arch.zip").unlink()

        # 预演：不移动
        plan = ops.plan_organize("desktop")
        check("整理计划 ok", plan.get("ok") is True, str(plan))
        check("计划 3 个文件", len(plan.get("actions", [])) == 3, str(plan.get("actions")))
        check("计划跳过 4 个", len(plan.get("skipped", [])) == 4, str(plan.get("skipped")))
        check("计划分到图片", plan.get("counts", {}).get("图片") == 1, str(plan.get("counts")))
        check("计划分到文档", plan.get("counts", {}).get("文档") == 1, str(plan.get("counts")))
        check("计划分到安装包", plan.get("counts", {}).get("安装包") == 1, str(plan.get("counts")))
        check("预演没动 a.jpg", (desktop / "a.jpg").exists())
        card = ops.render_plan(plan)
        check("计划卡说明确认", "/确认电脑" in card and "还没动文件" in card, card)
        check("计划卡无绝对路径/机器标签",
              "C:\\" not in card and "【" not in card and "目标：" not in card, card)

        # 执行 + 核对 + 撤销
        result = ops.execute_plan(plan)
        check("执行移动 3 个", result.get("ok") is True and result.get("moved") == 3, str(result))
        check("执行后有真实核对", result.get("verified") is True and not result.get("verify_failed"), str(result))
        check("源目录已移走", not (desktop / "a.jpg").exists() and not (desktop / "b.txt").exists())
        check("目标目录有文件", any((desktop / "大肥鱼归档").rglob("a.jpg")))
        receipt = ops.render_receipt(result)
        check("收据提示撤销", "/撤销" in receipt, receipt)
        check("收据没有箭头/落盘术语/绝对路径",
              "->" not in receipt and "清单已落盘" not in receipt and "C:\\" not in receipt, receipt)
        undo = ops.undo(result.get("task_id", ""))
        check("撤销成功", undo.get("ok") is True and "a.jpg" in undo.get("done", []), str(undo))
        check("撤销后 a.jpg 回来", (desktop / "a.jpg").exists())
        check("撤销后 b.txt 回来", (desktop / "b.txt").exists())

        # L1：mkdir / copy / move / rename
        made = ops.mkdir("desktop/新目录")
        check("新建目录", made.get("ok") is True and (desktop / "新目录").is_dir(), str(made))
        wrote = ops.write_text("desktop/新目录/说明.txt", "大肥鱼写的")
        check("新建文本", wrote.get("ok") is True and
              (desktop / "新目录" / "说明.txt").read_text(encoding="utf-8") == "大肥鱼写的", str(wrote))
        again = ops.write_text("desktop/新目录/说明.txt", "不要覆盖")
        check("新建文本不覆盖", again.get("ok") is False and
              (desktop / "新目录" / "说明.txt").read_text(encoding="utf-8") == "大肥鱼写的", str(again))
        appended = ops.append_text("desktop/新目录/说明.txt", "\n第二行")
        check("追加文本", appended.get("ok") is True and
              (desktop / "新目录" / "说明.txt").read_text(encoding="utf-8") == "大肥鱼写的\n第二行",
              str(appended))
        append_undo = ops.undo(appended.get("task_id", ""))
        check("追加可撤销", append_undo.get("ok") is True and
              (desktop / "新目录" / "说明.txt").read_text(encoding="utf-8") == "大肥鱼写的",
              str(append_undo))
        no_file_append = ops.append_text("desktop/不存在.txt", "x")
        check("追加不新建", no_file_append.get("ok") is False and not (desktop / "不存在.txt").exists(),
              str(no_file_append))
        overwritten = ops.overwrite_text("desktop/新目录/说明.txt", "覆盖后的完整内容")
        check("覆盖文本", overwritten.get("ok") is True and
              (desktop / "新目录" / "说明.txt").read_text(encoding="utf-8") == "覆盖后的完整内容",
              str(overwritten))
        overwrite_undo = ops.undo(overwritten.get("task_id", ""))
        check("覆盖可撤销", overwrite_undo.get("ok") is True and
              (desktop / "新目录" / "说明.txt").read_text(encoding="utf-8") == "大肥鱼写的",
              str(overwrite_undo))
        no_file_overwrite = ops.overwrite_text("desktop/不存在2.txt", "x")
        check("覆盖不新建", no_file_overwrite.get("ok") is False and not (desktop / "不存在2.txt").exists(),
              str(no_file_overwrite))
        outside_append = ops.append_text(str(outside / "escape.txt"), "no")
        check("白名单外不追加", outside_append.get("ok") is False, str(outside_append))
        outside_write = ops.write_text(str(outside / "escape2.txt"), "no")
        check("白名单外不写", outside_write.get("ok") is False and not (outside / "escape2.txt").exists(),
              str(outside_write))
        copied = ops.copy("desktop/b.txt", "desktop/新目录/b-copy.txt")
        check("复制文件", copied.get("ok") is True and (desktop / "新目录/b-copy.txt").exists(), str(copied))
        copied_undo = ops.undo(copied.get("task_id", ""))
        check("复制可撤销", copied_undo.get("ok") is True and not (desktop / "新目录/b-copy.txt").exists(), str(copied_undo))
        dir_copy = ops.copy("desktop/folder", "documents/folder-copy")
        check("复制目录", dir_copy.get("ok") is True and (documents / "folder-copy" / "inner.txt").exists(), str(dir_copy))
        dir_copy_undo = ops.undo(dir_copy.get("task_id", ""))
        check("目录复制可撤销", dir_copy_undo.get("ok") is True and not (documents / "folder-copy").exists(), str(dir_copy_undo))
        (documents / "move-dir").mkdir()
        (documents / "move-dir" / "m.txt").write_text("m", encoding="utf-8")
        dir_move = ops.move("documents/move-dir", "desktop/move-dir")
        check("移动目录", dir_move.get("ok") is True and (desktop / "move-dir" / "m.txt").exists(), str(dir_move))
        dir_move_undo = ops.undo(dir_move.get("task_id", ""))
        check("目录移动可撤销", dir_move_undo.get("ok") is True and (documents / "move-dir" / "m.txt").exists(), str(dir_move_undo))
        moved = ops.rename("desktop/a.jpg", "a-renamed.jpg")
        check("重命名", moved.get("ok") is True and (desktop / "a-renamed.jpg").exists(), str(moved))
        moved_back = ops.rename("desktop/a-renamed.jpg", "a.jpg")
        check("重命名回退", moved_back.get("ok") is True and (desktop / "a.jpg").exists(), str(moved_back))
        check("manifest 已落盘", len(list((base / "pc" / "manifests").glob("*.json"))) >= 4)
        check("last_task_id 可读", bool(ops.last_task_id()), str(ops.last_task_id()))
        check("审计已落盘", journal.count() >= 8, str(journal.count()))

        # 关闭 L1 后拒绝
        cfg_off = Cfg(base, {"desktop": str(desktop)}, allow_l1=False)
        policy_off = PcPolicy(cfg_off, project_root=project)
        ops_off = PcFileOps(policy_off, journal, base)
        denied = ops_off.mkdir("desktop/不该建")
        check("L1 关闭时拒绝 mkdir", denied.get("ok") is False and "L1" in denied.get("error", ""), str(denied))

        # 冲突不覆盖
        (desktop / "b.txt").write_text("keep", encoding="utf-8")
        conflict = ops.copy("desktop/a.jpg", "desktop/b.txt")
        check("复制不覆盖同名", conflict.get("ok") is False and (desktop / "b.txt").read_text(encoding="utf-8") == "keep", str(conflict))

        # 命令层：生成计划 → 确认 → 撤销
        class FakeBrain(BrainPcMixin):
            def __init__(self):
                self.store = SimpleNamespace(state={})
                self.pc_fileops = ops
                self.pc_policy = policy

            def _save_state(self):
                return None

        brain = FakeBrain()
        read_cmd = brain.cmd_pc_read("documents/note.md")
        check("命令读文件", "文件内容" in read_cmd and "note" in read_cmd, read_cmd)
        trash_cmd = brain.cmd_pc_trash("desktop/setup.exe")
        check("命令隔离自动执行", "隔离好了" in trash_cmd and not (desktop / "setup.exe").exists(), trash_cmd)
        check("自动隔离回执含 7 天", "7 天" in trash_cmd, trash_cmd)
        check("隔离回执不带绝对路径", "C:\\" not in trash_cmd and "移入隔离区" not in trash_cmd, trash_cmd)
        check("自动隔离不出确认卡", brain.store.state.get("pending_pc") is None)
        trash_restored = brain.cmd_pc_restore()
        check("命令恢复隔离", "撤销完成" in trash_restored and (desktop / "setup.exe").exists(), trash_restored)
        card = brain.cmd_pc_tidy_desktop()
        check("命令层自动整理", "桌面我收拾完了" in card and "做完了" in card, card)
        check("自动整理回执含分类", "图片一个" in card, card)
        check("自动整理不出确认卡", brain.store.state.get("pending_pc") is None)
        undone = brain.cmd_pc_undo()
        check("命令层撤销", "撤销完成" in undone and (desktop / "a.jpg").exists(), str(undone))
        cancelled = brain.cmd_pc_cancel()
        check("自动模式没有待确认计划", cancelled is None, str(cancelled))

        # 单文件命令：命令本身就是确认，但必须有 manifest 和 /撤销
        copy_cmd = brain.cmd_pc_copy("desktop/a.jpg 到 文档/cmd-copy.jpg")
        check("命令复制", "复制好了" in copy_cmd and (documents / "cmd-copy.jpg").exists(), copy_cmd)
        check("复制回执不带绝对路径", "C:\\" not in copy_cmd and "->" not in copy_cmd, copy_cmd)
        copy_cmd_undo = brain.cmd_pc_undo()
        check("命令复制可撤销", "撤销完成" in copy_cmd_undo and not (documents / "cmd-copy.jpg").exists(), copy_cmd_undo)

        move_cmd = brain.cmd_pc_move("desktop/b.txt 到 文档/cmd-move.txt")
        check("命令移动", "移动好了" in move_cmd and (documents / "cmd-move.txt").exists(), move_cmd)
        move_cmd_undo = brain.cmd_pc_undo()
        check("命令移动可撤销", "撤销完成" in move_cmd_undo and (desktop / "b.txt").exists(), move_cmd_undo)

        mkdir_cmd = brain.cmd_pc_mkdir("desktop/cmd-new")
        check("命令新建文件夹", "新建文件夹好了" in mkdir_cmd and (desktop / "cmd-new").is_dir(), mkdir_cmd)
        mkdir_cmd_undo = brain.cmd_pc_undo()
        check("命令新建可撤销", "撤销完成" in mkdir_cmd_undo and not (desktop / "cmd-new").exists(), mkdir_cmd_undo)

        rename_cmd = brain.cmd_pc_rename("desktop/a.jpg 为 a-cmd.jpg")
        check("命令重命名", "重命名好了" in rename_cmd and (desktop / "a-cmd.jpg").exists(), rename_cmd)
        rename_cmd_undo = brain.cmd_pc_undo()
        check("命令重命名可撤销", "撤销完成" in rename_cmd_undo and (desktop / "a.jpg").exists(), rename_cmd_undo)
        archive_cmd = brain.cmd_pc_archive("documents/arch 到 documents/arch-cmd.zip")
        check("命令压缩", "压缩好了" in archive_cmd and (documents / "arch-cmd.zip").exists(), archive_cmd)
        archive_undo = brain.cmd_pc_undo()
        check("命令压缩可撤销", "撤销完成" in archive_undo and not (documents / "arch-cmd.zip").exists(), archive_undo)

        # 自然语言只接高确定性说法，不把“整理心情”当电脑任务
        nl_desktop = brain.pc_intent_reply("帮我整理一下桌面")
        check("自然语言接桌面整理", "桌面我收拾完了" in nl_desktop and "做完了" in nl_desktop, nl_desktop)
        check("自然语言不接整理心情", brain.pc_intent_reply("我想整理一下心情") is None)
        nl_find = brain.pc_intent_reply("帮我找文件a.jpg")
        check("自然语言接找文件", "a.jpg" in nl_find, nl_find)
        (desktop / "quick.txt").write_text("quick", encoding="utf-8")
        brain.cmd_pc_tidy_desktop("预览")
        quick_yes = brain.pc_intent_reply("整")
        check("口头“整”能确认预览", bool(quick_yes) and not (desktop / "quick.txt").exists(), str(quick_yes))
        check("口头确认后 pending 清空", brain._pending_pc() is None)
        (desktop / "quick-no.txt").write_text("no", encoding="utf-8")
        brain.cmd_pc_tidy_desktop("预览")
        quick_no = brain.pc_intent_reply("算了")
        check("口头“算了”能取消", bool(quick_no) and (desktop / "quick-no.txt").exists(), str(quick_no))
        check("口头取消后 pending 清空", brain._pending_pc() is None)
        brain.cmd_pc_cancel()

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
