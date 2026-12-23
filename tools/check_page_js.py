# -*- coding: utf-8 -*-
"""抽出 web/index.html 里的内联脚本，用 node --check 验语法。"""
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

blocks = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
print("内联脚本块：", len(blocks), "长度", [len(b) for b in blocks])

node = shutil.which("node")
print("node:", node)
if not node:
    print("没有 node，跳过语法检查")
    sys.exit(0)

bad = 0
with tempfile.TemporaryDirectory() as tmp:
    for i, body in enumerate(blocks):
        f = Path(tmp) / f"block{i}.js"
        f.write_text(body, encoding="utf-8")
        p = subprocess.run([node, "--check", str(f)], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
        status = "OK" if p.returncode == 0 else "FAIL"
        if p.returncode != 0:
            bad += 1
            print(f"块 {i} {status}\n{(p.stderr or '')[:600]}")
        else:
            print(f"块 {i} {status}")

try:
    with urllib.request.urlopen("http://127.0.0.1:8765/", timeout=10) as r:
        page = r.read().decode("utf-8", "replace")
    print("页面可访问，含记忆库管理：", "记忆库管理" in page, "｜含加一条：", "memBankAdd" in page)
except Exception as exc:  # noqa: BLE001
    print("页面取不到：", exc)
    bad += 1

sys.exit(0 if bad == 0 else 1)
