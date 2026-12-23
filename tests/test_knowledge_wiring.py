"""常识层接线的守护测试：别让它成为"写了但没接上"的摆设。

守五件事：
1. 提示词真的带上了 A 档底线（`persona.py` 调 `knowledge_router.a_block`）
2. 查到的常识进的是**用户那一句**（`query + self._turn_kb`），不是 system 尾巴
3. 出口链路上不许绕过（`_turn_kb` 在 `_turn_hint` 之前）
4. 配置键两份都在，子系统登记没漏
5. `/api/knowledge` 顺带返回常识层状态
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import subsystems  # noqa: E402


def _read(name: str) -> str:
    # 2026-11-15 第 6 批：handler 搬到 console_panels.py，读 server.py 时一起读
    return __import__("_srchelper").combine(ROOT / "deepseek_qq" / name)


class TestPromptWiring(unittest.TestCase):
    def test_persona_carries_a_block(self):
        src = _read("persona.py")
        self.assertIn("knowledge_router", src)
        self.assertIn("knowledge_router.a_block(now)", src)

    def test_kb_goes_into_user_turn(self):
        src = _read("brain_reply.py")
        self.assertIn("knowledge_router.lookup(", src)
        self.assertIn("self._turn_kb", src)
        self.assertLess(
            src.index("query + self._turn_kb"),
            src.index("+ self._turn_hint"),
            "常识块必须贴在用户那句后面、提示块前面",
        )

    def test_kb_uses_realtime_weather(self):
        src = _read("brain_reply.py")
        self.assertIn('"environment"', src)
        self.assertIn("weather=", src)

    def test_failure_is_not_fatal(self):
        src = _read("brain_reply.py")
        self.assertIn("常识路由失败", src)


class TestConfigAndRegistry(unittest.TestCase):
    def test_config_keys(self):
        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            data = json.loads((ROOT / name).read_text(encoding="utf-8"))
            block = data["bot"]["knowledge"]
            for key in ("enabled", "b_min_score", "b_top", "b_max_chars", "a_max_chars"):
                self.assertIn(key, block, f"{name} 缺 {key}")

    def test_modules_registered(self):
        data = subsystems.coverage()
        self.assertEqual(data.get("unregistered") or [], [])
        names = set()
        for group in subsystems.SUBSYSTEMS:
            names.update(group.get("modules") or [])
        for module in ("knowledge_router", "kb_store", "kb_sources"):
            self.assertIn(module, names)

    def test_configs_registered(self):
        from deepseek_qq import subsystems as S

        self.assertIn("bot.knowledge", S.config_keys())


class TestApi(unittest.TestCase):
    def test_route_registered(self):
        src = _read("server.py")
        self.assertIn('"/api/knowledge"', src)
        self.assertIn("knowledge_router.panel(", src)

    def test_panel_shape(self):
        from deepseek_qq import knowledge_router

        data = knowledge_router.panel(cfg={"enabled": True})
        self.assertTrue(data["ok"])
        self.assertIn("index", data)
        self.assertIn("a_block", data)
        self.assertLessEqual(len(data["a_block"]), 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)