# -*- coding: utf-8 -*-
"""P0 命门保护 + 敏感目录 + symlink 源拒绝的守护测试（WB-2026-1119-02）。

这个测试只做只读/临时目录操作，不碰真实 data/state.json、config.json、源码或聊天库。
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_fileops import PcFileOps  # noqa: E402
from deepseek_qq.pc_journal import PcJournal  # noqa: E402
from deepseek_qq.pc_policy import PcPolicy  # noqa: E402
from deepseek_qq.pc_registry import get as cap_get  # noqa: E402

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
    def __init__(self, data_dir: Path, roots: dict[str, str | bool]):
        self.data_dir = data_dir
        self._d = {
            "bot.pc": {
                "enabled": True,
                "allow_l1": True,
                "allow_l2": False,
                "roots": roots,
            },
        }

    def get(self, key: str, default=None):
        return self._d.get(key, default)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="wb_selfprotect_", dir=ROOT.parent) as td:
        base = Path(td)
        desktop = base / "Desktop"
        downloads = base / "Downloads"
        documents = base / "Documents"
        for d in (desktop, downloads, documents):
            d.mkdir(parents=True)
        (desktop / "real.txt").write_text("real", encoding="utf-8")

        cfg = Cfg(base, {
            "desktop": str(desktop),
            "downloads": str(downloads),
            "documents": str(documents),
            "project": str(ROOT),
        })
        policy = PcPolicy(cfg, project_root=ROOT)
        journal = PcJournal(base / "data")
        ops = PcFileOps(policy, journal, base / "data")

        # 1. SELF_PROTECT：优先级高于 roots，连 allow_* 也不认
        hot = [
            ROOT,
            ROOT / "deepseek_qq" / "pc_policy.py",
            ROOT / ".git" / "config",
            ROOT / "data" / "state.json",
            (ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json"),
            (ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json"),
            ROOT / "tests" / "test_pc_fileops.py",
        ]
        for path in hot:
            ok, why = policy.check_path(path, roots={"documents": ROOT.parent, "project": ROOT})
            check(f"命门拒绝：{path.relative_to(ROOT)}", not ok and "受保护路径" in why, why)

        # 1b. 硬链接：resolve/is_symlink 看不出，必须按同一 inode 拒绝
        hard = desktop / "innocent.json"
        local_cfg = next((p for p in (ROOT / "config.json", ROOT / "persona.json") if p.exists()), None)
        if local_cfg is None:
            check("硬链接命门（没有本地配置文件，跳过）", True)
        else:
            try:
                os.link(local_cfg, hard)
            except OSError:
                check("硬链接命门（本机建不了，跳过）", True)
            else:
                ok, why = policy.check_path(hard, roots={"desktop": desktop})
                check("硬链接 check_path 被拒", not ok and "硬链接" in why, why)
                read = ops.read_text(hard)
                check("硬链接 read_text 被拒", read.get("ok") is False, str(read))
                hard.unlink()

        # 2. 回滚命门：Documents 下的大肥鱼备份，即使 documents 根放行也必须拒绝
        backup = Path.home() / "Documents" / "大肥鱼备份"
        ok, why = policy.check_path(backup, roots={"documents": str(Path.home() / "Documents")})
        check("命门拒绝：Documents/大肥鱼备份", not ok and "受保护路径" in why, why)

        # 3. copy / archive 在真实项目路径上也被命门挡住
        blocked_copy = ops.copy("desktop/real.txt", str(ROOT / "data" / "wb_evil.txt"))
        check("copy 目标进 data 被拒", blocked_copy.get("ok") is False and "受保护路径" in blocked_copy.get("error", ""), str(blocked_copy))
        blocked_archive = ops.archive(str(ROOT / "deepseek_qq"), "desktop/out.zip")
        check("archive 源码目录被拒", blocked_archive.get("ok") is False and "受保护路径" in blocked_archive.get("error", ""), str(blocked_archive))

        # 3. 敏感目录从整段相等改为包含匹配：QQ / 微信聊天库
        sensitive_roots = {"documents": Path("C:/Users/Test/Documents")}
        sensitive_paths = [
            Path("C:/Users/Test/Documents/Tencent Files/12345/nt_msg.db"),
            Path("C:/Users/Test/Documents/xwechat_files/msg.db"),
            Path("C:/Users/Test/Documents/WeChat Files/msg.db"),
        ]
        for path in sensitive_paths:
            ok, why = policy.check_path(path, roots=sensitive_roots)
            check(f"聊天库拒绝：{path.name}", not ok and ("敏感" in why), why)

        # 4. desktop 根缺失时，相对路径回退到 home，而不是项目根
        cfg_no_desktop = Cfg(base, {"desktop": False, "documents": str(documents)})
        policy_no_desktop = PcPolicy(cfg_no_desktop, project_root=ROOT)
        ops_no_desktop = PcFileOps(policy_no_desktop, journal, base / "data")
        fallback = ops_no_desktop.resolve("wb_fallback.txt")
        check("相对路径回退 home", fallback == Path.home() / "wb_fallback.txt", str(fallback))

        # 5. copy 拒绝 symlink 源（环境不支持创建 symlink 时只记录跳过）
        link = desktop / "link.txt"
        symlink_ok = False
        try:
            os.symlink(str(desktop / "real.txt"), str(link))
            symlink_ok = True
        except OSError as exc:
            print(f"  [skip] 环境不支持 symlink，无法实跑：{exc}")
        if symlink_ok:
            blocked_link = ops.copy("desktop/link.txt", "desktop/copied.txt")
            check("copy 拒绝 symlink 源",
                  blocked_link.get("ok") is False and "链接" in blocked_link.get("error", ""),
                  str(blocked_link))
        else:
            with patch.object(Path, "is_symlink", lambda self: str(self) == str(desktop / "real.txt")):
                blocked_link = ops.copy("desktop/real.txt", "desktop/copied-fake.txt")
            check("copy 拒绝 symlink 源（模拟路径）",
                  blocked_link.get("ok") is False and "链接" in blocked_link.get("error", ""),
                  str(blocked_link))

        # 6. file.trash 已放权到 L1 自动，仍可撤销
        check("file.trash 能力层级为 L1", cap_get("file.trash")["level"] == "L1", str(cap_get("file.trash")))
        check("file.trash 在 allow_l1 下可用", policy.can("file.trash")[0], str(policy.can("file.trash")))
        victim = desktop / "victim.txt"
        victim.write_text("victim", encoding="utf-8")
        trashed = ops.trash("desktop/victim.txt")
        check("trash 自动移入隔离区", trashed.get("ok") is True and not victim.exists(), str(trashed))
        restored = ops.undo(trashed.get("task_id", ""))
        check("trash 可恢复", restored.get("ok") is True and victim.exists(), str(restored))

    print(f"\nPASS {PASS} / FAIL {FAIL}")


if __name__ == "__main__":
    main()
    sys.exit(1 if FAIL else 0)
