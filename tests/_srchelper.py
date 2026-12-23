"""读后端源码给"形状"测试用（2026-11-15 第 6 批之后）。

第 6 批把 128 个 handler 从 `server.py` 搬进 `console_panels.py`，把静态文件与用量
统计搬进 `web_io.py`。老测试都在 `server.py` 里找 `def _xxx_panel`，一搬就全红。
这里给一个口径：**只要读的是 server.py，就把同一条链上的另外两块一起读进来**，
测试仍然在"整个后端"上看形状，而不需要知道谁搬去了哪个文件。
"""

from __future__ import annotations

from pathlib import Path

# 与 server.py 同属"后端 handler 层"的兄弟文件，按需追加
COMPANIONS = ("console_panels.py", "web_io.py", "web_routes.py")


def combine(path: Path | str) -> str:
    """读 path；如果它是"被拆过的那个文件"，就把拆出去的部分也拼在后面。"""
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="replace")
    pkg_dir = p.parent if (p.parent / "panels").is_dir() else p.parent / "deepseek_qq"

    if p.name == "brain_ticks.py":
        # 第 4 批：52 个 tick 按域搬进 ticks/（house/life/media/mind/social）
        ticks = pkg_dir / "ticks"
        if ticks.is_dir():
            for f in sorted(ticks.glob("*.py")):
                text += "\n" + f.read_text(encoding="utf-8", errors="replace")
        return text

    if p.name == "brain_mind.py":
        # 2026-11-15：27 个方法搬进 mind/（qzone/self/moments/proactive/reflect）
        pkg = pkg_dir / "mind_parts"
        if pkg.is_dir():
            for f in sorted(pkg.glob("*.py")):
                text += chr(10) + f.read_text(encoding="utf-8", errors="replace")
        return text

    if p.name == "brain_commands.py":
        # 2026-11-15：37 个命令方法搬进 commands/（memory/friends/media/group/checkup）
        pkg = pkg_dir / "commands"
        if pkg.is_dir():
            for f in sorted(pkg.glob("*.py")):
                text += "\n" + f.read_text(encoding="utf-8", errors="replace")
        return text

    if p.name == "brain_handlers.py":
        # 第 5.5 批：55 个入口方法按职能搬进 handlers/（proxy/outreach/chat/requests/skills）
        pkg = pkg_dir / "handlers"
        if pkg.is_dir():
            for f in sorted(pkg.glob("*.py")):
                text += "\n" + f.read_text(encoding="utf-8", errors="replace")
        return text

    if p.name == "memory_bank.py":
        # 2026-11-15：常量与工具在 helpers_core.py，管理与拼提示词在 manage/prompt.py
        pkg = pkg_dir / "memory_parts"
        if pkg.is_dir():
            for f in sorted(pkg.glob("*.py")):
                text += chr(10) + f.read_text(encoding="utf-8", errors="replace")
        return text

    if p.name == "brain_group.py":
        # 2026-11-15：群聊记忆/机器人过滤/节奏/社交/招呼搬进 group_parts/
        pkg = pkg_dir / "group_parts"
        if pkg.is_dir():
            for f in sorted(pkg.glob("*.py")):
                text += chr(10) + f.read_text(encoding="utf-8", errors="replace")
        return text

    if p.name == "brain_care.py":
        # 2026-11-15：状态与照顾按域搬进 care_parts/（sleep/machine/human/mood/comfort）
        pkg = pkg_dir / "care_parts"
        if pkg.is_dir():
            for f in sorted(pkg.glob("*.py")):
                text += chr(10) + f.read_text(encoding="utf-8", errors="replace")
        return text

    if p.name == "brain_media.py":
        # 2026-11-15：媒体四块搬进 media_parts/（voice/files/sticker/bili）
        pkg = pkg_dir / "media_parts"
        if pkg.is_dir():
            for f in sorted(pkg.glob("*.py")):
                text += chr(10) + f.read_text(encoding="utf-8", errors="replace")
        return text

    if p.name == "brain_reply.py":
        # 第 5 批：上下文/写句子/发送三块 + 小工具搬进 reply/
        pkg = pkg_dir / "reply"
        if pkg.is_dir():
            for f in sorted(pkg.glob("*.py")):
                text += "\n" + f.read_text(encoding="utf-8", errors="replace")
        for name in ("reply_bubbles.py", "reply_group.py", "reply_text.py"):
            mate = pkg_dir / name
            if mate.exists():
                text += "\n" + mate.read_text(encoding="utf-8", errors="replace")
        return text

    if p.name != "server.py":
        return text
    for name in COMPANIONS:
        mate = p.with_name(name)
        if not mate.exists():
            # 有的测试传的是 ROOT / "server.py"（少一层 deepseek_qq）
            mate = p.parent / "deepseek_qq" / name
        if mate.exists():
            text += "\n" + mate.read_text(encoding="utf-8", errors="replace")
    # 128 个 handler 又按域切进了 panels/（core/brain/memory/media/money/ops）
    pkg = pkg_dir / "panels"
    if pkg.is_dir():
        for f in sorted(pkg.glob("*.py")):
            text += "\n" + f.read_text(encoding="utf-8", errors="replace")
    return text


def server_text(root: Path | str) -> str:
    """root = 项目根（含 deepseek_qq/）。"""
    return combine(Path(root) / "deepseek_qq" / "server.py")
