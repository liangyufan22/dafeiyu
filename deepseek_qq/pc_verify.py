# -*- coding: utf-8 -*-
"""确定性验收器（P0，2026-11-19）。

原则：
- 能用文件系统、JSON、哈希判定的，交给这里；**不让模型自己说“成功”**。
- 不认识的验收类型一律 fail closed（返回失败），不猜、不放行。
- 这里只读，不写文件、不执行命令；真正的动作在 `pc_fileops` / `pc_desktop`。

P0 先接文件类和通用 JSON 类，GUI/UIA 验收器在 P2 再接。
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class VerifyResult:
    ok: bool
    kind: str = ""
    expected: Any = None
    actual: Any = None
    detail: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    needs_user: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": bool(self.ok),
            "kind": self.kind,
            "expected": self.expected,
            "actual": self.actual,
            "detail": self.detail,
            "evidence": dict(self.evidence or {}),
            "needs_user": bool(self.needs_user),
        }

    def render(self) -> str:
        mark = "通过" if self.ok else ("需人工" if self.needs_user else "未通过")
        text = f"{mark}｜{self.kind}"
        if self.detail:
            text += f"｜{self.detail}"
        return text


def _fail(kind: str, detail: str, *, expected: Any = None, actual: Any = None,
          needs_user: bool = False, evidence: dict[str, Any] | None = None) -> VerifyResult:
    return VerifyResult(
        ok=False, kind=kind, expected=expected, actual=actual,
        detail=detail, needs_user=needs_user, evidence=evidence or {},
    )


def _ok(kind: str, detail: str = "", *, expected: Any = None, actual: Any = None,
        evidence: dict[str, Any] | None = None) -> VerifyResult:
    return VerifyResult(ok=True, kind=kind, expected=expected, actual=actual,
                        detail=detail, evidence=evidence or {})


def _path(raw: Any, base_dir: str | Path | None = None) -> Path:
    path = Path(str(raw or "")).expanduser()
    if not path.is_absolute() and base_dir:
        path = Path(base_dir).expanduser() / path
    return path


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _count_entries(root: Path, pattern: str = "*", recursive: bool = False,
                   files_only: bool = True) -> int:
    if not root.is_dir():
        return 0
    rows = root.rglob(pattern) if recursive else root.glob(pattern)
    if files_only:
        return sum(1 for item in rows if item.is_file())
    return sum(1 for item in rows)


def _field_value(payload: Any, field_name: str) -> tuple[bool, Any]:
    current = payload
    for part in str(field_name or "").split("."):
        if not part:
            continue
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _compare_expected(actual: Any, expected: Any) -> bool:
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return float(actual) == float(expected)
    return actual == expected


def verify(spec: dict[str, Any] | None, *, base_dir: str | Path | None = None,
           desktop: Any = None) -> VerifyResult:
    """执行一条验收规格。`spec` 为空视为失败，不能默默当通过。

    desktop 只在 GUI/UIA/窗口/剪贴板/进程类验收时使用；不传就 fail closed。
    """
    if not isinstance(spec, dict) or not spec:
        return _fail("none", "没有验收规格，按失败处理")
    kind = str(spec.get("type") or "").strip()
    if not kind:
        return _fail("none", "验收规格缺少 type")

    if kind in ("exists", "not_exists", "is_file", "is_dir"):
        target = _path(spec.get("path"), base_dir)
        exists = target.exists()
        evidence = {"path": str(target), "exists": exists}
        if kind == "exists":
            return (_ok(kind, "文件/目录存在", expected=True, actual=True, evidence=evidence)
                    if exists else _fail(kind, "目标不存在", expected=True, actual=False, evidence=evidence))
        if kind == "not_exists":
            return (_ok(kind, "目标不存在", expected=False, actual=False, evidence=evidence)
                    if not exists else _fail(kind, "目标仍然存在", expected=False, actual=True, evidence=evidence))
        if kind == "is_file":
            return (_ok(kind, "是文件", expected=True, actual=True, evidence=evidence)
                    if target.is_file() else _fail(kind, "不是文件", expected=True, actual=False, evidence=evidence))
        return (_ok(kind, "是目录", expected=True, actual=True, evidence=evidence)
                if target.is_dir() else _fail(kind, "不是目录", expected=True, actual=False, evidence=evidence))

    if kind in ("file_count", "dir_count"):
        root = _path(spec.get("path"), base_dir)
        pattern = str(spec.get("pattern") or "*")
        recursive = bool(spec.get("recursive", False))
        if kind == "file_count":
            actual = _count_entries(root, pattern, recursive, files_only=True)
        else:
            actual = _count_entries(root, pattern, recursive, files_only=False)
        minimum = spec.get("min")
        maximum = spec.get("max")
        expected = {"min": minimum, "max": maximum, "pattern": pattern}
        evidence = {"path": str(root), "actual": actual, "pattern": pattern, "recursive": recursive}
        if not root.exists():
            return _fail(kind, "目录不存在", expected=expected, actual=actual, evidence=evidence)
        if minimum is not None:
            try:
                if actual < int(minimum):
                    return _fail(kind, f"数量 {actual} 小于下限 {minimum}", expected=expected, actual=actual, evidence=evidence)
            except (TypeError, ValueError):
                return _fail(kind, f"下限不是整数：{minimum}", expected=expected, actual=actual, evidence=evidence)
        if maximum is not None:
            try:
                if actual > int(maximum):
                    return _fail(kind, f"数量 {actual} 超过上限 {maximum}", expected=expected, actual=actual, evidence=evidence)
            except (TypeError, ValueError):
                return _fail(kind, f"上限不是整数：{maximum}", expected=expected, actual=actual, evidence=evidence)
        return _ok(kind, f"数量 {actual} 在范围内", expected=expected, actual=actual, evidence=evidence)

    if kind == "file_hash":
        target = _path(spec.get("path"), base_dir)
        expected = str(spec.get("sha256") or "").strip().lower()
        if not expected:
            return _fail(kind, "缺少 sha256 期望值", expected=expected, actual=None)
        if not target.is_file():
            return _fail(kind, "目标不是文件", expected=expected, actual=None, evidence={"path": str(target)})
        try:
            actual = _sha256(target)
        except OSError as exc:
            return _fail(kind, f"哈希读不了：{exc}", expected=expected, actual=None, evidence={"path": str(target)})
        evidence = {"path": str(target), "sha256": actual}
        if actual != expected:
            return _fail(kind, "哈希不匹配", expected=expected, actual=actual, evidence=evidence)
        return _ok(kind, "哈希匹配", expected=expected, actual=actual, evidence=evidence)

    if kind in ("file_contains", "file_equals"):
        target = _path(spec.get("path"), base_dir)
        expected = str(spec.get("text") or "")
        if not expected:
            return _fail(kind, "缺少 text 期望值", expected=expected, actual=None)
        if not target.is_file():
            return _fail(kind, "目标不是文件", expected=expected[:80], actual=None,
                         evidence={"path": str(target)})
        try:
            if target.stat().st_size > 2 * 1024 * 1024:
                return _fail(kind, "文件超过 2MB，不做全文验收", expected=expected[:80], actual=None,
                             evidence={"path": str(target)})
            actual = target.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as exc:
            return _fail(kind, f"文本读不了：{exc}", expected=expected[:80], actual=None,
                         evidence={"path": str(target)})
        evidence = {"path": str(target), "chars": len(actual), "expected_chars": len(expected)}
        ok = actual == expected if kind == "file_equals" else expected in actual
        return (_ok(kind, "文本符合", expected=expected[:80], actual=actual[:80], evidence=evidence)
                if ok else _fail(kind, "文本不符合", expected=expected[:80], actual=actual[:80],
                                 evidence=evidence))

    if kind in ("size_min", "size_max"):
        target = _path(spec.get("path"), base_dir)
        limit = spec.get("bytes")
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            return _fail(kind, "bytes 不是整数", expected=limit, actual=None)
        if not target.exists():
            return _fail(kind, "目标不存在", expected=limit, actual=None, evidence={"path": str(target)})
        actual = target.stat().st_size
        evidence = {"path": str(target), "bytes": actual}
        if kind == "size_min" and actual < limit:
            return _fail(kind, f"{actual} 小于 {limit}", expected=limit, actual=actual, evidence=evidence)
        if kind == "size_max" and actual > limit:
            return _fail(kind, f"{actual} 超过 {limit}", expected=limit, actual=actual, evidence=evidence)
        return _ok(kind, f"大小 {actual} 符合", expected=limit, actual=actual, evidence=evidence)

    if kind == "json_field":
        target = _path(spec.get("path"), base_dir)
        field_name = str(spec.get("field") or "")
        if not target.is_file():
            return _fail(kind, "JSON 文件不存在", expected=spec.get("expect"), actual=None,
                         evidence={"path": str(target), "field": field_name})
        try:
            payload = json.loads(target.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            return _fail(kind, f"JSON 读不了：{exc}", expected=spec.get("expect"), actual=None,
                         evidence={"path": str(target), "field": field_name})
        found, actual = _field_value(payload, field_name)
        evidence = {"path": str(target), "field": field_name, "found": found, "actual": actual}
        if "expect" not in spec:
            return _fail(kind, "缺少 expect 期望值", expected=None, actual=actual, evidence=evidence)
        if not found:
            return _fail(kind, "字段不存在", expected=spec.get("expect"), actual=None, evidence=evidence)
        expected = spec.get("expect")
        if not _compare_expected(actual, expected):
            return _fail(kind, "字段值不匹配", expected=expected, actual=actual, evidence=evidence)
        return _ok(kind, "字段匹配", expected=expected, actual=actual, evidence=evidence)

    if kind in ("window_exists", "window_active"):
        if desktop is None:
            return _fail(kind, "桌面没接上，无法验收窗口")
        title = str(spec.get("title") or "").strip()
        if not title:
            return _fail(kind, "缺少窗口 title")
        try:
            world = desktop.inspect()
        except Exception as exc:  # noqa: BLE001
            return _fail(kind, f"读窗口失败：{exc}")
        if not isinstance(world, dict) or not world.get("ok"):
            return _fail(kind, f"读窗口失败：{(world or {}).get('error') or '桌面返回失败'}")
        active = str(world.get("active") or "")
        windows = world.get("windows") or []
        exact = bool(spec.get("exact", False))
        needle = title.casefold()
        def hit(text: str) -> bool:
            value = str(text or "").casefold()
            return value == needle if exact else needle in value
        matched = [w for w in windows if hit(str(w.get("title") or ""))]
        if kind == "window_active":
            ok = hit(active)
            evidence = {"title": title, "active": active, "matched": ok}
            return (_ok(kind, "窗口在前台", expected=True, actual=True, evidence=evidence)
                    if ok else _fail(kind, "窗口不在前台", expected=True, actual=False, evidence=evidence))
        evidence = {"title": title, "active": active, "count": len(matched),
                    "windows": [str(w.get("title") or "")[:120] for w in matched[:8]]}
        return (_ok(kind, f"找到 {len(matched)} 个窗口", expected=True, actual=True, evidence=evidence)
                if matched else _fail(kind, "没找到窗口", expected=True, actual=False, evidence=evidence))

    if kind in ("ui_element", "ui_text", "ui_value"):
        if desktop is None:
            return _fail(kind, "桌面没接上，无法读 UIA 树")
        title = str(spec.get("title") or "").strip()
        if not title:
            return _fail(kind, "缺少窗口 title")
        try:
            snap = desktop.snapshot(title=title, max_nodes=int(spec.get("max_nodes") or 240))
        except Exception as exc:  # noqa: BLE001
            return _fail(kind, f"读 UIA 失败：{exc}")
        if not isinstance(snap, dict) or not snap.get("ok"):
            return _fail(kind, f"读 UIA 失败：{(snap or {}).get('error') or '桌面返回失败'}")
        nodes = snap.get("nodes") or []
        if kind == "ui_text":
            wanted = str(spec.get("text") or spec.get("name") or "").strip()
            if not wanted:
                return _fail(kind, "缺少 text")
            needle = wanted.casefold()
            matched = [n for n in nodes if needle in str(n.get("name") or "").casefold()]
            evidence = {"title": title, "text": wanted, "count": len(matched),
                        "window": snap.get("window") or title}
            return (_ok(kind, f"界面里出现「{wanted}」", expected=True, actual=True, evidence=evidence)
                    if matched else _fail(kind, f"界面里没出现「{wanted}」", expected=True,
                                          actual=False, evidence=evidence))
        if kind == "ui_value":
            # 输入框验收：按 name/automation_id 找唯一控件，再比它的 ValuePattern。
            # 密码框永远不读、不验，避免把凭据写进证据。
            expected = str(spec.get("expect") or spec.get("text") or "")
            if not expected:
                return _fail(kind, "缺少 expect/text 期望值")
            fields = {
                "name": str(spec.get("name") or "").strip(),
                "automation_id": str(spec.get("automation_id") or "").strip(),
                "control_type": str(spec.get("control_type") or "").strip(),
                "class": str(spec.get("class") or "").strip(),
            }
            if not any(fields.values()):
                return _fail(kind, "缺少 name/automation_id/control_type/class 任一条件")
            matched = []
            for node in nodes:
                if bool(node.get("password")):
                    continue
                good = True
                for key, wanted in fields.items():
                    if not wanted:
                        continue
                    if key == "control_type":
                        actual_field = str(node.get("type") or node.get("control_type") or "").casefold()
                    else:
                        actual_field = str(node.get(key) or "").casefold()
                    if wanted.casefold() not in actual_field:
                        good = False
                        break
                if good:
                    matched.append(node)
            actual = str((matched[0] or {}).get("value") or "") if matched else ""
            evidence = {"title": title, "fields": fields, "count": len(matched),
                        "actual": actual[:200]}
            if not matched:
                return _fail(kind, "界面里没找到输入控件", expected=expected[:80],
                             actual=None, evidence=evidence)
            if bool(spec.get("require_unique", True)) and len(matched) > 1:
                return _fail(kind, f"匹配到 {len(matched)} 个输入控件，不是唯一",
                             expected=expected[:80], actual=actual[:200], evidence=evidence)
            if bool(spec.get("equals", False)):
                ok = actual == expected
            else:
                ok = expected in actual
            return (_ok(kind, "输入框值符合", expected=expected[:80], actual=actual[:200], evidence=evidence)
                    if ok else _fail(kind, "输入框值不符合", expected=expected[:80],
                                     actual=actual[:200], evidence=evidence))
        fields = {
            "name": str(spec.get("name") or "").strip(),
            "automation_id": str(spec.get("automation_id") or "").strip(),
            "control_type": str(spec.get("control_type") or "").strip(),
            "class": str(spec.get("class") or "").strip(),
        }
        if not any(fields.values()):
            return _fail(kind, "缺少 name/automation_id/control_type/class 任一条件")
        matched = []
        for node in nodes:
            if bool(spec.get("visible", False)) and bool(node.get("offscreen")):
                continue
            good = True
            for field, wanted in fields.items():
                if not wanted:
                    continue
                if field == "control_type":
                    actual = str(node.get("type") or node.get("control_type") or "").casefold()
                else:
                    actual = str(node.get(field) or "").casefold()
                if wanted.casefold() not in actual:
                    good = False
                    break
            if good:
                matched.append(node)
        evidence = {"title": title, "fields": fields, "count": len(matched),
                    "matches": [
                        {"ref": n.get("ref"), "type": n.get("type"), "name": n.get("name")}
                        for n in matched[:8]
                    ]}
        if not matched:
            return _fail(kind, "界面里没找到匹配元素", expected=True, actual=False, evidence=evidence)
        if bool(spec.get("require_unique", False)) and len(matched) > 1:
            return _fail(kind, f"匹配到 {len(matched)} 个元素，不是唯一", expected=1,
                         actual=len(matched), evidence=evidence)
        return _ok(kind, f"找到 {len(matched)} 个匹配元素", expected=True, actual=True, evidence=evidence)

    if kind in ("clipboard_contains", "clipboard_equals"):
        if desktop is None:
            return _fail(kind, "桌面没接上，无法读剪贴板")
        wanted = str(spec.get("text") or "")
        if not wanted:
            return _fail(kind, "缺少 text")
        try:
            got = desktop.clipboard("read")
        except Exception as exc:  # noqa: BLE001
            return _fail(kind, f"读剪贴板失败：{exc}")
        if not isinstance(got, dict) or not got.get("ok"):
            return _fail(kind, f"读剪贴板失败：{(got or {}).get('error') or '桌面返回失败'}")
        actual = str(got.get("text") or "")
        evidence = {"chars": len(actual), "expected_chars": len(wanted)}
        ok = (actual == wanted) if kind == "clipboard_equals" else (wanted in actual)
        return (_ok(kind, "剪贴板符合", expected=wanted[:80], actual=actual[:80], evidence=evidence)
                if ok else _fail(kind, "剪贴板不符合", expected=wanted[:80], actual=actual[:80],
                                 evidence=evidence))

    if kind in ("page_url_contains", "page_url_equals", "page_title_contains",
                "page_text_contains"):
        if desktop is None:
            return _fail(kind, "桌面没接上，无法读网页")
        wanted = str(spec.get("text") or "").strip()
        if not wanted:
            return _fail(kind, "缺少 text")
        try:
            wait_seconds = max(0.0, min(30.0, float(spec.get("wait_seconds") or 0)))
        except (TypeError, ValueError):
            return _fail(kind, "wait_seconds 不是数字")
        deadline = time.monotonic() + wait_seconds
        page: dict[str, Any] = {}
        actual = ""
        ok = False
        reader = getattr(desktop, "cdp_info", None) if spec.get("cdp") else None
        if spec.get("cdp") and reader is None:
            return _fail(kind, "桌面没接 CDP，无法读网页")
        while True:
            try:
                page = (reader(str(spec.get("title") or "")) if reader
                        else desktop.page_info(str(spec.get("title") or "")))
            except Exception as exc:  # noqa: BLE001
                page = {"ok": False, "error": f"读网页失败：{exc}"}
            if isinstance(page, dict) and page.get("ok"):
                if kind.startswith("page_url"):
                    actual = str(page.get("url") or "")
                elif kind == "page_title_contains":
                    actual = str(page.get("title") or "")
                else:
                    actual = str(page.get("text") or "")
                if kind == "page_url_equals":
                    ok = actual.rstrip("/") == wanted.rstrip("/")
                else:
                    ok = wanted.casefold() in actual.casefold()
            if ok or time.monotonic() >= deadline:
                break
            time.sleep(0.4)
        if not isinstance(page, dict) or not page.get("ok"):
            return _fail(kind, f"读网页失败：{(page or {}).get('error') or '桌面返回失败'}")
        evidence = {"chars": len(actual), "count": int(page.get("count") or 0),
                    "wait_seconds": wait_seconds}
        if kind == "page_url_equals":
            detail = "网页地址相等" if ok else "网页地址不相等"
        else:
            detail = f"网页里出现「{wanted[:80]}」" if ok else f"网页里没出现「{wanted[:80]}」"
        return (_ok(kind, detail, expected=wanted[:120], actual=actual[:200], evidence=evidence)
                if ok else _fail(kind, detail, expected=wanted[:120], actual=actual[:200],
                                 evidence=evidence))

    if kind == "process_running":
        wanted = str(spec.get("name") or "").strip()
        if not wanted:
            return _fail(kind, "缺少进程 name")
        needle = wanted.casefold()
        names: list[str] = []
        try:
            import psutil  # 优先；没有就退回 tasklist
            for proc in psutil.process_iter(["name"]):
                try:
                    name = str((proc.info or {}).get("name") or "")
                except Exception:  # noqa: BLE001
                    continue
                if name:
                    names.append(name)
        except Exception:
            try:
                import csv
                import subprocess
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                out = subprocess.run(
                    ["tasklist", "/FO", "CSV", "/NH"],
                    capture_output=True, text=True, timeout=15,
                    encoding="gbk", errors="replace",
                    creationflags=flags,
                )
                for row in csv.reader(out.stdout.splitlines()):
                    if row:
                        names.append(str(row[0] or "").strip('"'))
            except Exception as exc:  # noqa: BLE001
                return _fail(kind, f"列进程失败：{exc}")
        names = [name for name in names if needle in name.casefold()]
        try:
            minimum = max(0, int(spec.get("min_count") or 1))
            maximum = int(spec["max_count"]) if "max_count" in spec else None
        except (TypeError, ValueError):
            return _fail(kind, "min_count/max_count 不是整数")
        actual = len(names)
        evidence = {"name": wanted, "count": actual, "matches": sorted(set(names))[:8]}
        if actual < minimum:
            return _fail(kind, f"进程数 {actual} 小于 {minimum}", expected=minimum,
                         actual=actual, evidence=evidence)
        if maximum is not None and actual > maximum:
            return _fail(kind, f"进程数 {actual} 超过 {maximum}", expected=maximum,
                         actual=actual, evidence=evidence)
        return _ok(kind, f"进程数 {actual} 符合", expected={"min": minimum, "max": maximum},
                   actual=actual, evidence=evidence)

    if kind == "manifest_verified":
        target = _path(spec.get("path"), base_dir)
        if not target.is_file():
            return _fail(kind, "manifest 不存在", expected=True, actual=None, evidence={"path": str(target)})
        try:
            payload = json.loads(target.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            return _fail(kind, f"manifest 读不了：{exc}", expected=True, actual=None, evidence={"path": str(target)})
        # 只认明确的 verified=true；旧 manifest 只有 status=done，不算“核过”。
        verified = payload.get("verified") is True if isinstance(payload, dict) else False
        evidence = {"path": str(target), "verified": verified}
        if not verified:
            return _fail(kind, "manifest 没有 verified=true", expected=True, actual=verified, evidence=evidence)
        return _ok(kind, "manifest 已核", expected=True, actual=True, evidence=evidence)

    if kind == "all":
        rows = spec.get("checks")
        if not isinstance(rows, list) or not rows:
            return _fail(kind, "all 没有 checks")
        results = [verify(item, base_dir=base_dir, desktop=desktop) for item in rows]
        return VerifyResult(
            ok=all(item.ok for item in results), kind=kind,
            expected="all", actual=[item.ok for item in results],
            detail="；".join(item.render() for item in results if not item.ok)[:300],
            evidence={"results": [item.to_dict() for item in results]},
            needs_user=any(item.needs_user for item in results),
        )

    if kind == "any":
        rows = spec.get("checks")
        if not isinstance(rows, list) or not rows:
            return _fail(kind, "any 没有 checks")
        results = [verify(item, base_dir=base_dir, desktop=desktop) for item in rows]
        return VerifyResult(
            ok=any(item.ok for item in results), kind=kind,
            expected="any", actual=[item.ok for item in results],
            detail="；".join(item.render() for item in results if item.ok)[:300],
            evidence={"results": [item.to_dict() for item in results]},
            needs_user=not any(item.ok for item in results) and any(item.needs_user for item in results),
        )

    if kind == "manual":
        return _fail(kind, str(spec.get("detail") or "需要人工验收"), expected=spec.get("expect"),
                     actual=None, needs_user=True)

    return _fail(kind, f"未知验收类型：{kind}", expected=None, actual=None)


def verify_many(specs: list[dict[str, Any]] | None, *,
                base_dir: str | Path | None = None,
                desktop: Any = None) -> VerifyResult:
    if not isinstance(specs, list) or not specs:
        return _fail("all", "没有验收标准，按失败处理")
    return verify({"type": "all", "checks": specs}, base_dir=base_dir, desktop=desktop)


class DesktopVerifier:
    """把 PcDesktop 绑进验收器；纯文件验收不需要它。"""

    def __init__(self, desktop: Any = None):
        self.desktop = desktop

    def __call__(self, spec: dict[str, Any] | None, *,
                 base_dir: str | Path | None = None) -> VerifyResult:
        return verify(spec, base_dir=base_dir, desktop=self.desktop)


def render_text(result: VerifyResult) -> str:
    return result.render()
