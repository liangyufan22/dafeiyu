# -*- coding: utf-8 -*-
"""驱力 + 自我模型的离线单测。

    python tests/test_psyche.py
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

from deepseek_qq.drives import DRIVES, Drives  # noqa: E402
from deepseek_qq.memory import Store  # noqa: E402
from deepseek_qq.self_model import SelfModel  # noqa: E402
from deepseek_qq.config import Config  # noqa: E402
from deepseek_qq import adaptive  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name} {detail}")


class FakeCfg:
    def get(self, dotted: str, default=None):
        if dotted == "bot.drives":
            return {"enabled": True, "rise_scale": 1.0}
        return default


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="psyche-"))
    try:
        store = Store(tmp)
        # 驱力升降现在由 adaptive 读“这一个”Store 的状态现算，不能绑别的假 state。
        adaptive.bind(store, Config((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")))
        store.state["owner_qq"] = 10001
        now = datetime.now()

        # ---------------- 驱力 ----------------
        drives = Drives(store, FakeCfg())
        base = drives.levels()
        check("五个驱力都在", set(base) == set(DRIVES), str(list(base)))
        check("初始值合理", all(0.0 <= v <= 1.0 for v in base.values()))

        # 久不说话 → 想靠近他上升
        store.state["last_user_at"] = (now - timedelta(hours=6)).isoformat(timespec="seconds")
        store.state["drives"]["updated_at"] = (now - timedelta(hours=3)).isoformat(timespec="seconds")
        before = drives.levels()["affiliation"]
        drives.tick(now)
        after = drives.levels()["affiliation"]
        check("久不联系会更想他", after > before, f"{before} -> {after}")

        # 满足后下降
        drives.satisfy("affiliation", 0.4)
        check("说过话就没那么想了", drives.levels()["affiliation"] < after,
              f"{after} -> {drives.levels()['affiliation']}")

        # 睡觉时"想歇会儿"被满足（下降）
        store.state["sleep"] = {"active": True}
        rest_before = drives.levels()["rest"]
        store.state["drives"]["updated_at"] = (now - timedelta(hours=2)).isoformat(timespec="seconds")
        drives.tick(now)
        check("睡着时不再想歇", drives.levels()["rest"] <= rest_before,
              f"{rest_before} -> {drives.levels()['rest']}")
        store.state["sleep"] = {"active": False}

        # 提示块：绷得紧的驱力才会出现
        store.state["drives"]["levels"]["curiosity"] = 0.9
        block = drives.prompt_block()
        check("驱力能进提示词", "好奇" in block, block[:60])
        snap = drives.snapshot()
        check("驱力快照有中文名", "想靠近他" in snap["levels"], str(snap["levels"]))

        # ---------------- 自我模型 ----------------
        me = SelfModel(store, FakeCfg())
        me.note_action("message", "你膝盖好点没", now, expect_reply=True)
        check("记下了自己说过的话", any("膝盖" in str(a.get("text")) for a in me.actions()))
        check("挂着等回应", len(me.state().get("pending") or []) == 1)

        # 他 5 分钟后回了 → 学到"很快就回"
        me.on_owner_message("好多了", now + timedelta(minutes=5))
        check("回应后清空 pending", not (me.state().get("pending") or []))
        lessons = me.evaluate(now + timedelta(minutes=35))
        check("从快回里学到东西", any("很快" in t for t in me.lessons()), str(lessons))
        check("动作标记已评估", all(a.get("evaluated") for a in me.state().get("actions") or []))

        # 发了没人回 5 小时 → 学到"别追着问"
        me.note_action("message", "在吗在吗", now - timedelta(hours=5), expect_reply=True)
        learned = me.evaluate(now + timedelta(minutes=1))
        check("没人回也会学到", any("别连着发" in t or "安静等" in t for t in me.lessons()) or bool(learned),
              str(learned))

        # 她自己更新自我认知
        me.update({"concerns": ["他最近总是熬夜", "我的论文还没动"], "self_view": "有点黏人，但不想改",
                   "lesson": "他忙的时候少说两句"}, now)
        check("在意的事记下了", len(me.concerns()) == 2, str(me.concerns()))
        check("自我评价记下了", "黏人" in me.self_view())
        check("提示块包含自我认知", "在意的事" in me.prompt_block(), me.prompt_block()[:60])

        # 持久化：重启（重开 Store）后还在
        store.state["owner_name"] = "阿明"
        store.save_state()
        store2 = Store(tmp)
        me2 = SelfModel(store2, FakeCfg())
        check("自我认知能跨重启保留", len(me2.concerns()) == 2 and me2.self_view() != "",
              str(me2.concerns()))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        sys.exit(1)
    print(f"驱力 / 自我模型测试全部通过 [OK] （{PASS} 项）")


if __name__ == "__main__":
    main()
