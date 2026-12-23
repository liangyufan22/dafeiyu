"""控制台不能"静悄悄地消失"（2026-11-06 21:46 出过一次）。

那天 21:45:57 之后 run.py 进程无痕消失：Windows 事件日志没有记录、内存充足、
自重启和 /quit 两条日志都没有 —— 因为 `tools/restart_bot_only.py` 把 stderr
丢进了 DEVNULL，主线程若抛未捕获异常，traceback 一个字都不留。

所以这个测试守三件事：
1. `run.py` 的 `serve_forever` 外面有看护循环：异常只记录 + 3 秒后重开，不再直接退出；
2. `run.py` 开了 faulthandler，硬崩会写 `data/crash.log`；
3. `tools/restart_bot_only.py` 不再吞 stderr，改写到 `data/bot.err.log`。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8", errors="replace")


class TestRunLoop:
    def test_serve_forever_in_while_loop(self):
        text = read("run.py")
        # 看护循环必须在 serve_forever 外面
        idx_loop = text.find("while True:")
        idx_serve = text.find("serve_forever(poll_interval=0.5)")
        assert idx_loop > 0, "run.py 里应该有 while True 看护循环"
        assert idx_serve > idx_loop, "serve_forever 必须包在看护循环里"

    def test_exception_is_logged_not_fatal(self):
        text = read("run.py")
        chunk = text[text.find("while True:") :]
        assert "log.exception" in chunk, "控制台挂掉必须 log.exception 留下原因"
        assert "秒后重开" in chunk.replace(" ", ""), "退出也要留话"
        # Ctrl+C 之后必须跳出循环收尾，而不是直接被 finally 带走
        assert re.search(r"except KeyboardInterrupt:\s*\n(?:.*\n){0,3}\s*break", text), "Ctrl+C 应 break 出看护循环"

    def test_rebinds_server_after_crash(self):
        text = read("run.py")
        assert "server.server_close()" in text, "重开前要关掉旧 socket"
        assert re.search(r"server = BotServer\(\(host, port\), app\)", text), "崩溃后必须重新 bind"

    def test_faulthandler_writes_crash_log(self):
        text = read("run.py")
        assert "faulthandler" in text
        assert "crash.log" in text
        assert "__main__" in text
        # faulthandler 要在 main() 之前启用，否则崩在启动阶段就没有现场
        idx_main = text.find("raise SystemExit(main())")
        idx_fault = text.find("faulthandler.enable")
        assert 0 < idx_fault < idx_main

    def test_ctrl_c_still_cleans_up(self):
        text = read("run.py")
        chunk = text[text.find("while True:") :]
        assert "KeyboardInterrupt" in chunk and "break" in chunk
        for call in ("scheduler.stop()", "app.shutdown()", "store.save_state()"):
            assert call in chunk, f"Ctrl+C 收尾里少了 {call}"


class TestRestartTool:
    def test_stderr_not_discarded(self):
        text = read("tools/restart_bot_only.py")
        assert "stderr=err_handle" in text
        assert "stderr=subprocess.DEVNULL" not in text, "stderr 不许再丢进 devnull"
        assert "bot.err.log" in text

    def test_launcher_paths_exist(self):
        assert (ROOT / "data").is_dir()
        assert (ROOT / "run.py").is_file()


class TestConsoleStillServes:
    def test_console_freshness_guard_present(self):
        # 控制台"每次更新都要更新"的老闸还在
        assert (ROOT / "tests" / "test_console_fresh.py").is_file()


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(ROOT))
    fails = 0
    total = 0
    for name in dir(TestRunLoop) + dir(TestRestartTool) + dir(TestConsoleStillServes):
        pass
    for cls in (TestRunLoop, TestRestartTool, TestConsoleStillServes):
        obj = cls()
        for attr in dir(obj):
            if not attr.startswith("test_"):
                continue
            total += 1
            try:
                getattr(obj, attr)()
                print(f"  ok  {cls.__name__}.{attr}")
            except AssertionError as exc:
                fails += 1
                print(f"  FAIL {cls.__name__}.{attr}: {exc}")
            except Exception as exc:  # noqa: BLE001
                fails += 1
                print(f"  ERR  {cls.__name__}.{attr}: {exc!r}")
    print(f"\nPASS {total - fails} / FAIL {fails}")
    raise SystemExit(1 if fails else 0)