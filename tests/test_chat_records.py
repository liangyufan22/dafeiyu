# -*- coding: utf-8 -*-
"""群分享聊天记录：解析 + 接线测试。"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.chat_records import (  # noqa: E402
    forward_id_from_segments,
    parse_forward,
    render,
    summarize_rows,
)
from deepseek_qq.brain_media import BrainMediaMixin  # noqa: E402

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


CARD = {"app": "com.tencent.multimsg", "meta": {"news": {"resid": "RES999"}}}
PAYLOAD = {"messages": [
    {"sender": {"nickname": "张三"}, "time": 1730000000,
     "message": [{"type": "text", "data": {"text": "在吗"}}]},
    {"sender": {"card": "李四"}, "time": 1730000060,
     "message": [{"type": "text", "data": {"text": "在 咋了"}},
                 {"type": "image", "data": {"summary": "[图片]"}}]},
]}


class FakeBank:
    def __init__(self) -> None:
        self.episodes: list[dict] = []

    def add_episode(self, summary, topics=(), importance=0.6, kind="session", mood=""):
        self.episodes.append({"summary": summary, "kind": kind})
        return True


class FakeOnebot:
    def __init__(self, payload=None, fail: bool = False) -> None:
        self.payload = payload
        self.fail = fail
        self.calls = 0

    def get_forward_msg(self, fid):
        self.calls += 1
        if self.fail:
            raise RuntimeError("NapCat 取不到")
        return self.payload


class Event:
    def __init__(self, fid="", text="", nickname="小王"):
        self.forward_id = fid
        self.forward_text = ""
        self.text = text
        self.nickname = nickname


def stub(onebot, bank) -> object:
    s = type("S", (), {})()
    s.onebot = onebot
    s.store = type("St", (), {"bank": bank})()
    return s


def main() -> int:
    print("== 从消息段里找聊天记录 id ==")
    check("forward 段", forward_id_from_segments([{"type": "forward", "data": {"id": "abc"}}]) == "abc")
    check("卡片 dict", forward_id_from_segments([{"type": "json", "data": {"data": CARD}}]) == "RES999")
    check("卡片字符串",
          forward_id_from_segments([{"type": "json", "data": {"data": json.dumps(CARD)}}]) == "RES999")
    check("普通卡片不误认", forward_id_from_segments(
        [{"type": "json", "data": {"data": json.dumps({"app": "com.tencent.miniapp", "meta": {}})}}]) == "")
    check("没有就空", forward_id_from_segments([{"type": "text", "data": {"text": "hi"}}]) == "")

    print("== 解析成可读文本 ==")
    rows = parse_forward(PAYLOAD)
    check("解析出 2 条", len(rows) == 2, str(rows))
    check("带名字", rows[0]["name"] == "张三", str(rows[0]))
    check("带时间", bool(rows[0]["time"]), str(rows[0]))
    text = render(rows)
    check("能读", "张三" in text and "在吗" in text, text)
    check("图片有占位", "[图片]" in text, text)
    check("记忆摘要", "在聊" in summarize_rows(rows), summarize_rows(rows))

    print("== 取回来 + 进上下文 + 进记忆 ==")
    tmp = Path(tempfile.mkdtemp(prefix="records_"))
    try:
        bank = FakeBank()
        ev = Event(fid="RES999")
        out = BrainMediaMixin._maybe_read_chat_records(stub(FakeOnebot(PAYLOAD), bank), ev)
        check("拿到文本", "张三" in out, out)
        check("写回 event", "在吗" in ev.forward_text, ev.forward_text)
        check("记了一条经历", any("聊天记录" in e["summary"] for e in bank.episodes), str(bank.episodes))

        print("== 边界：没有 id / 取失败 / 重复调用 ==")
        check("没 id 直接空", BrainMediaMixin._maybe_read_chat_records(
            stub(FakeOnebot(PAYLOAD), FakeBank()), Event()) == "")
        bad = BrainMediaMixin._maybe_read_chat_records(
            stub(FakeOnebot(PAYLOAD, fail=True), FakeBank()), Event(fid="x"))
        check("取失败不抛异常", bad == "", bad)
        ob = FakeOnebot(PAYLOAD)
        ev2 = Event(fid="RES999")
        st = stub(ob, FakeBank())
        BrainMediaMixin._maybe_read_chat_records(st, ev2)
        BrainMediaMixin._maybe_read_chat_records(st, ev2)
        check("同一条不重复取", ob.calls == 1, str(ob.calls))

        print("== 接线 ==")
        reply = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
        check("_reply 里调用了", "_maybe_read_chat_records(event)" in reply)
        check("拼进上下文", "他分享了一份聊天记录" in reply)
        cmds = (ROOT / "deepseek_qq" / "brain_commands.py").read_text(encoding="utf-8")
        check("有 /读记录", '"读记录"' in cmds)
        ob_src = (ROOT / "deepseek_qq" / "onebot.py").read_text(encoding="utf-8")
        check("有 get_forward_msg", "def get_forward_msg" in ob_src)
        check("事件带 forward_id", "forward_id: str" in ob_src)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"聊天记录解析测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
