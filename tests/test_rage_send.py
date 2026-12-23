# -*- coding: utf-8 -*-
"""集成测试：走真实 _send 路径，确认狂暴模式下脏话落不到主人身上。

用临时数据目录，不碰线上 state，也不联网（OneBot 发送被替换成记录器）。

    python tests/test_rage_send.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain import Brain  # noqa: E402
from deepseek_qq.config import Config  # noqa: E402
from deepseek_qq.memory import Store  # noqa: E402
from deepseek_qq.onebot import MessageEvent, OneBotClient  # noqa: E402
from deepseek_qq.persona import load_persona  # noqa: E402

PASS = 0
FAIL = 0
GROUP = 900100001
OWNER = 100010001


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


class StubLLM:
    monitor = None

    def chat(self, *a, **k):  # pragma: no cover
        raise RuntimeError("stub")


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="rage-"))
    sent: list[str] = []
    try:
        cfg = Config((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json"))
        persona = load_persona((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json"))
        store = Store(tmp)
        brain = Brain(cfg, persona, store, StubLLM(), OneBotClient())
        brain.owner_qq = OWNER
        brain.owner_name = "阿明"

        def fake_group(group_id, text, *a, **k):
            sent.append(text)
            return {"message_id": 1}

        brain.onebot.send_group = fake_group  # type: ignore[assignment]
        brain.onebot.send_group_reply = fake_group  # type: ignore[assignment]

        until = (datetime.now() + timedelta(minutes=10)).isoformat(timespec="seconds")
        store.state["rage_groups"] = {str(GROUP): {"until": until, "count": 0}}
        store.state["group_bot_msgs"] = {}
        event = MessageEvent(
            user_id=OWNER, text="全喷一遍", nickname="MX", group_id=GROUP, self_id=100000000
        )

        # 1. 线上真实事故：这句原来直接发了出去
        brain._send(event, "全喷一遍是吧，先喷你自己，没事找事的废物")
        joined = " ".join(sent)
        check("发送出去的文本不含「废物」", "废物" not in joined, joined)
        check("发送出去的文本不含「喷你自己」", "喷你自己" not in joined, joined)
        check("仍然发了内容（不是空回复）", bool(joined.strip()), joined)

        # 2. 冲别人的火力要保住
        sent.clear()
        brain._send(event, "他妈的都给我闭嘴，一个个嘴碎得要命")
        joined = " ".join(sent)
        check("喷别人保留火力", "闭嘴" in joined, joined)

        # 3. 非狂暴模式下不误伤
        sent.clear()
        store.state["rage_groups"] = {}
        brain._send(event, "脑子被门夹了在这说这种鬼话")
        check("狂暴关闭时不干预", "脑子被门夹" in " ".join(sent), " ".join(sent))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"狂暴模式发送链路测试通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
