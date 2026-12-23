# -*- coding: utf-8 -*-
"""电脑权限骨架（2026-11-18，v0.2 第一段）。

这一版只做三件事：
1. 能力 → 层级（读 `pc_registry`）；
2. 路径 → 是否在白名单根内；
3. 当前配置允许到哪一级。

它**不执行**任何文件动作；实际的 L1 文件动作在 `pc_fileops`，必须先经过：
`pc_policy.can(cap, path)` → `pc_journal.record()` → 执行 → 再记结果。
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

from . import pc_auth, pc_registry

log = logging.getLogger(__name__)

LEVELS: dict[str, str] = {
    "L0": "只读：看世界、看审计、看指标，不需要确认",
    "L1": "可逆：白名单内新建/复制/移动/重命名，可撤销",
    "L2": "破坏可恢复：需要确认的破坏性动作；当前文件层没有 L2 动作",
    "L3": "系统级：服务、注册表、计划任务、驱动、防火墙，默认关闭",
    "L4": "完全托管：桌面输入/任意命令/系统写操作；仅主人显式开启，全部审计，永久删除/密码/支付不接",
}

# 这些目录/文件名一律不碰，哪怕它在白名单根下面。
SENSITIVE_PARTS = (
    ".ssh", ".gnupg", "appdata", "login data", "cookies", "passwords",
    "wallet", "wechat files", "wechat", "xwechat", "nt_qq", "nt_qq_temp",
    "nt_msg", "msg.db", "tencent files", "tencent", "keychain",
    "credential", "credentials", "id_rsa", "id_ed25519",
    ".env", "secrets.json", "credentials.json",
)

# 命门：这些路径写死在代码里，优先级高于 roots，不读 config，也不认 allow_*。
SELF_PROTECT_NAMES = (".git", "data", "config.json", "persona.json", "tests")
# 回滚命门：Documents 下的整机备份目录，绝对路径保护，避免被整理/隔离/压缩走。
SELF_PROTECT_PATHS = (Path.home() / "Documents" / "大肥鱼备份",)

DEFAULT_ROOT_NAMES = ("desktop", "downloads", "documents", "pictures", "videos", "project")


def _default_roots(project_root: Path | None = None) -> dict[str, Path]:
    home = Path.home()
    return {
        "desktop": home / "Desktop",
        "downloads": home / "Downloads",
        "documents": home / "Documents",
        "pictures": home / "Pictures",
        "videos": home / "Videos",
        "project": Path(project_root) if project_root else Path.cwd(),
    }


class PcPolicy:
    """权限判断器。构造便宜，可每个 Brain 一个。"""

    def __init__(self, cfg: Any, project_root: Path | None = None,
                 owner_auth: dict[str, Any] | None = None,
                 data_dir: str | Path | None = None):
        self.cfg = cfg
        self.project_root = Path(project_root) if project_root else Path.cwd()
        self._defaults = _default_roots(self.project_root)
        self._data_dir = self._resolve_data_dir(data_dir)
        self._owner_auth = owner_auth if isinstance(owner_auth, dict) else pc_auth.load(self._data_dir)

    def _resolve_data_dir(self, data_dir: str | Path | None) -> Path:
        if data_dir:
            return Path(data_dir).expanduser()
        try:
            return Path(self.cfg.data_dir)
        except (AttributeError, TypeError, ValueError):  # silent-ok: 配置缺失时退回 bot.data_dir
            pass
        try:
            configured = self.cfg.get("bot.data_dir", "data")
        except AttributeError:
            configured = "data"
        path = Path(str(configured or "data")).expanduser()
        return path if path.is_absolute() else self.project_root / path


    def _config(self) -> dict[str, Any]:
        node = self.cfg.get("bot.pc", {}) or {}
        return node if isinstance(node, dict) else {}

    def enabled(self) -> bool:
        return bool(self._config().get("enabled", True))

    def roots(self) -> dict[str, Path]:
        """当前启用的白名单根。配置里 `bot.pc.roots` 可关掉某个根。"""
        raw = self._config().get("roots", {})
        roots = dict(self._defaults)
        if isinstance(raw, dict):
            for name, path in raw.items():
                key = str(name).strip().lower()
                if key not in roots:
                    continue
                if isinstance(path, str) and path.strip():
                    roots[key] = Path(path).expanduser()
                # false 表示关掉；true/缺省表示用默认路径
                if path is False:
                    roots.pop(key, None)
        elif isinstance(raw, list):
            # 也允许直接给路径列表；只保留真实存在的目录名
            roots = {
                str(Path(item).expanduser().name or "").lower() or f"root{i}": Path(item).expanduser()
                for i, item in enumerate(raw)
                if str(item).strip()
            }
        return roots

    def require_owner_auth(self) -> bool:
        return bool(self._config().get("require_owner_auth", False))

    def owner_authorized(self, level: str) -> bool:
        """L3/L4 的 owner 授权校验；未启用 require_owner_auth 时保持旧行为。"""
        if not self.require_owner_auth():
            return True
        auth = self._owner_auth or {}
        if not bool(auth.get("valid")):
            return False
        if str(level).upper() not in {str(x).upper() for x in (auth.get("levels") or [])}:
            return False
        configured = ""
        try:
            configured = str(self.cfg.get("bot.owner_qq", "") or "").strip()
        except AttributeError:  # silent-ok: 测试桩没有 get，按无 owner 处理
            pass
        return not configured or str(auth.get("owner_qq") or "") == configured

    def owner_auth_status(self) -> str:
        if not self.require_owner_auth():
            return "owner 授权：未启用（只认 config 的 allow_l*）"
        auth = self._owner_auth or {}
        if not auth.get("present"):
            return "owner 授权：缺失（L3/L4 被锁）"
        if not auth.get("valid"):
            return f"owner 授权：无效（{auth.get('reason') or '未知原因'}）"
        owner = pc_auth.masked_owner(auth.get("owner_qq"))
        return (f"owner 授权：有效至 {auth.get('expires_at')}，"
                f"主人 {owner}，层级 {'/'.join(auth.get('levels') or [])}")

    def allowed_levels(self) -> set[str]:
        cfg = self._config()
        allowed = {"L0"}
        # L1 要主人在 bot.pc.allow_l1 明确打开；L2 隔离还要 allow_l2 且每次确认。
        if bool(cfg.get("allow_l1", False)):
            allowed.add("L1")
        if bool(cfg.get("allow_l2", False)):
            allowed.add("L2")
        if bool(cfg.get("allow_l3", False)) and self.owner_authorized("L3"):
            allowed.add("L3")
        # L4 完全托管：必须 allow_l4 显式开启，且 owner 授权有效；没开就仍然拒绝。
        if bool(cfg.get("allow_l4", False)) and self.owner_authorized("L4"):
            allowed.add("L4")
        return allowed

    def level_of(self, cap: str) -> str:
        item = pc_registry.get(cap)
        return str((item or {}).get("level") or "L4").upper()

    def can(self, cap: str, need_confirm: bool = False) -> tuple[bool, str]:
        item = pc_registry.get(cap)
        if not item:
            return False, f"未知能力：{cap}"
        level = self.level_of(cap)
        if level not in self.allowed_levels():
            return False, f"{level} 未开启（{LEVELS.get(level, '')}）"
        if need_confirm and level in ("L2", "L3", "L4"):
            return False, f"{level} 需要主人确认后才执行"
        return True, "允许"

    def _self_protected(self, target: Path) -> str:
        """命门判定：项目自身永远不可被文件管家操作；不读 config，不认 allow_*。"""
        hot = [self.project_root]
        hot.extend(self.project_root / name for name in SELF_PROTECT_NAMES)
        hot.extend(SELF_PROTECT_PATHS)
        for path in hot:
            try:
                protected = Path(path).expanduser().resolve(strict=False)
            except (OSError, ValueError):
                continue
            if target == protected or target.is_relative_to(protected):
                return f"受保护路径：{protected.name or protected}"
        return ""

    def _hardlink_protected(self, target: Path) -> str:
        """硬链接绕过：is_symlink/resolve 都看不出，必须按文件身份比同一 inode。"""
        try:
            if not target.is_file():
                return ""
        except OSError:
            return ""
        hot = [self.project_root / name for name in SELF_PROTECT_NAMES]
        hot.append(self.project_root / ".env")
        hot.extend(SELF_PROTECT_PATHS)
        for path in hot:
            try:
                candidate = Path(path).expanduser()
                if not candidate.is_file():
                    continue
                if os.path.samefile(target, candidate):
                    return f"受保护文件（硬链接）：{candidate.name}"
            except (OSError, ValueError):
                continue
        return ""

    def check_path(self, path: str | Path, roots: dict[str, Path] | None = None) -> tuple[bool, str]:
        """路径必须在某个白名单根内，且不含敏感目录名。"""
        try:
            target = Path(path).expanduser().resolve(strict=False)
        except (OSError, ValueError) as exc:
            return False, f"路径无法解析：{exc}"
        protected = self._self_protected(target)
        if protected:
            return False, protected
        hardlinked = self._hardlink_protected(target)
        if hardlinked:
            return False, hardlinked
        names = {part.lower() for part in target.parts}
        names.add(target.name.lower())
        for bad in SENSITIVE_PARTS:
            if any(bad in part for part in names):
                return False, f"路径含敏感目录：{bad}"
        for name, root in (roots or self.roots()).items():
            try:
                root_r = Path(root).expanduser().resolve(strict=False)
            except (OSError, ValueError):
                continue
            if target == root_r or target.is_relative_to(root_r):
                return True, f"在 {name} 根内"
        return False, "不在白名单根内"

    def describe(self) -> str:
        """给 `/权限` 或提示词用的短清单。"""
        levels = self.allowed_levels()
        lines = [
            f"当前允许：{' / '.join(sorted(levels))}。",
            self.owner_auth_status(),
            "L4 只在主人显式开启 allow_l4 后生效；永久删除、密码、支付和绕过权限仍不接。",
            "自身保护：项目目录 / .git / data / config.json / persona.json / tests / "
            "Documents 下的大肥鱼备份（最高优先级，不读 config，不认 allow_*）。",
        ]
        for name, root in self.roots().items():
            lines.append(f"- {name}: {root}")
        lines.append("能力：")
        for item in pc_registry.all():
            mark = "✓" if item["level"] in levels else "×"
            lines.append(f"{mark} {item['id']} [{item['level']}] {item['title']}")
        return "\n".join(lines)

    def summary(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled(),
            "allowed": sorted(self.allowed_levels()),
            "roots": {name: str(path) for name, path in self.roots().items()},
            "owner_auth": {
                "required": self.require_owner_auth(),
                "present": bool((self._owner_auth or {}).get("present")),
                "valid": bool((self._owner_auth or {}).get("valid")),
                "levels": list((self._owner_auth or {}).get("levels") or []),
                "expires_at": (self._owner_auth or {}).get("expires_at"),
            },
            "caps": pc_registry.summarize(),
        }
