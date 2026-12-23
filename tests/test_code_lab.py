import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deepseek_qq.code_lab import run_code, format_result


def main():
    r = run_code("print(1 + 2)")
    assert r["ok"] is True, r
    assert r["stdout"].strip() == "3", r

    r = run_code("raise ValueError('boom')")
    assert r["ok"] is False
    assert "ValueError" in r["stderr"], r

    r = run_code("   ")
    assert r["ok"] is False

    r = run_code("import os; os.system('echo hi')")
    assert r["ok"] is False, r

    r = run_code("for i in range(3): print(i)")
    assert r["ok"] and r["stdout"].split() == ["0", "1", "2"], r

    text = format_result(run_code("print('你好')"))
    assert "你好" in text, text

    print("OK code_lab")
    return 0


if __name__ == "__main__":
    sys.exit(main())
