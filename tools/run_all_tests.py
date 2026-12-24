#!/usr/bin/env python3
"""跑全套回归测试：自动发现 tests/test_*.py，逐个在独立进程运行。

用法：
    python tools/run_all_tests.py                # 全部
    python tools/run_all_tests.py self_agency    # 只跑文件名包含关键字的
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# Windows 控制台默认代码页可能不是 UTF-8（GitHub Actions 上是 cp1252），
# 不重设的话打印中文测试统计会直接 UnicodeEncodeError。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")
TRACE_TMP = Path(tempfile.mkdtemp(prefix="dafeiyu-test-traces-"))
ENV = dict(os.environ, FISH_TRACE_DIR=str(TRACE_TMP), PYTHONUTF8="1")
TIMEOUT = int(os.environ.get("TEST_TIMEOUT", "180"))

filters = [a.lower() for a in sys.argv[1:]]
tests = sorted((ROOT / "tests").glob("test_*.py"))
if filters:
    tests = [t for t in tests if any(f in t.name.lower() for f in filters)]
if not tests:
    print("没有找到匹配的测试文件")
    sys.exit(2)

print(f"测试数 = {len(tests)}")
failed: list[tuple[str, str]] = []
t_all = time.time()
for path in tests:
    rel = path.relative_to(ROOT).as_posix()
    started = time.time()
    try:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(path)],
            cwd=str(ROOT), env=ENV, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        failed.append((rel, f"TIMEOUT {TIMEOUT}s"))
        print(f"FAIL {rel:44s} TIMEOUT {TIMEOUT}s")
        continue
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if not lines and (proc.stderr or "").strip():
        lines = [ln for ln in (proc.stderr or "").strip().splitlines() if ln.strip()]
    last = lines[-1] if lines else ""
    ok = proc.returncode == 0
    print(f"{'OK  ' if ok else 'FAIL'} {rel:44s} {last[:90]} ({time.time()-started:.1f}s)")
    if not ok:
        failed.append((rel, last))
        detail = [ln for ln in lines if any(k in ln for k in ("FAIL", "Traceback", "Error", "Assertion"))]
        for ln in (detail or lines)[-12:]:
            if ln != last:
                print(f"       | {ln[:200]}")

print(f"\n总用时 {time.time()-t_all:.1f}s；失败：", "无" if not failed else "")
for rel, msg in failed:
    print(f"  - {rel}: {msg}")
sys.exit(0 if not failed else 1)