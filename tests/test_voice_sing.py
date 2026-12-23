# -*- coding: utf-8 -*-
"""音色与唱歌测试。"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.sing import Singer  # noqa: E402
from deepseek_qq.tts import VOICES, TTS  # noqa: E402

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


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="voice_"))
    try:
        print("== 音色目录 ==")
        tts = TTS(tmp, {"engine": "edge", "voice": "zh-CN-XiaoxiaoNeural"})
        check("至少有 10 个音色", len(VOICES) >= 10, str(len(VOICES)))
        cur = tts.current_voice()
        check("能报当前音色", cur["name"] == "晓晓", str(cur))
        check("列表标出当前那个", any(v["current"] for v in tts.list_voices()))
        check("每个都有风格说明", all(v["style"] for v in tts.list_voices()))

        print("== 切音色 ==")
        info = tts.set_voice("晓伊")
        check("中文名能切", info["id"] == "zh-CN-XiaoyiNeural", str(info))
        check("切完立刻生效", tts.voice == "zh-CN-XiaoyiNeural", tts.voice)
        check("写回 settings", tts.settings.get("voice") == "zh-CN-XiaoyiNeural", str(tts.settings))
        info2 = tts.set_voice("zh-CN-YunxiNeural")
        check("voice id 也能切", info2["name"] == "云希", str(info2))
        info3 = tts.set_voice("辽宁")
        check("模糊名字能认", info3["name"] == "辽宁小北", str(info3))
        try:
            tts.set_voice("不存在的音色")
            check("乱写要报错", False)
        except ValueError:
            check("乱写要报错", True)

        print("== 唱歌：没 key 要老实说 ==")
        singer = Singer(tmp, {})
        check("没 key 时 ready=False", singer.ready() is False)
        st = singer.status()
        check("状态里说明原因", "key" in st["hint"], str(st))
        out = singer.sing("小小的一片云呀")
        check("没 key 不硬唱", out["ok"] is False and "key" in out["error"], str(out))
        check("空歌词也不硬唱", singer.sing("")["ok"] is False)

        singer2 = Singer(tmp, {"minimax_api_key": "fake-key-for-test"})
        check("给了 key 就 ready", singer2.ready() is True)
        check("状态带上模型名", singer2.status()["model"] == "music-1.5", str(singer2.status()))

        print("== GSV 引擎：没装就安静退回 ==")
        src = (ROOT / "deepseek_qq" / "tts.py").read_text(encoding="utf-8")
        check("有 _gsv 实现", "def _gsv" in src)
        check("GSV 地址可配", "gsv" in src and "9880" in src)

        print("== 接线 ==")
        cmds = (ROOT / "deepseek_qq" / "brain_commands.py").read_text(encoding="utf-8")
        check("有 /音色", '"音色"' in cmds)
        check("有 /唱歌", '"唱歌"' in cmds)
        server = __import__("_srchelper").combine(ROOT / "deepseek_qq" / "server.py")
        check("有 /api/voice", "/api/voice" in server)
        html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
        check("控制台有「她的声音」", "她的声音" in html)
        check("有换音色下拉", "voicePick" in html)
        check("有唱歌按钮", "singBtn" in html)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"音色与唱歌测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
