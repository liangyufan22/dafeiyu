"""代码练习沙箱：真跑一小段 Python，拿回真实输出。只用标准库。"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

BLOCKED = ("os.system(", "subprocess.", "shutil.rmtree", "socket.socket", "urllib.request", "requests.")


def check_code(code):
    if not code or not code.strip():
        return False, "代码是空的"
    for bad in BLOCKED:
        if bad in code:
            return False, "这句先别跑：%s" % bad
    return True, ""


def run_code(code, timeout=8, limit=4000):
    ok, why = check_code(code)
    if not ok:
        return {"ok": False, "stdout": "", "stderr": why, "timeout": False}
    d = tempfile.mkdtemp(prefix="code_lab_")
    p = Path(d) / "main.py"
    p.write_text(code, encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", str(p)],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=env, cwd=d)
    except subprocess.TimeoutExpired:
        return {"ok": False, "stdout": "", "stderr": "超时了（%ss）" % timeout, "timeout": True}
    out = (r.stdout or "")[:limit]
    err = (r.stderr or "")[:limit]
    return {"ok": r.returncode == 0, "stdout": out, "stderr": err, "timeout": False}


def format_result(res):
    if res.get("ok"):
        return "跑通了：\n" + (res.get("stdout") or "（没有任何输出）")
    parts = ["没跑通"]
    if res.get("stdout"):
        parts.append("输出：\n" + res["stdout"])
    if res.get("stderr"):
        parts.append("报错：\n" + res["stderr"])
    return "\n".join(parts)
