# -*- coding: utf-8 -*-
"""逐个 view 用 headless Edge dump-dom，检查页面里还有多少「读取中…」之类的死格。"""
from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # tools/ 的上一层才是项目根
EDGE = Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe")
BASE = "http://127.0.0.1:8765/"

def views() -> list[str]:
    """从 index.html 现读所有 `id="view-xxx"`。

    2026-11-06：原来这里手抄了一份视图清单，加「子系统」视图后它不认新视图，
    审计报「全部 OK」其实压根没检查 —— 手抄的清单一定会漂，改成现读。
    """
    html = (ROOT / "web" / "index.html").read_text("utf-8")
    return re.findall(r'<section[^>]*id="view-([a-z0-9_]+)"', html)


def dump(view: str) -> str:
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run([
            str(EDGE), "--headless=new", "--disable-gpu", "--no-first-run",
            "--window-size=1280,1200", "--virtual-time-budget=9000",
            f"--user-data-dir={td}", "--dump-dom", f"{BASE}#{view}",
        ], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        return r.stdout or ""


def section(html: str, view: str) -> str:
    m = re.search(rf'<section class="view[^"]*" id="view-{view}"', html)
    if not m:
        return ""
    start = m.start()
    rest = html[m.end():]
    # 2026-11-06：最后一个视图后面没有下一个 <section>，旧逻辑就把整段 <script> 也当成
    # 视图正文算进去，于是审计会在 JS 源码里数到"读取中…"占位符（假警告）。
    nxt = re.search(r"<section class=\"view|<script", rest)
    end = m.end() + nxt.start() if nxt else len(html)
    return html[start:end]


def main() -> int:
    bad_total = 0
    names = views()
    if not names:
        print("index.html 里一个 view 段都没找到，先确认文件路径")
        return 2
    print(f"共 {len(names)} 个视图：{' '.join(names)}")
    for v in names:
        html = dump(v)
        sec = section(html, v)
        if not sec:
            print(f"  [MISS] {v}：dump 里找不到 view 段（{len(html)} 字符）")
            bad_total += 1
            continue
        text = re.sub(r"<[^>]+>", " ", sec)
        pending = text.count("读取中")
        chars = len(re.sub(r"\s+", "", text))
        flag = "" if pending == 0 else f"  ← 还有 {pending} 处「读取中」"
        print(f"  [{ 'OK ' if pending == 0 else 'WAIT'}] {v:13s} {chars:5d} 字{flag}")
        if pending:
            bad_total += pending
    print("残留读取中：" + ("无" if bad_total == 0 else str(bad_total)))
    return 0 if bad_total == 0 else 1


if __name__ == "__main__":
    sys.exit(main())