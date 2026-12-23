# -*- coding: utf-8 -*-
"""P1 轻量规划器（2026-11-19）。

只把**高确定性的单步命令**编译成工程任务：
- 新建文件夹、复制、移动、压缩、隔离；
- 显式给出 http/https 的“打开网址”，验收用页面地址；
- 不猜“打开学习通做作业”这种需要页面识别/登录的长流程；
- 没有明确路径/网址就不生成步骤，避免凭空伪造。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

from .goal_stack import GoalTask, MacroStep


def _clean(text: str) -> str:
    return str(text or "").strip().strip('"').strip("'").strip()


def _resolver(fileops: Any = None) -> Callable[[str], Path]:
    if fileops is not None and hasattr(fileops, "resolve"):
        return lambda text: Path(fileops.resolve(_clean(text)))
    return lambda text: Path(_clean(text)).expanduser()


def _task(goal: str, step: MacroStep, criteria: dict[str, Any], owner: int) -> GoalTask:
    return GoalTask(
        task_id="t1",
        title="执行一步",
        goal=str(goal)[:300],
        owner=int(owner or 0),
        steps=[step],
        success_criteria=[criteria],
    )


def compile_goal(goal: str, *, fileops: Any = None, owner: int = 0) -> list[GoalTask]:
    """把明确文件命令编译成一个可执行任务；不认识返回空列表。"""
    raw = str(goal or "").strip()
    if not raw:
        return []
    resolve = _resolver(fileops)

    mk = re.search(r"^(?:新建文件夹|建文件夹|mkdir)\s+(.+)$", raw, re.I)
    if mk:
        path = resolve(mk.group(1))
        step = MacroStep(
            id="s1", title=f"新建目录 {path.name}", cap="file.mkdir",
            args={"path": str(path)}, level="L1",
            verify={"type": "is_dir", "path": str(path)},
        )
        return [_task(raw, step, {"type": "is_dir", "path": str(path)}, owner)]

    wr = re.search(r"^(?:新建文件|写文件|writefile|write_file)\s+(\S+)\s*"
                   r"(?:内容|写入内容|写入)[：:]?\s*(.*)$", raw, re.I | re.S)
    wr_empty = re.search(r"^(?:新建文件|写文件|writefile|write_file)\s+(\S+)$", raw, re.I)
    if wr or wr_empty:
        path = resolve((wr or wr_empty).group(1))
        text = _clean(wr.group(2)) if wr else ""
        checks: list[dict[str, Any]] = [{"type": "is_file", "path": str(path)}]
        if text:
            checks.append({"type": "file_equals", "path": str(path), "text": text})
        else:
            checks.append({"type": "size_max", "path": str(path), "bytes": 0})
        step = MacroStep(
            id="s1", title=f"写文件 {path.name}", cap="file.write",
            args={"path": str(path), "text": text}, level="L1",
            verify={"type": "all", "checks": checks},
        )
        return [_task(raw, step, {"type": "all", "checks": checks}, owner)]

    ap = re.search(r"^(?:追加文件|追加内容|追加文本|appendfile|append_file)\s+(\S+)\s*"
                   r"(?:内容|追加内容|追加)[：:]?\s*(.*)$", raw, re.I | re.S)
    if ap:
        path = resolve(ap.group(1))
        text = _clean(ap.group(2))
        if not text:
            return []
        checks = [{"type": "is_file", "path": str(path)},
                  {"type": "file_contains", "path": str(path), "text": text}]
        step = MacroStep(
            id="s1", title=f"追加文件 {path.name}", cap="file.append",
            args={"path": str(path), "text": text}, level="L1",
            verify={"type": "all", "checks": checks},
        )
        return [_task(raw, step, {"type": "all", "checks": checks}, owner)]

    ow = re.search(r"^(?:覆盖文件|覆盖文本|重写文件|改写文件|overwritefile|overwrite_file)\s+(\S+)\s*"
                   r"(?:内容|覆盖内容|重写内容)[：:]?\s*(.*)$", raw, re.I | re.S)
    if ow:
        path = resolve(ow.group(1))
        text = _clean(ow.group(2))
        checks = [{"type": "is_file", "path": str(path)}]
        if text:
            checks.append({"type": "file_equals", "path": str(path), "text": text})
        else:
            checks.append({"type": "size_max", "path": str(path), "bytes": 0})
        step = MacroStep(
            id="s1", title=f"覆盖文件 {path.name}", cap="file.overwrite",
            args={"path": str(path), "text": text}, level="L1",
            verify={"type": "all", "checks": checks},
        )
        return [_task(raw, step, {"type": "all", "checks": checks}, owner)]

    rn = re.search(r"^(?:重命名|改名|rename)\s+(.+?)\s+(?:为|到|->|→)\s+(\S+)$", raw, re.I)
    if rn:
        src = resolve(rn.group(1))
        new_name = _clean(rn.group(2))
        if not new_name or any(ch in new_name for ch in "\\/:*?\"<>|"):
            return []
        dst = src.with_name(new_name)
        checks = [{"type": "exists", "path": str(dst)},
                  {"type": "not_exists", "path": str(src)}]
        step = MacroStep(
            id="s1", title=f"重命名 {src.name} → {new_name}", cap="file.rename",
            args={"path": str(src), "new_name": new_name}, level="L1",
            verify={"type": "all", "checks": checks},
        )
        return [_task(raw, step, {"type": "all", "checks": checks}, owner)]

    cp = re.search(r"^(?:复制|拷贝|copy)\s+(.+?)\s+(?:到|->|→)\s+(.+)$", raw, re.I)
    if cp:
        src, dst = resolve(cp.group(1)), resolve(cp.group(2))
        step = MacroStep(
            id="s1", title=f"复制 {src.name}", cap="file.copy",
            args={"src": str(src), "dst": str(dst)}, level="L1",
            verify={"type": "all", "checks": [
                {"type": "is_file", "path": str(dst)},
            ]},
        )
        return [_task(raw, step, {"type": "is_file", "path": str(dst)}, owner)]

    mv = re.search(r"^(?:移动|move)\s+(.+?)\s+(?:到|->|→)\s+(.+)$", raw, re.I)
    if mv:
        src, dst = resolve(mv.group(1)), resolve(mv.group(2))
        step = MacroStep(
            id="s1", title=f"移动 {src.name}", cap="file.move",
            args={"src": str(src), "dst": str(dst)}, level="L1",
            verify={"type": "all", "checks": [
                {"type": "is_file", "path": str(dst)},
                {"type": "not_exists", "path": str(src)},
            ]},
        )
        return [_task(raw, step, {"type": "is_file", "path": str(dst)}, owner)]

    ar = re.search(r"^(?:压缩|打包|archive)\s+(.+?)\s+(?:到|->|→)\s+(.+)$", raw, re.I)
    if ar:
        src, dst = resolve(ar.group(1)), resolve(ar.group(2))
        if dst.suffix.lower() != ".zip":
            return []
        step = MacroStep(
            id="s1", title=f"压缩 {src.name}", cap="file.archive",
            args={"src": str(src), "dst": str(dst)}, level="L1",
            verify={"type": "is_file", "path": str(dst)},
        )
        return [_task(raw, step, {"type": "is_file", "path": str(dst)}, owner)]

    tr = re.search(r"^(?:隔离|trash)\s+(.+)$", raw, re.I)
    if tr:
        path = resolve(tr.group(1))
        step = MacroStep(
            id="s1", title=f"隔离 {path.name}", cap="file.trash",
            args={"path": str(path)}, level="L1",
            verify={"type": "not_exists", "path": str(path)},
        )
        return [_task(raw, step, {"type": "not_exists", "path": str(path)}, owner)]

    web = re.search(r"^(?:打开网址|打开网页|访问网址|访问网页|openurl|open_url)\s+"
                    r"(https?://[^\s]+)$", raw, re.I)
    if web:
        url = web.group(1).strip()
        host = urlsplit(url).netloc
        if not host:
            return []
        step = MacroStep(
            id="s1", title=f"打开网页 {host}", cap="browser.open",
            args={"url": url}, level="L1",
            verify={"type": "page_url_contains", "text": host},
        )
        return [_task(raw, step, {"type": "page_url_contains", "text": host}, owner)]

    # 整理是复合动作；计划本身可自动，但最终归类是否合主人意仍要人工验收。
    org = re.search(r"^(?:整理|收拾|归档)\s*(桌面|下载|文档)$", raw, re.I)
    if org:
        root = {"桌面": "desktop", "下载": "downloads", "文档": "documents"}[org.group(1)]
        step = MacroStep(
            id="s1", title=f"整理{org.group(1)}", cap="file.organize_execute",
            args={"root_name": root}, level="L1",
            verify={"type": "manual", "detail": f"核对{org.group(1)}归类结果"},
        )
        return [_task(raw, step, {"type": "manual", "detail": "核对归类结果"}, owner)]

    return []


def preview(goals: list[GoalTask]) -> str:
    if not goals:
        return "这个目标还没有可执行宏步骤，执行器不猜。"
    lines = ["规划结果："]
    for task in goals:
        lines.append(f"- {task.title}（{len(task.steps)} 个宏步骤）")
        for step in task.steps:
            lines.append(f"  · {step.title}｜{step.cap or step.kind}｜{step.verify.get('type') or '无验收'}")
    return "\n".join(lines)
