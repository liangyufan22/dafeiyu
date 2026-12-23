# -*- coding: utf-8 -*-
"""语音条真发测试：TTS 产物 → 24k mp3（或可选 AMR）→ OneBot record 段。

以前这条只在"她偶尔说一句"的时候被顺带跑到，没人守。
真正的坑有三个：生成的音频 QQ 不认、发失败没退回文字、群聊/私聊发错接口。
2026-11-13 起默认发 24k mp3（8k AMR 会把声音压得又闷又粗），要老格式得显式配 `bot.voice.qq_format: amr`。
这里只关心"发出去的是什么"，不关心台词写得怎么样（那是 voice_scene / tts 的事）。
"""

from __future__ import annotations

import math
import shutil
import struct
import sys
import tempfile
import wave
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain_media import BrainMediaMixin  # noqa: E402
from deepseek_qq.onebot import MessageEvent, OneBotError  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


def tone(path: Path, seconds: float = 1.2) -> Path:
    """造一段能压出 >1000 字节的音频（纯静音压出来太小）。"""
    rate = 16000
    with wave.open(str(path), "wb") as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(rate)
        frames = b"".join(
            struct.pack("<h", int(6000 * math.sin(2 * math.pi * 440 * i / rate)))
            for i in range(int(rate * seconds))
        )
        fh.writeframes(frames)
    return path


class FakeTTS:
    def __init__(self, path: Path | None):
        self.path = path
        self.texts: list[str] = []

    def synthesize(self, text: str):
        self.texts.append(text)
        return str(self.path) if self.path else None


class FakeOneBot:
    def __init__(self, boom: bool = False):
        self.boom = boom
        self.private: list[tuple[int, str]] = []
        self.group: list[tuple[int, str]] = []

    def send_private_voice(self, user_id: int, path: str):
        if self.boom:
            raise OneBotError("napcat 没连上")
        self.private.append((int(user_id), str(path)))
        return {"message_id": 1}

    def send_group_voice(self, group_id: int, path: str):
        if self.boom:
            raise OneBotError("napcat 没连上")
        self.group.append((int(group_id), str(path)))
        return {"message_id": 2}


class Stub(BrainMediaMixin):
    """只带 _send_voice 需要的那两个依赖；方法本身是真方法。"""

    def __init__(self, tts_path: Path | None, boom: bool = False, **cfg_over):
        cfg = {
            "bot.voice.enabled": True,
            "bot.voice.tts.enabled": True,
            "bot.voice.reply_with_voice": True,
            "bot.voice.group_voice_reply": True,
        }
        cfg.update(cfg_over)
        self.tts = FakeTTS(tts_path)
        self.onebot = FakeOneBot(boom)
        self.cfg = SimpleNamespace(get=lambda key, default=None: cfg.get(key, default))


def brain(tts_path: Path | None, boom: bool = False, **cfg_over) -> Stub:
    return Stub(tts_path, boom=boom, **cfg_over)


def private_event() -> MessageEvent:
    return MessageEvent(
        user_id=1001, nickname="阿明", text="在吗", message_id="1",
        group_id=None, self_id=2, mentioned=True, images=[], voice=None,
    )


def group_event() -> MessageEvent:
    return MessageEvent(
        user_id=1001, nickname="阿明", text="在吗", message_id="2",
        group_id=555, self_id=2, mentioned=True, images=[], voice=None,
    )


def main() -> int:
    # 必须放项目里：本机沙箱不许外部进程写系统 Temp，ffmpeg 会 Permission denied
    tmp = ROOT / "data" / "tmp" / "voice_send_test"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True, exist_ok=True)
    wav = tone(tmp / "say.wav")
    has_ffmpeg = (ROOT / "tools" / "ffmpeg" / "ffmpeg.exe").exists() or bool(shutil.which("ffmpeg"))

    print("\n一、开关判断")
    obj = brain(wav)
    check("私聊开语音", BrainMediaMixin._voice_enabled(obj, private_event()) is True)
    off = brain(wav, **{"bot.voice.enabled": False})
    check("总线关掉就不发", BrainMediaMixin._voice_enabled(off, private_event()) is False)
    off2 = brain(wav, **{"bot.voice.tts.enabled": False})
    check("TTS 关掉就不发", BrainMediaMixin._voice_enabled(off2, private_event()) is False)
    off3 = brain(wav, **{"bot.voice.reply_with_voice": False})
    check("私聊覆盖开关关掉就不发", BrainMediaMixin._voice_enabled(off3, private_event()) is False)
    check("群聊不受私聊开关影响", BrainMediaMixin._voice_enabled(off3, group_event()) is True)
    off4 = brain(wav, **{"bot.voice.group_voice_reply": False})
    check("群语音开关关掉群里就不发", BrainMediaMixin._voice_enabled(off4, group_event()) is False)

    print("\n二、转码：默认走 24k mp3（保真），配了 amr 才压成 8k")
    obj = brain(wav)
    out = BrainMediaMixin._to_qq_voice(obj, wav)
    if has_ffmpeg:
        check("默认转成 mp3 了", Path(out).suffix.lower() == ".mp3", str(out))
        check("mp3 有内容", Path(out).exists() and Path(out).stat().st_size > 1000,
              f"{Path(out).stat().st_size if Path(out).exists() else 'missing'}")
        again = BrainMediaMixin._to_qq_voice(brain(wav), wav)
        check("第二次直接用缓存", Path(again) == Path(out), str(again))
        # 老格式仍可显式要求
        old_obj = brain(wav, **{"bot.voice.qq_format": "amr"})
        amr_out = BrainMediaMixin._to_qq_voice(old_obj, wav)
        check("配 amr 才转 8k AMR", Path(amr_out).suffix.lower() == ".amr", str(amr_out))
        with open(amr_out, "rb") as fh:
            head = fh.read(6)
        check("是老式 AMR 头（#!AMR）", head == b"#!AMR\n", repr(head))
    else:
        check("没 ffmpeg 时退回原文件", Path(out) == wav, str(out))

    print("\n三、私聊发语音条")
    obj = brain(wav)
    ok = BrainMediaMixin._send_voice(obj, private_event(), "我在呢，听见没")
    check("发成功返回 True", ok is True)
    check("调的是私聊接口", len(obj.onebot.private) == 1 and not obj.onebot.group, str(obj.onebot.private))
    check("带上收件人", obj.onebot.private[0][0] == 1001)
    sent = Path(obj.onebot.private[0][1])
    check("发的是那个文件", sent.exists(), str(sent))
    if has_ffmpeg:
        check("发的是 mp3（保真）", sent.suffix.lower() == ".mp3", str(sent))
    check("台词原样交给 TTS", obj.tts.texts == ["我在呢，听见没"], str(obj.tts.texts))

    print("\n四、群聊发语音条")
    obj = brain(wav)
    ok = BrainMediaMixin._send_voice(obj, group_event(), "群里也听见没")
    check("群发成功", ok is True)
    check("调的是群接口", len(obj.onebot.group) == 1 and not obj.onebot.private, str(obj.onebot.group))
    check("带群号", obj.onebot.group[0][0] == 555)

    print("\n五、失败退路")
    obj = brain(None)
    ok = BrainMediaMixin._send_voice(obj, private_event(), "说不出话")
    check("TTS 没产物返回 False", ok is False)
    check("没有乱发东西", not obj.onebot.private and not obj.onebot.group)
    boom = brain(wav, boom=True)
    ok = BrainMediaMixin._send_voice(boom, private_event(), "发送会失败")
    check("OneBot 挂了返回 False", ok is False)
    check("挂了也没崩", True)

    print("\n六、record 段格式")
    from deepseek_qq.onebot import OneBotClient

    sent_file = Path(out) if has_ffmpeg else wav
    seg = OneBotClient._record_segment(str(sent_file))
    check("类型是 record", seg.get("type") == "record", str(seg))
    check("file 是 file:///", str(seg["data"]["file"]).startswith("file:///"), str(seg)[:80])
    check("路径是正斜杠", "\\" not in seg["data"]["file"], seg["data"]["file"])

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())