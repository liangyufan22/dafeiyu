"""视频通道测试：不碰网络、不碰真模型。"""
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
from deepseek_qq.onebot import MessageEvent, parse_event  # noqa: E402

FFMPEG = ROOT / "tools" / "ffmpeg" / "ffmpeg.exe"


def make_video(path: Path, seconds: int = 4) -> bool:
    if not FFMPEG.exists():
        return False
    try:
        subprocess.run(
            [str(FFMPEG), "-y", "-loglevel", "error",
             "-f", "lavfi", "-i", f"testsrc=size=160x120:rate=8:duration={seconds}",
             "-pix_fmt", "yuv420p", str(path)],
            capture_output=True, timeout=90,
        )
    except Exception:  # noqa: BLE001
        return False
    return path.exists() and path.stat().st_size > 0


class TestSettings(unittest.TestCase):
    def test_defaults(self):
        conf = vw.settings({})
        self.assertEqual(conf["frames"], 6)
        self.assertEqual(conf["cols"], 3)
        self.assertTrue(conf["enabled"])

    def test_override(self):
        conf = vw.settings({"frames": 3, "max_mb": 10})
        self.assertEqual(conf["frames"], 3)
        self.assertEqual(conf["max_mb"], 10)

    def test_bad_cfg_is_safe(self):
        self.assertEqual(vw.settings("nope")["frames"], 6)


class TestSample(unittest.TestCase):
    def test_inside_range(self):
        times = vw.sample_times(100, 5)
        self.assertEqual(len(times), 5)
        self.assertGreater(times[0], 0)
        self.assertLess(times[-1], 100)
        self.assertEqual(times, sorted(times))

    def test_single(self):
        self.assertEqual(vw.sample_times(10, 1), [5.0])

    def test_zero_seconds_uses_default(self):
        times = vw.sample_times(0, 3)
        self.assertEqual(len(times), 3)
        self.assertTrue(all(t > 0 for t in times))


class TestFrames(unittest.TestCase):
    def setUp(self):
        # 不能用系统 Temp：ffmpeg 写不进 8.3 短名路径（B 站抽帧踩过）
        base = ROOT / "data" / "tmp" / "video_tests"
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="fish-video-", dir=str(base)))
        self.video = self.tmp / "clip.mp4"
        self.ok = make_video(self.video)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_missing_file(self):
        got = vw.frames_from_video(self.tmp / "nope.mp4", self.tmp / "w", {})
        self.assertFalse(got["ok"])
        self.assertIn("不在", got["error"])

    def test_too_big(self):
        # 没 ffmpeg 就造个假文件：这条测的是"体积闸"，不依赖编码
        fake = self.tmp / "big.mp4"
        fake.write_bytes(b"0" * 20000)
        got = vw.frames_from_video(fake, self.tmp / "w", {"max_mb": 0.001})
        self.assertFalse(got["ok"])
        self.assertIn("太大", got["error"])

    def test_extracts_frames_and_tiles(self):
        if not self.ok:
            self.skipTest("本机没有 ffmpeg")
        got = vw.frames_from_video(self.video, self.tmp / "w", {"frames": 4})
        self.assertTrue(got["ok"], got.get("error"))
        self.assertGreaterEqual(got["count"], 2)
        sheet = Path(got["path"])
        self.assertTrue(sheet.exists())
        self.assertGreater(sheet.stat().st_size, 1000)
        self.assertGreater(got["seconds"], 0)

    def test_duration_readable(self):
        if not self.ok:
            self.skipTest("本机没有 ffmpeg")
        self.assertAlmostEqual(vw.duration_seconds(self.video), 4.0, delta=0.8)

    def test_panel_shape(self):
        panel = vw.panel({"frames": 4})
        self.assertEqual(panel["frames"], 4)
        self.assertIn("ffmpeg", panel)
        self.assertTrue(panel["config"]["cols"])


class TestMessageEvent(unittest.TestCase):
    def test_video_field_default(self):
        event = MessageEvent(user_id=1, text="[视频]")
        self.assertEqual(event.videos, [])

    def test_parse_collects_video(self):
        payload = {
            "post_type": "message", "message_type": "private",
            "user_id": 2, "message_id": "9",
            "sender": {"nickname": "他"},
            "message": [{"type": "video", "data": {"file": "a.mp4", "url": "http://x/a.mp4"}}],
        }
        event = parse_event(payload)
        self.assertIsNotNone(event)
        self.assertEqual(len(event.videos), 1)
        self.assertEqual(event.text, "[视频]")


class TestWiring(unittest.TestCase):
    def test_media_has_video_pipeline(self):
        import _srchelper
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_media.py")
        self.assertIn("def _describe_event_video(", src)
        self.assertIn("video_watch.describe_video(", src)
        self.assertIn("def _fetch_video(", src)

    def test_handler_calls_it(self):
        import _srchelper
        src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_handlers.py")
        self.assertIn("self._describe_event_video(event)", src)

    def test_registered_and_api(self):
        sub = (ROOT / "deepseek_qq" / "subsystems.py").read_text(encoding="utf-8")
        self.assertIn('"video_watch"', sub)
        srv = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        self.assertIn('"/api/video"', srv)

    def test_config_has_keys(self):
        import json

        data = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
        self.assertIn("videos", data["bot"])
        self.assertEqual(data["bot"]["videos"]["frames"], 6)

    def test_no_llm_direct(self):
        """抽帧模块自己不许调模型（要调也只经 vision.describe）。"""
        src = (ROOT / "deepseek_qq" / "video_watch.py").read_text(encoding="utf-8")
        self.assertNotIn("llm.chat(", src)
        self.assertNotIn("openai", src)


if __name__ == "__main__":
    unittest.main(verbosity=2)
