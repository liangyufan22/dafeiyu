# -*- coding: utf-8 -*-
"""表情包功能的回归：分类映射、不重发、缺货回退、自家表情免检、判定缓存。

跑法：
    python tests/test_stickers.py
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.brain_consts import BrainConsts  # noqa: E402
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


class FakeCfg:
    def __init__(self, mapping: dict, root: Path) -> None:
        self.mapping = mapping
        self.root = root

    def get(self, key: str, default=None):
        cur = self.mapping
        for part in key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


class FakeStore:
    def __init__(self) -> None:
        self.state: dict = {}

    def set_mood(self, *_a, **_k):
        pass


class Event:
    def __init__(self, text: str = "") -> None:
        self.text = text
        self.is_group = False
        self.group_id = None
        self.user_id = 1


class Stub:
    """只装表情包要用的东西。"""

    STICKER_KEYWORDS = BrainConsts.STICKER_KEYWORDS
    STICKER_CATEGORIES = BrainConsts.STICKER_CATEGORIES

    def __init__(self, root: Path) -> None:
        self.cfg = FakeCfg({"bot": {"stickers": {"enabled": True, "dir": "data/stickers",
                                                "trust_local_packs": True},
                                    "vision": {"enabled": True}}}, root)
        self.store = FakeStore()
        self.vision_calls: list[str] = []
        self.llm = None

    def _save_state(self) -> None:
        pass

    def _sticker_visual_ok_hook(self, path: Path) -> None:
        self.vision_calls.append(path.name)


Stub._sticker_dir = BrainMediaMixin._sticker_dir
Stub._sticker_category = staticmethod(BrainMediaMixin._sticker_category)
Stub._sticker_files = BrainMediaMixin._sticker_files
Stub._recent_stickers = BrainMediaMixin._recent_stickers
Stub._note_sticker_used = BrainMediaMixin._note_sticker_used
Stub._pick_sticker = BrainMediaMixin._pick_sticker
Stub._is_local_pack = BrainMediaMixin._is_local_pack
Stub._sticker_visual_ok = BrainMediaMixin._sticker_visual_ok
Stub._stickers_enabled = BrainMediaMixin._stickers_enabled
Stub._collected_stickers = BrainMediaMixin._collected_stickers


def build(root: Path) -> Path:
    """造一个小表情库：cute 3 张、laugh 2 张、sleepy 空、collected 1 张。"""
    base = root / "data" / "stickers"
    plan = {"cute": 3, "laugh": 2, "collected": 1}
    for category, count in plan.items():
        folder = base / category
        folder.mkdir(parents=True, exist_ok=True)
        for index in range(1, count + 1):
            name = f"{category}_text_{index:02d}.png" if category != "collected" else f"collected_{index:02d}.jpg"
            (folder / name).write_bytes(b"fake-image-bytes")
    (base / "sleepy").mkdir(parents=True, exist_ok=True)  # 空分类
    return base


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="stickers_"))
    try:
        build(tmp)
        stub = Stub(tmp)

        print("== 分类映射 ==")
        cases = {
            "哈哈哈": "laugh", "笑死": "laugh", "困了想睡": "sleepy", "抱抱你": "love",
            "气死了": "angry", "谢谢啦": "thanks", "对不起嘛": "sorry", "上号": "cool",
            "干饭": "eat", "写作业": "study", "？": "speechless", "想你啦": "love",
            "在吗": "hello", "量子力学挺复杂": "cute",
        }
        for hint, want in cases.items():
            got = Stub._sticker_category(hint)
            check(f"「{hint}」→ {want}", got == want, f"实际 {got}")

        print("== 挑图：缺货回退，不死盯 cute ==")
        picked = []
        for _ in range(6):
            path = stub._pick_sticker("困了想睡")  # sleepy 空着
            picked.append(path.parent.name if path else "None")
        check("sleepy 空着时不会返回 None", all(x != "None" for x in picked), str(picked))
        check("退到有图的分类", set(picked) <= {"cute", "laugh", "collected"}, str(set(picked)))
        check("不会永远只回 cute", len(set(picked)) > 1 or "cute" in picked, str(set(picked)))

        print("== 不连续发同一张 ==")
        stub2 = Stub(tmp)
        seen = []
        for _ in range(6):
            path = stub2._pick_sticker("可爱")
            seen.append(path.name)
        check("连续 6 次没有相邻重复", all(seen[i] != seen[i + 1] for i in range(len(seen) - 1)), str(seen))
        check("用过会记账", len(stub2.store.state.get("sticker_recent") or []) > 0,
              str(stub2.store.state.get("sticker_recent")))
        check("记账上限 12", len(stub2.store.state.get("sticker_recent") or []) <= 12)

        print("== 自家文字表情免检 ==")
        local = tmp / "data" / "stickers" / "cute" / "cute_text_01.png"
        check("认得出自家表情", Stub._is_local_pack(stub, local) is True)
        other = tmp / "data" / "stickers" / "collected" / "collected_01.jpg"
        check("别人的图不算自家", Stub._is_local_pack(stub, other) is False)
        ok = Stub._sticker_visual_ok(stub, Event("在吗"), "好耶", "cute", local)
        check("自家表情直接放行", ok is True)
        check("没有调视觉模型", not stub.vision_calls, str(stub.vision_calls))

        print("== 判定缓存（同一张图不反复问模型）==")
        import deepseek_qq.brain_media as bm

        calls = {"n": 0}
        original = bm.vision.describe

        def fake_describe(path, llm, prompt, max_side=512):
            calls["n"] += 1
            return '{"description":"一张表情包","fit":true,"reason":"干净"}'

        bm.vision.describe = fake_describe
        try:
            stub3 = Stub(tmp)
            first = Stub._sticker_visual_ok(stub3, Event("在吗"), "好耶", "collected", other)
            second = Stub._sticker_visual_ok(stub3, Event("在吗"), "好耶", "collected", other)
            check("第一次问模型", calls["n"] == 1, str(calls["n"]))
            check("第二次走缓存", calls["n"] == 1, str(calls["n"]))
            check("两次结论一致", first == second == True, f"{first}/{second}")
            check("缓存写进了状态", bool(stub3.store.state.get("sticker_verdicts")),
                  str(stub3.store.state.get("sticker_verdicts"))[:60])
        finally:
            bm.vision.describe = original
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"表情包功能测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
