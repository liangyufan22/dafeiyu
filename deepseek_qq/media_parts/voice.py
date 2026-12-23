# -*- coding: utf-8 -*-
"""媒体与文件：语音、图片、表情包、办公文档、查文档、搜索

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import random
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import bili_url
from .. import asr, office, video_watch, vision, web
from ..llm import LLMError, parse_json
from .. import office
from ..mcp_client import MCPClient, MCPError
from ..onebot import MessageEvent, OneBotError
from ..persona import build_system_prompt
from ..web import WebError
log = logging.getLogger(__name__)
from ..brain_util import (
    HELP_TEXT,
    clean_reply,
    clean_task_reply,
    compact_chat,
    compute_typing_delay,
    human_gap,
    in_quiet_hours,
    parse_iso,
    split_bubbles,
)
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class MediaVoice:
    def _voice_enabled(self, event: MessageEvent) -> bool:
        if not self.cfg.get("bot.voice.enabled", True):
            return False
        if not self.cfg.get("bot.voice.tts.enabled", True):
            return False
        if event.is_group:
            if not self.cfg.get("bot.voice.group_voice_reply", True):
                return False
        elif not self.cfg.get("bot.voice.reply_with_voice", True):
            return False
        return True

    def _to_qq_voice(self, path: Path) -> Path:
        """把合成结果变成 QQ 能发的语音文件。

        **2026-11-13 改：默认不再压成 AMR-NB 8k。**
        实测（`out/diag_ab`）：8k/12.2kbps 的 AMR 把频谱质心从 1999Hz 砍到 931Hz，
        听起来又闷又"粗"，克隆出来那种气声全没了。
        而 NapCat 直接收 24k 的 mp3 也发得出去，QQ 服务端自己回流的质心是 1943Hz
        （源 1999）—— 基本无损。所以默认走 `high`（mp3 96k），要老格式才配 `amr`。
        """
        path = Path(path)
        if path.suffix.lower() in (".amr", ".silk"):
            return path
        ffmpeg = Path(__file__).resolve().parents[2] / "tools" / "ffmpeg" / "ffmpeg.exe"  # 拆包后深一层：parents[2] 才是项目根
        if not ffmpeg.exists():
            found = shutil.which("ffmpeg")
            if not found:
                return path
            ffmpeg = Path(found)

        mode = str(self.cfg.get("bot.voice.qq_format") or "high").lower()
        if mode == "amr":
            out = path.with_suffix(".amr")
            if out.exists() and out.stat().st_size > 1000:
                return out
            try:
                subprocess.run(
                    [str(ffmpeg), "-y", "-loglevel", "error", "-i", str(path),
                     "-ar", "8000", "-ac", "1", "-c:a", "libopencore_amrnb",
                     "-b:a", "12.2k", str(out)],
                    check=True, timeout=60,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except (subprocess.SubprocessError, OSError) as exc:
                log.debug("转 AMR 失败，直接用原音频：%s", exc)
                return path
            return out if out.exists() and out.stat().st_size > 1000 else path

        # high：转成 24k 单声道 mp3（QQ 认，且不会把高频砍掉）
        if path.suffix.lower() == ".mp3":
            return path
        out = path.with_suffix(".mp3")
        if out.exists() and out.stat().st_size > 1000 and \
                out.stat().st_mtime >= path.stat().st_mtime:
            return out
        try:
            subprocess.run(
                [str(ffmpeg), "-y", "-loglevel", "error", "-i", str(path),
                 "-ar", "24000", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "96k", str(out)],
                check=True, timeout=60,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (subprocess.SubprocessError, OSError) as exc:
            log.debug("转 mp3 失败，直接用原音频：%s", exc)
            return path
        return out if out.exists() and out.stat().st_size > 1000 else path

    _VOICE_EMOTION = {
        "开心": "happy",
        "难过": "sad",
        "受伤": "sad",
        "孤独": "sad",
        "焦虑": "tired",
        "疲惫": "tired",
        "生气": "angry",
        "羞耻": "gentle",
    }

    def _voice_synth(self, text: str, *, emotion: str = "") -> Path | None:
        """统一走 tts（内部再按配置走克隆音色/edge）；中文情绪自动翻成工坊的键。"""
        key = self._VOICE_EMOTION.get((emotion or "").strip(), "gentle")
        try:
            return self.tts.synthesize(text, emotion=key)
        except TypeError:  # 老签名（只有 text）
            return self.tts.synthesize(text)
        except Exception as exc:  # noqa: BLE001
            log.warning("语音合成失败：%s", exc)
            return None

    def _send_voice(self, event: MessageEvent, text: str, *, emotion: str = "") -> bool:
        path = self._voice_synth(text, emotion=emotion)
        if not path:
            return False
        path = self._to_qq_voice(Path(path))
        try:
            if event.is_group and event.group_id:
                self.onebot.send_group_voice(event.group_id, str(path))
            else:
                self.onebot.send_private_voice(event.user_id, str(path))
            return True
        except OneBotError as exc:
            log.warning("语音发送失败：%s", exc)
            return False

    def _voice_say(self, event: MessageEvent, text: str = "") -> bool:
        if not self._voice_enabled(event):
            self._send(event, "现在没开语音，或者这个群不让发语音")
            return False
        text = (text or "").strip()
        if not text:
            system = build_system_prompt(
                self.persona,
                self.store.state,
                self.store.bank,
                datetime.now(),
                mode="chat",
                query="（用语音跟阿明说一句）",
                extra=(
                    "【语音】用一句很短、很自然的话跟阿明说，像 QQ 语音，"
                    "10~20 字，可以带一点语气词和停顿，不总结、不提 AI、不念稿。"
                ),
            )
            try:
                raw = self.llm.chat(
                    [{"role": "system", "content": system},
                     {"role": "user", "content": "（说一句）"}],
                    purpose="voice", temperature=1.05,
                )
                text = clean_reply(raw, self.persona.get("name", ""))
            except LLMError as exc:
                log.warning("语音台词生成失败：%s", exc)
            text = text or "我在呢，听到我说话没"
        text = self._capability_safe(text)
        path = self.tts.synthesize(text)
        if not path:
            self._send(event, "语音没生成出来，先文字说：" + text)
            return False
        try:
            if event.is_group and event.group_id:
                self.onebot.send_group_voice(event.group_id, str(path))
            else:
                self.onebot.send_private_voice(event.user_id, str(path))
        except OneBotError as exc:
            log.warning("语音发送失败：%s", exc)
            self._send(event, "语音发不出去，先文字说：" + text)
            return False
        if event.is_group and event.group_id:
            self.store.append_group(event.group_id, "assistant", text, name=self.persona.get("name"))
        else:
            self.store.append_history(event.user_id, "assistant", text, name=self.persona.get("name"))
        self.store.state["last_bot_at"] = datetime.now().isoformat(timespec="seconds")
        self._save_state()
        return True

    def _transcribe_voice(self, event: MessageEvent) -> str:
        if not self.cfg.get("bot.voice.enabled", True):
            return ""
        voice = event.voice or {}
        data: dict[str, Any] = {}
        try:
            data = self.onebot.get_record(
                file=voice.get("file") or voice.get("file_id"),
                file_id=voice.get("file_id"),
                out_format="wav",
            )
        except OneBotError as exc:
            log.warning("获取语音失败，尝试直接用事件里的地址：%s", exc)

        temp = self.cfg.data_dir / "tmp" / f"voice_{int(time.time() * 1000)}.wav"
        temp.parent.mkdir(parents=True, exist_ok=True)
        raw = str(data.get("file") or data.get("url") or voice.get("url") or voice.get("file") or "")
        try:
            if data.get("base64"):
                temp.write_bytes(base64.b64decode(str(data["base64"])))
            elif raw.startswith("file:///"):
                temp.write_bytes(Path(raw[8:]).read_bytes())
            elif raw.startswith(("http://", "https://")):
                web.download(raw, temp)
            elif raw and Path(raw).exists():
                temp.write_bytes(Path(raw).read_bytes())
            else:
                log.warning("语音文件地址为空")
                return ""
        except (OSError, WebError, ValueError) as exc:
            log.warning("语音下载失败：%s", exc)
            return ""

        model_dir = Path(str(self.cfg.get("bot.voice.model_dir", "data/models/vosk-cn")))
        if not model_dir.is_absolute():
            model_dir = self.cfg.root / model_dir
        text = asr.transcribe(temp, model_dir)
        try:
            temp.unlink()
        except OSError as exc:
            _se.handle("media_parts/voice.py::MediaVoice._transcribe_voice::1", exc, level="log")
        log.info("语音转文字：%s", text or "（空）")
        return text

    def _maybe_read_chat_records(self, event: MessageEvent) -> str:
        """群里/私聊分享的合并转发聊天记录：取出来读成文字，并记一条经历。"""
        fid = str(getattr(event, "forward_id", "") or "")
        if not fid:
            return ""
        if str(getattr(event, "forward_text", "") or ""):
            return event.forward_text
        try:
            from ..chat_records import parse_forward, render, summarize_rows

            payload = self.onebot.get_forward_msg(fid)
            rows = parse_forward(payload)
            if not rows:
                log.info("聊天记录是空的或取不到：%s", fid[:24])
                return ""
            text = render(rows, max_chars=1800)
            event.forward_text = text
            log.info("读了一份聊天记录：%s 条", len(rows))
            # 记一条经历，让她以后能想起来"谁分享过什么"
            bank = getattr(self.store, "bank", None)
            if bank is not None:
                try:
                    bank.add_episode(
                        f"{event.nickname or '他'}分享了一份聊天记录：" + summarize_rows(rows),
                        topics=["聊天记录"], importance=0.45, kind="shared_record",
                    )
                except Exception as exc:  # noqa: BLE001
                    log.debug("聊天记录写记忆失败：%s", exc)
            return text
        except Exception as exc:  # noqa: BLE001
            log.warning("取聊天记录失败：%s", exc)
            return ""

    def _to_wav_for_play(self, src: Path) -> Path | None:
        """把 mp3 之类转成 wav 才能用 winsound 播；没有 ffmpeg 就返回 None。"""
        ffmpeg = Path(__file__).resolve().parents[2] / "tools" / "ffmpeg" / "ffmpeg.exe"  # 拆包后深一层：parents[2] 才是项目根
        if not ffmpeg.exists():
            found = shutil.which("ffmpeg")
            if not found:
                return None
            ffmpeg = Path(found)
        out = src.with_suffix(".play.wav")
        try:
            subprocess.run(
                [str(ffmpeg), "-y", "-loglevel", "error", "-i", str(src), str(out)],
                check=True, timeout=60,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return out if out.exists() and out.stat().st_size > 1000 else None
        except (subprocess.SubprocessError, OSError) as exc:
            log.warning("转码音频失败：%s", exc)
            return None

    def speak_out(self, text: str) -> bool:
        """在她电脑的音响上直接读出声（桌面存在感）。"""
        cfg = self.cfg.get("bot.voice.presence", {}) or {}
        if not cfg.get("enabled", True):
            return False
        text = (text or "").strip()
        if not text:
            return False
        now = datetime.now()
        if self._sleep_active(now):
            return False
        quiet = [str(h) for h in (cfg.get("quiet_hours") or [])]
        if str(now.hour) in quiet:
            return False
        text = self._mandarin_safe(self._capability_safe(text))[: int(cfg.get("max_chars", 60))]
        try:
            wav = self.tts.synthesize(text)
        except Exception as exc:  # noqa: BLE001
            log.warning("合成语音失败：%s", exc)
            return False
        if not wav or not Path(wav).exists():
            return False
        play_path = Path(wav)
        if play_path.suffix.lower() != ".wav":
            # Edge TTS 出的是 mp3，winsound 只认 wav，用 ffmpeg 转一下
            play_path = self._to_wav_for_play(play_path)
            if play_path is None:
                log.warning("没有 ffmpeg，无法在电脑上播放 %s", wav)
                return False
        try:
            import winsound

            winsound.PlaySound(str(play_path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
        except Exception as exc:  # noqa: BLE001
            log.warning("播放语音失败：%s", exc)
            return False
        log.info("她在电脑上出声说了：%s", text[:40])
        self.store.state["last_spoken_at"] = now.isoformat(timespec="seconds")
        self._save_state()
        return True
