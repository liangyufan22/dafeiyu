# -*- coding: utf-8 -*-
"""群聊开智守护：听得懂"别插嘴"、不刷屏、群聊与私聊记忆互通。

来自 2026-10-28 的真实翻车：
- 群友「@大肥鱼 你凑什么热闹／一边玩去」，她回「看看怎么了，我又没瞎掺和」→ 被管理员禁言 1 天；
- 「干？」她当成吃饭，连发文字 + 表情包 → 刷屏；
- 群里刚发生的事（谁禁言了谁、谁在生气）跟他私聊时完全接不上。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.attitudes import Attitudes  # noqa: E402
from deepseek_qq.group_context import is_stop_talking  # noqa: E402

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
    print("== 听得懂「让她别说话」==")
    for text in ("@大肥鱼 你凑什么热闹", "一边玩去", "你别插嘴", "别刷屏了", "你话真多",
                 "关你什么事", "滚", "退群吧"):
        check(f"认得出：{text}", is_stop_talking(text, True) is True)
    for text in ("今天天气不错", "干？", "你吃饭了吗", "我也去打一把"):
        check(f"不误判：{text}", is_stop_talking(text, True) is False)
    check("光一个问号也算不耐烦（仅在 @ 她时）", is_stop_talking("？", True) is True)
    check("没 @ 她时纯问号不算", is_stop_talking("？", False) is False)

    print("== 群里不刷屏 ==")
    cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))["bot"]
    check("群里一次只说 1 句", int((cfg.get("bubbles") or {}).get("group_max") or 9) == 1,
          str((cfg.get("bubbles") or {}).get("group_max")))
    check("群里少发表情包（≤10%）", float(cfg.get("group_sticker_chance") or 0) <= 0.10,
          str(cfg.get("group_sticker_chance")))
    check("群历史看到 20 条（才接得住上下文）",
          int(cfg.get("group_history_limit") or 0) >= 20, str(cfg.get("group_history_limit")))

    print("== 代码接线 ==")
    reply = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
    check("群聊路径会因 stop_talking 直接退出", 'group_refs.get("stop_talking")' in reply)
    check("退场前会记一笔 stay_quiet", '"stay_quiet"' in reply)
    check("群历史用配置条数", "bot.group_history_limit" in reply)

    grp = _srchelper.combine(ROOT / "deepseek_qq" / "brain_group.py")
    check("群聊会同步进她自己的记忆", "def _group_share_to_self" in grp)
    check("同步写进 bank 的 episode", "group_chat" in grp)
    check("同步也写进记忆中枢", 'hub.remember("shared"' in grp)
    check("群记忆 tick 会调用同步", "_group_share_to_self(gid, now)" in grp)

    print("== 被赶过会记账（学着看场合）==")
    with tempfile.TemporaryDirectory() as tmp:
        att = Attitudes(Path(tmp), owner_qq=10001)
        att.note_silenced(20002, "冬凛雪")
        entry = att.get(20002)
        check("记了次数", int(entry.get("silenced") or 0) == 1, str(entry.get("silenced")))
        check("耐心降了一点", float(entry.get("patience") or 1) < 0.6, str(entry.get("patience")))
        check("没有一键拉黑", float(entry.get("anger") or 0) < 50, str(entry.get("anger")))
        att.note_silenced(20002, "冬凛雪")
        check("第二次继续累加", int(att.get(20002).get("silenced") or 0) == 2)

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
