# -*- coding: utf-8 -*-
"""只重启大肥鱼本体（run.py），不碰 NapCat/QQ —— 改代码后不用重新扫码。

用法：
    python tools\\restart_bot_only.py            # 重启她
    python tools\\restart_bot_only.py --status   # 只看状态

为什么需要它：`launcher.py --stop` 会连 NapCat 一起杀，而这版登录方式只能扫码，
于是每次改代码都掉线、每次都要你重扫。这个脚本只动 run.py 那个进程。
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
from deepseek_qq.config import panel_headers  # noqa: E402

LOG = APP / "data" / "launcher.log"
PYW = Path(sys.executable).with_name("pythonw.exe")
if not PYW.exists():
    PYW = Path(sys.executable)


def log(text: str) -> None:
    stamp = datetime.now().strftime("%H:%M:%S")
    try:
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} [只重启] {text}\n")
    except OSError:
        pass
    print(text)


def alive(timeout: float = 3.0) -> dict:
    try:
        req = urllib.request.Request("http://127.0.0.1:8765/api/ping", headers=panel_headers())
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def bot_pids() -> list[int]:
    """找她的进程：优先读 data/bot.pid，再用 8765 端口的占用者兜底。

    不再用 wmic 解析命令行（那玩意儿的 CSV 列顺序不稳，我踩过：
    它误报"没有进程"，于是脚本以为她没在跑，又拉起一个）。
    """
    pids: list[int] = []
    pid_file = APP / "data" / "bot.pid"
    try:
        pid = int(pid_file.read_text(encoding="utf-8").strip() or 0)
        if pid > 0:
            pids.append(pid)
    except (OSError, ValueError):
        pass

    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue)"
             " | Select-Object -First 1 -ExpandProperty OwningProcess"],
            capture_output=True, text=True, timeout=20,
        ).stdout.strip()
        if out.isdigit() and int(out) not in pids:
            pids.append(int(out))
    except Exception:  # noqa: BLE001
        pass
    return [p for p in pids if p > 0]


def main() -> int:
    if "--status" in sys.argv:
        info = alive()
        pids = bot_pids()
        print("面板：", "通" if info.get("ok") else "不通", "｜run.py 进程：", pids or "无")
        return 0

    pids = bot_pids()
    if pids:
        log(f"先停掉她（PID {pids}）—— NapCat 不动")
        for pid in pids:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=20)
        time.sleep(3)

    log("重新拉起 run.py")
    # stderr 以前丢进 devnull：主线程一抛没捕获的异常，进程静悄悄地消失，
    # 一点线索都不留（2026-11-06 21:46 控制台就是这么"打不开"的）。
    # 现在留一份 data/bot.err.log，正常跑的时候它是空的。
    err_log = APP / "data" / "bot.err.log"
    try:
        err_log.parent.mkdir(parents=True, exist_ok=True)
        err_handle = err_log.open("a", encoding="utf-8", errors="replace")
        err_handle.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} 起 =====\n")
        err_handle.flush()
    except Exception:  # noqa: BLE001
        err_handle = subprocess.DEVNULL

    subprocess.Popen(
        [str(PYW), "run.py"],
        cwd=str(APP),
        stdout=subprocess.DEVNULL, stderr=err_handle,
        stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        | getattr(subprocess, "DETACHED_PROCESS", 0),
    )

    for _ in range(20):        # 最多等 40 秒
        if alive(2.0):
            log("她回来了（QQ 登录没动，不用重扫码）")
            return 0
        time.sleep(2)
    log("等了 40 秒还没起来，看看 data/bot.log 尾部")
    return 1


if __name__ == "__main__":
    sys.exit(main())
