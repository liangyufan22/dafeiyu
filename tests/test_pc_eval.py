# -*- coding: utf-8 -*-
"""P11 端到端门禁评测回归。"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.eval_suite import run_suite, render_suite  # noqa: E402


def main():
    result = run_suite()
    print(render_suite(result))
    ok = bool(result.get("ok")) and int(result.get("total") or 0) >= 10
    print(f"PASS {int(result.get('passed') or 0)} / FAIL {int(result.get('total') or 0) - int(result.get('passed') or 0)}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
