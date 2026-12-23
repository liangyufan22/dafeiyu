# -*- coding: utf-8 -*-
"""守卫「接入 git」这件事（2026-11-06 阿明装好 git 后接进来的）。

测的是**规矩**，不是 git 命令本身：
1. 仓库根在 qq-deepseek/，分支 main，有提交；
2. `config.json`（api_key）、`data/`（她的记忆与聊天）、`*.db`、`*.log`、`*.bak*`
   必须被 .gitignore 挡住，**绝不能被跟踪**——仓库里出现密钥就没法往外推了；
3. `config.example.json` 必须被跟踪（别人拿仓库得知道要填什么）；
4. 根目录的 `_*.py` 一次性补丁不上库（用完归档到 data/self_dev/backups/）；
5. `tools/git_save.py` 的密钥扫描真能认出 sk- key / SESSDATA / 令牌，
   提交信息太短要拒绝；
6. `.gitattributes` 存在且把 .bat/.vbs 钉成 CRLF（Windows 上双击才跑得动）。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

GIT_CANDIDATES = ["git", r"D:\Git\cmd\git.exe", r"C:\Program Files\Git\cmd\git.exe"]


def _git(*args: str) -> str:
    for cand in GIT_CANDIDATES:
        exe = cand if Path(cand).exists() else shutil.which(cand)
        if not exe:
            continue
        proc = subprocess.run([exe, *args], cwd=ROOT, capture_output=True,
                              text=True, encoding="utf-8", errors="replace")
        return proc.stdout or ""
    return ""


def _have_git() -> bool:
    return bool(_git("--version").strip())


def _tracked() -> set[str]:
    return {line.strip() for line in _git("ls-files").splitlines() if line.strip()}


class TestRepo(unittest.TestCase):
    def test_repo_exists_and_has_commit(self):
        self.assertTrue((ROOT / ".git").exists(), "qq-deepseek 应该是 git 仓库根")
        if not _have_git():
            self.skipTest("这台机器上找不到 git")
        branch = _git("rev-parse", "--abbrev-ref", "HEAD").strip()
        self.assertEqual(branch, "main")
        self.assertTrue(_git("log", "--oneline", "-1").strip(), "至少要有一个提交")

    def test_no_secrets_tracked(self):
        self.assertFalse([f for f in _tracked() if f == "config.json"], "config.json 里有 api_key，绝不能进仓库")
        self.assertNotIn(".env", _tracked())

    def test_data_not_tracked(self):
        bad = [f for f in _tracked()
               if (f.startswith("data/") and f != "data/tmp/.gitkeep")
               or f.startswith(".data/")
               or f.endswith((".db", ".db-shm", ".db-wal", ".log"))]
        self.assertEqual(bad, [], f"这些是她的数据/日志，不该进仓库：{bad[:5]}")
        bak = [f for f in _tracked() if ".bak" in f]
        self.assertEqual(bak, [], f"手工备份不该进仓库：{bak[:5]}")

    def test_example_config_tracked(self):
        self.assertIn("config.example.json", _tracked())

    def test_temp_patches_not_tracked(self):
        stray = [f for f in _tracked()
                 if re.match(r"_[^/]+\.(py|md|txt|js)$", f)]
        self.assertEqual(stray, [], f"根目录一次性脚本不该进仓库：{stray[:5]}")

    def test_gitignore_covers_essentials(self):
        text = (ROOT / ".gitignore").read_text(encoding="utf-8")
        for needle in ["data/", "config.json", "*.pyc", "__pycache__/",
                       "*.db", "*.log", "*.bak", "tools/ffmpeg/", "_*.py"]:
            self.assertIn(needle, text, f".gitignore 少了 {needle}")

    def test_gitattributes(self):
        path = ROOT / ".gitattributes"
        self.assertTrue(path.exists(), "要有 .gitattributes，否则 Windows 上换行会乱")
        text = path.read_text(encoding="utf-8")
        self.assertIn("text=auto", text)
        self.assertIn("*.bat text eol=crlf", text)


class TestGitSaveTool(unittest.TestCase):
    def setUp(self):
        import importlib
        self.tool = importlib.import_module("tools.git_save")

    def test_secret_patterns_hit(self):
        # 样本故意用"拼"出来的假值：写成连在一起的字符串的话，
        # 本文件自己提交时就会被 git_save 的密钥扫描拦下来（自食其果）
        samples = {
            "sk-" + "0123456789abcdef" * 3: "API key",
            "Cookie: SESSDATA=" + "abcdef123456" * 2 + "; bili_jct=1": "cookie",
            "Authorization: Bear" + "er fish-token-" + "100010001": "token",
        }
        for text, why in samples.items():
            self.assertTrue(any(p.search(text) for p, _ in self.tool.SECRET_PATTERNS),
                            f"扫不出{why}：{text[:30]}")

    def test_secret_patterns_quiet_on_normal_code(self):
        normal = 'text = "今天吃了三碗白米饭"\nkey = cfg.get("deepseek.api_key")'
        self.assertFalse(any(p.search(normal) for p, _ in self.tool.SECRET_PATTERNS))

    def test_messages_guard(self):
        # 短的和"敷衍"的都拒绝，而且**在 git add 之前**就拒（不能顺手把工作区暂存了）
        for bad in ["", "  ", "update", "改", "FIX", "提交"]:
            self.assertEqual(self.tool.save(bad), 1, f"不该接受：{bad!r}")

    def test_compiles(self):
        import py_compile
        py_compile.compile(str(ROOT / "tools" / "git_save.py"), doraise=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)