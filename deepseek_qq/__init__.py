"""DeepSeek × QQ：一个有独立人格的 QQ 搭子。

零第三方依赖，只使用 Python 标准库。
"""

__version__ = "1.0.0"

# 全局静默子进程：Windows 上任何 Popen/run 默认带 CREATE_NO_WINDOW，
# 免得控制台程序在没有控制台的父进程底下偷开一个 Windows Terminal 窗口。
from . import quiet_proc  # noqa: E402

quiet_proc.install_quiet_subprocess()
