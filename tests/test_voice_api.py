"""语音工坊的控制台接口（不真发语音）。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


class FakeStudio:
    def __init__(self, path="fake.wav"):
        self.path = path

    def status(self):
        return {"enabled": True, "backend": "cosy", "running": False, "notes": []}

    def synthesize(self, text, *, emotion="neutral", timeout=None):
        last["text"] = text
        last["emotion"] = emotion
        return Path(self.path) if self.path else None


last = {}


class FakeTTS:
    def current_voice(self):
        return {"name": "克隆音色", "id": "clone", "engine": "cosy"}

    def list_voices(self):
        return []

    def synthesize(self, text, *, emotion="neutral"):
        last["tts_emotion"] = emotion
        return Path("fake.wav")


class FakeBrain:
    def __init__(self):
        self.tts = FakeTTS()
        self.singer = None
        self.voice_studio = FakeStudio()
        self.owner_qq = 1


class FakeApp:
    def __init__(self):
        self.brain = FakeBrain()


class FakeServer:
    """真实 Handler.app 是只读 property（取 self.server.app），所以给个假 server。"""

    def __init__(self, app):
        self.app = app


class TestVoiceApi(unittest.TestCase):
    def _handler(self):
        from deepseek_qq import server

        h = server.Handler.__new__(server.Handler)
        captured = {}

        def fake_json(payload, code=200):
            captured["payload"] = payload
            captured["code"] = code

        h._json = fake_json
        h.server = FakeServer(FakeApp())
        return h, captured

    def test_voice_payload_has_clone(self):
        h, cap = self._handler()
        h._voice()
        self.assertTrue(cap["payload"]["ok"])
        self.assertIn("clone", cap["payload"])
        self.assertTrue(cap["payload"]["clone"]["enabled"])

    def test_voice_payload_survives_studio_error(self):
        h, cap = self._handler()

        class Boom:
            def status(self):
                raise RuntimeError("炸了")

        h.server.app.brain.voice_studio = Boom()
        h._voice()
        self.assertIn("error", cap["payload"]["clone"])

    def test_say_passes_emotion(self):
        h, cap = self._handler()
        last.clear()
        h._voice_action({"action": "say", "text": "你好", "emotion": "sad", "preview": True})
        self.assertEqual(last["tts_emotion"], "sad")
        self.assertTrue(cap["payload"]["ok"])

    def test_clone_test_uses_studio(self):
        h, cap = self._handler()
        last.clear()
        h._voice_action({"action": "clone_test", "text": "试试", "emotion": "happy"})
        self.assertEqual(last["emotion"], "happy")
        self.assertTrue(cap["payload"]["ok"])
        self.assertIn("clone", cap["payload"])

    def test_clone_test_reports_reason(self):
        h, cap = self._handler()
        h.server.app.brain.voice_studio = FakeStudio(path=None)
        h._voice_action({"action": "clone_test", "text": "试试"})
        self.assertFalse(cap["payload"]["ok"])
        self.assertIn("notes", json.dumps(cap["payload"]["clone"], ensure_ascii=False))

    def test_clone_test_without_studio(self):
        h, cap = self._handler()
        h.server.app.brain.voice_studio = None
        h._voice_action({"action": "clone_test"})
        self.assertFalse(cap["payload"]["ok"])

    def test_unknown_action_lists_clone_test(self):
        h, cap = self._handler()
        h._voice_action({"action": "nope"})
        self.assertIn("clone_test", cap["payload"]["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
