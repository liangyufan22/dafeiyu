"""群聊人物记忆：按 QQ 认人，跨群合并同一个人。"""

from __future__ import annotations

import json
import re
import logging
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from . import people_gate
from .llm import parse_json

log = logging.getLogger(__name__)

MAX_PEOPLE = 500
MAX_LOGS = 400

# 落盘前打码：好友档案是明文 jsonl，手机号/邮箱/身份证/一长串数字不该躺着当素材。
_MASK_RULES = (
    (re.compile(r"1[3-9]\d{9}"), "1**********"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "***@***"),
    (re.compile(r"\b\d{15,18}[\dXx]?\b"), "****************"),
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


def mask_sensitive(text: str) -> str:
    """把一眼能认出来的隐私打码，别原样写进 `data/memory/people/<qq>.jsonl`。"""
    out = str(text or "")
    for pattern, repl in _MASK_RULES:
        try:
            out = pattern.sub(repl, out)
        except Exception:  # noqa: BLE001
            continue
    return out


def _load(path: Path, fallback: Any) -> Any:
    if not path.exists():
        return fallback
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return fallback


class PeopleMemory:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir) / "memory"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.path = self.dir / "people.json"
        self.log_dir = self.dir / "people"
        self.log_dir.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        data = _load(self.path, {})
        self.people: dict[str, dict[str, Any]] = data if isinstance(data, dict) else {}

    def _save(self) -> None:
        _tmp = self.path.with_suffix(".tmp")
        # Windows 上杀毒/索引器偶尔会短暂占住 people.tmp 或 people.json，
        # 直接 replace 会抛 WinError 5；这里短暂退避重试，别让一次群聊记忆写盘把整轮打断。
        for attempt in range(5):
            try:
                _tmp.write_text(json.dumps(self.people, ensure_ascii=False, indent=2), encoding="utf-8")
                _tmp.replace(self.path)
                return
            except PermissionError:
                if attempt >= 4:
                    raise
                time.sleep(0.05 * (attempt + 1))

    def _log_path(self, qq: int) -> Path:
        return self.log_dir / f"{qq}.jsonl"

    # ---------- 记录 ----------
    def observe(
        self,
        qq: int,
        name: str,
        group_id: int | None,
        text: str,
        is_owner: bool = False,
        now: datetime | None = None,
    ) -> None:
        if not qq:
            return
        now = (now or datetime.now()).isoformat(timespec="seconds")
        key = str(qq)
        with self.lock:
            profile = self.people.setdefault(
                key,
                {
                    "qq": qq,
                    "is_owner": bool(is_owner),
                    "names": [],
                    "groups": {},
                    "facts": [],
                    "impression": "",
                    "relation": "",
                    "important": None,
                    "message_count": 0,
                    "since_learn": 0,
                    "last_seen": now,
                    "last_learn": "",
                    "updated_at": now,
                },
            )
            if is_owner:
                profile["is_owner"] = True
            name = (name or "").strip()[:40]
            if name and name not in profile["names"]:
                profile["names"] = (profile["names"] + [name])[-5:]
            if group_id:
                gkey = str(group_id)
                group = profile["groups"].setdefault(
                    gkey, {"name": name, "count": 0, "last_seen": now}
                )
                group["name"] = name or group.get("name") or ""
                group["count"] = int(group.get("count", 0)) + 1
                group["last_seen"] = now
            profile["message_count"] = int(profile.get("message_count", 0)) + 1
            profile["last_seen"] = now
            profile["updated_at"] = now
            if not is_owner:
                profile["since_learn"] = int(profile.get("since_learn", 0)) + 1

            if text and (is_owner or profile["message_count"] >= 3):
                with self._log_path(qq).open("a", encoding="utf-8") as fh:
                    fh.write(
                        json.dumps(
                            {"ts": now, "gid": group_id, "name": name,
                             "text": mask_sensitive(text)[:400]},
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
                self._trim_log(qq)
            self._save()

    def _trim_log(self, qq: int) -> None:
        path = self._log_path(qq)
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        if len(lines) > MAX_LOGS:
            path.write_text("\n".join(lines[-MAX_LOGS:]) + "\n", encoding="utf-8")

    def _logs(self, qq: int, limit: int = 30) -> list[dict[str, Any]]:
        path = self._log_path(qq)
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines()[-limit:]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    # ---------- 给提示词用 ----------
    def context(self, qq: int, group_id: int | None = None, is_owner: bool = False,
                *, owner_name: str = "", owner_call: str = "",
                owner_relation: str = "", is_primary: bool = True) -> str:
        if not qq:
            return ""
        with self.lock:
            profile = self.people.get(str(qq), {})
            groups = dict(profile.get("groups") or {})
            names = list(profile.get("names") or [])
            facts = list(profile.get("facts") or [])[-5:]
            impression = str(profile.get("impression") or "")
            relation = str(profile.get("relation") or "")
            count = int(profile.get("message_count", 0))

        if is_owner or profile.get("is_owner"):
            # 2026-11-14：多主人之后这里不能写死"阿明"。称呼/关系由 owner_lens 给，
            # 姐姐进私聊时也得是「这是小夏本人（第二个主人…）」，不然她真会以为对面是阿明。
            if owner_name or owner_call:
                who = str(owner_name or "阿明")
                call = str(owner_call or "")
                rel = str(owner_relation or "你的主人")
                tail = "对他用你平时的黏人语气，记得他是不喜欢句号、在校大学生。" if is_primary else \
                    ("对她照样可以黏、可以撒娇，是那种黏着姐姐想被夸、想被惦记的语气；"
                     "但别用哄主人（爸爸）的腔，也别喊她爸爸。")
                called = f"，我喊他「{call}」" if call and is_primary else (
                    f"，我喊她「{call}」" if call else "")
                return (
                    f"这是{who}本人（{rel}{called}），QQ {qq}。"
                    f"你们一起待过 {len(groups)} 个群。{tail}"
                )
            return (
                f"这是阿明本人（你的主人、你偷偷喜欢的人），QQ {qq}。"
                f"你们一起待过 {len(groups)} 个群。"
                "对他用你平时的黏人语气，记得他是不喜欢句号、在校大学生。"
            )

        current_name = ((groups.get(str(group_id)) or {}).get("name") or (names[-1] if names else ""))
        others = [
            f"{g.get('name')}"
            for key, g in groups.items()
            if str(key) != str(group_id) and g.get("name")
        ]
        parts = [f"QQ {qq}，这个群里叫「{current_name or '不知道'}」。"]
        if len(groups) > 1:
            parts.append(
                f"你在 {len(groups)} 个群见过同一个 QQ 号，其他群名片：{'、'.join(others[:5])}。"
                "同一个 QQ 就是同一个人，只是群名片不同。"
            )
        if names:
            parts.append(f"你记得的名字：{'、'.join(names[-4:])}。")
        if relation:
            parts.append(f"关系：{relation}。")
        if impression:
            parts.append(f"印象：{impression}。")
        if facts:
            parts.append("知道的事：" + "；".join(facts) + "。")
        parts.append(f"他一共跟你说过 {count} 条消息。")
        if not facts and not impression:
            # 2026-11-14 C-2：没印象不等于什么都不知道——用不打评价词的名片兜底
            try:
                from . import people_card as _people_card

                card = _people_card.for_qq(self, qq, name_hint=current_name, with_name=False)
            except Exception:  # noqa: BLE001
                card = ""
            if card:
                parts.append(card)
            else:
                parts.append("你对他了解不多，别装熟，也别把阿明的事套到他身上。")
        return "".join(parts)

    # ---------- 自动整理 ----------
    def _learn_threshold(self, profile: dict[str, Any]) -> int:
        """这个人的学习门槛要多少条新发言。

        以前一刀切 25 条：597 个人里 91% 从来没被学过（现场 `since_learn` 最大才 24，
        永远排不上队）。现在按"值不值得学"分档：

        - 标了重要 / 群主管理员：3 条就开始学
        - 同时在 2 个以上群出现过：门槛打六折
        - 只在 1 个群、话也不多：仍然 25 条（噪声太大）

        门槛本身可以被他调（`bot.people.learn_threshold`），这里只做缩放。
        """
        base = int(_CONF.get("learn_threshold", 12) or 12)
        base = max(3, base)
        try:
            if profile.get("important") or str(profile.get("role") or "") in ("owner", "admin"):
                return 3
            groups = profile.get("groups") or {}
            if len(groups) >= 2:
                return max(3, int(base * 0.6))
        except (AttributeError, TypeError, ValueError) as exc:
            _se.handle("people.py::PeopleMemory._learn_threshold::1", exc, level="log")
        return base

    def due(self, now: datetime | None = None) -> int | None:
        now = now or datetime.now()
        with self.lock:
            candidates = []
            for key, profile in self.people.items():
                if profile.get("is_owner"):
                    continue
                if int(profile.get("since_learn", 0)) < self._learn_threshold(profile):
                    continue
                last = profile.get("last_learn") or ""
                if last:
                    try:
                        if now - datetime.fromisoformat(last) < timedelta(hours=6):
                            continue
                    except ValueError as exc:
                        _se.handle("people.py::PeopleMemory.due::1", exc, level="log")
                candidates.append((int(profile.get("message_count", 0)), key))
        if not candidates:
            return None
        candidates.sort(reverse=True)
        return int(candidates[0][1])

    def learn(self, qq: int, llm: Any, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        logs = self._logs(qq, 30)
        if len(logs) < 5:
            return False
        text = "\n".join(f"{item.get('name') or '某人'}：{item.get('text', '')}" for item in logs)
        system = (
            "你在整理对群里一个人的印象。只根据下面的发言提取稳定、可复用的信息。"
            "不要记录住址、电话、密码、身份证等隐私；不要猜测；不确定就留空。"
            "只输出 JSON："
            '{"facts":["最多3条，关于他的稳定事实/喜好"],'
            '"impression":"一句话印象，20字内",'
            '"relation":"一句话关系定位，比如普通群友/爱开玩笑/有点熟"}'
        )
        try:
            raw = llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": text}],
                purpose="person_learn",
                json_mode=True,
                temperature=0.5,
                max_tokens=400,
            )
            data = parse_json(raw)
        except Exception as exc:  # noqa: BLE001
            log.warning("人物记忆整理失败（%s）：%s", qq, exc)
            return False
        if not isinstance(data, dict):
            return False
        with self.lock:
            profile = self.people.get(str(qq))
            if not profile:
                return False
            # 名片闸（2026-11-14）：脏话/手机号/整段复述/"暂无" 不进名片
            for fact in people_gate.gate_list(data.get("facts") or [], people_gate.MAX_FACT):
                if fact not in profile["facts"]:
                    profile["facts"] = (profile["facts"] + [fact])[-10:]
            impression = people_gate.gate(
                data.get("impression"), people_gate.MAX_IMPRESSION, kind="impression")
            if impression:
                profile["impression"] = impression
            relation = people_gate.gate(
                data.get("relation"), people_gate.MAX_RELATION, kind="relation")
            if relation:
                profile["relation"] = relation
            profile["since_learn"] = 0
            profile["last_learn"] = now.isoformat(timespec="seconds")
            profile["updated_at"] = now.isoformat(timespec="seconds")
            self._save()
        log.info("人物记忆更新：%s", qq)
        return True

    # ---------- 导出 ----------
    def export(self, limit: int = 50) -> dict[str, Any]:
        """导出好友档案。`limit=0` 要全量（面板"导出/看全部"用），默认仍是前 50（列表页够用）。"""
        with self.lock:
            items = []
            for profile in self.people.values():
                items.append(
                    {
                        "qq": profile.get("qq"),
                        "names": profile.get("names", []),
                        "is_owner": profile.get("is_owner", False),
                        "groups": profile.get("groups", {}),
                        "facts": profile.get("facts", []),
                        "impression": profile.get("impression", ""),
                        "relation": profile.get("relation", ""),
                        "important": profile.get("important"),
                        "message_count": profile.get("message_count", 0),
                        "last_seen": profile.get("last_seen", ""),
                    }
                )
            items.sort(key=lambda x: int(x.get("message_count", 0)), reverse=True)
            total = len(items)
            if limit and limit > 0:
                items = items[:limit]
            return {"count": total, "shown": len(items), "items": items}

    def remember(
        self,
        qq: int,
        *,
        facts: list[str] | None = None,
        impression: str = "",
        relation: str = "",
        now: datetime | None = None,
    ) -> bool:
        """往名片里补事实/印象/关系（去重、上限 10 条事实）。

        第 9 批加的：`person_unify.merge_back()` 要把个人库里学到的
        （lazy 提炼 / 群聊提炼）写回名片，以前名片只能被 learn() 单向写。
        """
        qq = int(qq)
        with self.lock:
            profile = self.people.get(str(qq)) or self.people.get(qq)
            if not isinstance(profile, dict):
                return False
            have = [str(x or "").strip() for x in (profile.get("facts") or [])]
            seen = {x for x in have if x}
            for text in (facts or []):
                text = str(text or "").strip()
                if not text or text in seen:
                    continue
                seen.add(text)
                have.append(text)
            profile["facts"] = have[-10:]
            if impression:
                profile["impression"] = str(impression)[:60]
            if relation:
                profile["relation"] = str(relation)[:40]
            profile["updated"] = (now or datetime.now()).isoformat(timespec="seconds")
            self.people[str(qq)] = profile
            try:
                self._save()
            except Exception as exc:  # noqa: BLE001
                log.warning("名片写盘失败 qq=%s: %s", qq, exc)
                return False
            return True

    def get(self, qq: int) -> dict[str, Any] | None:
        with self.lock:
            profile = self.people.get(str(qq))
            return dict(profile) if profile else None

    def set_important(self, qq: int, important: bool) -> bool:
        with self.lock:
            profile = self.people.get(str(qq))
            if not profile:
                return False
            profile["important"] = bool(important)
            profile["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self._save()
            return True


# 学习门槛的全局配置（`run.py` 启动时调 `configure(cfg)`；没调就是默认值）
_CONF: dict[str, Any] = {"learn_threshold": 12}


def configure(cfg: Any = None) -> dict[str, Any]:
    """把 `bot.people.learn_threshold` 写进模块全局（门面，跟 memory_bank.configure 一个套路）。"""
    raw: Any = {}
    if cfg is not None:
        try:
            raw = cfg.get("bot.people", None)
        except Exception:  # noqa: BLE001
            raw = None
    if not isinstance(raw, dict) and isinstance(cfg, dict):
        # 普通 dict 没有点号键（`get("bot.people")` 只会给默认值），走一层层取
        node = cfg.get("bot")
        raw = (node or {}).get("people") if isinstance(node, dict) else None
    if not isinstance(raw, dict):
        raw = {}
    if isinstance(raw, dict):
        try:
            _CONF["learn_threshold"] = max(3, int(raw.get("learn_threshold", 12) or 12))
        except (TypeError, ValueError):
            _CONF["learn_threshold"] = 12
    return dict(_CONF)
