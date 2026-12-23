# -*- coding: utf-8 -*-
"""把 web/index.html 里的内联 <script> 抽出来喂给 node --check，顺便检查 view 段是否齐全。

node 不在 PATH 上时用环境变量 NODE_EXE 指定（本机 bundled node:
AppData/Local/Programs/DeepSeek Harness/resources/runtime/primary-runtime/dependencies/node/bin/node.exe）
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # tools/ 的上一层才是项目根
HTML = ROOT / "web" / "index.html"
NODE = os.environ.get("NODE_EXE") or "node"


def main() -> int:
    html = HTML.read_text(encoding="utf-8")
    blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S)
    print(f"内联 script 块：{len(blocks)}")
    bad = 0
    for i, blk in enumerate(blocks, 1):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(blk)
            p = f.name
        r = subprocess.run([NODE, "--check", p], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        if r.returncode == 0:
            print(f"  [ OK ] script#{i} {len(blk)} 字符")
        else:
            bad += 1
            print(f"  [FAIL] script#{i}")
            print((r.stderr or "")[:1500])
        Path(p).unlink(missing_ok=True)

    views = sorted(set(re.findall(r'id="view-([a-z_]+)"', html)))
    need = {"overview", "chat", "conversations", "people", "important", "friends", "attitudes",
            "group_social", "qzone", "comfort", "memory", "memory_bank", "knowledge",
            "curriculum", "timeline", "systems", "scheduler", "brain", "usage",
            "settings", "persona", "actions"}
    missing = sorted(need - set(views))
    print(f"view 段：{len(views)} 个" + (f"，缺 {missing}" if missing else "，全部齐"))
    if "大二上学期" in html:
        print("  [WARN] 还留着「大二上学期」")
        bad += 1
    print("失败：" + ("无" if bad == 0 else str(bad)))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())