# -*- coding: utf-8 -*-
"""电脑文件管家（2026-11-18，v0.2）。

这一版只做 **白名单根内的 L0 只读 + L1 可逆文件动作 + L2 隔离**：
- L0：list / search / read_text / hash / organize_plan（只出清单）；
- L1：mkdir / copy / move / rename / archive / trash / undo（move 只允许同盘）；
- L2：留给后续需要确认的破坏性动作；当前文件层没有 L2 动作。

所有写动作必须先过 `PcPolicy.can()` 和 `PcPolicy.check_path()`，再写
`PcJournal`，然后才碰文件；失败、拒绝也写审计。批量整理先生成
`data/pc/manifests/<task_id>.json`，执行后 `/撤销` 按 manifest 反向操作。

不做：
- 不读二进制、不读剪贴板、不碰窗口；
- 不覆盖同名文件；冲突自动加序号或跳过；
- 不跨盘 move；不永久删除；不启动应用。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .pc_policy import PcPolicy
from .pc_world import human_count, human_size, friendly_error

log = logging.getLogger(__name__)

MAX_FILES = 100
MAX_BYTES = 2 * 1024 * 1024 * 1024
MAX_SEARCH = 200
MAX_READ_BYTES = 2 * 1024 * 1024
MAX_READ_CHARS = 12000
MAX_WRITE_BYTES = 2 * 1024 * 1024
MAX_APPEND_BYTES = 2 * 1024 * 1024
MAX_OVERWRITE_BYTES = 2 * 1024 * 1024
MAX_TRASH_BYTES = 2 * 1024 * 1024 * 1024
DISK_RESERVE = 50 * 1024 * 1024
TRASH_RETENTION_DAYS = 7

READ_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl",
    ".py", ".js", ".ts", ".java", ".c", ".cpp", ".h", ".go", ".rs",
    ".html", ".css", ".scss", ".yml", ".yaml", ".toml", ".ini",
    ".xml", ".sql", ".bat", ".cmd", ".ps1", ".log", ".conf", ".cfg",
}

CATEGORY_BY_EXT: dict[str, str] = {
    **{ext: "图片" for ext in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".svg")},
    **{ext: "文档" for ext in (".doc", ".docx", ".pdf", ".txt", ".md", ".rtf", ".odt", ".xls", ".xlsx", ".csv", ".ppt", ".pptx")},
    **{ext: "压缩包" for ext in (".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz")},
    **{ext: "安装包" for ext in (".exe", ".msi", ".msix", ".appx", ".dmg", ".pkg")},
    **{ext: "视频" for ext in (".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm")},
    **{ext: "音频" for ext in (".mp3", ".wav", ".flac", ".aac", ".m4a", ".ogg")},
    **{ext: "代码" for ext in (".py", ".js", ".ts", ".java", ".c", ".cpp", ".h", ".go", ".rs", ".html", ".css", ".json", ".yml", ".yaml")},
}
SKIP_NAMES = {"desktop.ini", "thumbs.db", ".ds_store"}
SKIP_DIRS = {
    ".git", ".venv", "__pycache__", "node_modules", "target", "build", "dist",
    "$recycle.bin", "system volume information",
}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _task_id() -> str:
    now = datetime.now()
    return f"pc_{now:%Y%m%d_%H%M%S}_{now.microsecond // 1000:03d}"


def _size_text(size: int) -> str:
    value = float(max(0, int(size)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f}{unit}" if unit != "B" else f"{int(value)}B"
        value /= 1024
    return f"{value:.1f}TB"


def _category(name: str) -> str:
    return CATEGORY_BY_EXT.get(Path(name).suffix.lower(), "其他")


def _tree_has_symlink(root: Path) -> bool:
    """目录树里有任何 symlink 就拒绝整树复制，避免把链接目标带出去。"""
    try:
        for path in root.rglob("*"):
            if path.is_symlink():
                return True
    except OSError:
        return True
    return False


def _tree_size(root: Path) -> int:
    total = 0
    try:
        for path in root.rglob("*"):
            if path.is_file() and not path.is_symlink():
                total += path.stat().st_size
    except OSError as exc:
        log.debug("_tree_size 跳过不可读路径：%s", exc)
    return total


def _sha256(path: Path, limit: int = 64 * 1024 * 1024) -> str:
    """只对不超过 64MB 的文件算完整 sha256；大文件返回空串，避免卡住。"""
    try:
        if path.stat().st_size > limit:
            return ""
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return ""


class PcFileOps:
    """白名单内的文件操作。一个 Brain 一个实例。"""

    def __init__(self, policy: PcPolicy, journal: Any, data_dir: str | Path):
        self.policy = policy
        self.journal = journal
        self.base_dir = Path(data_dir) / "pc"
        self.manifest_dir = self.base_dir / "manifests"
        self.trash_dir = self.base_dir / "trash"
        self.backup_dir = self.base_dir / "backups"
        self.manifest_dir.mkdir(parents=True, exist_ok=True)
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir.mkdir(parents=True, exist_ok=True)

    # ---------- 路径与权限 ----------

    def _roots(self) -> dict[str, Path]:
        return self.policy.roots()

    def resolve(self, text: str | Path) -> Path:
        """把“桌面/下载/文档/项目”或绝对路径变成 Path；相对路径落在桌面。"""
        raw = str(text or "").strip().strip('"').strip("'")
        roots = self._roots()
        aliases = {
            "桌面": "desktop", "desktop": "desktop",
            "下载": "downloads", "downloads": "downloads",
            "文档": "documents", "documents": "documents",
            "图片": "pictures", "pictures": "pictures",
            "视频": "videos", "videos": "videos",
            "项目": "project", "project": "project",
        }
        key = aliases.get(raw.lower())
        if key and key in roots:
            return roots[key]
        path = Path(raw).expanduser()
        if not path.is_absolute():
            first = path.parts[0].lower() if path.parts else ""
            root_key = aliases.get(first)
            if root_key and root_key in roots and len(path.parts) > 1:
                return roots[root_key].joinpath(*path.parts[1:])
            base = roots.get("desktop") or Path.home()
            path = base / path
        return path

    def _allowed(self, path: Path, cap: str) -> tuple[bool, str]:
        ok, msg = self.policy.can(cap)
        if not ok:
            return False, msg
        return self.policy.check_path(path)

    def _audit(self, cap: str, level: str, result: str, summary: str,
               args: dict[str, Any] | None = None, task_id: str = "") -> None:
        try:
            self.journal.record(
                cap=cap, level=level, result=result, summary=summary,
                args=args or {}, task_id=task_id, caller="dialog",
                evidence="pc_fileops",
            )
        except Exception:  # noqa: BLE001
            log.debug("审计写入失败（文件操作仍继续）", exc_info=True)

    # ---------- L0 ----------

    def list_dir(self, path_text: str | Path, limit: int = 200) -> dict[str, Any]:
        target = self.resolve(path_text)
        ok, why = self._allowed(target, "file.list")
        if not ok:
            self._audit("file.list", "L0", "denied", why, {"path": str(target)})
            return {"ok": False, "error": why, "path": str(target)}
        if not target.exists():
            return {"ok": False, "error": "目录不存在", "path": str(target)}
        if not target.is_dir():
            return {"ok": False, "error": "不是目录", "path": str(target)}
        entries: list[dict[str, Any]] = []
        try:
            children = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold()))
            for child in children:
                if len(entries) >= max(1, min(int(limit), 500)):
                    break
                if child.name.lower() in SKIP_NAMES:
                    continue
                if child.name.lower() in {p.lower() for p in SKIP_DIRS}:
                    continue
                if not self.policy.check_path(child)[0]:
                    continue
                try:
                    stat = child.stat()
                    entries.append({
                        "name": child.name,
                        "path": str(child),
                        "is_dir": child.is_dir(),
                        "size": 0 if child.is_dir() else int(stat.st_size),
                        "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                    })
                except OSError:
                    continue
        except OSError as exc:
            log.warning("列目录失败：%s", exc)
            return {"ok": False, "error": str(exc), "path": str(target)}
        self._audit("file.list", "L0", "ok", f"列目录 {len(entries)} 项", {"path": str(target)})
        return {"ok": True, "path": str(target), "entries": entries, "count": len(entries)}

    def search(self, keyword: str, roots: list[str] | None = None,
               limit: int = 50) -> dict[str, Any]:
        keyword = str(keyword or "").strip()
        if not keyword:
            return {"ok": False, "error": "关键词为空"}
        limit = max(1, min(int(limit), MAX_SEARCH))
        all_roots = self._roots()
        names = roots or ["desktop", "downloads", "documents", "pictures", "videos"]
        hits: list[dict[str, Any]] = []
        scanned = 0
        for name in names:
            root = all_roots.get(name)
            if root is None or not root.exists():
                continue
            for current, dirs, files in os.walk(root):
                dirs[:] = [
                    d for d in dirs
                    if d.lower() not in SKIP_DIRS
                    and d.lower() not in SKIP_NAMES
                    and self.policy.check_path(Path(current) / d)[0]
                ]
                for filename in files:
                    scanned += 1
                    if scanned > 5000:
                        break
                    if filename.lower() in SKIP_NAMES:
                        continue
                    if keyword.casefold() not in filename.casefold():
                        continue
                    path = Path(current) / filename
                    if not self.policy.check_path(path)[0]:
                        continue
                    try:
                        stat = path.stat()
                        hits.append({
                            "name": path.name,
                            "path": str(path),
                            "root": name,
                            "size": int(stat.st_size),
                            "mtime": datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds"),
                        })
                    except OSError:
                        continue
                    if len(hits) >= limit:
                        break
                if len(hits) >= limit or scanned > 5000:
                    break
            if len(hits) >= limit or scanned > 5000:
                break
        self._audit("file.search", "L0", "ok", f"搜索「{keyword}」命中 {len(hits)} 个",
                    {"keyword": keyword, "roots": names})
        return {"ok": True, "keyword": keyword, "hits": hits, "count": len(hits),
                "scanned": scanned, "truncated": len(hits) >= limit}

    def hash_file(self, path_text: str | Path) -> dict[str, Any]:
        target = self.resolve(path_text)
        ok, why = self._allowed(target, "file.hash")
        if not ok:
            return {"ok": False, "error": why}
        if not target.is_file():
            return {"ok": False, "error": "不是文件"}
        digest = _sha256(target)
        self._audit("file.hash", "L0", "ok" if digest else "skipped",
                    "算文件指纹", {"path": str(target), "sha256": digest[:16]})
        return {"ok": bool(digest), "sha256": digest, "path": str(target)}

    def read_text(self, path_text: str | Path) -> dict[str, Any]:
        """读白名单内的纯文本；只读、限 2MB、敏感路径拒绝。"""
        target = self.resolve(path_text)
        ok, why = self._allowed(target, "file.read")
        if not ok:
            self._audit("file.read", "L0", "denied", why, {"path": str(target)})
            return {"ok": False, "error": why}
        if not target.is_file():
            return {"ok": False, "error": "不是文件"}
        if target.suffix.lower() not in READ_EXTS:
            return {"ok": False, "error": f"只读文本类文件，不接 {target.suffix or '无扩展名'} 二进制"}
        try:
            size = int(target.stat().st_size)
        except OSError as exc:
            return {"ok": False, "error": f"读不到文件大小：{exc}"}
        if size > MAX_READ_BYTES:
            return {"ok": False, "error": f"文件超过 {_size_text(MAX_READ_BYTES)}，不整份读"}
        try:
            data = target.read_bytes()
        except OSError as exc:
            self._audit("file.read", "L0", "error", str(exc), {"path": str(target)})
            return {"ok": False, "error": f"读文件失败：{exc}"}
        if b"\x00" in data[:4096]:
            return {"ok": False, "error": "看起来是二进制文件，不读"}
        text = ""
        for encoding in ("utf-8-sig", "gb18030"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if not text:
            return {"ok": False, "error": "无法按 UTF-8/GB18030 解码"}
        truncated = len(text) > MAX_READ_CHARS
        if truncated:
            text = text[:MAX_READ_CHARS]
        self._audit("file.read", "L0", "ok",
                    f"读文本 {len(text)} 字", {"path": str(target), "bytes": size, "truncated": truncated})
        return {"ok": True, "path": str(target), "text": text,
                "bytes": size, "chars": len(text), "truncated": truncated}

    # ---------- L2 隔离 ----------

    def preview_trash(self, path_text: str | Path) -> dict[str, Any]:
        """校验能不能隔离，但不移动；L1 自动动作也先做安全检查。"""
        target = self.resolve(path_text)
        ok, why = self._allowed(target, "file.trash")
        if not ok:
            self._audit("file.trash", "L1", "denied", why, {"path": str(target)})
            return {"ok": False, "error": why}
        if not target.exists():
            return {"ok": False, "error": f"找不到这个文件：{target.name or target}"}
        if target.is_dir():
            return {"ok": False, "error": "隔离暂只接单文件，目录不接"}
        if not target.is_file():
            return {"ok": False, "error": "隔离只接普通文件；链接/快捷方式不接"}
        if target.is_symlink():
            return {"ok": False, "error": "链接/快捷方式不接"}
        try:
            size = int(target.stat().st_size)
        except OSError as exc:
            return {"ok": False, "error": f"读不到文件大小：{exc}"}
        if size > MAX_TRASH_BYTES:
            return {"ok": False, "error": f"文件超过 {_size_text(MAX_TRASH_BYTES)}，先手动处理"}
        try:
            free = shutil.disk_usage(self.trash_dir).free
        except OSError:
            free = 0
        if free < size + DISK_RESERVE:
            return {"ok": False, "error": f"隔离区磁盘余量不够（剩 {_size_text(free)}）"}
        self._audit("file.trash", "L1", "planned", f"隔离预览 {target.name}",
                    {"path": str(target), "bytes": size})
        return {"ok": True, "path": str(target), "name": target.name, "bytes": size,
                "retention_days": TRASH_RETENTION_DAYS}

    def trash(self, path_text: str | Path) -> dict[str, Any]:
        """把单个文件移入 data/pc/trash，不永久删除；L1 自动动作。"""
        preview = self.preview_trash(path_text)
        if not preview.get("ok"):
            return preview
        source = Path(str(preview["path"]))
        task_id = _task_id()
        day = datetime.now().strftime("%Y-%m-%d")
        dest = self.trash_dir / day / task_id / source.name
        try:
            dest.parent.mkdir(parents=True, exist_ok=False)
            if dest.exists():
                return {"ok": False, "error": "隔离区已有同名文件，没覆盖"}
            shutil.move(str(source), str(dest))
        except OSError as exc:
            self._audit("file.trash", "L1", "error", str(exc), {"src": str(source), "dst": str(dest)}, task_id)
            return {"ok": False, "error": str(exc)}
        manifest = {
            "task_id": task_id, "created_at": _now_iso(), "kind": "trash",
            "ops": [{"op": "trash", "src": str(source), "dst": str(dest)}],
            "retention_days": TRASH_RETENTION_DAYS,
        }
        self._write_manifest(manifest)
        self._audit("file.trash", "L1", "ok", "移入隔离区",
                    {"src": str(source), "dst": str(dest), "bytes": preview.get("bytes")}, task_id)
        return {"ok": True, "task_id": task_id, "src": str(source), "dst": str(dest),
                "name": source.name, "bytes": int(preview.get("bytes") or 0),
                "retention_days": TRASH_RETENTION_DAYS}

    def render_trash_receipt(self, result: dict[str, Any]) -> str:
        if not result.get("ok"):
            return f"隔离没成——{friendly_error(result.get('error'))}。换个文件再试？"
        days = int(result.get("retention_days") or TRASH_RETENTION_DAYS)
        name = result.get("name") or "那个文件"
        return (f"隔离好了——{name}我先收起来了，没真删。\n"
                f"{days} 天之内你后悔都来得及，跟我说声 /撤销，我就还回去。")

    def expired_trash(self, days: int = TRASH_RETENTION_DAYS,
                      limit: int = 50) -> dict[str, Any]:
        """列出已满保留期的隔离条目；只读，不删除。"""
        keep = max(1, int(days or TRASH_RETENTION_DAYS))
        rows: list[dict[str, Any]] = []
        now = datetime.now()
        for path in sorted(self.manifest_dir.glob("*.json")):
            if path.name == "last.json":
                continue
            try:
                manifest = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if str(manifest.get("kind") or "") != "trash":
                continue
            if str(manifest.get("status") or "") in ("undo", "cleaned"):
                continue
            try:
                created = datetime.fromisoformat(str(manifest.get("created_at") or ""))
            except ValueError:
                continue
            age_days = (now - created).total_seconds() / 86400
            if age_days < keep:
                continue
            for op in (manifest.get("ops") or []):
                if str(op.get("op") or "") != "trash":
                    continue
                dst = Path(str(op.get("dst") or ""))
                if not dst.exists() or not dst.is_file():
                    continue
                rows.append({
                    "task_id": str(manifest.get("task_id") or path.stem),
                    "name": dst.name,
                    "path": str(dst),
                    "src": str(op.get("src") or ""),
                    "created_at": str(manifest.get("created_at") or ""),
                    "age_days": round(age_days, 1),
                    "bytes": int(dst.stat().st_size),
                })
                if len(rows) >= max(1, int(limit or 50)):
                    return {"ok": True, "items": rows, "count": len(rows), "truncated": True}
        return {"ok": True, "items": rows, "count": len(rows), "truncated": False}

    def render_expired_trash(self, result: dict[str, Any]) -> str:
        items = result.get("items") or []
        if not items:
            return "隔离区没有到期的东西（满 7 天才列；发 /隔离 清理 确认 才会清）。"
        lines = [f"隔离区有{human_count(len(items))}个到期文件（满 7 天）："]
        for item in items[:12]:
            lines.append(f"- {item.get('name')}（{human_size(item.get('bytes') or 0)}，"
                         f"放了 {item.get('age_days')} 天）")
        if len(items) > 12:
            lines.append(f"……还有{human_count(len(items) - 12)}个")
        lines.append("要清就发 /隔离 清理 确认；我不会自动永久删除，清也是移进系统回收站。")
        return "\n".join(lines)

    def clean_expired_trash(self, confirmed: bool = False,
                            days: int = TRASH_RETENTION_DAYS) -> dict[str, Any]:
        """把到期隔离文件移进系统回收站；必须显式确认，不自动跑。"""
        ok, why = self.policy.can("file.trash_clean")
        if not ok:
            self._audit("file.trash_clean", "L2", "denied", why)
            return {"ok": False, "error": why}
        if not confirmed:
            return {"ok": False, "need_confirm": True,
                    "error": "清理要先看 /隔离 清理 预览，再发 /隔离 清理 确认"}
        listed = self.expired_trash(days=days, limit=200)
        if not listed.get("ok"):
            return listed
        items = listed.get("items") or []
        if not items:
            return {"ok": True, "cleaned": 0, "failed": 0, "message": "没有到期文件"}
        try:
            from send2trash import send2trash
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"系统回收站组件不可用：{exc}"}
        cleaned: list[str] = []
        failed: list[dict[str, str]] = []
        touched: set[str] = set()
        for item in items:
            path = Path(str(item.get("path") or ""))
            try:
                path.resolve().relative_to(self.trash_dir.resolve())
            except (OSError, ValueError):
                failed.append({"name": path.name, "why": "不在隔离区目录内"})
                continue
            try:
                send2trash(str(path))
                cleaned.append(str(item.get("name") or path.name))
                touched.add(str(item.get("task_id") or ""))
            except Exception as exc:  # noqa: BLE001
                failed.append({"name": path.name, "why": str(exc)})
        for task_id in touched:
            if not task_id:
                continue
            mpath = self._manifest_path(task_id)
            try:
                manifest = json.loads(mpath.read_text(encoding="utf-8"))
                manifest["status"] = "cleaned"
                manifest["cleaned_at"] = _now_iso()
                mpath.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            except (OSError, ValueError):
                log.debug("标记隔离清单清理状态失败（文件已进回收站）", exc_info=True)
        self._audit("file.trash_clean", "L2", "ok" if cleaned else "error",
                    f"清理到期隔离：{len(cleaned)} 个", {"cleaned": cleaned, "failed": failed})
        return {"ok": bool(cleaned) or not failed, "cleaned": len(cleaned),
                "failed": len(failed), "names": cleaned, "errors": failed,
                "message": f"清到系统回收站 {len(cleaned)} 个，失败 {len(failed)} 个"}

    # ---------- L1 压缩 ----------

    def archive(self, source_text: str | Path, dest_text: str | Path) -> dict[str, Any]:
        """把白名单内的单文件或目录压成 zip；不覆盖，可撤销。"""
        source = self.resolve(source_text)
        dest = self.resolve(dest_text)
        ok, why = self._allowed(source, "file.archive")
        if not ok:
            self._audit("file.archive", "L1", "denied", why, {"src": str(source)})
            return {"ok": False, "error": why}
        ok, why = self._allowed(dest, "file.archive")
        if not ok:
            self._audit("file.archive", "L1", "denied", why, {"dst": str(dest)})
            return {"ok": False, "error": why}
        if not source.exists():
            return {"ok": False, "error": "源不存在"}
        if source.is_symlink():
            return {"ok": False, "error": "链接/快捷方式不接"}
        if dest.suffix.lower() != ".zip":
            return {"ok": False, "error": "目标要 .zip 结尾"}
        if dest.exists():
            return {"ok": False, "error": "目标已存在，没覆盖"}
        if not dest.parent.is_dir():
            return {"ok": False, "error": "目标父目录不存在，先 /新建文件夹"}
        if not self.policy.check_path(dest.parent)[0]:
            return {"ok": False, "error": "目标父目录出了白名单"}
        if dest == source or (source.is_dir() and dest.is_relative_to(source)):
            return {"ok": False, "error": "目标不能在源目录里面"}

        candidates: list[Path] = []
        skipped = 0
        total = 0
        if source.is_file():
            try:
                total = int(source.stat().st_size)
            except OSError as exc:
                return {"ok": False, "error": f"读不到源文件大小：{exc}"}
            if total > MAX_BYTES:
                return {"ok": False, "error": f"源文件超过 {_size_text(MAX_BYTES)}，不分批压"}
            candidates = [source]
        elif source.is_dir():
            for path in sorted(source.rglob("*")):
                if not path.is_file() or path.is_symlink():
                    continue
                if any(part.lower() in SKIP_DIRS for part in path.parts):
                    continue
                if path.name.lower() in SKIP_NAMES:
                    continue
                if not self.policy.check_path(path)[0]:
                    skipped += 1
                    continue
                try:
                    size = int(path.stat().st_size)
                except OSError:
                    skipped += 1
                    continue
                if len(candidates) >= MAX_FILES:
                    return {"ok": False, "error": f"文件超过 {MAX_FILES} 个，分批压"}
                if total + size > MAX_BYTES:
                    return {"ok": False, "error": f"总大小超过 {_size_text(MAX_BYTES)}，分批压"}
                candidates.append(path)
                total += size
        else:
            return {"ok": False, "error": "源既不是文件也不是目录"}
        if not candidates:
            return {"ok": False, "error": "没有可压的文件"}

        try:
            free = shutil.disk_usage(dest.parent).free
        except OSError:
            free = 0
        if free < total + DISK_RESERVE:
            return {"ok": False, "error": f"目标磁盘余量不够（剩 {_size_text(free)}）"}

        task_id = _task_id()
        temp = dest.parent / f".{dest.name}.part-{task_id}"
        try:
            with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, compresslevel=6,
                                 strict_timestamps=False) as zf:
                for path in candidates:
                    if source.is_dir():
                        arcname = f"{source.name}/{path.relative_to(source).as_posix()}"
                    else:
                        arcname = path.name
                    zf.write(str(path), arcname)
            if dest.exists():
                raise FileExistsError("目标在压缩过程中出现了，不覆盖")
            os.replace(str(temp), str(dest))
        except (OSError, zipfile.BadZipFile, ValueError) as exc:
            try:
                if temp.exists():
                    temp.unlink()
            except OSError:
                log.debug("清理压缩临时文件失败", exc_info=True)
            self._audit("file.archive", "L1", "error", str(exc),
                        {"src": str(source), "dst": str(dest)}, task_id)
            return {"ok": False, "error": f"压缩失败：{exc}"}

        manifest = {
            "task_id": task_id, "created_at": _now_iso(), "kind": "archive",
            "ops": [{"op": "archive", "src": str(source), "dst": str(dest)}],
        }
        self._write_manifest(manifest)
        self._audit("file.archive", "L1", "ok", "压缩成 zip",
                    {"src": str(source), "dst": str(dest), "files": len(candidates),
                     "bytes": total, "skipped": skipped}, task_id)
        return {"ok": True, "task_id": task_id, "src": str(source), "dst": str(dest),
                "files": len(candidates), "bytes": total, "skipped": skipped}

    def render_archive_receipt(self, result: dict[str, Any]) -> str:
        if not result.get("ok"):
            return f"压缩没成——{friendly_error(result.get('error'))}。要换个地方再压吗？"
        count = human_count(result.get("files") or 0)
        dest_name = Path(str(result.get("dst") or "")).name or "压缩包"
        lines = [f"压缩好了——{count} 个文件都装进 {dest_name} 了。"]
        if result.get("skipped"):
            lines.append(f"有 {human_count(result.get('skipped'))} 个我没敢塞，怕出问题，先留在原处。")
        lines.append("想反悔跟我说 /撤销，我把它拆回去。")
        return "\n".join(lines)

    # ---------- 计划 ----------

    def plan_organize(self, root_name: str = "desktop",
                      dest_name: str = "大肥鱼归档") -> dict[str, Any]:
        roots = self._roots()
        root = roots.get(root_name)
        if root is None:
            return {"ok": False, "error": f"没有 {root_name} 根"}
        if not root.exists() or not root.is_dir():
            return {"ok": False, "error": f"{root_name} 不存在"}
        try:
            children = sorted(root.iterdir(), key=lambda p: p.name.casefold())
        except OSError as exc:
            return {"ok": False, "error": f"读目录失败：{exc}"}
        actions: list[dict[str, Any]] = []
        skipped: list[dict[str, str]] = []
        counts: dict[str, int] = {}
        dest_root = root / dest_name
        reserved: set[str] = set()
        now = datetime.now()
        month = now.strftime("%Y-%m")
        for child in children:
            name = child.name
            if name.lower() in SKIP_NAMES or name.startswith("."):
                skipped.append({"name": name, "why": "隐藏/系统文件"})
                continue
            if child.is_dir():
                skipped.append({"name": name, "why": "文件夹不动"})
                continue
            if child.is_symlink():
                skipped.append({"name": name, "why": "快捷方式/链接不动"})
                continue
            if child.suffix.lower() == ".lnk":
                skipped.append({"name": name, "why": "快捷方式不动"})
                continue
            if child.is_relative_to(dest_root):
                skipped.append({"name": name, "why": "已在归档目录"})
                continue
            if not self.policy.check_path(child)[0]:
                skipped.append({"name": name, "why": "不在白名单/敏感路径"})
                continue
            try:
                size = int(child.stat().st_size)
            except OSError:
                skipped.append({"name": name, "why": "读不到文件大小"})
                continue
            category = _category(name)
            target_dir = dest_root / month / category
            candidate = target_dir / name
            # 同一批里重名也要错开
            target = candidate
            index = 2
            while str(target).casefold() in reserved or target.exists():
                target = target_dir / f"{candidate.stem} ({index}){candidate.suffix}"
                index += 1
            reserved.add(str(target).casefold())
            counts[category] = counts.get(category, 0) + 1
            actions.append({
                "op": "move",
                "src": str(child),
                "dst": str(target),
                "name": name,
                "category": category,
                "size": size,
            })
        total = sum(item["size"] for item in actions)
        if len(actions) > MAX_FILES:
            return {"ok": False, "error": f"一次最多 {MAX_FILES} 个文件，这次 {len(actions)} 个，先分批"}
        if total > MAX_BYTES:
            return {"ok": False, "error": f"一次最多 {_size_text(MAX_BYTES)}，这次 {_size_text(total)}"}
        try:
            free = shutil.disk_usage(root).free
        except OSError:
            free = 0
        if actions and free < total * 2 + DISK_RESERVE:
            return {"ok": False, "error": f"磁盘余量不够（剩 {_size_text(free)}，需要约 {_size_text(total * 2)}）"}
        plan = {
            "ok": True,
            "kind": f"organize_{root_name}",
            "root_name": root_name,
            "root": str(root),
            "dest_root": str(dest_root),
            "month": month,
            "actions": actions,
            "skipped": skipped,
            "counts": counts,
            "total_bytes": total,
            "created_at": _now_iso(),
            "expires_at": (now + timedelta(minutes=5)).isoformat(timespec="seconds"),
            "task_id": _task_id(),
        }
        self._audit("file.organize_plan", "L0", "ok" if actions else "empty",
                    f"整理{root_name}计划：{len(actions)} 个文件",
                    {"root": str(root), "count": len(actions), "skipped": len(skipped)})
        return plan

    def render_plan(self, plan: dict[str, Any]) -> str:
        if not plan.get("ok"):
            return f"整理计划没生成——{friendly_error(plan.get('error'))}。"
        if not plan.get("actions"):
            return "这个目录已经很干净，没有要移动的文件。"
        root_label = {"desktop": "桌面", "downloads": "下载", "documents": "文档"}.get(
            str(plan.get("root_name") or ""), str(plan.get("root_name") or "这个目录"))
        counts = plan.get("counts", {}) or {}
        cat_text = "、".join(
            f"{name}{human_count(value)}个" for name, value in counts.items()
        ) or "还没分好类"
        skipped = plan.get("skipped", []) or []
        if skipped:
            skip_bits = "；".join(
                f"{x.get('name')}（{friendly_error(x.get('why'))}）"
                for x in skipped[:3]
            )
            skip_line = f"另外{human_count(len(skipped))}个我没敢动：{skip_bits}。"
        else:
            skip_line = ""
        lines = [
            f"{root_label}我扫了一遍，预演一下——{human_count(len(plan['actions']))}个文件能归位：{cat_text}，还没动文件。",
            f"一共{human_size(plan.get('total_bytes', 0))}，按月份和类型放进“大肥鱼归档”，文件夹、快捷方式和隐藏文件我不碰。",
            "重名我会加序号，不会删、不会盖、也不会改系统设置。" + skip_line,
            "想让我动手，说声“整”（或 /确认电脑）我就开工；不想动就说“算了”。",
        ]
        return "\n".join(lines)

    # ---------- L1 写 ----------

    def mkdir(self, path_text: str | Path) -> dict[str, Any]:
        target = self.resolve(path_text)
        ok, why = self._allowed(target, "file.mkdir")
        if not ok:
            self._audit("file.mkdir", "L1", "denied", why, {"path": str(target)})
            return {"ok": False, "error": why}
        if target.exists():
            return {"ok": False, "error": "目录已存在，没覆盖"}
        try:
            target.mkdir(parents=False, exist_ok=False)
        except OSError as exc:
            self._audit("file.mkdir", "L1", "error", str(exc), {"path": str(target)})
            return {"ok": False, "error": str(exc)}
        task_id = _task_id()
        manifest = {
            "task_id": task_id, "created_at": _now_iso(), "kind": "mkdir",
            "ops": [{"op": "mkdir", "path": str(target)}],
        }
        self._write_manifest(manifest)
        self._audit("file.mkdir", "L1", "ok", "新建目录", {"path": str(target)}, task_id)
        return {"ok": True, "path": str(target), "task_id": task_id}

    def write_text(self, path_text: str | Path, text: str) -> dict[str, Any]:
        """白名单内新建 UTF-8 文本文件；只新建，不覆盖已有文件。"""
        target = self.resolve(path_text)
        ok, why = self._allowed(target, "file.write")
        if not ok:
            self._audit("file.write", "L1", "denied", why,
                        {"path": str(target), "chars": len(str(text or ""))})
            return {"ok": False, "error": why}
        content = str(text or "")
        try:
            raw = content.encode("utf-8")
        except UnicodeEncodeError as exc:
            self._audit("file.write", "L1", "error", str(exc), {"path": str(target)})
            return {"ok": False, "error": "内容不是合法 UTF-8 文本"}
        if len(raw) > MAX_WRITE_BYTES:
            self._audit("file.write", "L1", "denied", "内容超过 2MB",
                        {"path": str(target), "bytes": len(raw)})
            return {"ok": False, "error": "内容超过 2MB，不写"}
        if target.is_symlink():
            self._audit("file.write", "L1", "denied", "链接/快捷方式不接",
                        {"path": str(target)})
            return {"ok": False, "error": "链接/快捷方式不接"}
        if target.exists():
            self._audit("file.write", "L1", "denied", "目标已存在，不覆盖",
                        {"path": str(target)})
            return {"ok": False, "error": "目标已存在，不覆盖；先换文件名或先隔离原文件"}
        if not target.parent.is_dir():
            self._audit("file.write", "L1", "error", "父目录不存在", {"path": str(target)})
            return {"ok": False, "error": "父目录不存在，先建目录"}
        try:
            target.write_text(content, encoding="utf-8")
        except OSError as exc:
            self._audit("file.write", "L1", "error", str(exc), {"path": str(target)})
            return {"ok": False, "error": str(exc)}
        self._audit("file.write", "L1", "ok", "新建文本文件",
                    {"path": str(target), "bytes": len(raw)})
        return {"ok": True, "path": str(target), "bytes": len(raw), "message": f"写好了 {target.name}"}

    def append_text(self, path_text: str | Path, text: str) -> dict[str, Any]:
        """向白名单内已有 UTF-8 文本追加内容；追加前做快照，可 /撤销。"""
        target = self.resolve(path_text)
        ok, why = self._allowed(target, "file.append")
        if not ok:
            self._audit("file.append", "L1", "denied", why,
                        {"path": str(target), "chars": len(str(text or ""))})
            return {"ok": False, "error": why}
        content = str(text or "")
        if not content:
            return {"ok": False, "error": "没内容可追加"}
        try:
            raw = content.encode("utf-8")
        except UnicodeEncodeError as exc:
            self._audit("file.append", "L1", "error", str(exc), {"path": str(target)})
            return {"ok": False, "error": "内容不是合法 UTF-8 文本"}
        if target.is_symlink():
            self._audit("file.append", "L1", "denied", "链接/快捷方式不接",
                        {"path": str(target)})
            return {"ok": False, "error": "链接/快捷方式不接"}
        if not target.is_file():
            self._audit("file.append", "L1", "denied", "只接已有文本文件",
                        {"path": str(target)})
            return {"ok": False, "error": "只接已有文本文件；先新建，或换路径"}
        try:
            old_raw = target.read_bytes()
        except OSError as exc:
            self._audit("file.append", "L1", "error", str(exc), {"path": str(target)})
            return {"ok": False, "error": str(exc)}
        if len(old_raw) > MAX_APPEND_BYTES or len(old_raw) + len(raw) > MAX_APPEND_BYTES:
            self._audit("file.append", "L1", "denied", "追加后超过 2MB",
                        {"path": str(target), "bytes": len(old_raw) + len(raw)})
            return {"ok": False, "error": "追加后超过 2MB，不写"}
        try:
            old_raw.decode("utf-8")
        except UnicodeDecodeError:
            self._audit("file.append", "L1", "denied", "不是 UTF-8 文本",
                        {"path": str(target)})
            return {"ok": False, "error": "不是 UTF-8 文本，不追加"}
        task_id = _task_id()
        backup = self.backup_dir / task_id / target.name
        try:
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup)
            before_sha = _sha256(target)
            with target.open("ab") as handle:
                handle.write(raw)
                handle.flush()
            after_sha = _sha256(target)
        except OSError as exc:
            self._audit("file.append", "L1", "error", str(exc),
                        {"path": str(target), "task_id": task_id})
            return {"ok": False, "error": str(exc)}
        manifest = {
            "task_id": task_id, "created_at": _now_iso(), "kind": "append",
            "ops": [{"op": "append", "path": str(target), "backup": str(backup),
                     "before_sha256": before_sha, "after_sha256": after_sha,
                     "bytes": len(raw)}],
        }
        self._write_manifest(manifest)
        self._audit("file.append", "L1", "ok", "追加文本",
                    {"path": str(target), "bytes": len(raw)}, task_id)
        return {"ok": True, "path": str(target), "bytes": len(raw),
                "task_id": task_id, "message": f"追加好了 {target.name}"}

    def overwrite_text(self, path_text: str | Path, text: str) -> dict[str, Any]:
        """覆盖白名单内已有 UTF-8 文本；先备份旧版本，撤销只恢复未被后续改过的文件。"""
        target = self.resolve(path_text)
        ok, why = self._allowed(target, "file.overwrite")
        if not ok:
            self._audit("file.overwrite", "L1", "denied", why,
                        {"path": str(target), "chars": len(str(text or ""))})
            return {"ok": False, "error": why}
        content = str(text or "")
        try:
            raw = content.encode("utf-8")
        except UnicodeEncodeError as exc:
            self._audit("file.overwrite", "L1", "error", str(exc), {"path": str(target)})
            return {"ok": False, "error": "内容不是合法 UTF-8 文本"}
        if len(raw) > MAX_OVERWRITE_BYTES:
            self._audit("file.overwrite", "L1", "denied", "内容超过 2MB",
                        {"path": str(target), "bytes": len(raw)})
            return {"ok": False, "error": "内容超过 2MB，不写"}
        if target.is_symlink():
            self._audit("file.overwrite", "L1", "denied", "链接/快捷方式不接",
                        {"path": str(target)})
            return {"ok": False, "error": "链接/快捷方式不接"}
        if not target.is_file():
            self._audit("file.overwrite", "L1", "denied", "只接已有文本文件",
                        {"path": str(target)})
            return {"ok": False, "error": "只接已有文本文件；先新建，或换路径"}
        try:
            old_raw = target.read_bytes()
        except OSError as exc:
            self._audit("file.overwrite", "L1", "error", str(exc), {"path": str(target)})
            return {"ok": False, "error": str(exc)}
        if len(old_raw) > MAX_OVERWRITE_BYTES:
            self._audit("file.overwrite", "L1", "denied", "原文件超过 2MB",
                        {"path": str(target), "bytes": len(old_raw)})
            return {"ok": False, "error": "原文件超过 2MB，不覆盖"}
        try:
            old_raw.decode("utf-8")
        except UnicodeDecodeError:
            self._audit("file.overwrite", "L1", "denied", "不是 UTF-8 文本",
                        {"path": str(target)})
            return {"ok": False, "error": "不是 UTF-8 文本，不覆盖"}
        task_id = _task_id()
        backup = self.backup_dir / task_id / target.name
        try:
            backup.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup)
            before_sha = _sha256(target)
            with target.open("wb") as handle:
                handle.write(raw)
                handle.flush()
            after_sha = _sha256(target)
        except OSError as exc:
            try:
                if backup.is_file():
                    shutil.copy2(backup, target)
            except OSError:
                log.debug("覆盖失败后回滚旧版本也失败", exc_info=True)
            self._audit("file.overwrite", "L1", "error", str(exc),
                        {"path": str(target), "task_id": task_id})
            return {"ok": False, "error": str(exc)}
        manifest = {
            "task_id": task_id, "created_at": _now_iso(), "kind": "overwrite",
            "ops": [{"op": "overwrite", "path": str(target), "backup": str(backup),
                     "before_sha256": before_sha, "after_sha256": after_sha,
                     "bytes": len(raw)}],
        }
        self._write_manifest(manifest)
        self._audit("file.overwrite", "L1", "ok", "覆盖文本",
                    {"path": str(target), "bytes": len(raw)}, task_id)
        return {"ok": True, "path": str(target), "bytes": len(raw),
                "task_id": task_id, "message": f"覆盖好了 {target.name}"}

    def copy(self, src_text: str | Path, dst_text: str | Path) -> dict[str, Any]:
        src = self.resolve(src_text)
        dst = self.resolve(dst_text)
        if src.is_symlink():
            self._audit("file.copy", "L1", "denied", "链接/快捷方式源不接",
                        {"src": str(src), "dst": str(dst)})
            return {"ok": False, "error": "链接/快捷方式源不接"}
        for path, cap in ((src, "file.copy"), (dst, "file.copy")):
            ok, why = self._allowed(path, cap)
            if not ok:
                self._audit("file.copy", "L1", "denied", why, {"src": str(src), "dst": str(dst)})
                return {"ok": False, "error": why}
        real_src = src.resolve(strict=False)
        if real_src != src:
            ok, why = self.policy.check_path(real_src)
            if not ok:
                self._audit("file.copy", "L1", "denied", why,
                            {"src": str(src), "real_src": str(real_src), "dst": str(dst)})
                return {"ok": False, "error": why}
        if not src.is_file() and not src.is_dir():
            return {"ok": False, "error": "复制只接文件或目录"}
        if src.is_dir() and _tree_has_symlink(src):
            return {"ok": False, "error": "目录里有链接/快捷方式，不整树复制"}
        if dst.exists():
            return {"ok": False, "error": "目标已存在，没覆盖"}
        if not dst.parent.exists():
            return {"ok": False, "error": "目标父目录不存在，先建目录"}
        try:
            free = shutil.disk_usage(dst.parent).free
            size = _tree_size(src) if src.is_dir() else src.stat().st_size
            if free < size * 2 + DISK_RESERVE:
                return {"ok": False, "error": "磁盘余量不够"}
            if src.is_dir():
                shutil.copytree(src, dst, symlinks=False)
            else:
                shutil.copy2(src, dst)
        except OSError as exc:
            self._audit("file.copy", "L1", "error", str(exc), {"src": str(src), "dst": str(dst)})
            return {"ok": False, "error": str(exc)}
        task_id = _task_id()
        manifest = {
            "task_id": task_id, "created_at": _now_iso(), "kind": "copy",
            "ops": [{"op": "copy", "src": str(src), "dst": str(dst),
                     "sha256": "" if src.is_dir() else _sha256(dst),
                     "tree": src.is_dir()}],
        }
        self._write_manifest(manifest)
        self._audit("file.copy", "L1", "ok", "复制文件", {"src": str(src), "dst": str(dst)}, task_id)
        return {"ok": True, "src": str(src), "dst": str(dst), "task_id": task_id}

    def move(self, src_text: str | Path, dst_text: str | Path) -> dict[str, Any]:
        src = self.resolve(src_text)
        dst = self.resolve(dst_text)
        ok, why, task_id = self._move_one(src, dst, task_id="")
        return {"ok": ok, "src": str(src), "dst": str(dst), "task_id": task_id,
                "error": "" if ok else why}

    def rename(self, path_text: str | Path, new_name: str) -> dict[str, Any]:
        src = self.resolve(path_text)
        name = str(new_name or "").strip()
        if not name or any(ch in name for ch in "\\/:*?\"<>|"):
            return {"ok": False, "error": "新名字不合法"}
        dst = src.with_name(name)
        ok, why, task_id = self._move_one(src, dst, task_id="", cap="file.rename")
        return {"ok": ok, "src": str(src), "dst": str(dst), "task_id": task_id,
                "error": "" if ok else why}

    def _move_one(self, src: Path, dst: Path, task_id: str,
                  cap: str = "file.move") -> tuple[bool, str, str]:
        for path in (src, dst):
            ok, why = self._allowed(path, cap)
            if not ok:
                self._audit(cap, "L1", "denied", why, {"src": str(src), "dst": str(dst)}, task_id)
                return False, why, ""
        if not src.is_file() and not src.is_dir():
            return False, "移动只接文件或目录", ""
        if src.is_symlink():
            return False, "链接/快捷方式源不接", ""
        if src.is_dir() and _tree_has_symlink(src):
            return False, "目录里有链接/快捷方式，不整树移动", ""
        if dst.exists():
            return False, "目标已存在，没覆盖", ""
        if src.drive.lower() != dst.drive.lower():
            return False, "跨盘移动需要复制+删除，属 L2，暂不接", ""
        created_dir = False
        try:
            if not dst.parent.exists():
                dst.parent.mkdir(parents=True, exist_ok=False)
                created_dir = True
            shutil.move(str(src), str(dst))
        except OSError as exc:
            self._audit(cap, "L1", "error", str(exc), {"src": str(src), "dst": str(dst)}, task_id)
            return False, str(exc), ""
        self._audit(cap, "L1", "ok",
                    "重命名文件" if cap == "file.rename" else "移动文件",
                    {"src": str(src), "dst": str(dst)}, task_id)
        if not task_id:
            # 单次 move/rename 也留一条 manifest，便于 /撤销
            task_id = _task_id()
            manifest = {
                "task_id": task_id, "created_at": _now_iso(),
                "kind": "rename" if cap == "file.rename" else "move",
                "ops": [{"op": "rename" if cap == "file.rename" else "move",
                         "src": str(src), "dst": str(dst)}],
                "created_dirs": [str(dst.parent)] if created_dir else [],
            }
            self._write_manifest(manifest)
        return True, "", task_id

    # ---------- 执行计划 / 撤销 ----------

    def execute_plan(self, plan: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(plan, dict) or not plan.get("ok"):
            return {"ok": False, "error": "计划无效"}
        actions = plan.get("actions") or []
        if not actions:
            return {"ok": False, "error": "计划里没有动作"}
        task_id = str(plan.get("task_id") or _task_id())
        ops: list[dict[str, Any]] = []
        created_dirs: list[str] = []
        moved = 0
        skipped: list[dict[str, str]] = []
        failed: list[dict[str, str]] = []
        for action in actions:
            src = Path(str(action.get("src") or ""))
            dst = Path(str(action.get("dst") or ""))
            if not src.exists():
                skipped.append({"name": src.name, "why": "源文件已不在了"})
                continue
            if dst.exists():
                skipped.append({"name": src.name, "why": "目标已存在，没覆盖"})
                continue
            if not self._allowed(src, "file.move")[0]:
                skipped.append({"name": src.name, "why": "源文件不在白名单"})
                continue
            if not self._allowed(dst, "file.move")[0]:
                skipped.append({"name": src.name, "why": "目标不在白名单"})
                continue
            if src.drive.lower() != dst.drive.lower():
                skipped.append({"name": src.name, "why": "跨盘移动属 L2，跳过"})
                continue
            try:
                if not dst.parent.exists():
                    dst.parent.mkdir(parents=True, exist_ok=False)
                    created_dirs.append(str(dst.parent))
                shutil.move(str(src), str(dst))
                moved += 1
                ops.append({"op": "move", "src": str(src), "dst": str(dst)})
                self._audit("file.move", "L1", "ok", "整理移动", {"src": str(src), "dst": str(dst)}, task_id)
            except OSError as exc:
                failed.append({"name": src.name, "why": str(exc)})
                self._audit("file.move", "L1", "error", str(exc), {"src": str(src), "dst": str(dst)}, task_id)
                break  # 失败即停
        manifest = {
            "task_id": task_id,
            "created_at": _now_iso(),
            "kind": str(plan.get("kind") or "organize"),
            "plan": {"root": plan.get("root"), "dest_root": plan.get("dest_root"), "month": plan.get("month")},
            "ops": ops,
            "created_dirs": created_dirs,
            "skipped": skipped,
            "failed": failed,
            "status": "done" if not failed else "partial",
        }
        self._write_manifest(manifest)
        # 真核对：目标在、源已不在；核对失败时回执不许说“我核过”。
        verify_bad: list[dict[str, str]] = []
        for op in ops:
            src = Path(str(op.get("src") or ""))
            dst = Path(str(op.get("dst") or ""))
            if not dst.exists() or src.exists():
                verify_bad.append({"name": src.name, "why": "落点没核上"})
        verified = bool(ops) and not verify_bad
        ok = moved > 0 and not failed
        return {
            "ok": ok, "task_id": task_id, "moved": moved,
            "skipped": skipped, "failed": failed,
            "created_dirs": created_dirs, "manifest": str(self._manifest_path(task_id)),
            "verified": verified, "verify_failed": verify_bad,
        }

    def render_receipt(self, result: dict[str, Any]) -> str:
        moved = int(result.get("moved") or 0)
        if not result.get("ok") and moved <= 0:
            return f"没做成——{friendly_error(result.get('error'))}。要不要我换个方式再试？"
        lines = [f"做完了——整理了{human_count(moved)}个文件。"]
        skipped = result.get("skipped") or []
        failed = result.get("failed") or []
        if skipped:
            lines.append(f"有{human_count(len(skipped))}个我没敢动，怕弄乱。")
        if failed:
            lines.append("卡住的：" + "；".join(
                f"{x.get('name')}（{friendly_error(x.get('why'))}）" for x in failed[:3]))
        if result.get("verified") is True:
            lines.append("我核过一遍，该在的都在，原来的位置也腾出来了；想反悔跟我说 /撤销。")
        else:
            lines.append("我按清单动手了，但落点还没敢说全对上；想反悔跟我说 /撤销。")
        return "\n".join(lines)

    def last_task_id(self) -> str:
        """最近一次可撤销文件任务的 id；工具层直接调用也能被 /撤销 找到。"""
        try:
            pointer = self.manifest_dir / "last.json"
            return str(json.loads(pointer.read_text(encoding="utf-8")).get("task_id") or "")
        except (OSError, ValueError):
            return ""

    def undo(self, task_id: str = "") -> dict[str, Any]:
        task_id = str(task_id or "").strip()
        if not task_id:
            pointer = self.manifest_dir / "last.json"
            try:
                task_id = str(json.loads(pointer.read_text(encoding="utf-8")).get("task_id") or "")
            except (OSError, ValueError):
                task_id = ""
        if not task_id:
            return {"ok": False, "error": "没有可撤销的任务"}
        path = self._manifest_path(task_id)
        if not path.exists():
            return {"ok": False, "error": "找不到这个任务的清单"}
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": f"清单读不了：{exc}"}
        ops = manifest.get("ops") or []
        if not ops:
            return {"ok": False, "error": "这个任务没有可撤销的文件动作"}
        done: list[str] = []
        skipped: list[dict[str, str]] = []
        for op in reversed(ops):
            kind = str(op.get("op") or "")
            if kind in ("move", "rename"):
                src = Path(str(op.get("src") or ""))
                dst = Path(str(op.get("dst") or ""))
                if not dst.exists():
                    skipped.append({"name": dst.name, "why": "目标已经不在了"})
                    continue
                if not self.policy.check_path(src)[0] or not self.policy.check_path(dst)[0]:
                    skipped.append({"name": dst.name, "why": "路径出了白名单"})
                    continue
                if src.exists():
                    skipped.append({"name": src.name, "why": "原位置已有同名文件，没覆盖"})
                    continue
                try:
                    src.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dst), str(src))
                    done.append(src.name)
                except OSError as exc:
                    skipped.append({"name": dst.name, "why": str(exc)})
            elif kind == "mkdir":
                target = Path(str(op.get("path") or ""))
                if not self.policy.check_path(target)[0]:
                    skipped.append({"name": target.name, "why": "路径出了白名单"})
                    continue
                try:
                    if target.exists() and target.is_dir() and not any(target.iterdir()):
                        target.rmdir()
                        done.append(target.name)
                    else:
                        skipped.append({"name": target.name, "why": "目录不空或已不在"})
                except OSError as exc:
                    skipped.append({"name": target.name, "why": str(exc)})
            elif kind == "copy":
                dst = Path(str(op.get("dst") or ""))
                if not dst.exists():
                    skipped.append({"name": dst.name, "why": "副本已经不在了"})
                    continue
                if not self.policy.check_path(dst)[0]:
                    skipped.append({"name": dst.name, "why": "路径出了白名单"})
                    continue
                quarantine = self.trash_dir / "undo" / task_id
                try:
                    quarantine.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dst), str(quarantine / dst.name))
                    done.append(dst.name)
                except OSError as exc:
                    skipped.append({"name": dst.name, "why": str(exc)})
            elif kind == "archive":
                dst = Path(str(op.get("dst") or ""))
                if not dst.exists():
                    skipped.append({"name": dst.name, "why": "压缩包已经不在了"})
                    continue
                if not self.policy.check_path(dst)[0]:
                    skipped.append({"name": dst.name, "why": "路径出了白名单"})
                    continue
                quarantine = self.trash_dir / "undo" / task_id
                try:
                    quarantine.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dst), str(quarantine / dst.name))
                    done.append(dst.name)
                except OSError as exc:
                    skipped.append({"name": dst.name, "why": str(exc)})
            elif kind == "append":
                target = Path(str(op.get("path") or ""))
                backup = Path(str(op.get("backup") or ""))
                if not target.is_file():
                    skipped.append({"name": target.name, "why": "文件已经不在了"})
                    continue
                if not backup.is_file():
                    skipped.append({"name": target.name, "why": "追加快照已经不在了"})
                    continue
                if not self.policy.check_path(target)[0]:
                    skipped.append({"name": target.name, "why": "路径出了白名单"})
                    continue
                try:
                    if _sha256(target) != str(op.get("after_sha256") or ""):
                        skipped.append({"name": target.name, "why": "追加后又改过，没覆盖"})
                        continue
                    shutil.copy2(backup, target)
                    done.append(target.name)
                except OSError as exc:
                    skipped.append({"name": target.name, "why": str(exc)})
            elif kind == "overwrite":
                target = Path(str(op.get("path") or ""))
                backup = Path(str(op.get("backup") or ""))
                if not target.is_file():
                    skipped.append({"name": target.name, "why": "文件已经不在了"})
                    continue
                if not backup.is_file():
                    skipped.append({"name": target.name, "why": "覆盖快照已经不在了"})
                    continue
                if not self.policy.check_path(target)[0]:
                    skipped.append({"name": target.name, "why": "路径出了白名单"})
                    continue
                try:
                    if _sha256(target) != str(op.get("after_sha256") or ""):
                        skipped.append({"name": target.name, "why": "覆盖后又改过，没覆盖"})
                        continue
                    shutil.copy2(backup, target)
                    done.append(target.name)
                except OSError as exc:
                    skipped.append({"name": target.name, "why": str(exc)})
            elif kind == "trash":
                src = Path(str(op.get("src") or ""))
                dst = Path(str(op.get("dst") or ""))
                if not dst.exists():
                    skipped.append({"name": dst.name, "why": "隔离区里已经不在了"})
                    continue
                if src.exists():
                    skipped.append({"name": src.name, "why": "原位置已有同名文件，没覆盖"})
                    continue
                if not self.policy.check_path(src)[0]:
                    skipped.append({"name": src.name, "why": "原路径出了白名单"})
                    continue
                try:
                    src.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dst), str(src))
                    done.append(src.name)
                    for parent in (dst.parent, dst.parent.parent):
                        try:
                            if parent.exists() and parent.is_dir() and not any(parent.iterdir()):
                                parent.rmdir()
                        except OSError:
                            log.debug("清理空隔离目录失败（不影响恢复）", exc_info=True)
                except OSError as exc:
                    skipped.append({"name": src.name, "why": str(exc)})
        # 只删本次自己建的空目录，非空绝不碰
        for dir_text in reversed(manifest.get("created_dirs") or []):
            directory = Path(str(dir_text))
            try:
                if directory.exists() and directory.is_dir() and not any(directory.iterdir()):
                    directory.rmdir()
            except OSError:
                continue
        manifest["status"] = "undo_partial" if skipped else "undo"
        manifest["undo_at"] = _now_iso()
        self._write_manifest(manifest)
        self._audit("file.undo", "L1", "ok" if done else "skipped",
                    f"撤销 {task_id}：{len(done)} 个", {"task_id": task_id, "done": done, "skipped": skipped}, task_id)
        return {"ok": bool(done), "task_id": task_id, "done": done, "skipped": skipped}

    # ---------- manifest ----------

    def _manifest_path(self, task_id: str) -> Path:
        return self.manifest_dir / f"{task_id}.json"

    def _write_manifest(self, manifest: dict[str, Any]) -> Path:
        task_id = str(manifest.get("task_id") or _task_id())
        manifest["task_id"] = task_id
        path = self._manifest_path(task_id)
        path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        pointer = self.manifest_dir / "last.json"
        pointer.write_text(json.dumps({"task_id": task_id, "path": str(path)}, ensure_ascii=False, indent=2),
                            encoding="utf-8")
        return path
