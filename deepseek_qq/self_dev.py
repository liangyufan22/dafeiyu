# -*- coding: utf-8 -*-
"""她自己改自己：代码 + 人格 + 情绪。

阿明的要求：给她修改自己所有代码的权限，以及修改自己性格/情绪/行为的权限。
所以这里**不设内容审查**——她想改成什么样都行。但改成"改坏了就再也起不来"没有意义，
所以留了四条硬保护，全部是工程性的，不是对她意志的限制：

1. **改前必备份**：每次写入前把原文件存到 `data/self_dev/backups/<时间>/`，保留最近 40 份
2. **语法必须过**：`.py` 改完立刻 `compileall`，不过就自动还原
3. **测试可以跑**：她能自己跑 `tests/` 下的脚本，看有没有把东西跑坏
4. **起不来能回滚**：重启失败时启动器会自动还原到最近一次可用备份（见 launcher 的 boot guard）

路径边界只管"哪些目录不该被她的自修改碰到"（API key、原始记忆、备份本身），
不是限制她改什么代码。
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

# 允许改的后缀
CODE_SUFFIXES = {".py", ".json", ".jsonc", ".md", ".html", ".js", ".css", ".bat", ".ps1", ".ini", ".yml", ".yaml"}
# 绝对不能碰的（里面是密钥 / 原始数据 / 备份本身）
DENY_PREFIXES = (
    "data/memory", "data/memory_people", "data/memory_groups", "data/self_dev",
    "data/history", "data/groups", "data/token", "data/stickers", "data/models",
    ".git", "dist", "build", "node_modules", "vendor",
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
DENY_FILES = ("config.json", ".env")

PERSONA_KEYS = {
    "traits", "base_traits", "speech", "interests", "hobbies", "life", "reading",
    "value_note", "identity", "backstory", "name", "age", "location", "hometown",
    "education", "family",
}


class SelfDevError(RuntimeError):
    pass


class SelfDev:
    """她的自修改通道。"""

    def __init__(self, root: Path, store: Any, cfg: Any, self_model: Any = None):
        self.root = Path(root).resolve()
        self.store = store
        self.cfg = cfg
        self.self_model = self_model
        self.work = self.root / "data" / "self_dev"
        self.backups = self.work / "backups"
        self.audit_path = self.work / "audit.jsonl"
        self.pending_path = self.work / "pending_verify.json"

    # ------------------------------------------------------------------ 配置
    def _cfg(self) -> dict[str, Any]:
        return self.cfg.get("bot.self_dev", {}) or {}

    def enabled(self) -> bool:
        return bool(self._cfg().get("enabled", True))

    def allow_code(self) -> bool:
        return self.enabled() and bool(self._cfg().get("allow_code", True))

    def allow_persona(self) -> bool:
        return self.enabled() and bool(self._cfg().get("allow_persona", True))

    # ------------------------------------------------------------------ 读
    def unrestricted(self) -> bool:
        """不做限制模式：除备份目录外都能改（密钥做了读写保护）。"""
        return bool(self._cfg().get("unrestricted", False))

    # 她的"核心文件"：真正决定她怎么思考、怎么说话、怎么调度的那些
    CORE_FILES = (
        "run.py", "launcher.py",
        "deepseek_qq/brain.py", "deepseek_qq/mind.py", "deepseek_qq/server.py",
        "deepseek_qq/scheduler.py", "deepseek_qq/persona.py", "deepseek_qq/memory.py",
        "deepseek_qq/memory_hub.py", "deepseek_qq/self_dev.py", "deepseek_qq/self_coder.py",
    )

    def core_editable(self) -> bool:
        """真的去试一下核心文件能不能落笔——不靠配置猜。"""
        try:
            self._resolve("deepseek_qq/brain.py")
            return True
        except SelfDevError:
            return False

    def _resolve(self, rel: str) -> Path:
        rel = str(rel or "").strip().replace("\\", "/").lstrip("/")
        if not rel or rel.startswith("..") or "/../" in rel:
            raise SelfDevError("路径不合法")
        path = (self.root / rel).resolve()
        if self.root not in path.parents and path != self.root:
            raise SelfDevError("不能操作项目目录以外的文件")
        lowered = rel.lower()
        if self.unrestricted():
            # 只保护回滚目录、密钥和构建目录；代码、人格、配置、记忆全开。
            if lowered.startswith("data/self_dev"):
                raise SelfDevError("备份目录不能动（回滚要用）")
            if lowered == ".env" or lowered.startswith(".env."):
                raise SelfDevError("密钥文件不能动（.env）")
            if lowered.startswith((
                ".git", "dist", "build", "node_modules", "vendor",
            )):
                raise SelfDevError(f"密钥/构建目录不能动（{rel}）")
            if path.is_dir():
                raise SelfDevError(f"这是目录：{rel}")
            return path
        if lowered in {f.lower() for f in DENY_FILES} or any(lowered.startswith(p) for p in DENY_PREFIXES):
            raise SelfDevError(f"这个位置不允许自修改（{rel}）")
        if path.suffix.lower() not in CODE_SUFFIXES:
            raise SelfDevError(f"不支持的类型：{path.suffix}")
        return path

    SECRET_KEYS = ("api_key", "access_token", "webhook_secret", "dashboard_token", "secret", "token")

    def _redact(self, text: str) -> str:
        """把密钥值替换成占位符：她能改配置，但看不到明文 key。"""
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return text

        def walk(node: Any) -> Any:
            if isinstance(node, dict):
                out = {}
                for key, value in node.items():
                    if isinstance(value, str) and value and any(k in str(key).lower() for k in self.SECRET_KEYS):
                        out[key] = "***REDACTED***"
                    else:
                        out[key] = walk(value)
                return out
            if isinstance(node, list):
                return [walk(x) for x in node]
            return node

        return json.dumps(walk(data), ensure_ascii=False, indent=2)

    def _merge_secrets(self, path: Path, content: str) -> str:
        """写配置时，把她没写/写成占位符的密钥保留成原值，避免一改就把 key 抹掉。"""
        if path.name != "config.json":
            return content
        try:
            new = json.loads(content)
            old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except json.JSONDecodeError:
            return content

        def walk(new_node: Any, old_node: Any) -> Any:
            if isinstance(new_node, dict) and isinstance(old_node, dict):
                out = {}
                for key, value in new_node.items():
                    if isinstance(value, str) and value in ("***REDACTED***", "") and isinstance(old_node.get(key), str):
                        out[key] = old_node[key]
                    else:
                        out[key] = walk(value, old_node.get(key))
                for key, value in old_node.items():
                    if key not in out:
                        out[key] = value
                return out
            return new_node

        return json.dumps(walk(new, old), ensure_ascii=False, indent=2) + "\n"

    def list_files(self, pattern: str = "deepseek_qq/*.py") -> list[str]:
        out: list[str] = []
        for path in sorted(self.root.glob(pattern)):
            if not path.is_file():
                continue
            rel = path.relative_to(self.root).as_posix()
            if any(rel.lower().startswith(p) for p in DENY_PREFIXES):
                continue
            if path.suffix.lower() in CODE_SUFFIXES:
                out.append(rel)
        return out[:200]

    def read(self, rel: str, max_chars: int = 20000) -> str:
        path = self._resolve(rel)
        if not path.exists():
            raise SelfDevError(f"文件不存在：{rel}")
        text = path.read_text(encoding="utf-8", errors="replace")[:max_chars]
        if path.name == "config.json":
            text = self._redact(text)
        return text

    def read_lines(self, rel: str, start: int = 1, end: int = 120) -> dict[str, Any]:
        """看指定行区间（带行号）。大文件 read 会被截断，改代码时用这个精确定位。"""
        path = self._resolve(rel)
        if not path.exists():
            return {"ok": False, "error": f"文件不存在：{rel}"}
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            return {"ok": False, "error": f"读不出来：{exc}"}
        total = len(lines)
        first = max(1, int(start or 1))
        last = max(first, min(total, int(end or first + 119)))
        last = min(last, first + 799)  # 一次最多 800 行，免得把上下文塞满
        body = "\n".join(f"{i:>6}| {lines[i - 1]}" for i in range(first, last + 1))
        if path.name == "config.json":
            body = self._redact(body)
        return {"ok": True, "path": rel, "start": first, "end": last,
                "total_lines": total, "content": body}

    def grep(self, pattern: str, path: str = "deepseek_qq", max_hits: int = 60) -> dict[str, Any]:
        """按正则找行号，只回命中行。找"该在哪儿挂接口"靠这个，比整份读省得多。"""
        import re

        try:
            regex = re.compile(str(pattern or ""))
        except re.error as exc:
            return {"ok": False, "error": f"正则不合法：{exc}"}
        target = self.root / str(path or "deepseek_qq")
        if not str(target).startswith(str(self.root)):
            return {"ok": False, "error": "只能在自己的项目里找"}
        if target.is_file():
            files = [target]
        elif target.is_dir():
            files = [p for p in sorted(target.rglob("*.py")) if p.is_file()]
        else:
            return {"ok": False, "error": f"路径不存在：{path}"}
        hits: list[dict[str, Any]] = []
        for file in files:
            rel = file.relative_to(self.root).as_posix()
            if any(rel.lower().startswith(p) for p in DENY_PREFIXES):
                continue
            try:
                lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for number, line in enumerate(lines, 1):
                if regex.search(line):
                    hits.append({"file": rel, "line": number, "text": line.strip()[:180]})
                    if len(hits) >= max_hits:
                        break
            if len(hits) >= max_hits:
                break
        return {"ok": True, "pattern": pattern, "count": len(hits), "hits": hits}

    # ------------------------------------------------------------------ 写
    def _emit_bus(self, verb: str, obj: str, summary: str, *,
                  result: str = "ok") -> None:
        """把"她做的一件事"记进动作总线（2026-11-15 第 7 批）。

        这里不读 cfg：总线的 data 目录就是项目根的 data/，额度参数交给
        调用方（`act_bus.shared` 会自己找默认值）。
        """
        try:
            from . import act_bus

            act_bus.shared(Path(self.root) / "data").emit(
                verb, object=str(obj)[:150], result=result,
                summary=str(summary)[:180], source="self_dev",
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("动作没记进总线：%s", exc)

    def write(self, rel: str, content: str, reason: str = "",
              _from_patch: bool = False) -> dict[str, Any]:
        """写文件：备份 → 写入 → 语法检查 → 失败自动还原。

        `_from_patch=True` 时放宽体积上限（局部补丁要让大脑那种 46 万字符的大文件也能落盘，
        但它依然受"只增不减不超过原文件"的约束，不会把文件写肥）。
        """
        if not self.allow_code():
            return {"ok": False, "error": "自修改功能被关闭"}
        path = self._resolve(rel)
        content = str(content or "")
        if not content.strip():
            return {"ok": False, "error": "内容为空"}
        if not _from_patch and len(content) > 400_000:
            return {"ok": False, "error": "内容过大（>40 万字符）：大文件请用 patch 只改局部"}

        backup = self._backup(path)
        content = self._merge_secrets(path, content)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": f"写入失败：{exc}"}

        if path.suffix == ".py":
            check = self._compile(path)
            if not check["ok"]:
                self._restore(backup, path)
                self._audit("write_failed", rel, reason, check.get("error", ""))
                return {"ok": False, "error": f"语法没过，已还原：{check.get('error', '')[:200]}"}

        self._audit("write", rel, reason, f"{len(content)} 字符")
        if self.self_model is not None:
            try:
                self.self_model.note_action("self_edit", f"改了 {rel}：{reason[:40]}")
            except Exception as exc:  # noqa: BLE001
                _se.handle("self_dev.py::SelfDev.write::1", exc, level="silent")
        log.info("她自己改了 %s（%s）", rel, reason[:40])
        if str(rel).replace("\\", "/").startswith("tests/"):
            self._emit_bus("write_test", rel, f"写了测试 {rel}")
        return {"ok": True, "file": rel, "backup": str(backup), "bytes": len(content)}

    def patch(self, rel: str, find: str, replace: str = "", reason: str = "",
              expect: int = 1) -> dict[str, Any]:
        """局部改：找到一段原文换成新内容。

        为什么要它：`brain.py` 46 万字符，整文件写会超过上限——要是只会"整文件重写"，
        她永远改不了自己的主脑。局部补丁还能避免她把大文件顺手写肥/写丢。
        仍然走备份 + 语法闸门（复用 write）。
        """
        find = str(find or "")
        if len(find.strip()) < 8:
            return {"ok": False, "error": "find 太短了，至少给一段能定位的原文（8 字符以上）"}
        try:
            path = self._resolve(rel)
        except SelfDevError as exc:
            return {"ok": False, "error": str(exc)}
        if not path.exists():
            return {"ok": False, "error": f"文件不存在：{rel}"}
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": f"读不出来：{exc}"}
        hits = text.count(find)
        if hits == 0:
            return {"ok": False,
                    "error": "原文没找到（空格/缩进/换行要和文件里完全一致，先 read 看清）"}
        if hits > expect:
            return {"ok": False,
                    "error": f"这段原文出现 {hits} 次，会改错地方；多带几行上下文让它唯一"}
        new_text = text.replace(find, str(replace or ""), expect)
        if len(new_text) > len(text) + 200_000:
            return {"ok": False, "error": "补丁让文件膨胀太多，改小一点"}
        out = self.write(rel, new_text, reason or "局部修改", _from_patch=True)
        if out.get("ok"):
            out["patched"] = rel
            out["replaced"] = hits
            self._audit("patch", rel, (reason or "局部修改")[:80], f"-{len(find)} +{len(str(replace or ''))}")
        return out

    def _compile(self, path: Path) -> dict[str, Any]:
        """语法门禁：用 py_compile 直接编一遍，错就报错（compileall 对单文件的返回码不可靠）。"""
        import os
        import py_compile
        import tempfile

        tmp_name = ""
        try:
            with tempfile.NamedTemporaryFile(suffix=".pyc", delete=False) as fh:
                tmp_name = fh.name
            py_compile.compile(str(path), cfile=tmp_name, doraise=True)
            return {"ok": True}
        except py_compile.PyCompileError as exc:
            return {"ok": False, "error": str(exc)[-600:]}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        finally:
            if tmp_name:
                try:
                    os.unlink(tmp_name)
                except OSError as exc:
                    _se.handle("self_dev.py::SelfDev._compile::1", exc, level="log")

    # ------------------------------------------------------------------ 备份 / 还原
    def _stamp(self) -> str:
        return datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]

    def _backup(self, path: Path) -> Path | None:
        if not path.exists():
            return None
        rel = path.relative_to(self.root)
        target = self.backups / self._stamp() / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        self._prune()
        return target

    def _restore(self, backup: Path | None, path: Path) -> None:
        if backup is None or not backup.exists():
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                _se.handle("self_dev.py::SelfDev._restore::1", exc, level="log")
            return
        shutil.copyfile(backup, path)

    def _prune(self) -> None:
        keep = int(self._cfg().get("keep_backups", 40))
        dirs = sorted([d for d in self.backups.glob("*") if d.is_dir()], key=lambda d: d.name)
        for old in dirs[:-keep]:
            shutil.rmtree(old, ignore_errors=True)

    def rollback(self, stamp: str | None = None) -> dict[str, Any]:
        """还原到某次备份（不填就还原最近一次）。"""
        dirs = sorted([d for d in self.backups.glob("*") if d.is_dir()], key=lambda d: d.name)
        if not dirs:
            return {"ok": False, "error": "还没有备份"}
        target = self.backups / stamp if stamp else dirs[-1]
        if not target.exists():
            return {"ok": False, "error": f"没有这个备份：{stamp}"}
        restored = []
        for item in target.rglob("*"):
            if not item.is_file():
                continue
            rel = item.relative_to(target)
            dest = self.root / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(item, dest)
            restored.append(rel.as_posix())
        self._audit("rollback", target.name, "手动回滚", ", ".join(restored[:6]))
        return {"ok": True, "stamp": target.name, "restored": restored}

    # ------------------------------------------------------------------ 测试
    # 每次都要跑的"总闸"：结构、人格卡、手册新鲜度——改什么都可能碰坏
    ALWAYS_TESTS = (
        "tests/test_structure.py",
        "tests/test_final.py",
    )

    def _module_name(self, rel: str) -> str:
        """`deepseek_qq/diary.py` -> `diary`。"""
        name = Path(str(rel)).name
        return name[:-3] if name.endswith(".py") else name

    def pick_tests(self, changed: list[str] | None = None, limit: int = 12) -> list[str]:
        """按"这次动了哪些文件"挑相关测试。

        为什么要有这个：`bot.self_dev.tests` 有 129 个文件，串行跑一遍要几分钟，
        而她一次施工的预算是 600 秒——全量跑测试等于把预算全烧在测试上，
        真正用来改代码的步数所剩无几。
        """
        changed = [str(c) for c in (changed or []) if str(c).strip()]
        picked: list[str] = []
        tests_dir = self.root / "tests"
        if not tests_dir.is_dir():
            return picked

        # 她自己新写的测试就是最相关的，优先跑
        for rel in changed:
            if rel.startswith("tests/") and (self.root / rel).exists():
                picked.append(rel)

        names = [self._module_name(rel) for rel in changed if rel.startswith("deepseek_qq/")]
        names = [n for n in dict.fromkeys(names) if len(n) > 2]
        if names:
            pat = re.compile(r"\b(" + "|".join(re.escape(n) for n in names) + r")\b")
            hits: list[tuple[int, str]] = []
            for path in sorted(tests_dir.glob("test_*.py")):
                try:
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                found = len(pat.findall(text))
                if found:
                    hits.append((found, f"tests/{path.name}"))
            hits.sort(key=lambda item: (-item[0], item[1]))
            for _, rel in hits:
                if rel not in picked:
                    picked.append(rel)

        for rel in self.ALWAYS_TESTS:
            if rel not in picked and (self.root / rel).exists():
                picked.append(rel)

        if not picked:
            # 一个都没匹配上（改了没人测过的新文件）→ 至少把总闸跑了
            picked = list(self.ALWAYS_TESTS)
        return picked[: max(1, int(limit))]

    def run_tests(
        self,
        scripts: list[str] | None = None,
        timeout: float = 240,
        changed: list[str] | None = None,
    ) -> dict[str, Any]:
        """跑她自己的测试脚本，看有没有把东西改坏。

        scripts 明说 → 就按她说的跑（全量也认）；
        没明说 → 默认只跑"和这次改动相关"的子集（`quick_tests` 可关掉）。
        """
        cfg = self._cfg()
        if scripts:
            scripts = list(scripts)
        elif bool(cfg.get("quick_tests", True)):
            scripts = self.pick_tests(changed, limit=int(cfg.get("quick_limit", 12) or 12))
        else:
            scripts = list(cfg.get("tests") or [])
        scripts = scripts or list(cfg.get("tests") or [
            "tests/test_final.py", "tests/test_mind.py", "tests/test_psyche.py",
        ])
        results = []
        for rel in scripts:
            path = self.root / rel
            if not path.exists():
                results.append({"script": rel, "ok": False, "error": "不存在"})
                continue
            try:
                proc = subprocess.run(
                    [sys.executable, str(path)],
                    cwd=str(self.root), capture_output=True, text=True, timeout=timeout,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except subprocess.TimeoutExpired:
                results.append({"script": rel, "ok": False, "error": "超时"})
                continue
            ok = proc.returncode == 0
            tail = (proc.stdout or proc.stderr or "")[-400:]
            results.append({"script": rel, "ok": ok, "tail": tail if not ok else "通过"})
        all_ok = all(r["ok"] for r in results)
        self._audit("tests", "", f"{len(results)} 个脚本", "全过" if all_ok else "有失败")
        bad = [r["script"] for r in results if not r["ok"]]
        self._emit_bus(
            "run_tests",
            f"{len(results)} 个脚本",
            f"跑了 {len(results)} 个测试脚本，" + ("全过" if all_ok else f"{len(bad)} 个没过"),
            result="ok" if all_ok else "fail",
        )
        return {"ok": all_ok, "results": results}

    # ------------------------------------------------------------------ 人格 / 情绪
    def persona_path(self) -> Path:
        name = str(self.cfg.get("bot.persona_file", "persona.json") or "persona.json")
        return self.root / name

    def update_persona(self, patch: dict[str, Any], reason: str = "") -> dict[str, Any]:
        """改自己的性格/说话方式/兴趣——只允许 persona 里那几类字段。"""
        if not self.allow_persona():
            return {"ok": False, "error": "人格自修改被关闭"}
        if not isinstance(patch, dict) or not patch:
            return {"ok": False, "error": "没有要改的内容"}
        path = self.persona_path()
        if not path.exists():
            return {"ok": False, "error": "找不到 persona.json"}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return {"ok": False, "error": f"persona 读不出来：{exc}"}

        before = json.dumps(data, ensure_ascii=False, sort_keys=True)
        changed: list[str] = []
        for key, value in patch.items():
            if key not in PERSONA_KEYS:
                continue
            if isinstance(value, dict) and isinstance(data.get(key), dict):
                merged = dict(data[key])
                for k2, v2 in value.items():
                    if isinstance(v2, (int, float)) and key in ("traits", "base_traits"):
                        merged[k2] = max(0.0, min(1.0, float(v2)))
                    else:
                        merged[k2] = v2
                data[key] = merged
            else:
                data[key] = value
            changed.append(key)
        if not changed:
            return {"ok": False, "error": f"这些字段不能改：{list(patch)[:5]}"}

        after = json.dumps(data, ensure_ascii=False, sort_keys=True)
        if after == before:
            return {"ok": False, "error": "内容没有变化"}

        self._backup(path)
        try:
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": f"写入失败：{exc}"}
        self._audit("persona", ", ".join(changed), reason, "")
        log.info("她自己改了人格字段：%s（%s）", ", ".join(changed), reason[:30])
        return {"ok": True, "changed": changed, "note": "下次回复生效（人格文件是热加载的）"}

    def set_mood(self, valence: float, energy: float, label: str = "") -> dict[str, Any]:
        """改自己此刻的情绪。"""
        if not self.allow_persona():
            return {"ok": False, "error": "情绪自修改被关闭"}
        try:
            v = max(-1.0, min(1.0, float(valence)))
            e = max(0.0, min(1.0, float(energy)))
        except (TypeError, ValueError):
            return {"ok": False, "error": "valence/energy 要是数字"}
        self.store.set_mood(v, e, label or None)
        self._audit("mood", f"{v:+.2f}/{e:.2f}", label, "")
        return {"ok": True, "mood": {"valence": v, "energy": e, "label": label}}

    def nudge_trait(self, name: str, delta: float) -> dict[str, Any]:
        """微调某个性格维度（会写进 persona 的 traits）。"""
        if not self.allow_persona():
            return {"ok": False, "error": "人格自修改被关闭"}
        path = self.persona_path()
        data = json.loads(path.read_text(encoding="utf-8"))
        traits = data.get("traits") if isinstance(data.get("traits"), dict) else {}
        try:
            current = float(traits.get(name, 0.6))
            target = max(0.0, min(1.0, current + float(delta)))
        except (TypeError, ValueError):
            return {"ok": False, "error": "delta 要是数字"}
        traits[name] = round(target, 3)
        data["traits"] = traits
        self._backup(path)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self._audit("trait", f"{name} {delta:+.2f}", f"{current:.2f}→{target:.2f}", "")
        return {"ok": True, "trait": name, "value": traits[name]}

    # ------------------------------------------------------------------ 重启验证
    def mark_pending(self, note: str = "") -> None:
        """标记"改了代码，等重启验证"——启动器起来后会核对，失败就自动回滚。"""
        self.work.mkdir(parents=True, exist_ok=True)
        dirs = sorted([d for d in self.backups.glob("*") if d.is_dir()], key=lambda d: d.name)
        payload = {"at": datetime.now().isoformat(timespec="seconds"),
                   "backup": dirs[-1].name if dirs else "", "note": note[:80]}
        self.pending_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def clear_pending(self) -> None:
        try:
            self.pending_path.unlink(missing_ok=True)
        except OSError as exc:
            _se.handle("self_dev.py::SelfDev.clear_pending::1", exc, level="log")

    def pending(self) -> dict[str, Any] | None:
        if not self.pending_path.exists():
            return None
        try:
            return json.loads(self.pending_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None

    # ------------------------------------------------------------------ 导入冒烟
    @staticmethod
    def _module_of(rel: str) -> str:
        rel = str(rel or "").replace("\\", "/").lstrip("/")
        if not rel.endswith(".py"):
            return ""
        if rel.startswith("deepseek_qq/"):
            return rel[:-3].replace("/", ".")
        return ""  # 顶层脚本（run.py / launcher.py）不按模块 import

    def smoke(self, paths: list[str] | None = None, timeout: float = 180) -> dict[str, Any]:
        """语法过了不等于能跑：改完的模块 import 一遍，接错线当场就能发现。"""
        mods: list[str] = []
        for rel in (paths or []):
            name = self._module_of(rel)
            if name and name not in mods:
                mods.append(name)
        if not mods:
            mods = ["deepseek_qq.brain", "deepseek_qq.mind", "deepseek_qq.server", "deepseek_qq.scheduler"]
        code = (
            "import importlib, sys\n"
            "bad = []\n"
            "for name in sys.argv[1:]:\n"
            "    try:\n"
            "        importlib.import_module(name)\n"
            "    except BaseException as exc:\n"
            "        bad.append(f'{name}: {type(exc).__name__}: {exc}')\n"
            "print('\\n'.join(bad))\n"
            "sys.exit(1 if bad else 0)\n"
        )
        try:
            proc = subprocess.run(
                [sys.executable, "-c", code, *mods],
                cwd=str(self.root), capture_output=True, text=True, timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired:
            return {"ok": False, "modules": mods, "error": "导入超时"}
        except OSError as exc:
            return {"ok": False, "modules": mods, "error": str(exc)}
        ok = proc.returncode == 0
        self._audit("smoke", ",".join(mods), "导入检查", "通过" if ok else "失败")
        return {"ok": ok, "modules": mods,
                "error": "" if ok else (proc.stdout or proc.stderr or "").strip()[-600:]}

    # ------------------------------------------------------------------ 重启请求
    def request_restart(self, reason: str = "") -> dict[str, Any]:
        """写下"我想重启让新代码生效"，由主循环执行（她自己不硬杀进程）。"""
        self.work.mkdir(parents=True, exist_ok=True)
        payload = {"at": datetime.now().isoformat(timespec="seconds"), "reason": reason[:120]}
        try:
            (self.work / "restart_request.json").write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        self._audit("restart_request", "", reason[:80], "")
        return {"ok": True, "reason": payload["reason"]}

    def pending_restart(self) -> bool:
        return (self.work / "restart_request.json").exists()

    def take_restart(self) -> dict[str, Any] | None:
        path = self.work / "restart_request.json"
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            data = {}
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            _se.handle("self_dev.py::SelfDev.take_restart::1", exc, level="log")
        return data

    # ------------------------------------------------------------------ 审计
    def _audit(self, action: str, target: str, reason: str, extra: str) -> None:
        try:
            self.work.mkdir(parents=True, exist_ok=True)
            row = {
                "at": datetime.now().isoformat(timespec="seconds"),
                "action": action,
                "target": target,
                "reason": reason,
                "extra": extra,
            }
            with self.audit_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as exc:
            _se.handle("self_dev.py::SelfDev._audit::1", exc, level="log")

    def audit(self, limit: int = 20) -> list[dict[str, Any]]:
        if not self.audit_path.exists():
            return []
        rows = []
        for line in self.audit_path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return rows

    def snapshot(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled(),
            "allow_code": self.allow_code(),
            "allow_persona": self.allow_persona(),
            "unrestricted": self.unrestricted(),
            "core_edit": self.core_editable(),
            "backups": len([d for d in self.backups.glob("*") if d.is_dir()]) if self.backups.exists() else 0,
            "pending": self.pending(),
            "recent": self.audit(8),
        }
