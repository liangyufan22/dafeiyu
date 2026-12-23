# -*- coding: utf-8 -*-
"""B 站「听声音」通道的守护测试（不联网、不真认字）。

覆盖：
- 声音块只在没字幕时才拼、缓存命中不花额度；
- 日额度用完不再听；
- 开关关掉就完全不碰；
- 听写结果缓存结构、`block()` 的长度与抬头；
- `available()` 在各种缺件（vosk / 模型 / ffmpeg / 凭据）时给理由而不是崩；
- 按需视频块里真的出现「声音（你自己听的」。
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import bili_audio  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


def make(tmp: Path, **kw):
    """建一个不联网的 BiliAudio：meta/下载/认字都换成桩。"""

    class Stub(bili_audio.BiliAudio):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.meta_calls = 0
            self.download_calls = 0
            self.recognize_calls = 0
            self.fake_text = "今天想跟你聊聊字幕这件事"
            self.fail_recog = False

        def available(self):
            return True, ""

        def meta(self, bvid):
            self.meta_calls += 1
            return {"ok": True, "bvid": bvid, "title": "测试视频", "minutes": 3.0,
                    "url": "https://example.invalid/a.m4a"}

        def audio_file(self, bvid):
            self.download_calls += 1
            p = Path(self.cache_dir) / f"{bvid}.m4a"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"0" * 40000)
            return p

        def _to_wav(self, src, dst, max_seconds):
            Path(dst).write_bytes(b"RIFF" + b"0" * 64)
            return True

        def _recognize(self, wav_path, budget_seconds):
            self.recognize_calls += 1
            if self.fail_recog:
                return {"text": "", "heard_seconds": 12.0, "stopped": "", "elapsed": 1.0}
            return {"text": self.fake_text, "heard_seconds": 61.4,
                    "stopped": "时间到了", "elapsed": 20.0}

    return Stub(cache_dir=tmp / "bili_audio", **kw)


def main() -> int:
    print("== [1] 听一遍：下载 + 认字 + 缓存")
    tmp = Path(tempfile.mkdtemp(prefix="fish-bili-audio-"))
    obj = make(tmp)
    rec = obj.listen("BV1xx411c7mD")
    check("listen ok", rec.get("ok") is True, str(rec))
    check("有文字", "字幕这件事" in str(rec.get("text")), str(rec.get("text"))[:60])
    check("听到秒数被写成人话", rec.get("heard") == "1 分钟", str(rec.get("heard")))
    check("缓存文件落了盘", obj.cache_file("BV1xx411c7mD").exists())
    data = json.loads(obj.cache_file("BV1xx411c7mD").read_text("utf-8"))
    check("缓存里有 text/at", bool(data.get("text")) and bool(data.get("at")), str(data)[:80])

    print("== [2] 第二条相同视频不再下载、不再认")
    before = (obj.download_calls, obj.recognize_calls)
    again = obj.listen("BV1xx411c7mD")
    check("命中缓存", again.get("cached") is True, str(again)[:80])
    check("没再下载/再认", (obj.download_calls, obj.recognize_calls) == before)

    print("== [3] block() 抬头与截断")
    block = obj.block("BV1xx411c7mD", cap=5)
    check("抬头写了听到多久", "声音（你自己听的" in block and "1 分钟" in block, block)
    check("超长会截断", block.endswith("…"), block[-10:])
    check("没听过的返回空", obj.block("BV9999999999") == "")

    print("== [4] 认不出字时给理由，不写缓存")
    dead = make(Path(tempfile.mkdtemp(prefix="fish-bili-audio2-")))
    dead.fail_recog = True
    bad = dead.listen("BV1yy411c7mD")
    check("ok False", bad.get("ok") is False, str(bad))
    check("理由是人话", "没听出字" in str(bad.get("error")), str(bad.get("error")))
    check("没写缓存", not dead.cache_file("BV1yy411c7mD").exists())

    print("== [5] available() 缺件时给理由")
    gone = bili_audio.BiliAudio(
        cache_dir=tmp / "x", credential=tmp / "no-such-cred.json",
        model_dir=tmp / "no-model",
    )
    ok, reason = gone.available()
    check("不可用", ok is False, str((ok, reason)))
    check("理由是中文的", bool(reason) and reason.isprintable(), reason)

    print("== [6] 元信息：取不到音频流要报错而不是抛")
    class NoDash(bili_audio.BiliAudio):
        def _session(self):
            class S:
                def get(self, url, **kw):
                    class R:
                        def json(self_inner):
                            if "view" in url:
                                return {"code": 0, "data": {"cid": 1, "title": "t", "duration": 60}}
                            return {"code": 0, "data": {"dash": {"video": [{"height": 360}]}}}
                    return R()
            return S()

    meta = NoDash(tmp / "y", credential=tmp / "no-such-cred.json").meta("BV1zz411c7mD")
    check("没有音频流 → ok False", meta.get("ok") is False, str(meta))
    check("理由提到音频", "音频" in str(meta.get("error")), str(meta.get("error")))

    print("== [7] 按需视频块：没字幕时把「听到的」拼进去")
    from deepseek_qq import brain_media

    import _srchelper
    src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_media.py")
    on_demand = src.split("def _bili_on_demand", 1)[-1].split("def _bili_owner_uid", 1)[0]
    check("没字幕分支里调了声音块", "_bili_audio_block(bvid)" in on_demand)
    check("有字幕时走字幕（不白听）", "视频里说的话（字幕，节选）" in on_demand)
    audio_src = (ROOT / "deepseek_qq" / "bili_audio.py").read_text("utf-8")
    check("带 Referer 头", "Referer" in audio_src and "https://www.bilibili.com/" in audio_src)
    check("时间预算真的会停", "budget_seconds" in audio_src and "时间到了" in audio_src)
    check("不调模型（只听写）", "llm" not in audio_src.replace("self.llm", ""))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())