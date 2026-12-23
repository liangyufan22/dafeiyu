"""临时文件清理（`deepseek_qq/tmp_clean.py`）的守护测试。

要钉住的就一件事：**只删够老的、只动 data/tmp、别人要用的东西不许碰**。
清太狠会把她正在处理的语音/图片删掉；不清又会把盘吃满。
"""

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import tmp_clean  # noqa: E402

PASS = FAIL = 0
FAILS = []


def check(name, ok, detail=""):
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ok] {name}")
    else:
        FAIL += 1
        FAILS.append(name)
        print(f"  [FAIL] {name} {detail}")


def touch(path: Path, *, age_days: float = 0.0, size: int = 10) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if age_days:
        old = time.time() - age_days * 86400
        import os

        os.utime(path, (old, old))
    return path


print("== 基本形状 ==")
check("DEFAULTS 有开关", tmp_clean.DEFAULTS["enabled"] is True)
check("默认只清两天前的", tmp_clean.DEFAULTS["days"] == 2)
check("有单次上限", tmp_clean.DEFAULTS["max_files"] == 400)
check("语音测试目录在保护名单里", "voice_test" in tmp_clean.DEFAULTS["keep_dirs"])

print("== stats ==")
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    check("目录不存在时不炸", tmp_clean.stats(root / "nope")["exists"] is False)
    touch(root / "a.png", size=100)
    touch(root / "sub" / "b.wav", size=50)
    st = tmp_clean.stats(root)
    check("数到了文件", st["files"] == 2, str(st))
    check("字节数对", st["bytes"] == 150, str(st))
    check("兆数对", abs(st["mb"] - 0.0) < 0.01, str(st))

print("== 只删够老的 ==")
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    old = touch(root / "old.png", age_days=5)
    fresh = touch(root / "fresh.png", age_days=0.1)
    res = tmp_clean.clean(root, cfg={"enabled": True, "days": 2})
    check("老文件被删了", not old.exists())
    check("新文件留着", fresh.exists())
    check("报出来删了几个", res["removed"] == 1, str(res))
    check("报出来腾了多少", res["freed"] == 10, str(res))
    check("剩下的文件数对", res["files"] == 1, str(res))

print("== 扫子目录 ==")
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    deep = touch(root / "draw_test" / "a.png", age_days=4)
    deeper = touch(root / "x" / "y" / "b.png", age_days=4)
    res = tmp_clean.clean(root, cfg={"days": 2})
    check("子目录里的也删", not deep.exists() and not deeper.exists(), str(res))
    check("两个都算进 removed", res["removed"] == 2, str(res))
    check("空目录顺手收掉", not (root / "draw_test").exists())

print("== 保护名单 ==")
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    kept = touch(root / "voice_test" / "a.m4a", age_days=9)
    res = tmp_clean.clean(root, cfg={"days": 1, "keep_dirs": ["voice_test"]})
    check("voice_test 里的不删", kept.exists(), str(res))
    check("算进 kept", res.get("kept", 0) >= 1, str(res))

print("== 上限 ==")
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    for i in range(6):
        touch(root / f"f{i}.png", age_days=5, size=10 + i)
    res = tmp_clean.clean(root, cfg={"days": 1, "max_files": 2})
    check("一次最多删 max_files 个", res["removed"] == 2, str(res))
    check("还有剩的", len(list(root.glob("*.png"))) == 4)

print("== 关掉就不动 ==")
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    old = touch(root / "old.png", age_days=9)
    res = tmp_clean.clean(root, cfg={"enabled": False})
    check("关掉时不删", old.exists())
    check("关掉时说清楚", "关着" in str(res.get("skipped", "")), str(res))
    check("关掉时也报现状", res.get("files") == 1, str(res))

print("== 目录不存在 ==")
with tempfile.TemporaryDirectory() as td:
    res = tmp_clean.clean(Path(td) / "nope")
    check("没这个目录也不炸", res["ok"] is True and res["removed"] == 0, str(res))

print("== 坏配置兜底 ==")
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    touch(root / "old.png", age_days=9)
    for bad in (None, {}, "junk", 123, {"days": "many"}):
        res = tmp_clean.clean(root, cfg=bad)
        check(f"cfg={bad!r} 不炸", isinstance(res, dict), str(res))

print("== 不碰 data 以外的东西 ==")
with tempfile.TemporaryDirectory() as td:
    root = Path(td)
    outside = touch(root.parent / "outside_keep_me.png", age_days=30)
    touch(root / "old.png", age_days=9)
    tmp_clean.clean(root, cfg={"days": 1})
    check("隔壁目录的文件没动", outside.exists(), str(outside))
    outside.unlink()

print(f"\nPASS {PASS} / FAIL {FAIL}")
if FAIL:
    print("挂了：" + "、".join(FAILS))
raise SystemExit(1 if FAIL else 0)