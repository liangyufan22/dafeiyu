"""受控的自我优化：先出补丁，备份、编译、测试都过了才允许应用。"""

from __future__ import annotations

import difflib
import json
import logging
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .llm import LLMError, parse_json

log = logging.getLogger(__name__)

ALLOWED_PREFIXES = ("deepseek_qq/", "web/", "README.md", "config.example.json")
FORBIDDEN = (
    "os.system", "os.popen", "subprocess.", "shutil.rmtree", "eval(", "exec(",
    "__import__", "socket.", "requests.", "urllib.request.urlopen(",
)
MAX_CONTEXT = 300_000


class SelfEditor:
    def __init__(self, root: Path, data_dir: Path, llm: Any):
        self.root = Path(root)
        self.llm = llm
        self.dir = Path(data_dir) / "self_edits"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir = self.dir / "backups"

    # ---------- 读代码 ----------
    def _code_files(self) -> list[Path]:
        files = []
        for path in sorted(self.root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(self.root).as_posix()
            if "__pycache__" in rel or rel.startswith("data/") or rel.startswith(".git/"):
                continue
            if rel.endswith((".pyc", ".pyo", ".log", ".png", ".jpg", ".jpeg", ".gif", ".webp")):
                continue
            if not rel.startswith(ALLOWED_PREFIXES):
                continue
            if path.stat().st_size > 200_000:
                continue
            files.append(path)
        return files

    def _context(self) -> str:
        parts = []
        used = 0
        for path in self._code_files():
            rel = path.relative_to(self.root).as_posix()
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            block = f"\n===== {rel} =====\n{text}\n"
            if used + len(block) > MAX_CONTEXT:
                continue
            parts.append(block)
            used += len(block)
        return "".join(parts)

    # ---------- 生成提案 ----------
    def propose(self, goal: str) -> dict[str, Any]:
        goal = (goal or "").strip()
        if not goal:
            return {"ok": False, "error": "要优化什么"}
        system = (
            "你是大肥鱼的代码维护代理。根据目标阅读现有代码，提出尽量小、可测试的修改。"
            "只输出 JSON，不要解释：\n"
            '{"summary":"一句话说明改什么",'
            '"risk":"low|medium|high",'
            '"edits":[{"path":"deepseek_qq/xxx.py","find":"原文件中逐字存在的片段",'
            '"replace":"替换后的片段","reason":"为什么这样改"}]}\n'
            "规则：一次最多 8 处；find 必须与原文逐字一致且只出现一次；"
            "只改必要行，不重写整个文件；不删安全校验、权限校验、隐私边界；"
            "不引入新依赖；不改 config.json、密钥、run.py；"
            "不要加入执行系统命令、eval/exec、读密钥、外传数据的代码；"
            "改完必须能通过 compileall 和现有测试。"
            "路径只能在这些范围：deepseek_qq/、web/、README.md、config.example.json。"
        )
        user = f"目标：{goal}\n\n当前代码：\n{self._context()}"
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="self_edit",
                json_mode=True,
                temperature=0.25,
                max_tokens=6000,
            )
            data = parse_json(raw)
        except LLMError as exc:
            return {"ok": False, "error": f"生成失败：{exc}"}
        if not isinstance(data, dict):
            return {"ok": False, "error": "模型没给出 JSON"}
        edits = data.get("edits") or []
        if not isinstance(edits, list) or not edits:
            return {"ok": False, "error": "没有可应用的修改"}
        checked = []
        for edit in edits[:8]:
            if not isinstance(edit, dict):
                continue
            path = str(edit.get("path") or "").strip()
            find = str(edit.get("find") or "")
            replace = str(edit.get("replace") or "")
            if not path or not find or not replace:
                continue
            if not path.startswith(ALLOWED_PREFIXES) or ".." in path:
                return {"ok": False, "error": f"路径不在白名单：{path}"}
            target = (self.root / path).resolve()
            if self.root.resolve() not in target.parents:
                return {"ok": False, "error": f"路径越界：{path}"}
            if not target.exists():
                return {"ok": False, "error": f"文件不存在：{path}"}
            content = target.read_text(encoding="utf-8")
            if content.count(find) != 1:
                return {"ok": False, "error": f"{path} 里的 find 片段不唯一或不存在"}
            if len(replace) > 20_000:
                return {"ok": False, "error": "单处修改太大"}
            for bad in FORBIDDEN:
                if bad in replace and bad not in find:
                    return {"ok": False, "error": f"修改里包含危险调用：{bad}"}
            checked.append(
                {
                    "path": path,
                    "find": find,
                    "replace": replace,
                    "reason": str(edit.get("reason") or "")[:300],
                }
            )
        if not checked:
            return {"ok": False, "error": "没有有效修改"}
        edit_id = datetime.now().strftime("%Y%m%d_%H%M%S") + f"_{int(time.time() * 1000) % 1000:03d}"
        proposal = {
            "id": edit_id,
            "goal": goal,
            "summary": str(data.get("summary") or goal)[:300],
            "risk": str(data.get("risk") or "medium"),
            "edits": checked,
            "created": datetime.now().isoformat(timespec="seconds"),
            "status": "proposed",
        }
        (self.dir / f"{edit_id}.json").write_text(
            json.dumps(proposal, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        (self.dir / f"{edit_id}.md").write_text(self._render(proposal), encoding="utf-8")
        return {"ok": True, "proposal": self._public(proposal)}

    def _render(self, proposal: dict[str, Any]) -> str:
        lines = [
            f"# 自我优化 {proposal['id']}",
            f"- 目标：{proposal['goal']}",
            f"- 摘要：{proposal['summary']}",
            f"- 风险：{proposal['risk']}",
            "",
        ]
        for edit in proposal["edits"]:
            path = self.root / edit["path"]
            old = path.read_text(encoding="utf-8").splitlines(keepends=True)
            new_text = path.read_text(encoding="utf-8").replace(edit["find"], edit["replace"])
            new = new_text.splitlines(keepends=True)
            diff = difflib.unified_diff(
                old, new, fromfile=f"a/{edit['path']}", tofile=f"b/{edit['path']}", n=3
            )
            lines += [f"## {edit['path']}", f"{edit.get('reason', '')}", "```diff", *diff, "```", ""]
        return "\n".join(lines)

    # ---------- 列表 ----------
    def list(self) -> list[dict[str, Any]]:
        items = []
        for path in sorted(self.dir.glob("*.json"), reverse=True)[:50]:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            items.append(self._public(data))
        return items

    def get(self, edit_id: str) -> dict[str, Any] | None:
        path = self.dir / f"{Path(edit_id).name}.json"
        if not path.exists():
            return None
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

    def _public(self, proposal: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": proposal.get("id"),
            "goal": proposal.get("goal"),
            "summary": proposal.get("summary"),
            "risk": proposal.get("risk"),
            "status": proposal.get("status"),
            "created": proposal.get("created"),
            "files": sorted({e.get("path") for e in proposal.get("edits", [])}),
            "edits": len(proposal.get("edits", [])),
        }

    # ---------- 应用 / 回滚 ----------
    def apply(self, edit_id: str) -> dict[str, Any]:
        proposal = self.get(edit_id)
        if not proposal:
            return {"ok": False, "error": "找不到这个提案"}
        if proposal.get("status") == "applied":
            return {"ok": False, "error": "已经应用过了"}
        backup = self.backup_dir / str(proposal["id"])
        backup.mkdir(parents=True, exist_ok=True)
        for edit in proposal["edits"]:
            src = self.root / edit["path"]
            dst = backup / edit["path"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        try:
            for edit in proposal["edits"]:
                path = self.root / edit["path"]
                text = path.read_text(encoding="utf-8")
                if text.count(edit["find"]) != 1:
                    raise RuntimeError(f"{edit['path']} 的 find 已变化")
                path.write_text(text.replace(edit["find"], edit["replace"], 1), encoding="utf-8")
            check = subprocess.run(
                [sys.executable, "-m", "compileall", "-q", "deepseek_qq", "run.py"],
                cwd=self.root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
            if check.returncode != 0:
                raise RuntimeError((check.stderr or check.stdout or "编译失败")[-1200:])
            tests = subprocess.run(
                [sys.executable, "tests/e2e.py"],
                cwd=self.root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=240,
            )
            if tests.returncode != 0:
                raise RuntimeError((tests.stdout or tests.stderr or "测试失败")[-1200:])
        except Exception as exc:  # noqa: BLE001
            self._restore(backup, proposal)
            return {"ok": False, "error": f"应用失败，已回滚：{exc}"}
        proposal["status"] = "applied"
        proposal["applied_at"] = datetime.now().isoformat(timespec="seconds")
        (self.dir / f"{proposal['id']}.json").write_text(
            json.dumps(proposal, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return {"ok": True, "message": "改好了，重启机器人后生效"}

    def rollback(self, edit_id: str) -> dict[str, Any]:
        proposal = self.get(edit_id)
        if not proposal:
            return {"ok": False, "error": "找不到这个提案"}
        backup = self.backup_dir / str(proposal["id"])
        if not backup.exists():
            return {"ok": False, "error": "没有备份"}
        self._restore(backup, proposal)
        proposal["status"] = "rolled_back"
        (self.dir / f"{proposal['id']}.json").write_text(
            json.dumps(proposal, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return {"ok": True, "message": "已回滚，重启后生效"}

    def _restore(self, backup: Path, proposal: dict[str, Any]) -> None:
        for edit in proposal["edits"]:
            src = backup / edit["path"]
            dst = self.root / edit["path"]
            if src.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
