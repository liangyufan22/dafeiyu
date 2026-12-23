import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from deepseek_qq.minimal_impl import run_minimal, format_result


def main():
    r = run_minimal("print('hi')", "ok_case")
    assert r["ok"] is True, r
    assert "hi" in r["stdout"], r
    assert r["returncode"] == 0

    r = run_minimal("raise ValueError('boom')", "err_case")
    assert r["ok"] is False, r
    assert r["returncode"] != 0
    assert "ValueError" in r["stderr"], r
    assert "ValueError" in format_result(r)

    r = run_minimal("", "empty")
    assert r["ok"] is False and r.get("error")

    r = run_minimal("import time; time.sleep(5)", "slow", timeout=1)
    assert r["ok"] is False and r["returncode"] == -1, r

    print("PASS test_minimal_impl")


if __name__ == "__main__":
    main()
