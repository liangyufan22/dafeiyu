# -*- coding: utf-8 -*-
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from deepseek_qq import desktop_window as dw


def test_settings():
    s = dw.get_window_settings()
    assert isinstance(s, dict)
    assert s["title"]
    assert isinstance(s["width"], int) and s["width"] > 0
    assert isinstance(s["height"], int) and s["height"] > 0
    assert isinstance(s["refresh_ms"], int) and s["refresh_ms"] >= 200
    assert isinstance(s["always_on_top"], bool)


def test_status():
    st = dw.collect_status()
    assert isinstance(st, dict)
    assert st["name"]
    assert st["time"]
    assert isinstance(st["memory_lines"], int)
    assert isinstance(st["modules"], int)
    assert isinstance(st["config_ok"], bool)


def test_build_text():
    txt = dw.build_text()
    assert isinstance(txt, str)
    assert "记忆行数" in txt
    assert "模块数" in txt
    assert "-" * 10 in txt


def test_build_text_custom():
    st = {"name": "X", "time": "00:00:00", "memory_lines": 7,
          "modules": 3, "config_ok": True}
    txt = dw.build_text(st)
    assert "X" in txt
    assert "7" in txt
    assert "3" in txt
    assert "已加载" in txt


if __name__ == "__main__":
    test_settings()
    test_status()
    test_build_text()
    test_build_text_custom()
    print("OK")
