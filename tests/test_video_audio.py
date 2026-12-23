"""第 8 批测试：视频听声音 + 听不清不瞎编（F1/F2，2026-11-15）。"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import video_watch as vw  # noqa: E402


def tmp_dir() -> Path:
    base = ROOT / "data" / "tmp" / "p8"
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix="p8-", dir=str(base)))


def ffmpeg() -> str:
    return vw.ffmpeg_exe()


class TestTranscriptJudge(unittest.TestCase):
    def test_garbage_singing_rejected(self) -> None:
        got = vw.judge_transcript("的的的的的的的的的的的的")
        self.assertFalse(got["ok"])
        self.assertEqual(got["heard"], False)
        self.assertIn("听不清", got["why"])

    def test_too_short_rejected(self) -> None:
        got = vw.judge_transcript("啊")
        self.assertFalse(got["ok"])

    def test_empty_rejected(self) -> None:
        got = vw.judge_transcript("")
        self.assertFalse(got["ok"])

    def test_real_speech_kept(self) -> None:
        text = "大家好今天我们讲三件事第一件是把预算砍掉第二件是重做入口第三件是月底上线"
        got = vw.judge_transcript(text)
        self.assertTrue(got["ok"])
        self.assertEqual(got["text"], text)

    def test_thresholds_configurable(self) -> None:
        text = "的的的今天我们来聊聊这件事大家好啊"
        self.assertFalse(vw.judge_transcript(text, cfg={"audio_junk_ratio": 0.05})["ok"])
        self.assertTrue(vw.judge_transcript(text, cfg={"audio_junk_ratio": 0.9})["ok"])


class TestTranscribeAudio(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tmp_dir()

    def tearDown(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_disabled_skips(self) -> None:
        got = vw.transcribe_audio(self.dir / "x.mp4", self.dir, {"audio": False})
        self.assertFalse(got["ok"])
        self.assertIn("关着", got["skipped"])

    def test_missing_file_is_not_ok(self) -> None:
        got = vw.transcribe_audio(self.dir / "none.mp4", self.dir, {"audio": True})
        self.assertFalse(got["ok"])
        self.assertTrue(got.get("error"))

    def test_silent_video_reports_no_words(self) -> None:
        """纯静音视频：要么"音轨抽不出来"，要么"没听出字"——都不许编话。"""
        exe = ffmpeg()
        if not exe:
            self.skipTest("没有 ffmpeg")
        clip = self.dir / "silent.mp4"
        try:
            subprocess.run(
                [exe, "-y", "-loglevel", "error", "-f", "lavfi",
                 "-i", "color=c=black:s=160x120:d=2", str(clip)],
                check=True, timeout=60,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        except (subprocess.SubprocessError, OSError):
            self.skipTest("造不出测试视频")
        got = vw.transcribe_audio(clip, self.dir, {"audio": True, "audio_seconds": 3})
        self.assertFalse(got["ok"])
        self.assertFalse(got.get("text"))


class TestDescribeKeepsHonesty(unittest.TestCase):
    def test_prompt_says_dont_guess(self) -> None:
        self.assertIn("别猜", vw.PROMPT)
        self.assertIn("别评价", vw.PROMPT)

    def test_describe_appends_unheard_note(self) -> None:
        src = (ROOT / "deepseek_qq" / "video_watch.py").read_bytes().decode("utf-8")
        self.assertIn("所以别编对话内容", src)
        self.assertIn("transcribe_audio(video, work, cfg)", src)
        self.assertIn('"heard": heard', src)

    def test_panel_exposes_audio(self) -> None:
        panel = vw.panel({"audio": True, "audio_seconds": 45})
        self.assertTrue(panel["audio"])
        self.assertEqual(panel["config"]["audio_seconds"], 45)

    def test_defaults_have_audio_keys(self) -> None:
        for key in ("audio", "audio_seconds", "audio_min_chars", "audio_junk_ratio"):
            self.assertIn(key, vw.DEFAULT_CFG)


class TestConfigKeys(unittest.TestCase):
    def test_configs_carry_audio_flags(self) -> None:
        import json

        for name in (("config.json", "config.example.json") if (ROOT / "config.json").exists() else ("config.example.json",)):
            cfg = json.loads((ROOT / name).read_text(encoding="utf-8"))
            conf = cfg["bot"]["videos"]
            self.assertIn("audio", conf, f"{name} 缺 bot.videos.audio")
            self.assertGreaterEqual(int(conf.get("audio_seconds") or 0), 10)


if __name__ == "__main__":
    unittest.main(verbosity=2)
