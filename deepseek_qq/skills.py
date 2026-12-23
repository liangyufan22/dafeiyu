"""她自己能加的小功能：只允许声明式技能，不执行任意代码。

技能 JSON 放在 data/skills/skills.json。
支持的 action：
- template: 固定模板，支持 {arg} {date} {time} {owner}
- random: 从 lines 里随机一句
- time: 当前时间
- web_search: 用 query 模板上网查，返回前几条
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

ALLOWED_ACTIONS = {"template", "random", "time", "web_search"}


def _safe_name(name: str) -> str:
    return re.sub(r"[^\w\u4e00-\u9fff-]+", "", (name or "").strip())[:30]


class SkillRegistry:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "skills"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "skills.json"
        self.ideas_path = self.dir / "ideas.jsonl"
        self.skills: list[dict] = self._load()

    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _save(self) -> None:
        self.path.write_text(
            json.dumps(self.skills, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def list(self) -> list[dict]:
        return list(self.skills)

    def get(self, key: str) -> dict | None:
        key = (key or "").strip()
        if not key:
            return None
        for skill in self.skills:
            if key == skill.get("name") or key == skill.get("id"):
                return skill
        for skill in self.skills:
            if key in skill.get("name", ""):
                return skill
        return None

    def add(self, spec: dict, source: str = "self") -> dict | None:
        name = _safe_name(str(spec.get("name") or ""))
        action = str(spec.get("action") or "").strip()
        if len(name) < 2 or action not in ALLOWED_ACTIONS:
            return None
        triggers = [str(t).strip()[:20] for t in (spec.get("triggers") or []) if str(t).strip()]
        triggers = list(dict.fromkeys(triggers))[:8]
        if not triggers:
            return None
        if any(s.get("name") == name for s in self.skills):
            return None
        template = str(spec.get("template") or "").strip()[:500]
        query = str(spec.get("query") or "").strip()[:300]
        lines = [str(x).strip()[:300] for x in (spec.get("lines") or []) if str(x).strip()][:20]
        if action == "template" and not template:
            return None
        if action == "random" and not lines:
            return None
        if action == "web_search" and not query:
            return None
        skill = {
            "id": hashlib.sha1(name.encode("utf-8")).hexdigest()[:10],
            "name": name,
            "triggers": triggers,
            "action": action,
            "template": template,
            "lines": lines,
            "query": query,
            "description": str(spec.get("description") or "")[:160],
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "source": source,
            "uses": 0,
        }
        self.skills.append(skill)
        self._save()
        return skill

    def match(self, text: str) -> tuple[dict, str] | None:
        text = (text or "").strip()
        if not text:
            return None
        best: tuple[int, dict, str] | None = None
        for skill in self.skills:
            for trigger in skill.get("triggers") or []:
                if trigger and trigger in text:
                    if best is None or len(trigger) > best[0]:
                        arg = text.split(trigger, 1)[1].strip(" ：:，,。!！")
                        best = (len(trigger), skill, arg)
        if best is None:
            return None
        return best[1], best[2]

    def record_use(self, skill: dict) -> None:
        for item in self.skills:
            if item.get("id") == skill.get("id"):
                item["uses"] = int(item.get("uses", 0)) + 1
                break
        self._save()

    def save_idea(self, description: str) -> None:
        try:
            with self.ideas_path.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {"ts": datetime.now().isoformat(timespec="seconds"),
                         "description": description[:400]},
                        ensure_ascii=False,
                    ) + "\n"
                )
        except OSError as exc:
            _se.handle("skills.py::SkillRegistry.save_idea::1", exc, level="log")

    def text(self) -> str:
        if not self.skills:
            return "我还没给自己加过技能。发 /加功能 描述，我试着做一个"
        lines = [f"我会的小功能（{len(self.skills)} 个）："]
        for skill in self.skills:
            trig = "、".join(skill.get("triggers") or [])[:60]
            lines.append(f"- {skill['name']}：{trig}")
        return "\n".join(lines)
