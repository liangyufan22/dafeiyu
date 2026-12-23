# -*- coding: utf-8 -*-
"""控制台页面守护：脚本能不能解析、引用的元素在不在、老功能别偷偷回来。

页面只有一个内联 <script>，一处语法错就整个控制台白屏（踩过一次：
momentsToggle 那行尾巴被复制了一遍，全部 JS 直接不解析）。所以这里拿 node --check 兜着，
没有 node 就退化成结构检查。
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HTML_PATH = ROOT / "web" / "index.html"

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


def main() -> int:
    html = HTML_PATH.read_text(encoding="utf-8")
    blocks = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)

    print("== 结构 ==")
    check("页面存在且只有一个内联脚本", len(blocks) == 1, str(len(blocks)))
    script = blocks[0] if blocks else ""

    print("== 脚本语法（node --check）==")
    node = shutil.which("node")
    if node:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "page.js"
            f.write_text(script, encoding="utf-8")
            p = subprocess.run([node, "--check", str(f)], capture_output=True, text=True,
                               encoding="utf-8", errors="replace")
        check("控制台脚本能解析", p.returncode == 0, (p.stderr or "")[:300])
    else:
        print("  SKIP  没有 node，跳过语法检查")

    print("== 别再有复制粘贴的尾巴 ==")
    broken = [ln for ln in script.splitlines()
              if ln.count("catch (err)") > 1 or ln.count("}) } };") > 1]
    check("没有一行出现两个 catch（重复尾巴）", not broken, str(broken[:2]))

    print("== 引用的元素都存在 ==")
    ids = set(re.findall(r'\bid="([A-Za-z0-9_\-]+)"', html))
    used = set(re.findall(r'\$\("([A-Za-z0-9_\-]+)"\)', script))
    missing = sorted(u for u in used if u not in ids)
    check("$(\"…\") 都能在页面里找到", not missing, str(missing))

    print("== 记忆库管理的接线 ==")
    for name in ("view-memory_bank", "memBankKinds", "memBankQuery", "memBankList",
                 "memBankAdd", "memBankNew"):
        check(f"有 {name}", name in html)
    check("子标签里有记忆库管理", '["memory_bank", "记忆库管理"]' in html)
    check("走 /api/memory/bank 读", "/api/memory/bank?" in script)
    check("走 /api/memory/bank/action 写", "/api/memory/bank/action" in script)
    check("三种动作都接了", all(f'action: "{a}"' in script for a in ("add", "update", "delete")))
    check("删除有二次确认", "confirm(" in script)

    print("== B站她的话（口径面板）==")
    for name in ("pondVoice", "biliVoiceTitle", "biliVoiceSummary", "biliVoiceTry"):
        check(f"有 {name}", name in html)
    check("接了 /api/bili-voice 的读写",
          "/api/bili-voice" in script and "loadBiliVoice" in script)

    print("== 系统总图入口（别再让人满硬盘找文件）==")
    check("概览页有思维导图按钮", 'data-open="/mindmap"' in html)
    check("有全景大图按钮", 'data-open="/mindmap-full.png"' in html)
    check("data-open 有统一的点击处理", 'closest("[data-open]")' in script)
    server_src = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
    check("服务端有 /mindmap 路由", '"/mindmap"' in server_src)
    for name in ("ARCHITECTURE.md", "CONFIGURATION.md", "SECURITY.md"):
        check(f"docs/{name} 在", (ROOT / "docs" / name).exists())

    print("== 已下线功能别回来 ==")
    for gone in ("bookshelf", "novel", "/api/books", "读书", "找书"):
        check(f"没有 {gone}", gone not in html)

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
