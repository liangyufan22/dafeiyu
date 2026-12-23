# -*- coding: utf-8 -*-
"""2026-11-06 四问题的回归测试（不连网、不碰真 data/）。

阿明报的四件事：
1. 经常跟她聊同一个话题 + 经常弹奇奇怪怪的话；
2. 不能接群友的话（被 @ / 被回复也不理）；
3. 两个主人的聊天是"共同发送"的，没分开；
4. 记忆记不住 / 不互通 / 她自己改不了记忆。

跑：$env:PYTHONUTF8='1'; python -X utf8 tests/test_fix_20261106.py
"""

from __future__ import annotations

import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import brain_group, memory_bank, mind, outbound, voice_guard  # noqa: E402
import _srchelper  # noqa: E402
from deepseek_qq.memory_edit import MemoryEditor  # noqa: E402

PASS = 0
FAIL = 0


def check(ok: bool, label: str) -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  [ OK ] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label}")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="fix1106-"))

    print("== [1] 奇奇怪怪的话：模型标签 / 时间戳回声 ==")
    r = voice_guard.guard("<thinking> </thinking> 哪儿说了，鱼翻回去看了两遍呢")
    check("thinking" not in r.text and "哪儿说了" in r.text, f"标签连内容一起剥掉（{r.text[:20]}）")
    r = voice_guard.guard("<build>`/api/x`</build>好了")
    check(r.text == "好了", f"build 标签也不漏（{r.text}）")
    r = voice_guard.guard("现在是 10:16")
    check(r.dropped or not r.text, "孤零零的时间戳不发")
    r = voice_guard.guard("现在是十点多了，你还不睡？")
    check(not r.dropped and "十点多" in r.text, "正常聊时间不受影响")
    r = voice_guard.guard("正常一句话 (๑•̀ㅂ•́)و✧")
    check("✧" in r.text, "颜文字照留")

    print("== [2] 同一个话题：挂念去重 + 硬过期 ==")
    now = datetime(2026, 11, 6, 12, 0)

    class FakeMind(mind.Mind):
        def __init__(self):  # noqa: D401 - 测试替身，不碰真文件
            self._state = {"goals": [
                {"text": "催爸爸早点睡", "urge": 0.9, "kind": "care",
                 "created_at": (now - timedelta(hours=2)).isoformat(timespec="seconds")},
                {"text": "先补个觉", "urge": 0.9, "kind": "life",
                 "created_at": (now - timedelta(hours=1)).isoformat(timespec="seconds")},
                {"text": "问问他下课吃没吃饭", "urge": 0.85, "kind": "care",
                 "created_at": (now - timedelta(hours=1)).isoformat(timespec="seconds")},
            ]}

        def state(self, *a, **k):
            return self._state

        def _cfg(self):
            return {}

        def _save(self):
            pass

    m = FakeMind()
    m._merge_goals([], now)
    texts = [g["text"] for g in m.state()["goals"]]
    check(len(texts) == 2, f"「睡」这一话题只留一条（{texts}）")
    check(any("睡" in t for t in texts), "留下的确实是睡觉那条")
    check(any("吃" in t for t in texts), "吃饭那条还在")

    m = FakeMind()
    old = {"text": "催爸爸早点睡", "urge": 1.0, "kind": "care",
           "created_at": (now - timedelta(hours=48)).isoformat(timespec="seconds")}
    m._state["goals"] = [old]
    m._merge_goals([], now)
    check(m.state()["goals"] == [], "再高的 urge 也不会挂三天")

    m = FakeMind()
    m._state["goals"] = [{"text": "催爸爸早点睡", "urge": 0.8, "kind": "care",
                          "created_at": now.isoformat(timespec="seconds")}]
    m._merge_goals([{"text": "问问他睡觉没", "urge": 0.95, "kind": "care"}], now)
    check(len(m.state()["goals"]) == 1, "换个说法同一话题不再追加")

    print("== [3] 接群友的话：被点名不受连聊/配额限制 ==")

    class StubBrain(brain_group.BrainGroupMixin):
        def __init__(self, cfg):
            self.cfg = _Cfg(cfg)
            self.store = _Store()

    brain = StubBrain({"bot": {"group_rate": {"enabled": True, "max_per_hour": 2, "max_per_day": 4}}})
    state = brain._group_rate_state(now)
    state["groups"]["1"] = {"hour": 2, "day": 2}
    check(brain._group_rate_allowed(1, now) is False, "说满了就不凑话")
    check(brain._group_rate_allowed(1, now, relaxed=True) is True, "被点名时放宽，照样能回")
    state["groups"]["1"] = {"hour": 4, "day": 4}
    check(brain._group_rate_allowed(1, now, relaxed=True) is False, "放宽也有硬顶，防刷屏")

    src = _srchelper.combine(Path(brain_group.__file__))
    import inspect

    # 2026-11-15：55 个方法拆进 handlers/ 了，getsource(类) 只能拿到空壳（类体只有 docstring），
    # 所以改成把 brain_handlers.py + handlers/*.py 一起读进来。

    handler_src = _srchelper.combine(
        ROOT / "deepseek_qq" / "brain_handlers.py"
    )
    idx_pair = handler_src.find("_group_pair_allowed(event)")
    idx_addressed = handler_src.find("addressed = mentioned or reply_to_bot")
    check(0 < idx_addressed < idx_pair, "先算 addressed 再判连聊上限（点名优先）")
    check("not addressed and not self._group_pair_allowed" in handler_src.replace("\n", " ")
          or "not addressed and not self._group_pair_allowed" in " ".join(handler_src.split()),
          "被点名时跳过连聊上限")
    check("relaxed=addressed" in " ".join(handler_src.split()), "配额按是否被点名放宽")
    check("def _group_rate_allowed" in src and "relaxed" in src, "brain_group 支持 relaxed")
    del src

    print("== [4] 两个主人分开：主动消息默认只发主号 ==")

    class FakeOut(outbound.Outbound):
        def __init__(self, brain):  # noqa: D401
            self.brain = brain

    b1 = _Brain([100010001, 100020002], owner=100010001)
    check(FakeOut(b1)._targets() == [100010001], f"默认只有主号（{FakeOut(b1)._targets()}）")
    b2 = _Brain([100010001, 100020002], owner=100010001, all_owners=True)
    check(FakeOut(b2)._targets() == [100010001, 100020002], "显式开了才抄送")
    b3 = _Brain([100020002, 100010001], owner=100020002)
    check(FakeOut(b3)._targets() == [100020002], "谁是他，就发给谁")

    print("== [5] 记忆：真记住 / 能查 / 能改 / 能忘能撤销 ==")
    bank = memory_bank.MemoryBank(tmp / "mem")
    editor = MemoryEditor(bank=bank)
    result = editor.remember("阿明不吃香菜", category="偏好")
    check(result.get("ok") is True, "说记住就真落库")
    rows = editor.search("香菜")
    check(len(rows) == 1, f"查得到（{len(rows)} 条）")
    mid = rows[0]["id"]
    check(editor.edit(mid, "阿明吃香菜但不多")["ok"] is True, "能改")
    check(editor.search("不多") and "不多" in editor.search("不多")[0]["text"], "改完是新的")
    check(editor.edit("f-nope", "x")["ok"] is False, "改不存在的会老实报错")

    bank.add_episode("跟阿明吵了一架，关于香菜")
    gone = editor.forget("香菜")
    check(gone.get("removed") == 2, f"关键词连经历一起忘（{gone.get('removed')}）")
    check(editor.search("香菜") == [], "忘干净了")
    check(len(bank.trash()) >= 2, "进回收站了")
    first = gone["tids"][0]
    check(editor.undo(first).get("ok") is True, "能撤销")
    check(len(editor.search("香菜")) == 1, "撤销后回来一条")

    check(editor.hears_remember("记住，我周六要去医院") == "我周六要去医院", "听懂「记住，…」")
    check(editor.hears_remember("今天好累") == "", "闲聊不当记忆指令")
    check("不吃菠菜" in editor.hears_correction("你记错了，我其实不吃菠菜"), "听懂「你记错了」")

    print("== [6] 记忆：满库不再把老的重要记忆挤掉 ==")
    rows = [{"id": "old", "text": "十月她第一次叫他爸爸", "importance": 0.95,
             "strength": 1.2, "recall_count": 4, "status": "active",
             "ts": "2026-10-20T10:00:00"},
            {"id": "mid", "text": "普通的流水账", "importance": 0.3,
             "strength": 1.0, "recall_count": 0, "status": "active",
             "ts": "2026-11-05T10:00:00"}]
    for i in range(3):
        rows.append({"id": f"n{i}", "text": f"今天的口水话{i}", "importance": 0.2,
                     "strength": 1.0, "recall_count": 0, "status": "active",
                     "ts": "2026-11-06T10:00:00"})
    kept = memory_bank._prune(rows, 3)
    ids = [r["id"] for r in kept]
    check("old" in ids, f"重要的老记忆留下（{ids}）")
    check(len(ids) == 3, "按时截到上限")
    check(ids[:2] == ["old", "mid"], f"保持原时间顺序（{ids}）")
    check(memory_bank.MAX_FACTS >= 2000, f"事实库上限放大了（{memory_bank.MAX_FACTS}）")
    check(memory_bank.MAX_EPISODES >= 2000, f"经历库上限放大了（{memory_bank.MAX_EPISODES}）")
    check("_prune(self.facts" in Path(memory_bank.__file__).read_text(encoding="utf-8"),
          "落盘走的是按重要性淘汰，不是先进先出")

    print("== [7] 群聊记忆不再被静默吞掉 ==")
    group_src = " ".join(_srchelper.combine(Path(brain_group.__file__)).split())
    code_only = [
        line for line in _srchelper.combine(Path(brain_group.__file__)).splitlines()
        if not line.strip().startswith("#")
    ]
    check(not any('hub.remember("shared"' in line for line in code_only),
          "不再把字符串当 Scope 传")
    check("hub.shared_scope()" in group_src, "群摘要写进公共记忆（跨作用域互通）")
    check("hub.group_scope(group_id)" in group_src, "群摘要也写进群自己的记忆")
    hub_src = " ".join(Path(memory_bank.__file__).parent.joinpath("memory_hub.py")
                       .read_text(encoding="utf-8").split())
    check("def shared_scope" in hub_src, "记忆中枢有公共作用域")
    check("召回公共记忆失败" in hub_src, "回忆时会并上公共记忆")

    print()
    print(f"PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


class _Cfg(dict):
    """够用的配置替身：支持 `cfg.get("bot.owners")` 这种点号路径。"""

    def __init__(self, data):
        super().__init__(data)
        self.data_dir = Path(tempfile.mkdtemp(prefix="fix1106-cfg"))

    def get(self, key, default=None):  # noqa: D102
        node = self
        for part in str(key).split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return node


class _Store:
    def __init__(self):
        self.state = {}
        self.bank = None

    def _save(self):
        pass

    save_state = _save
    append_group = lambda *a, **k: None  # noqa: E731
    append_history = lambda *a, **k: None  # noqa: E731


class _Brain:
    def __init__(self, owners, owner=0, all_owners=False):
        self.cfg = _Cfg({"bot": {"owners": list(owners),
                                 "proactive_all_owners": all_owners}})
        self.owner_qq = owner


if __name__ == "__main__":
    raise SystemExit(main())