# -*- coding: utf-8 -*-
"""能力自知清单测试（2026-11-19，P0）。

不碰真实电脑：只验证清单、提示词和 `/能力` 明细的文字。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import capability_manifest as cap  # noqa: E402
from deepseek_qq.brain_commands import BrainCommandsCore  # noqa: E402

PASS = 0
FAIL = 0


class E:
    def __init__(self, user_id=123, is_group=False):
        self.user_id = user_id
        self.is_group = is_group
        self.group_id = 999 if is_group else None


class FakePolicy:
    def allowed_levels(self):
        return ["L0", "L1", "L2", "L3", "L4"]

    def summary(self):
        return {
            "allowed": ["L0", "L1", "L2", "L3", "L4"],
            "caps": {"total": 47, "available": 47},
        }


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


def main() -> int:
    s = cap.summary()
    total = int(s["pc_total"])
    check("电脑能力 >= 43 项", total >= 43, str(s))
    check("L0 12 项（含看屏幕）", s["pc_levels"].get("L0") == 12, str(s["pc_levels"]))
    check("12 个子系统", s["subsystems"] == 12, str(s))
    check("全部登记可用", s["pc_available"] == total, str(s))

    ids = {c["id"] for c in cap.pc_cards()}
    check("登记了 ui.observe", "ui.observe" in ids)
    check("登记了 ui.screenshot", "ui.screenshot" in ids)
    check("登记了全部电脑能力", len(ids) == total, str(len(ids)))

    prompt = cap.prompt_block()
    check("提示里有总数", f"{total} 项" in prompt)
    check("提示里有 L0 分布", "L0 12" in prompt, prompt)
    check("提示里有主人私聊边界", "主人私聊" in prompt, prompt)
    check("提示里有‘知道能力不等于有权限’", "知道能力不等于有权限" in prompt)
    check("提示里不写死 L4 永不接", "L4 永不接" not in prompt)

    boundary = cap.identity_boundary()
    check("能力边界不再说只存在于 QQ 聊天里", "只存在于 QQ 聊天里" not in boundary)
    check("能力边界承认能看屏幕", "能看屏幕" in boundary, boundary)
    check("能力边界仍承认出不了屏幕", "出不了屏幕" in boundary, boundary)
    check("能力边界不冒充能上号", "不能上号" in boundary, boundary)

    screen = cap.render_detail("屏幕")
    check("/能力 屏幕 有看屏幕画面", "看屏幕画面" in screen, screen)
    check("/能力 屏幕 有屏幕截图", "屏幕截图" in screen, screen)
    check("/能力 屏幕 不混入文件", "整理" not in screen, screen)

    files = cap.render_detail("文件")
    check("/能力 文件 有文件能力", "文件" in files, files)
    check("/能力 文件 不混入屏幕", "看屏幕画面" not in files, files)

    subs = cap.render_detail("子系统")
    check("/能力 子系统 有 12 个", "（12 项）" in subs, subs[:200])
    check("/能力 子系统 有对话系统", "对话" in subs or "聊天" in subs, subs[:300])

    all_cards = cap.render_detail("全部")
    check("/能力 全部 包含全部电脑能力", f"电脑能力 {total} 项" in all_cards, all_cards[:200])

    no_pc = cap.render_overview(include_pc=False)
    check("非主人总览不报电脑明细", f"电脑能力 {total} 项" not in no_pc, no_pc)

    hits = cap.cards_for("看屏幕")
    check("关键词能搜到看屏幕", any(c["id"] == "ui.observe" for c in hits), str(hits))

    # 命令层：/能力 和 /看屏幕 不走模型，直接给清单/真实观察。
    core = BrainCommandsCore()
    core.owner_qq = 123
    core.pc_policy = FakePolicy()
    core.cmd_pc_screen = lambda arg, event: "屏幕回执：" + str(arg or "默认")
    owner = E()
    group = E(is_group=True)
    out_cap = core._handle_command("/能力", owner)
    check("/能力 主人能看到电脑明细", f"电脑能力 {total} 项" in (out_cap or ""), str(out_cap)[:200])
    check("/能力 主人能看到明细入口", "/能力 pc" in (out_cap or ""), str(out_cap)[:200])
    out_group = core._handle_command("/能力", group)
    check("/能力 群里不报电脑明细", f"电脑能力 {total} 项" not in (out_group or ""), str(out_group)[:200])
    out_screen = core._handle_command("/看屏幕", owner)
    check("/看屏幕 走屏幕观察", "屏幕回执" in (out_screen or ""), str(out_screen))
    out_perm = core._handle_command("/权限", owner)
    check("/权限 不再说 L4 永不接", "L4 永不接" not in (out_perm or ""), str(out_perm))
    check("/权限 给出当前允许层级", "当前允许" in (out_perm or ""), str(out_perm))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())


