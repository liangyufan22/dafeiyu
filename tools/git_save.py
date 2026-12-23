# -*- coding: utf-8 -*-
"""给她改完代码就存一版：`git add -A` + 一条人话提交。

用法：
    python tools\\git_save.py --status            # 看现在有什么没提交
    python tools\\git_save.py -m "修了什么"        # 存一版
    python tools\\git_save.py -m "..." --no-check  # 跳过密钥扫描（慎用）

为什么有这个：阿明 2026-11-06 装了 git，要求"接入 git"。以前改完只能靠
`data/self_dev/backups/` 和桌面快照回滚，翻哪次改了什么很费劲；有 git 之后
每次改动就是一条能看懂的提交。这个脚本负责三件事：
1. 提交前**扫一遍要提交的内容有没有密钥**（`sk-` 开头的 key、SESSDATA 之类），
   扫到就中止 —— 仓库里绝不能出现 `config.json` 里的 api_key；
2. 提交信息必须是人话（至少 4 个字），不接受 `update`、`fix` 这种；
3. 提交完把"改了几个文件、加了删了多少行"打出来，省得自己再 `git show`。
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Windows 上 git 不一定在 PATH 里（阿明装在 D:\Git），按常见位置兜个底
GIT_CANDIDATES = [
    "git",
    r"D:\Git\cmd\git.exe",
    r"C:\Program Files\Git\cmd\git.exe",
]

SECRET_PATTERNS = [
    (re.compile(r"sk-[0-9a-f]{20,}", re.I), "看起来像 API key（sk-…）"),
    (re.compile(r"SESSDATA=[^;\s]{10,}", re.I), "B 站登录 cookie"),
    (re.compile(r"fish-token-\d{6,}"), "控制台/OneBot 令牌"),
    (re.compile(r"authorization:\s*bearer\s+\S{10,}", re.I), "Bearer 令牌"),
]


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    for cand in GIT_CANDIDATES:
        exe = cand if Path(cand).exists() else shutil.which(cand)
        if not exe:
            continue
        proc = subprocess.run([exe, *args], cwd=ROOT, capture_output=True,
                              text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0 and check:
            print((proc.stdout or "") + (proc.stderr or ""))
            raise SystemExit(f"git {' '.join(args)} 失败")
        return proc
    raise SystemExit("找不到 git（装在别的地方就把它加进 PATH）")


def has_repo() -> bool:
    return (ROOT / ".git").exists()


def staged_files() -> list[str]:
    out = git("diff", "--cached", "--name-only").stdout or ""
    return [line.strip() for line in out.splitlines() if line.strip()]


def scan_secrets(files: list[str]) -> list[str]:
    """扫一遍**暂存区**的内容，扫到密钥就返回人话告警。"""
    if not files:
        return []
    diff = git("diff", "--cached", "-U0").stdout or ""
    hits: list[str] = []
    for pattern, label in SECRET_PATTERNS:
        if pattern.search(diff):
            hits.append(label)
    return hits


def summarize(files: list[str]) -> str:
    buckets: dict[str, int] = {}
    for name in files:
        top = name.split("/")[0] if "/" in name else "(根目录)"
        buckets[top] = buckets.get(top, 0) + 1
    parts = [f"{name} {count} 个" for name, count in sorted(buckets.items(),
                                                          key=lambda kv: -kv[1])[:6]]
    return " · ".join(parts)


def status() -> int:
    if not has_repo():
        print("这个目录还不是 git 仓库：git init -b main")
        return 1
    out = (git("status", "--short").stdout or "").strip()
    if not out:
        print("工作区是干净的（没有未提交的改动）")
        return 0
    changed = [line[3:] for line in out.splitlines() if line.strip()]
    print(f"还没提交：{len(changed)} 个文件")
    print("  " + summarize(changed))
    branch = (git("rev-parse", "--abbrev-ref", "HEAD", check=False).stdout or "").strip()
    log = (git("log", "--oneline", "-3", check=False).stdout or "").strip()
    print(f"当前分支：{branch or '(还没有提交)'}")
    if log:
        print("最近三版：")
        for line in log.splitlines():
            print("  " + line)
    return 0


LAZY_MESSAGES = {
    "update", "updates", "fix", "fixes", "test", "done", "wip", "temp",
    "修改", "改了", "提交", "保存", "存一下", "改一下", "随便", "aaa", "111",
}


def save(message: str, *, no_check: bool = False) -> int:
    if not has_repo():
        print("这个目录还不是 git 仓库：先 git init -b main")
        return 1
    msg = message.strip()
    if len(msg) < 4 or msg.lower() in LAZY_MESSAGES:
        print("提交信息太笼统了，写句人话（改了什么、为什么），以后看日志才认得出")
        return 1
    git("add", "-A")
    files = staged_files()
    if not files:
        print("没有改动可存（工作区是干净的）")
        return 0
    if not no_check:
        hits = scan_secrets(files)
        if hits:
            print("暂存区里扫到像密钥的东西，先别提交：")
            for item in hits:
                print("  ·", item)
            print("\n确认没问题再加 --no-check；更稳妥的做法是把它加进 .gitignore")
            return 2
    proc = git("commit", "-q", "-m", message.strip(), check=False)
    if proc.returncode != 0:
        print((proc.stdout or "") + (proc.stderr or ""))
        return 1
    stat = (git("show", "--stat", "--oneline", "-1", check=False).stdout or "").strip()
    last = stat.splitlines()[-1] if stat else ""
    print(f"存好了：{message.strip()}")
    print(f"  {len(files)} 个文件 · {summarize(files)}")
    if last:
        print("  " + last.strip())
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="改完就存一版")
    parser.add_argument("-m", "--message", default="", help="提交信息（一句人话）")
    parser.add_argument("--status", action="store_true", help="只看状态，不提交")
    parser.add_argument("--no-check", action="store_true", help="跳过密钥扫描")
    args = parser.parse_args()
    if args.status or not args.message:
        return status()
    return save(args.message, no_check=args.no_check)


if __name__ == "__main__":
    sys.exit(main())