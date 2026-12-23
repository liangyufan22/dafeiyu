# -*- coding: utf-8 -*-
"""守卫（2026-11-15 第 12 批）：拆包出来的模块里，宽异常不许无声无息。

为什么：`_pond` 调用了拆包后就不存在的 `cached()`，异常被 `except: tools=[]` 吞掉，
鱼塘面板因此长期显示「B 站未登录 / 工具 0 个」，没有一个人知道。同一类吞法在
`ticks/`、`reply/`、`handlers/` 里还有 90 多处，全都在"后台悄悄失败"。

口径（AST，不看正则）：`reply/ handlers/ ticks/ commands/ mind_parts/ panels/` 下每个
`except:` / `except Exception:` / `except BaseException:` 必须
①自带 log 或 `safe_errors.handle`，或 ②在 except 行写 `# silent-ok: 理由`。
窄异常（`except ValueError:` 这种"输入不合法"的预期分支）不在管辖范围。
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "deepseek_qq"
PACKAGES = ("reply", "handlers", "ticks", "commands", "mind_parts", "panels")

BROAD = {"Exception", "BaseException"}
SPEAKS = {"warning", "exception", "error", "info", "debug", "handle", "note_failure"}


def speaks(node: ast.ExceptHandler) -> bool:
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            fn = n.func
            if isinstance(fn, ast.Attribute) and fn.attr in SPEAKS:
                return True
            if isinstance(fn, ast.Name) and fn.id in SPEAKS:
                return True
    return False


def type_name(node: ast.ExceptHandler) -> str:
    if node.type is None:
        return "Exception"
    if isinstance(node.type, ast.Name):
        return node.type.id
    if isinstance(node.type, ast.Attribute):
        return node.type.attr
    return ""


class TestNoSilentBroadHandlers(unittest.TestCase):
    def test_every_broad_handler_leaves_a_trace(self):
        offenders = []
        for pkg in PACKAGES:
            for path in sorted((PKG / pkg).glob("*.py")):
                if path.name == "__init__.py":
                    continue
                text = path.read_text(encoding="utf-8")
                lines = text.splitlines()
                for node in ast.walk(ast.parse(text)):
                    if not isinstance(node, ast.ExceptHandler):
                        continue
                    if type_name(node) not in BROAD:
                        continue
                    if speaks(node):
                        continue
                    if "silent-ok" in lines[node.lineno - 1]:
                        continue
                    offenders.append("%s/%s:%s" % (pkg, path.name, node.lineno))
        self.assertEqual(offenders, [], "这些宽异常还在无声无息：%s" % offenders[:8])

    def test_packages_import_safe_errors(self):
        for pkg in PACKAGES:
            wired = 0
            for path in sorted((PKG / pkg).glob("*.py")):
                if path.name == "__init__.py":
                    continue
                if "safe_errors.handle(" in path.read_text(encoding="utf-8"):
                    wired += 1
            self.assertGreater(wired, 0, "%s 里没有任何一处接 safe_errors" % pkg)


if __name__ == "__main__":
    unittest.main(verbosity=1)
