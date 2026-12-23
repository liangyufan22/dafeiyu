# -*- coding: utf-8 -*-
"""v8：sing/project 动作 + 念头根因去重。"""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import autonomy_v6
from deepseek_qq.life_kernel import LifeKernel
from deepseek_qq.mind import MAX_THOUGHTS, Mind
from deepseek_qq.memory import Store


class Cfg:
    def get(self, dotted, default=None):
        if dotted == "bot.autonomy_v5":
            return {"enabled": True, "mode": "max", "context_inject": True,
                    "capability_prompt": True}
        if dotted == "bot.life_kernel":
            return {"enabled": True, "shadow": False, "context_inject": True,
                    "agency_takeover": True, "reflection_structured": True}
        if dotted == "bot.life_kernel.permissions":
            return {}
        if dotted == "bot.proactive":
            return {"quiet_hours": []}
        return default

    def set(self, key, value):
        pass

    def save(self):
        pass


def check(label, cond, extra=""):
    if not cond:
        raise AssertionError(f"{label} {extra}")
    print(f"[ok] {label}")


def main():
    cfg = Cfg()
    perms = autonomy_v6.permissions(cfg)
    check("sing 映射 music", autonomy_v6.can(perms, "sing") is True, perms)

    class K:
        permissions = dict(perms)

    m = Mind(Store(Path(tempfile.mkdtemp(prefix="v8-"))), None, cfg, life_kernel=K())
    now = datetime.now()

    got = m._decide({"do": "sing", "sing": "小小的一片云呀，慢慢地走过来"}, now)
    check("Mind 放行 sing", got.get("do") == "sing", got)
    check("sing 带歌词", "云" in str(got.get("sing") or ""), got)

    got2 = m._decide({"do": "project", "project": "整理临时文件夹并写一份清单"}, now)
    check("Mind 放行 project", got2.get("do") == "project", got2)
    check("project 带目标", "整理" in str(got2.get("project") or ""), got2)

    # 同一段歌词 24 小时内不能再唱
    from deepseek_qq import variety
    variety.note("小小的一片云呀，慢慢地走过来", m.store.state, now, scope="sing", kind="sing")
    again = m._decide({"do": "sing", "sing": "小小的一片云呀，慢慢地走过来"}, now)
    check("重复唱歌被拦", again.get("do") == "none" and "唱过" in str(again.get("skipped")), again)

    # 根因去重：12 条以前的老念头也不能借尸还魂
    st = m.state()
    old = [f"第{i}条普通念头" for i in range(MAX_THOUGHTS - 1)]
    old[0] = "群里那两句没头没尾，我盯了半天"
    old[-1] = "今天窗外的雨声有点闷"
    st["thoughts"] = old[-MAX_THOUGHTS:]
    kept = m.keep_fresh_thoughts(["群里那两条我看了半天", "窗外的雨声有点闷"])
    check("跨 12 条旧念头仍被拦", all("群里" not in x for x in kept), kept)
    check("近似重复被拦", all("窗外" not in x for x in kept), kept)

    # 疲劳话题硬冷却：最近 20 条里同一话题出现 3 次，新念头也先冷掉
    st["thoughts"] = [
        "群里那两句没头没尾",
        "群友又在聊雪",
        "群里那个人说话好怪",
    ] + [f"别的事{i}" for i in range(17)]
    kept2 = m.keep_fresh_thoughts(["群里又有人喊我名字了"])
    check("疲劳话题新念头被冷处理", kept2 == [], kept2)

    # 意图板上的 project 不再只搜一下，接到 project 动作
    store2 = Store(Path(tempfile.mkdtemp(prefix="v8k-")))
    store2.state["owner_qq"] = 10001
    kernel = LifeKernel(store2, cfg, llm=None, persona={"name": "大肥鱼"})
    item = kernel.agency.add(
        "project", "把临时文件整理成一个可交付的小包",
        why="答应过自己", due_at=(now - timedelta(minutes=1)).isoformat(timespec="seconds"),
        priority=0.9, source_event="test:v8",
    )
    kernel.data["last_selected"] = item["id"]
    take = kernel.takeover_decision({"do": "none", "skipped": ""}, now)
    check("项目意图走 project 动作", take.get("do") == "project", take)
    check("项目动作带目标", "临时文件" in str(take.get("project") or ""), take)

    # 文件步骤才自动跑；浏览器/键鼠步骤只停在计划
    from deepseek_qq.brain_mind import BrainMindCore

    class FakeProjectBrain:
        def __init__(self):
            self.called = []

        def _cmd_pc_project_run(self, project_id, event=None, *, confirmed=False,
                                resume=False, max_steps=0):
            self.called.append((project_id, confirmed, max_steps))
            return "【工程执行】paused 到本次 1 步上限"

    def proj(cap):
        return {"project_id": "p-test", "tasks": [{
            "status": "planned",
            "steps": [{"id": "s1", "cap": cap, "status": "pending"}],
        }]}

    fp = FakeProjectBrain()
    out = BrainMindCore._autonomy_project_step(fp, proj("file.mkdir"))
    check("纯文件步骤自动跑一小步", out.get("mode") == "run" and fp.called, out)
    check("自动跑只跑 1 步", fp.called[0][2] == 1, fp.called)

    fp2 = FakeProjectBrain()
    blocked = BrainMindCore._autonomy_project_step(fp2, proj("ui.click"))
    check("键鼠步骤不自动跑", blocked.get("mode") == "blocked" and not fp2.called, blocked)

    print("V8 OK")


if __name__ == "__main__":
    main()
