# -*- coding: utf-8 -*-
"""跨系统联动 + B站收窄 的测试。

要点：
- 学到东西必须真的改变她：知识、兴趣、心情、驱力、自我模型（不是只塞一条记忆）
- 联动有上下限，跑很多次也不会飘到极端
- 学到的东西要能触发"改自己"，但有次数/间隔/正在施工的闸
- B 站只留学习用的工具，社交发布类的已关掉
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import linker  # noqa: E402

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


class FakeStore:
    def __init__(self) -> None:
        self.state: dict = {"mood": {"valence": 0.1, "energy": 0.6, "label": "平静"}}
        self.saved = 0
        self.bank = None

    def save_state(self) -> None:
        self.saved += 1


class FakeDrives:
    def __init__(self) -> None:
        self.levels = dict
        self.satisfied: list[tuple[str, float]] = []
        # 键用英文（跟 drives.DRIVES 一致）；中文别名由 drives.key_of 负责换算
        self._levels = {"curiosity": 0.7, "expression": 0.4, "affiliation": 0.3,
                        "rest": 0.3, "competence": 0.5}

    def satisfy(self, name: str, amount: float = 0.45) -> None:
        self.satisfied.append((name, amount))
        self._levels[name] = max(0.0, self._levels.get(name, 0.5) - amount)

    def level(self, name: str) -> float:
        return float(self._levels.get(name, 0.4))

    def levels_fn(self) -> dict:
        return dict(self._levels)


class FakeSelfModel:
    def __init__(self) -> None:
        self.actions: list[tuple[str, str]] = []

    def note_action(self, kind: str, text: str, now=None) -> None:
        self.actions.append((kind, text))


class FakeCfg:
    def __init__(self, mapping: dict) -> None:
        self.mapping = mapping

    def get(self, key: str, default=None):
        cur = self.mapping
        for part in key.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


class FakeBrain:
    def __init__(self, conf: dict | None = None) -> None:
        self.store = FakeStore()
        self.drives = FakeDrives()
        self.drives.levels = self.drives.levels_fn          # linker 调的是 drives.levels()
        self.self_model = FakeSelfModel()
        self.cfg = FakeCfg({"bot": {"bili_learn": {"self_update": conf or {
            "enabled": True, "min_idea_chars": 8, "max_per_day": 3,
            "min_gap_minutes": 90, "only_when_idle": True}}}})
        self.built: list[str] = []

    def run_self_build(self, intent: str) -> dict:
        self.built.append(intent)
        return {"ok": True, "summary": "改完了", "changed": ["deepseek_qq/x.py"]}


def main() -> int:
    now = datetime(2026, 10, 28, 12, 0)

    print("== 学到东西，她自己会变 ==")
    brain = FakeBrain()
    before = dict(brain.store.state["mood"])
    eff = linker.learn(brain, "养鱼 水草 光照", {"insight": "面板没写的要自己实测"}, {"bvid": "BV1"}, now)
    mood = brain.store.state["mood"]
    check("心情变好了", float(mood["valence"]) > float(before["valence"]), f"{before} -> {mood}")
    check("心情有标签", bool(mood.get("label")), str(mood))
    check("兴趣记下来了", "养鱼 水草 光照" in (brain.store.state.get("learned_interests") or []),
          str(brain.store.state.get("learned_interests")))
    check("兴趣有热度分", float((brain.store.state.get("interest_boost") or {}).get("养鱼 水草 光照", {}).get("score") or 0) > 0)
    # 2026-12-08：游戏话题可以学，但不能进“兴趣”，否则下一轮又会被兴趣块带回提示词。
    linker.learn(brain, "三角洲 脚架 后坐力", {}, None, now)
    check("游戏话题不进兴趣", "三角洲 脚架 后坐力" not in (brain.store.state.get("learned_interests") or []),
          str(brain.store.state.get("learned_interests")))
    check("好奇被满足", any(n == "curiosity" for n, _ in brain.drives.satisfied), str(brain.drives.satisfied))
    check("自我模型记了一笔", any(k == "learn" for k, _ in brain.self_model.actions))
    check("写进联动日志", bool(brain.store.state.get("linker_log")))
    check("effects 里有心情变化", "mood" in eff, str(eff.keys()))

    print("== 心情不会被刷爆 ==")
    for _ in range(30):
        linker.learn(brain, "同一个话题", {}, None, now)
    check("valance 不超过上限", float(brain.store.state["mood"]["valence"]) <= 0.76,
          str(brain.store.state["mood"]["valence"]))
    check("兴趣不重复堆", [x for x in brain.store.state["learned_interests"]].count("同一个话题") == 1)

    print("== 兴趣变浓会影响下次选题 ==")
    boost = brain.store.state.get("interest_boost") or {}
    check("得分会累加", float(boost["同一个话题"]["score"]) > 1.0, str(boost.get("同一个话题")))
    check("最多留 20 条", len(boost) <= 20, str(len(boost)))

    print("== 情绪 ↔ 驱力 ↔ 关系 的耦合 ==")
    b2 = FakeBrain()
    b2.store.state["mood"] = {"valence": 0.5, "energy": 0.7, "label": "开心"}
    b2.store.state["human"] = {"relationship_depth": 0.6, "social_battery": 0.8}
    eff2 = linker.synapse(b2, now)
    check("心情好会想说话", any(n == "expression" for n, _ in b2.drives.satisfied), str(b2.drives.satisfied))
    check("关系深会想靠近", any(n == "affiliation" for n, _ in b2.drives.satisfied), str(b2.drives.satisfied))
    check("联动结果有记录", "chatty" in eff2 or "close" in eff2, str(eff2))

    b3 = FakeBrain()
    b3.store.state["mood"] = {"valence": -0.45, "energy": 0.2, "label": "难过"}
    b3.store.state["human"] = {"social_battery": 0.2}
    eff3 = linker.synapse(b3, now)
    check("低落会想歇会儿", any(n == "rest" for n, _ in b3.drives.satisfied), str(b3.drives.satisfied))
    check("低落会想有人陪", bool(b3.store.state.get("wants_company")) is True)
    check("低沉也会被记下来", "lonely" in eff3 or "tired" in eff3, str(eff3))

    print("== 学到 → 真去改自己（带安全闸）==")
    b4 = FakeBrain()
    out = linker.propose(b4, "给自己加一个把实测数据整理成表的能力", "三角洲脚架", now)
    check("能提议并真的开工", out.get("ok") is True and len(b4.built) == 1, str(out))
    check("意图里带来源", "B 站学习" in b4.built[0], b4.built[0])

    out2 = linker.propose(b4, "再给自己加个别的能力", "别的话题", now + timedelta(minutes=10))
    check("间隔不够会被拦", out2.get("ok") is False, str(out2))
    check("拦下也记了原因", any(r.get("kind") == "self_update_skip" for r in linker.recent(b4)), str(linker.recent(b4)[-1:]))

    out3 = linker.propose(b4, "短", "x", now + timedelta(minutes=200))
    check("想法太短不算数", out3.get("ok") is False, str(out3))

    b5 = FakeBrain({"enabled": False})
    out4 = linker.propose(b5, "给自己加个把实测数据整理成表的能力", "x", now)
    check("开关关着就不动手", out4.get("ok") is False and not b5.built, str(out4))

    b6 = FakeBrain()
    b6.store.state["self_build_progress"] = {"active": True}
    out5 = linker.propose(b6, "给自己加个把实测数据整理成表的能力", "x", now)
    check("正在施工时不插队", out5.get("ok") is False, str(out5))

    b7 = FakeBrain({"enabled": True, "min_idea_chars": 8, "max_per_day": 1, "min_gap_minutes": 0})
    linker.propose(b7, "给自己加个把实测数据整理成表的能力", "x", now)
    out6 = linker.propose(b7, "给自己加个别的东西吧", "y", now + timedelta(minutes=5))
    check("每天次数有上限", out6.get("ok") is False, str(out6))

    print("== 学习心得不算要加功能 ==")
    ok1, why1 = linker.looks_buildable("我可以学着把攻略按新手和极限分层整理")
    check("纯心得被拦下", ok1 is False, why1)
    check("拦下时说得清原因", "心得" in why1 or "具体功能" in why1, why1)
    ok2, why2 = linker.looks_buildable("加个把实测数据整理成表格的命令")
    check("像功能就放行", ok2 is True, why2)
    ok3, _ = linker.looks_buildable("以后要注意别把无关攻略当答案")
    check("'以后要注意'也算心得", ok3 is False)

    b8 = FakeBrain()
    out7 = linker.propose(b8, "我可以学着把攻略按新手和极限分层整理", "星露谷", now)
    check("心得不进施工队", out7.get("ok") is False and not b8.built, str(out7))

    print("== 连续空跑就自动停 ==")

    class DryBrain(FakeBrain):
        def run_self_build(self, intent: str) -> dict:
            self.built.append(intent)
            return {"ok": True, "summary": "看了 14 步没动手", "changed": []}

    b9 = DryBrain()
    linker.propose(b9, "加个把实测数据整理成表格的命令", "x", now)
    check("空跑记了一次 dry", int(linker._update_state(b9).get("dry_streak") or 0) == 1,
          str(linker._update_state(b9)))
    linker.propose(b9, "加个把实测数据整理成表格的命令", "x", now + timedelta(minutes=200))
    out8 = linker.propose(b9, "加个把实测数据整理成表格的命令", "x", now + timedelta(minutes=400))
    check("连空两次就停手", out8.get("ok") is False, str(out8))
    check("停手原因说得清", "没真改" in str(out8.get("reason") or ""), str(out8.get("reason")))

    print("== status 能给人看 ==")
    st = linker.status(b4)
    check("有今天改自己的次数", "count" in st, str(st.keys()))
    check("有最近联动", isinstance(st.get("recent_links"), list))
    check("有兴趣热度", isinstance(st.get("interest_boost"), dict))

    print("== B 站示例配置安全边界 ==")
    import _adaptive_fixture
    cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))["bot"]["bili_learn"]
    live = _adaptive_fixture.cfg("config.json")
    check("完整权限示例默认关闭", cfg.get("full_access") is False)
    check("工具白名单为列表", isinstance(cfg.get("tools"), list), str(cfg.get("tools")))
    check("学习通道示例默认关闭", cfg.get("enabled") is False)
    check("学习有联动闸（每天有上限、间隔非零）",
          0 < int(live.get("bot.bili_learn.per_day")) <= 8
          and float(live.get("bot.bili_learn.min_gap_minutes")) > 0,
          str(live.get("bot.bili_learn.per_day")))
    check("有自我更新的闸门配置", isinstance(cfg.get("self_update"), dict))

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
