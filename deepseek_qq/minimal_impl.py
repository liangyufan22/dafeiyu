import subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN_DIR = ROOT / "data" / "minimal"


def run_minimal(code, name="", timeout=20):
    if not code or not code.strip():
        return {"ok": False, "error": "code 为空"}
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    safe = "".join(c for c in name if c.isalnum() or c in "_-.") or time.strftime("run_%Y%m%d_%H%M%S")
    p = RUN_DIR / (safe + ".py")
    p.write_text(code, encoding="utf-8")
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, "-X", "utf8", str(p)], cwd=str(ROOT),
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=max(1, min(int(timeout or 20), 120)))
        rc, out, err = r.returncode, r.stdout or "", r.stderr or ""
    except subprocess.TimeoutExpired:
        rc, out, err = -1, "", "超时"
    except Exception as e:
        rc, out, err = -2, "", str(e)
    return {"ok": rc == 0, "name": safe, "path": str(p), "returncode": rc,
            "stdout": out, "stderr": err, "elapsed": round(time.time() - t0, 3)}


def format_result(r):
    if not isinstance(r, dict):
        return "bad: %r" % (r,)
    if r.get("error"):
        return "没跑成：%s" % r["error"]
    s = "%s %s %ss" % (r.get("name"), "OK" if r.get("ok") else "rc=%s" % r.get("returncode"), r.get("elapsed"))
    if (r.get("stdout") or "").strip():
        s += "\nOUT:\n" + r["stdout"][:800]
    if (r.get("stderr") or "").strip():
        s += "\nERR:\n" + r["stderr"][:800]
    return s
