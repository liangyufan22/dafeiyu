# -*- coding: utf-8 -*-
"""确定性验收器测试（P0，2026-11-19）。"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.pc_verify import verify, verify_many  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


def main() -> int:
    tmp = tempfile.TemporaryDirectory()
    root = Path(tmp.name)
    (root / "a.txt").write_text("hello", encoding="utf-8")
    (root / "b.bin").write_bytes(b"xx")
    (root / "sub").mkdir()
    (root / "sub" / "c.txt").write_text("world", encoding="utf-8")
    digest = hashlib.sha256((root / "a.txt").read_bytes()).hexdigest()

    print("== 路径类")
    check("exists", verify({"type": "exists", "path": root / "a.txt"}).ok)
    check("missing 不算通过", not verify({"type": "exists", "path": root / "no.txt"}).ok)
    check("not_exists", verify({"type": "not_exists", "path": root / "no.txt"}).ok)
    check("is_file", verify({"type": "is_file", "path": root / "a.txt"}).ok)
    check("is_dir", verify({"type": "is_dir", "path": root / "sub"}).ok)
    check("文件当目录不通过", not verify({"type": "is_dir", "path": root / "a.txt"}).ok)

    print("== 数量类")
    check("file_count 2 个文件", verify({"type": "file_count", "path": root, "min": 2, "max": 2}).ok)
    check("file_count 递归 3 个", verify({"type": "file_count", "path": root, "recursive": True, "min": 3}).ok)
    check("file_count 少于下限不通过", not verify({"type": "file_count", "path": root, "min": 3}).ok)
    check("dir_count 3 个条目", verify({"type": "dir_count", "path": root, "min": 3}).ok)
    check("目录不存在不通过", not verify({"type": "file_count", "path": root / "no"}).ok)

    print("== 哈希/大小")
    check("哈希匹配", verify({"type": "file_hash", "path": root / "a.txt", "sha256": digest}).ok)
    check("哈希不匹配不通过", not verify({"type": "file_hash", "path": root / "a.txt", "sha256": "0" * 64}).ok)
    check("缺哈希期望不通过", not verify({"type": "file_hash", "path": root / "a.txt"}).ok)
    check("大小上限", verify({"type": "size_max", "path": root / "b.bin", "bytes": 100}).ok)
    check("大小下限不通过", not verify({"type": "size_min", "path": root / "b.bin", "bytes": 100}).ok)

    print("== 文本内容")
    check("file_contains 命中", verify({"type": "file_contains", "path": root / "a.txt", "text": "ell"}).ok)
    check("file_contains 不命中", not verify({"type": "file_contains", "path": root / "a.txt", "text": "zzz"}).ok)
    check("file_equals 精确命中", verify({"type": "file_equals", "path": root / "a.txt", "text": "hello"}).ok)
    check("file_equals 多一字不通过", not verify({"type": "file_equals", "path": root / "a.txt", "text": "hello!"}).ok)
    check("file_contains 缺 text 不通过", not verify({"type": "file_contains", "path": root / "a.txt"}).ok)

    print("== JSON/manifest")
    manifest = root / "manifest.json"
    manifest.write_text(json.dumps({
        "verified": True, "status": "done", "count": 2,
        "nested": {"value": "ok"}, "ops": [{"op": "copy"}],
    }, ensure_ascii=False), encoding="utf-8")
    check("json 字段匹配", verify({"type": "json_field", "path": manifest, "field": "nested.value",
                                    "expect": "ok"}).ok)
    check("json 字段不匹配", not verify({"type": "json_field", "path": manifest, "field": "count",
                                        "expect": 3}).ok)
    check("json 字段不存在", not verify({"type": "json_field", "path": manifest, "field": "missing",
                                        "expect": 1}).ok)
    check("manifest verified=true", verify({"type": "manifest_verified", "path": manifest}).ok)
    manifest2 = root / "manifest2.json"
    manifest2.write_text(json.dumps({"status": "done", "ops": [{"op": "copy"}]}), encoding="utf-8")
    check("旧 status=done 不等于核过", not verify({"type": "manifest_verified", "path": manifest2}).ok)

    print("== 组合/fail closed")
    check("all 全过", verify({"type": "all", "checks": [
        {"type": "exists", "path": root / "a.txt"},
        {"type": "is_file", "path": root / "a.txt"},
    ]}).ok)
    check("all 一个失败就失败", not verify({"type": "all", "checks": [
        {"type": "exists", "path": root / "a.txt"},
        {"type": "exists", "path": root / "no.txt"},
    ]}).ok)
    check("any 一个过就行", verify({"type": "any", "checks": [
        {"type": "exists", "path": root / "no.txt"},
        {"type": "exists", "path": root / "a.txt"},
    ]}).ok)
    check("空规格不通过", not verify({}).ok)
    check("未知类型不通过", not verify({"type": "made_up"}).ok)
    check("manual 不冒充通过", not verify({"type": "manual", "detail": "等主人"}).ok)
    check("manual 标记需人工", verify({"type": "manual"}).needs_user)
    check("verify_many 空不通过", not verify_many([]).ok)

    tmp.cleanup()
    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
