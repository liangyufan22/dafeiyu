"""大肥鱼的知识库：把兴趣、本地生活、读书、自学和自加技能都存下来。"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

CATEGORIES = ("兴趣", "生活", "本地", "书", "学习", "技能", "人生", "家人", "其他")


def _norm(text: str) -> str:
    return re.sub(r"[\s，,。.!！?？、；;：:（）()【】\[\]《》\"'“”‘’]+", "", (text or "").lower())


class KnowledgeBase:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "knowledge"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "entries.jsonl"
        self.entries: list[dict] = self._load()

    def _load(self) -> list[dict]:
        rows: list[dict] = []
        if not self.path.exists():
            return rows
        try:
            for line in self.path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict) and item.get("topic"):
                    rows.append(item)
        except OSError as exc:
            _se.handle("knowledge.py::KnowledgeBase._load::1", exc, level="log")
        return rows

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            "\n".join(json.dumps(item, ensure_ascii=False) for item in self.entries) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def add(
        self,
        category: str,
        topic: str,
        content: str,
        tags: list[str] | None = None,
        source: str = "",
    ) -> bool:
        category = category if category in CATEGORIES else "其他"
        topic = re.sub(r"\s+", " ", (topic or "").strip())[:80]
        content = re.sub(r"\s+", " ", (content or "").strip())[:1200]
        if len(topic) < 2 or len(content) < 3:
            return False
        key = _norm(topic)
        now = datetime.now().isoformat(timespec="seconds")
        for item in self.entries:
            if _norm(item.get("topic", "")) == key:
                if content and content != item.get("content"):
                    item["content"] = content
                    item["updated_at"] = now
                item["tags"] = list(dict.fromkeys((item.get("tags") or []) + (tags or [])))[:12]
                item["source"] = source or item.get("source") or ""
                self._save()
                return False
        self.entries.append(
            {
                "id": hashlib.sha1(f"{category}|{topic}".encode("utf-8")).hexdigest()[:10],
                "category": category,
                "topic": topic,
                "content": content,
                "tags": list(dict.fromkeys(tags or []))[:12],
                "source": source[:200],
                "created_at": now,
                "updated_at": now,
            }
        )
        self.entries = self.entries[-1000:]
        self._save()
        return True

    def seed_persona(self, persona: dict, location: dict | None = None) -> int:
        added = 0
        interests = persona.get("interests") or []
        for interest in interests:
            if self.add("兴趣", str(interest), f"大肥鱼喜欢{interest}", ["爱好"], "persona"):
                added += 1
        hobbies = persona.get("hobbies") or {}
        for topic, detail in (persona.get("hobby_details") or {}).items():
            if self.add(
                "兴趣", topic, str(detail), ["爱好细节"], "persona",
            ):
                added += 1
        labels = {
            "weekday": "周中生活", "weekend": "周末生活", "little": "小爱好",
            "food": "吃喝", "social": "社交", "current": "最近在追",
        }
        for key, text in hobbies.items():
            if self.add("生活", labels.get(key, key), str(text), ["日常"], "persona"):
                added += 1
        # 书架/读书已下线：不再用 persona.reading.current 种“最近在读”。
        # 书库为空时，这个字段会变成一条假阅读记忆；旧书偏好已经在兴趣/阅读条目里。
        if location:
            if self.add(
                "本地",
                f"她在{location.get('city') or '本地'}",
                f"在{location.get('city') or '本地'}{location.get('district', '')}上学/生活；"
                f"气候：{location.get('climate', '四季分明')}；"
                f"常去：{location.get('local', '')}",
                ["本地", "定位"],
                "persona",
            ):
                added += 1
        life = persona.get("life") or {}
        hometown = persona.get("hometown") or {}
        real_name = str(persona.get("real_name") or "").strip()
        if real_name and self.add(
            "人生", "真名", f"她真名叫{real_name}，平时叫大肥鱼；真名只告诉阿明",
            ["名字", "真名"], "persona",
        ):
            added += 1
        if hometown.get("city"):
            if self.add(
                "人生", "老家",
                f"{hometown.get('city')}{hometown.get('area', '')}长大；{hometown.get('note', '')}",
                ["老家", "家乡"], "persona",
            ):
                added += 1
        for item in life.get("timeline") or []:
            if self.add(
                "人生", f"{item.get('year', '')} · {str(item.get('event', ''))[:24]}",
                str(item.get("event") or ""), ["人生轨迹"], "persona",
            ):
                added += 1
        for key, text in (life.get("family") or {}).items():
            labels = {"mom": "妈妈", "dad": "爸爸", "brother": "弟弟", "grandma": "外婆"}
            if self.add(
                "家人", labels.get(key, key), str(text), ["家人"], "persona",
            ):
                added += 1
        school = life.get("school") or {}
        if school:
            if self.add(
                "人生", "她的大学",
                f"{school.get('university', '')} {school.get('major', '')} {school.get('year', '')}；"
                f"{school.get('routine', '')} {school.get('note', '')}",
                ["大学", "专业"], "persona",
            ):
                added += 1
        education = persona.get("education") or {}
        for key, label in (("primary", "小学"), ("middle", "初中"), ("high", "高中")):
            item = education.get(key) or {}
            if not isinstance(item, dict) or not item.get("school"):
                continue
            if self.add(
                "人生", f"{label} · {item.get('school')}",
                f"{item.get('from', '')}—{item.get('to', '')} 在{item.get('school')}读{label}",
                ["上学经历", label], "persona",
            ):
                added += 1
        for quirk in life.get("quirks") or []:
            if self.add(
                "生活", str(quirk)[:24], str(quirk), ["小习惯"], "persona",
            ):
                added += 1
        return added

    def import_learning(self, topic: str, summary: str, source: str = "web") -> bool:
        return self.add("学习", topic, summary, ["自学"], source)

    def import_skill(self, skill: dict) -> bool:
        name = str(skill.get("name") or "")
        desc = str(skill.get("description") or "")
        triggers = "、".join(skill.get("triggers") or [])
        return self.add(
            "技能",
            f"技能：{name}",
            f"{desc}（触发词：{triggers}）" if desc else f"触发词：{triggers}",
            ["自己加的"],
            "skill",
        )

    def search(self, query: str, limit: int = 30) -> list[dict]:
        q = _norm(query)
        if not q:
            return list(self.entries[-limit:])
        scored = []
        for item in self.entries:
            hay = _norm(
                " ".join(
                    [item.get("topic", ""), item.get("content", ""), " ".join(item.get("tags") or [])]
                )
            )
            if q in hay:
                score = 3 if q in _norm(item.get("topic", "")) else 1
                scored.append((score, item))
        scored.sort(key=lambda pair: (pair[0], pair[1].get("updated_at", "")), reverse=True)
        return [item for _, item in scored[:limit]]

    def all(self, category: str = "", limit: int = 200) -> list[dict]:
        rows = [item for item in self.entries if not category or item.get("category") == category]
        return rows[-limit:][::-1]

    def knowledge_topics(self, limit: int = 12) -> list[str]:
        """最近学到的主题，供 B 站兴趣词袋使用。"""
        if limit <= 0:
            return []
        return [str(item.get("topic") or "") for item in self.entries[-limit:]]

    def stats(self) -> dict:
        counts: dict[str, int] = {}
        for item in self.entries:
            cat = item.get("category", "其他")
            counts[cat] = counts.get(cat, 0) + 1
        return {"total": len(self.entries), "categories": counts}

    def text(self) -> str:
        counts = self.stats()["categories"]
        parts = "、".join(f"{key} {value}" for key, value in sorted(counts.items(), key=lambda x: -x[1]))
        lines = [f"知识库共 {len(self.entries)} 条：{parts or '还没东西'}"]
        for item in self.entries[-8:][::-1]:
            lines.append(f"- [{item.get('category')}] {item.get('topic')}：{item.get('content','')[:80]}")
        return "\n".join(lines)
