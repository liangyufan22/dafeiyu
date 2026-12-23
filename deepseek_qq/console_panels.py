"""控制台接口的入口（2026-11-15 第 6 批）。

128 个 handler 按域分到 `panels/` 下的六个 mixin，这里只做组合。
`class Handler(ConsolePanelsMixin, BaseHTTPRequestHandler)` 照旧挂这一个名字。
"""
from __future__ import annotations

from .panels.brain import PanelBrain
from .panels.core import PanelCore
from .panels.media import PanelMedia
from .panels.memory import PanelMemory
from .panels.money import PanelMoney
from .panels.ops import PanelOps
from .panels.pc import PanelPc
from .panels.posts import PanelPosts


class ConsolePanelsMixin(PanelCore, PanelBrain, PanelMemory, PanelMedia, PanelMoney, PanelOps, PanelPc, PanelPosts):
    """六个域的处理函数合成一个名字，Handler 只认它。"""
