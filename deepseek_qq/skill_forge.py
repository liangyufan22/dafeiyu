"""能力卡自造通路：她自己长本事，但长歪了要收回。

原来的两条路是分开的：
  · `self_extension` 只能造**声明式小动作**（模板/随机/报时/搜索），是"演出"；
  · `skillkit` 的能力卡（`skills/<id>/skill.json`）是"她真的知道怎么做事"的提示词，但只有我手写。

这里补上中间那段：**她说想要个本事 → 模型写出卡 → 自检 → 过了才挂上，没过自己撤掉**。
硬规矩（都写进 `selftest`，不靠模型自觉）：
  1. 卡先落盘成 `enabled=false`（草稿），自检通过才置 true；
  2. 自检不只查字段类型，还要**真的能被一句话命中**（拿第一个关键词当样本去 `kit.match`）；
  3. 任何一项不过 → 整个目录删掉，并记进 `data/skill_forge.jsonl`，可查可回滚；
  4. 卡片总数有上限（`bot.skillkit.forge.max_cards`，默认 12），免得她一天造三百张把提示词撑爆。
"""

from __future__ import annotations

import json
import logging
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .skillkit import PROMPT_MAX, PROMPT_MIN, SkillKit
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

KEYWORD_MIN = 3
KEYWORD_MAX = 12
ATTEMPT_KEEP = 200
SOURCE_SELF = "self"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _slug(text: str, limit: int = 40) -> str:
    """把中文/英文描述压成合法 id：只留小写字母数字，用短横线连。留不出东西就返回空。"""
    raw = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return raw[:limit].strip("-")


def _extract_json(raw: str) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else None
    except (ValueError, TypeError) as exc:
        _se.handle("skill_forge.py::_extract_json::1", exc, level="log")
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            return data if isinstance(data, dict) else None
        except (ValueError, TypeError):
            return None
    return None


class SkillForge:
    """把"想要个本事"变成一张过了自检的能力卡。"""

    def __init__(self, kit: SkillKit, cfg: Any = None, root: Path | str | None = None):
        self.kit = kit
        self.cfg = cfg
        self.root = Path(root).resolve() if root else Path(kit.dir).resolve().parent
        self.data = self.root / "data"
        self.log_path = self.data / "skill_forge.jsonl"

    # ------------------------------------------------------------------ 配置
    def _conf(self) -> dict[str, Any]:
        if self.cfg is None:
            return {}
        try:
            conf = self.cfg.get("bot.skillkit.forge", {}) or {}
        except Exception:  # noqa: BLE001  cfg 是别人的实现，取不到就当没配
            return {}
        return conf if isinstance(conf, dict) else {}

    def enabled(self) -> bool:
        conf = self._conf()
        return bool(conf.get("enabled", True))

    def max_cards(self) -> int:
        try:
            return max(1, int(self._conf().get("max_cards", 12)))
        except (TypeError, ValueError):
            return 12

    # ------------------------------------------------------------------ 记录
    def _log(self, row: dict[str, Any]) -> None:
        row.setdefault("at", _now())
        try:
            self.data.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as exc:
            log.warning("写造卡记录失败：%s", exc)
        self._trim()

    def _trim(self) -> None:
        try:
            if not self.log_path.exists():
                return
            rows = self.log_path.read_text(encoding="utf-8").splitlines()
            if len(rows) > ATTEMPT_KEEP:
                self.log_path.write_text(
                    "\n".join(rows[-ATTEMPT_KEEP:]) + "\n", encoding="utf-8"
                )
        except OSError as exc:
            log.debug("裁剪造卡记录失败：%s", exc)

    def attempts(self, limit: int = 30) -> list[dict[str, Any]]:
        try:
            cap = max(1, int(limit))
        except (TypeError, ValueError):
            cap = 30
        try:
            rows = self.log_path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out: list[dict[str, Any]] = []
        for line in rows[-cap:][::-1]:
            try:
                row = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(row, dict):
                out.append(row)
        return out

    # ------------------------------------------------------------------ 统计
    def mine(self) -> list[Any]:
        """她自己造出来的卡（带 `source: self` 的）。"""
        return [
            skill
            for skill in self.kit.all()
            if str((skill.config or {}).get("source") or "") == SOURCE_SELF
            or str(getattr(skill, "source", "") or "") == SOURCE_SELF
        ]

    # ------------------------------------------------------------------ 生成
    def prompt_for(self, description: str, existing: list[str]) -> list[dict[str, str]]:
        system = (
            "你在给一只住在电脑里的蓝鲸写「能力卡」。"
            "能力卡不是代码，是一段她看到这句话时该想起的提示词（她照着它去做/去说）。\n"
            "只输出 JSON，不要解释，字段如下：\n"
            '{"id":"小写短横线英文id","name":"中文名","desc":"一句话说明",'
            '"keywords":["触发词1","触发词2","触发词3"],"min_hits":1,'
            '"modes":["chat"],"prompt":"她该怎么做（第二人称，30~200 字，写清做法和边界）"}\n'
            f"要求：id 只用小写字母数字短横线（≤{40} 位）；keywords 3~12 个，"
            "必须是阿明真的会说的词（越具体越好，别写'功能''帮忙'这种）；"
            f"prompt 说清 做什么、什么时候做、别做什么，长度 {PROMPT_MIN}~{PROMPT_MAX} 字；"
            "prompt 一律用第二人称写（\"你…\"，像是在提醒你自己），不要写\"我…\"，"
            "也别写'不许/不要/禁止'这类禁令措辞。"
        )
        user = (
            f"已经有的卡：{'、'.join(existing) or '无'}\n想加的本事：{description}"
        )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

    def draft(self, spec: dict[str, Any], *, source: str = SOURCE_SELF) -> dict[str, Any]:
        """落成一张**不挂载**的草稿卡。"""
        if not isinstance(spec, dict):
            return {"ok": False, "error": "spec 不是对象"}
        sid = _slug(spec.get("id") or spec.get("name") or "", limit=40)
        if not sid:
            return {"ok": False, "error": "id 里没有可用的英文字母数字"}
        if self.kit.get(sid) is not None and not self._is_mine(sid):
            return {"ok": False, "error": f"id 已被占用了：{sid}"}
        if len(self.mine()) >= self.max_cards():
            return {"ok": False, "error": f"自己造的卡已经有 {self.max_cards()} 张，先撤掉几张"}
        keywords = spec.get("keywords")
        if isinstance(keywords, str):
            keywords = [keywords]
        keywords = [str(k).strip() for k in (keywords or []) if str(k).strip()]
        keywords = keywords[:KEYWORD_MAX]
        config = dict(spec.get("config") or {}) if isinstance(spec.get("config"), dict) else {}
        config["source"] = source
        config["created_at"] = _now()
        why = str(spec.get("description") or spec.get("desc") or "").strip()
        if why:
            config["why"] = why[:200]
        payload = {
            "id": sid,
            "name": str(spec.get("name") or sid).strip(),
            "desc": str(spec.get("desc") or spec.get("description") or "").strip(),
            "version": 1,
            "enabled": False,                      # 草稿：自检过了才挂
            "modes": spec.get("modes") or ["chat"],
            "when": {"keywords": keywords, "min_hits": spec.get("min_hits") or 1},
            "prompt": str(spec.get("prompt") or "").strip(),
            "tools": spec.get("tools") or [],
            "config": config,
        }
        try:
            skill = self.kit.create(sid, payload)
        except (ValueError, OSError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)[:200]}
        return {"ok": True, "id": skill.id, "path": str(skill.path), "enabled": bool(skill.enabled)}

    def _is_mine(self, sid: str) -> bool:
        skill = self.kit.get(sid)
        if skill is None:
            return False
        conf = skill.config or {}
        return str(conf.get("source") or "") == SOURCE_SELF

    # ------------------------------------------------------------------ 自检
    def selftest(self, sid: str) -> dict[str, Any]:
        """字段自检（交给 skillkit）+ 三条自造卡专属检查。"""
        out = self.kit.selftest(sid)
        checks = list(out.get("checks") or [])
        skill = self.kit.get(sid)

        def add(check: str, ok: bool, detail: str = "") -> None:
            checks.append({"skill": str(sid), "check": check, "ok": bool(ok), "detail": detail})

        if skill is None:
            add("卡存在", False, "读不出来")
            return {"ok": False, "checks": checks, "skills": 0}

        keys = [str(k) for k in (skill.keywords or []) if str(k).strip()]
        add(f"关键词 ≥{KEYWORD_MIN} 个", len(keys) >= KEYWORD_MIN, f"实际 {len(keys)} 个：{keys}")
        add(
            "prompt 用第二人称",
            "你" in (skill.prompt or ""),
            "提示词要写成给她自己的指令（\"你…\"），第三人称/第一人称拼进人设会像别人在说话",
        )
        vague = {"功能", "帮忙", "做事", "看看", "那个"}
        add(
            "关键词不是大词",
            not any(k in vague for k in keys),
            f"太泛的关键词会天天命中：{[k for k in keys if k in vague]}",
        )
        # 真拿一句话试着命中一次，别只看字段。
        # 注意不能用 kit.match()：它会把"还没挂载的草稿"过滤掉，草稿就永远过不了自检。
        sample = keys[0] if keys else ""
        if sample:
            mode = (skill.modes or ["chat"])[0]
            try:
                hit = skill.hits(sample) >= max(1, skill.min_hits) and skill.matches_mode(mode)
            except Exception as exc:  # noqa: BLE001  卡的字段已经乱到命中都算不动
                hit = False
                add("能被一句话命中", False, str(exc)[:120])
            else:
                add("能被一句话命中", bool(hit), f"样本「{sample}」，场景 {mode}")

        ok = all(item.get("ok") for item in checks)
        return {"ok": ok, "checks": checks, "skills": out.get("skills", 0)}

    def failed(self, report: dict[str, Any]) -> list[str]:
        return [str(c.get("check")) for c in (report.get("checks") or []) if not c.get("ok")]

    # ------------------------------------------------------------------ 挂 / 撤
    def publish(self, sid: str) -> dict[str, Any]:
        report = self.selftest(sid)
        if not report.get("ok"):
            return {"ok": False, "error": "自检没过：" + "、".join(self.failed(report)), "checks": report.get("checks")}
        try:
            skill = self.kit.set_enabled(sid, True)
        except (ValueError, OSError, RuntimeError) as exc:
            return {"ok": False, "error": str(exc)[:200]}
        return {"ok": True, "id": skill.id, "name": skill.name, "checks": report.get("checks")}

    def rollback(self, sid: str, why: str = "") -> dict[str, Any]:
        """撤掉一张自造卡：删目录（草稿）或只关掉（已挂载过的留着看）。"""
        skill = self.kit.get(sid)
        if skill is None:
            return {"ok": False, "error": "没这张卡"}
        if not self._is_mine(sid):
            return {"ok": False, "error": "不是我造的卡，不能这样撤"}
        removed = False
        if not skill.enabled:
            try:
                shutil.rmtree(skill.path.parent, ignore_errors=True)
                removed = True
            except OSError as exc:
                log.warning("删草稿卡失败：%s", exc)
        else:
            try:
                self.kit.set_enabled(sid, False)
            except (ValueError, OSError, RuntimeError) as exc:
                return {"ok": False, "error": str(exc)[:200]}
        self.kit.reload()
        self._log({"id": sid, "ok": True, "kind": "rollback", "removed": removed, "why": why[:200]})
        return {"ok": True, "id": sid, "removed": removed}

    # ------------------------------------------------------------------ 一步到位
    def forge(self, llm: Any, description: str, *, source: str = SOURCE_SELF) -> dict[str, Any]:
        """她想要个本事 → 生成 → 草稿 → 自检 → 挂上/撤掉。返回结果里带 failed 便于她回话。"""
        desc = str(description or "").strip()
        if not self.enabled():
            return {"ok": False, "error": "自造能力卡的开关关着"}
        if not desc:
            return {"ok": False, "error": "没说要什么本事"}
        if len(self.mine()) >= self.max_cards():
            return {"ok": False, "error": f"自己造的卡已经有 {self.max_cards()} 张了"}
        existing = [s.name for s in self.kit.all()]
        raw = ""
        try:
            raw = llm.chat(
                self.prompt_for(desc, existing),
                purpose="skill_forge",
                json_mode=True,
                temperature=0.6,
            )
        except Exception as exc:  # noqa: BLE001  模型层什么都会抛
            self._log({"ok": False, "description": desc, "error": f"生成失败：{exc}"[:200]})
            return {"ok": False, "error": f"生成失败：{exc}"[:200]}
        spec = _extract_json(raw)
        if not spec:
            self._log({"ok": False, "description": desc, "error": "模型没给出 JSON"})
            return {"ok": False, "error": "模型没给出能用的 JSON"}
        spec.setdefault("description", desc)
        made = self.draft(spec, source=source)
        if not made.get("ok"):
            self._log({"ok": False, "description": desc, "error": made.get("error", "")})
            return {"ok": False, "error": made.get("error", "草稿没写出来")}
        sid = str(made["id"])
        published = self.publish(sid)
        if not published.get("ok"):
            failed = self.failed({"checks": published.get("checks") or []})
            self.rollback(sid, why="自检没过：" + "、".join(failed))
            self._log(
                {"ok": False, "description": desc, "id": sid, "failed": failed,
                 "error": published.get("error", "")}
            )
            return {"ok": False, "id": sid, "failed": failed, "error": published.get("error", "自检没过")}
        skill = self.kit.get(sid)
        self._log({"ok": True, "description": desc, "id": sid, "name": (skill.name if skill else sid)})
        return {
            "ok": True,
            "id": sid,
            "name": skill.name if skill else sid,
            "desc": skill.desc if skill else "",
            "keywords": list(skill.keywords) if skill else [],
        }