"""能力卡（Skill）：一个能力 = 一个目录里的 `skill.json`。

她的能力原来硬编码在 91 个模块里，想给她加个"记得哪些 UP 主在等更新"就得动主代码。
能力卡把这件事变成 **新建目录 → 跑自检 → 挂载/卸载**，她的自我改造只碰 `skills/`。

    skills/bili-follow/skill.json
    {
      "id": "bili-follow", "name": "B站追更", "desc": "她记得哪些 UP 主在等更新",
      "version": 1, "enabled": true,
      "modes": ["chat", "group"],
      "when": {"keywords": ["追更", "更新了", "UP主", "B站"], "min_hits": 1},
      "prompt": "【追更】你记得……",
      "tools": ["bili_notes"],
      "config": {}
    }

接线（只读，不需要改这里）：

    kit = SkillKit(ROOT / "skills")
    block = kit.assemble(query, mode="chat")      # 没命中返回 ""
    system = build_system_prompt(..., extra=block)

纯标准库，不引新依赖；json 坏掉只标 broken，不让她的主流程炸。
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

SPEC_NAME = "skill.json"
ID_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
ID_RE = re.compile(ID_PATTERN)
ID_MAX = 48
DEFAULT_MODES: tuple[str, ...] = ("chat",)
KNOWN_MODES: tuple[str, ...] = ("chat", "group", "proxy", "guest", "proactive", "reflect")
# 这些场景就是"跟她聊天"，按 chat 算；group 完全独立（群里的卡不进私聊）
MODE_ALIASES: dict[str, str] = {"private": "chat", "proactive": "chat"}
PROMPT_MIN = 20
PROMPT_MAX = 800
SEP = "\n\n"


def _norm(text: Any) -> str:
    """比对用的归一化：去空白 + 小写（中英混写、'UP 主'/'UP主' 都能对上）。"""
    return re.sub(r"\s+", "", str(text or "")).lower()


def _as_str_list(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out: list[str] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, (str, int, float)):
            continue
        text = str(item).strip()
        if text and text not in out:
            out.append(text)
    return out


def _as_int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or "").strip().lower()
    if text in ("1", "true", "yes", "on", "开", "开启"):
        return True
    if text in ("0", "false", "no", "off", "关", "关闭"):
        return False
    return default


def norm_mode(mode: Any) -> str:
    """把调用方给的 mode 归一到卡里写的那套名字。"""
    text = str(mode or "").strip().lower()
    return MODE_ALIASES.get(text, text or "chat")


@dataclass
class Skill:
    """一张能力卡。`path` 指向它自己的 skill.json，`broken` 表示读坏了。"""

    id: str = ""
    name: str = ""
    desc: str = ""
    prompt: str = ""
    tools: list[str] = field(default_factory=list)
    modes: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)
    min_hits: int = 1
    enabled: bool = True
    version: int = 1
    path: Path = field(default_factory=Path)
    broken: bool = False
    error: str = ""
    config: dict[str, Any] = field(default_factory=dict)

    def matches_mode(self, mode: str) -> bool:
        return norm_mode(mode) in [norm_mode(item) for item in self.modes]

    def hits(self, query: str) -> int:
        """query 里命中了几个关键词（归一化后子串匹配）。"""
        text = _norm(query)
        if not text:
            return 0
        seen: set[str] = set()
        count = 0
        for keyword in self.keywords:
            key = _norm(keyword)
            if key and key not in seen and key in text:
                seen.add(key)
                count += 1
        return count

    def brief(self) -> dict[str, Any]:
        """给面板/`index()` 用的轻量视图。"""
        return {
            "id": self.id,
            "name": self.name,
            "desc": self.desc,
            "enabled": bool(self.enabled),
            "version": int(self.version),
            "modes": list(self.modes),
            "tools": list(self.tools),
            "keywords": list(self.keywords),
            "broken": bool(self.broken),
            "source": str((self.config or {}).get("source") or ""),
        }

class SkillKit:
    """扫 `skills/` 下的能力卡，按 query 挑卡、装配提示词、自检、增改开关。"""

    def __init__(self, skills_dir: Path | str) -> None:
        self.dir = Path(skills_dir)
        self._lock = threading.Lock()
        self._skills: list[Skill] = []
        self.reload()

    # ---------- 加载 ----------

    def reload(self) -> None:
        """重新扫盘。面板改完 skill.json 必须调一次（这里不每句话 stat 磁盘）。"""
        loaded: list[Skill] = []
        seen: dict[str, Skill] = {}
        root = self.dir
        if root.is_dir():
            for folder in sorted(root.iterdir(), key=lambda p: p.name.lower()):
                if not folder.is_dir() or folder.name.startswith((".", "_")):
                    continue
                skill = self._load_one(folder)
                if skill is None:
                    continue
                twin = seen.get(skill.id)
                if twin is not None:
                    skill.broken = True
                    skill.error = f"id 重复：{twin.path.parent.name} 已经用过 {skill.id}"
                seen[skill.id] = skill
                loaded.append(skill)
        loaded.sort(key=lambda s: (s.broken, s.id))
        with self._lock:
            self._skills = loaded

    def _load_one(self, folder: Path) -> Skill | None:
        file = folder / SPEC_NAME
        if not file.is_file():
            return None
        folder_id = folder.name
        try:
            raw = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return Skill(
                id=folder_id, name=folder_id, path=file,
                broken=True, error=f"skill.json 解析失败：{exc}",
            )
        if not isinstance(raw, dict):
            return Skill(
                id=folder_id, name=folder_id, path=file,
                broken=True, error="skill.json 顶层不是对象",
            )

        when = raw.get("when") if isinstance(raw.get("when"), dict) else {}
        raw_id = str(raw.get("id") or "").strip()
        if raw_id and not self._valid_id(raw_id):
            return Skill(
                id=folder_id, name=str(raw.get("name") or folder_id), path=file,
                broken=True, error=f"id 不合法：{raw_id!r}（只允许 [a-z0-9-]）",
            )
        sid = raw_id or folder_id
        modes = [norm_mode(item) for item in _as_str_list(raw.get("modes"))]
        skill = Skill(
            id=sid,
            name=str(raw.get("name") or sid).strip(),
            desc=str(raw.get("desc") or "").strip(),
            prompt=str(raw.get("prompt") or "").strip(),
            tools=_as_str_list(raw.get("tools")),
            modes=modes or list(DEFAULT_MODES),
            keywords=_as_str_list(when.get("keywords", raw.get("keywords"))),
            min_hits=max(1, _as_int(when.get("min_hits", raw.get("min_hits")), 1)),
            enabled=_as_bool(raw.get("enabled"), True),
            version=max(1, _as_int(raw.get("version"), 1)),
            path=file,
            config=dict(raw.get("config") or {}) if isinstance(raw.get("config"), dict) else {},
        )
        return skill

    @staticmethod
    def _valid_id(sid: str) -> bool:
        return bool(sid) and len(sid) <= ID_MAX and bool(ID_RE.match(sid))

    # ---------- 查询 ----------

    def all(self) -> list[Skill]:
        """全部卡（含 broken，面板要能看见读坏的那张）。"""
        with self._lock:
            return list(self._skills)

    def get(self, sid: str) -> Skill | None:
        key = str(sid or "").strip()
        with self._lock:
            for skill in self._skills:
                if skill.id == key:
                    return skill
        return None

    def index(self) -> list[dict[str, Any]]:
        """给面板用的清单。"""
        return [skill.brief() for skill in self.all()]

    def match(self, query: str, mode: str = "chat", limit: int = 2) -> list[Skill]:
        """挑卡：关键词命中是入场券，mode 必须对上；按 (命中数 + 0.5×mode) 降序，同分按 id。"""
        want = norm_mode(mode)
        try:
            cap = max(0, int(limit))
        except (TypeError, ValueError):
            cap = 2
        if cap == 0:
            return []
        scored: list[tuple[float, Skill]] = []
        for skill in self.all():
            if skill.broken or not skill.enabled:
                continue
            if not skill.matches_mode(want):
                continue
            hits = skill.hits(query)
            if hits < max(1, skill.min_hits):
                continue
            score = float(hits) + 0.5
            if score <= 0:
                continue
            scored.append((score, skill))
        scored.sort(key=lambda pair: (-pair[0], pair[1].id))
        return [skill for _, skill in scored[:cap]]

    def assemble(
        self,
        query: str,
        mode: str = "chat",
        limit: int = 2,
        max_chars: int = 600,
    ) -> str:
        """把命中的卡的 prompt 拼成一段文本；一个都没命中返回 ""，总长封顶 max_chars。"""
        try:
            budget_total = max(0, int(max_chars))
        except (TypeError, ValueError):
            budget_total = 600
        out = ""
        for skill in self.match(query, mode, limit):
            text = str(skill.prompt or "").strip()
            if not text:
                continue
            sep = SEP if out else ""
            budget = budget_total - len(out) - len(sep)
            if budget < 8:
                break
            if len(text) > budget:
                text = text[: budget - 1].rstrip() + "…"
                if len(out) + len(sep) + len(text) > budget_total:
                    text = text[: budget_total - len(out) - len(sep)]
            out += sep + text
        return out

    # ---------- 改卡 ----------

    def create(self, sid: str, spec: dict) -> Skill:
        """新建（或整张覆盖）一张卡，原子写到 skills/<sid>/skill.json。"""
        sid = str(sid or "").strip()
        if not self._valid_id(sid):
            raise ValueError(
                f"id 不合法：{sid!r}（只允许小写字母/数字/短横线，最长 {ID_MAX} 位，不能以短横线开头结尾）"
            )
        if not isinstance(spec, dict):
            raise ValueError("spec 必须是 dict")
        when = spec.get("when") if isinstance(spec.get("when"), dict) else {}
        keywords = _as_str_list(when.get("keywords", spec.get("keywords")))
        if not keywords:
            raise ValueError("when.keywords 至少给一个关键词，否则这张卡永远不命中")
        prompt = str(spec.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("prompt 不能为空")
        modes = [norm_mode(item) for item in _as_str_list(spec.get("modes"))] or list(DEFAULT_MODES)
        data: dict[str, Any] = {
            "id": sid,
            "name": str(spec.get("name") or sid).strip(),
            "desc": str(spec.get("desc") or "").strip(),
            "version": max(1, _as_int(spec.get("version"), 1)),
            "enabled": _as_bool(spec.get("enabled"), True),
            "modes": modes,
            "when": {
                "keywords": keywords,
                "min_hits": max(1, _as_int(when.get("min_hits", spec.get("min_hits")), 1)),
            },
            "prompt": prompt,
            "tools": _as_str_list(spec.get("tools")),
            "config": dict(spec.get("config") or {}) if isinstance(spec.get("config"), dict) else {},
        }
        for key, value in spec.items():
            if key not in data and key not in ("when", "keywords", "min_hits"):
                data[key] = value          # 卡片自己的扩展字段照抄，别丢
        file = self.dir / sid / SPEC_NAME
        self._write_atomic(file, data)
        self.reload()
        skill = self.get(sid)
        if skill is None:
            raise RuntimeError(f"写完了却读不到这张卡：{file}")
        return skill

    def set_enabled(self, sid: str, enabled: bool) -> Skill:
        """改 skill.json 里的 enabled（只动这一个字段，其余原样保留）。"""
        skill = self.get(sid)
        if skill is None:
            raise KeyError(f"没有这张能力卡：{sid}")
        file = skill.path
        try:
            raw = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"这张卡的 skill.json 读不出来，先修好再改开关：{exc}") from exc
        if not isinstance(raw, dict):
            raise ValueError("skill.json 顶层不是对象")
        raw["enabled"] = bool(enabled)
        raw.setdefault("id", skill.id)
        self._write_atomic(file, raw)
        self.reload()
        return self.get(skill.id) or skill

    def _write_atomic(self, file: Path, data: dict) -> None:
        """tmp + os.replace：面板/她自己在写的时候，读的人不会读到半个文件。"""
        file.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        fd, tmp = tempfile.mkstemp(prefix=".skill-", suffix=".tmp", dir=str(file.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(payload)
                fh.flush()
                try:
                    os.fsync(fh.fileno())
                except OSError as exc:
                    _se.handle("skillkit.py::SkillKit._write_atomic::1", exc, level="log")
            os.replace(tmp, file)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError as exc:
                _se.handle("skillkit.py::SkillKit._write_atomic::2", exc, level="log")
            raise

    # ---------- 自检 ----------

    def selftest(self, sid: str | None = None) -> dict[str, Any]:
        """查每张卡的字段/类型/长度；返回 {ok, checks, skills}。"""
        if sid is not None:
            skill = self.get(sid)
            if skill is None:
                return {
                    "ok": False,
                    "checks": [{"skill": str(sid), "check": "存在", "ok": False, "detail": "找不到这张卡"}],
                    "skills": 0,
                }
            targets = [skill]
        else:
            targets = self.all()
        checks: list[dict[str, Any]] = []
        for skill in targets:
            checks.extend(self._checks_for(skill))
        if not targets:
            checks.append({"skill": "*", "check": "目录里至少一张卡", "ok": False, "detail": str(self.dir)})
        ok = bool(targets) and all(item["ok"] for item in checks)
        return {"ok": ok, "checks": checks, "skills": len(targets)}

    def _checks_for(self, skill: Skill) -> list[dict[str, Any]]:
        defs: list[dict[str, Any]] = []

        def add(check: str, ok: bool, detail: str = "") -> None:
            defs.append({"skill": skill.id, "check": check, "ok": bool(ok), "detail": detail})

        if skill.broken:
            add("能读出来", False, skill.error or "skill.json 有问题")
            return defs
        add("能读出来", True)
        add("id 合法", self._valid_id(skill.id), f"实际={skill.id!r}，规则 {ID_PATTERN}")
        folder_name = skill.path.parent.name
        add("id 与目录名一致", folder_name == skill.id, f"目录={folder_name} id={skill.id}")
        add("name 非空", bool(skill.name))
        add("desc 非空", bool(skill.desc))
        add("prompt 非空", bool(skill.prompt))
        add(
            f"prompt 长度 {PROMPT_MIN}~{PROMPT_MAX}",
            PROMPT_MIN <= len(skill.prompt) <= PROMPT_MAX,
            f"实际={len(skill.prompt)}",
        )
        add("modes 是字符串列表", bool(skill.modes), f"实际={skill.modes}")
        add("modes 都是认识的场景", all(m in KNOWN_MODES for m in skill.modes), f"认识={list(KNOWN_MODES)}")
        add("keywords 是字符串列表", bool(skill.keywords), f"实际={skill.keywords}")
        add("min_hits 是正整数", isinstance(skill.min_hits, int) and skill.min_hits >= 1)
        add(
            "min_hits 不超过关键词数",
            1 <= skill.min_hits <= max(1, len(skill.keywords)),
            f"min_hits={skill.min_hits} 关键词={len(skill.keywords)}",
        )
        add("tools 是字符串列表", isinstance(skill.tools, list) and all(isinstance(t, str) for t in skill.tools))
        add("version 是正整数", isinstance(skill.version, int) and skill.version >= 1)
        add("enabled 是布尔", isinstance(skill.enabled, bool))
        add("config 是对象", isinstance(skill.config, dict), f"实际={type(skill.config).__name__}")
        return defs


def load(skills_dir: Path | str) -> SkillKit:
    """一句话拿 kit（`personal` 那边接线用）。"""
    return SkillKit(skills_dir)

# ── 进程级单例 ────────────────────────────────────────────────
# 每句话都 new 一个 SkillKit 会反复扫盘，还会打乱拼装顺序（提示词前缀缓存就废了）。
_KIT_LOCK = threading.Lock()
_DEFAULT_KIT: SkillKit | None = None


def default_kit(reload: bool = False) -> SkillKit:
    """项目根 `skills/` 下的那一个实例。`reload=True` 重新扫盘（面板改完卡用）。"""
    global _DEFAULT_KIT
    with _KIT_LOCK:
        if _DEFAULT_KIT is None:
            _DEFAULT_KIT = SkillKit(Path(__file__).resolve().parent.parent / "skills")
        elif reload:
            _DEFAULT_KIT.reload()
        return _DEFAULT_KIT
