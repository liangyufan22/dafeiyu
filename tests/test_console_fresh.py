# -*- coding: utf-8 -*-
"""控制台守护：接口不许漏 ok、视图必须都有入口、脚本必须能过 node --check。

由来（2026-11-06）：
- 阿明报「每次打开设置都弹请求失败」。根因是 `/api/brain-model` 直接回了
  `brain_status()` 那份 dict，**里面没有 ok 字段**，前端 `if (!data.ok) throw`
  就弹「请求失败」。现在 `server._json()` 给所有 2xx 的 dict 统一补 ok，
  前端也只认明确的 `ok === false`。
- 他还提了「每次更新完都要更新控制台」：所以这里除了语法检查，还检查
  **每个视图都有入口、每个入口都指向真视图**，加页面忘了接导航会红。
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "deepseek_qq" / "server.py"
PANELS = ROOT / "deepseek_qq" / "console_panels.py"   # 2026-11-15 第 6 批：handler 搬到这里
WEB = ROOT / "web" / "index.html"

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [OK] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def _server_text() -> str:
    # 2026-11-15 第 6 批：handler 搬进 console_panels.py + panels/，合成一份看
    return __import__("_srchelper").combine(SERVER)


def _web_text() -> str:
    return WEB.read_text(encoding="utf-8")


def test_json_ok() -> None:
    print("[1] 接口一律带 ok")
    src = _server_text()
    check("_json 会给 dict 补 ok", "ok 字段统一补齐" in src)
    check("补 ok 只补 2xx", 'status < 400' in src)
    check("补 ok 不动已有 ok", '"ok" not in data' in src)
    check("_brain_model 显式带 ok", 'self._json({"ok": True, **status})' in src)
    check("_note_bad_response 还在（坏了能查）", "_note_bad_response" in src)


def test_frontend_ok() -> None:
    print("[2] 前端只认明确的 ok:false")
    html = _web_text()
    check("api() 用 data.ok === false", "data.ok === false" in html)
    check("不再用 !data.ok 判失败", "if (!data.ok)" not in html)
    check("失败时带 url 提示", "请求失败（${url}）" in html)
    check("失败会 console.warn", 'console.warn("[api]"' in html)


def _views(html: str) -> set[str]:
    return set(re.findall(r'id="view-([A-Za-z0-9_]+)"', html))


def _group_map(html: str) -> dict[str, str]:
    block = re.search(r"const VIEW_GROUP = \{(.*?)\};", html, re.S)
    if not block:
        return {}
    return dict(re.findall(r"([A-Za-z0-9_]+)\s*:\s*\"([A-Za-z0-9_]+)\"", block.group(1)))


def _subviews(html: str) -> list[tuple[str, str]]:
    block = re.search(r"const SUBVIEWS = \{(.*?)\n\};", html, re.S)
    if not block:
        return []
    return re.findall(r"\[\"([A-Za-z0-9_]+)\",\s*\"([^\"]+)\"\]", block.group(1))


def test_views_wired() -> None:
    print("[3] 视图与导航对齐")
    html = _web_text()
    views = _views(html)
    group = _group_map(html)
    subs = _subviews(html)
    check("页面至少 20 个视图", len(views) >= 20, f"实际 {len(views)}")
    check("VIEW_GROUP 非空", bool(group))
    check("SUBVIEWS 非空", bool(subs))

    missing_group = sorted(v for v in views if v not in group and v not in {s[0] for s in subs})
    check("每个视图至少有一个入口", not missing_group, f"没入口：{missing_group}")

    ghost_group = sorted(v for v in group if v not in views)
    check("VIEW_GROUP 不指向不存在的视图", not ghost_group, f"幽灵：{ghost_group}")

    ghost_sub = sorted(v for v, _ in subs if v not in views)
    check("SUBVIEWS 不指向不存在的视图", not ghost_sub, f"幽灵：{ghost_sub}")

    groups = set(group.values())
    sub_groups = set()
    for m in re.finditer(r"^\s{2}([a-z_]+): \[", html, re.M):
        sub_groups.add(m.group(1))
    # 只有一两个视图的分组不需要子导航（比如 overview）
    multi = {g for g in groups if sum(1 for v in group.values() if v == g) > 1}
    check("多视图分组都有子导航", multi.issubset(sub_groups), f"缺：{sorted(multi - sub_groups)}")


def test_script_syntax() -> None:
    print("[4] 内联脚本语法")
    node = os.environ.get("NODE_EXE") or "node"
    try:
        r = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            raise FileNotFoundError
    except Exception:  # noqa: BLE001
        bundled = Path(os.environ.get("LOCALAPPDATA", "")) / (
            "Programs/DeepSeek Harness/resources/runtime/primary-runtime/dependencies/node/bin/node.exe")
        if bundled.exists():
            node = str(bundled)
        else:
            print("  [SKIP] 没有 node，跳过语法检查")
            return
    r = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "tools" / "web_check_js.py")],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=120, env=dict(os.environ, NODE_EXE=node))
    check("web_check_js.py 通过", r.returncode == 0, (r.stdout or "")[-400:] + (r.stderr or "")[-400:])


def test_api_used_by_console_exists() -> None:
    print("[5] 控制台调的接口后端真有")
    html = _web_text()
    src = _server_text()
    paths = set(re.findall(r'api\("(/api/[A-Za-z0-9_/\\-]+)"', html))
    missing = []
    for p in sorted(paths):
        name = p.split("?")[0]
        if name not in src:
            missing.append(name)
    check("控制台调的接口都能在 server.py 找到", not missing, f"找不到：{missing[:8]}")


def main() -> int:
    test_json_ok()
    test_frontend_ok()
    test_views_wired()
    test_script_syntax()
    test_api_used_by_console_exists()
    print(f"\n[控制台] PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())