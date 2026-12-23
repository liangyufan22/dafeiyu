# -*- coding: utf-8 -*-
"""2026-11-06 记忆写入链路修复的守护测试（审计②的 F1/F2/F3）。

四条防线：
1. 同一个目录开两个 MemoryBank，谁后写都不能把对方新写的条目吃掉（合并而不是覆盖）；
2. hub.remember 认 semantic/episodic 这两个别名（写库时该叫 fact/episode）；
3. 真写错的 kind 必须**抛错**，不许再静默 skipped（好友记忆就是这么丢的）；
4. brain_group 的个人库/群库必须向记忆中枢要那唯一一份实例。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ panels/ 一起拼进来
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.memory_bank import MemoryBank  # noqa: E402
from deepseek_qq.memory_hub import MemoryHub  # noqa: E402

PASS = 0
FAIL = 0


def check(label: str, cond: bool, extra: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [ok] {label}")
    else:
        FAIL += 1
        print(f"  [FAIL] {label} {extra}")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="fish-mem-dupe-"))

    print("== [1] 两个实例同目录：后写的不许吃掉先写的")
    a = MemoryBank(tmp)
    b = MemoryBank(tmp)
    a.add_episode("A 先写的一条群事件", topics=["群1"])
    b.add_episode("B（记忆中枢）后写的一条", topics=["群1"])
    rows = MemoryBank(tmp).episodes
    texts = [str(r.get("summary") or "") for r in rows]
    check("A 的条目还在", any("A 先写" in t for t in texts), str(texts))
    check("B 的条目也在", any("B（记忆中枢）" in t for t in texts), str(texts))
    check("一共两条，没有重复", len(texts) == 2, str(len(texts)))

    print("== [2] 三条事实也不许互相覆盖")
    t2 = Path(tempfile.mkdtemp(prefix="fish-mem-dupe2-"))
    x = MemoryBank(t2)
    y = MemoryBank(t2)
    x.add_fact("阿明喜欢吃白饭", category="偏好")
    y.add_fact("阿明不吃香菜", category="边界")
    z = MemoryBank(t2)
    facts = [str(f.get("text") or "") for f in z.facts]
    check("两条事实都在", len(facts) == 2, str(facts))
    check("白饭那条没丢", any("白饭" in f for f in facts), str(facts))
    check("香菜那条没丢", any("香菜" in f for f in facts), str(facts))

    print("== [3] hub.remember 认写法别名")
    t3 = Path(tempfile.mkdtemp(prefix="fish-mem-alias-"))
    hub = MemoryHub(t3, owner_qq=100010001)
    scope = hub.owner_scope()
    action, _ = hub.remember(scope, "semantic", "阿明在准备考研", importance=0.7)
    check("semantic → 写成事实", action == "added", action)
    check("事实库真多了那条", any("考研" in str(f.get("text") or "") for f in scope.bank.facts))
    action2, _ = hub.remember(scope, "episodic", "今天一起去吃了拉面", importance=0.5)
    check("episodic → 写成经历", action2 == "added", action2)
    check("经历库真多了那条", any("拉面" in str(e.get("summary") or "") for e in scope.bank.episodes))

    print("== [4] 真写错的 kind 必须吵起来，不许静默丢")
    raised = ""
    try:
        hub.remember(scope, "semantics", "写错词的这条", importance=0.5)
    except ValueError as exc:
        raised = str(exc)
    check("抛 ValueError", bool(raised), raised or "没抛")
    check("错误信息带原始 kind", "semantics" in raised, raised)
    check("坏 kind 一条都没写进去",
          not any("写错词的这条" in str(f.get("text") or "") for f in scope.bank.facts))

    print("== [5] 空文本仍然安静跳过（这是正常情况）")
    check("空文本返回 skipped", hub.remember(scope, "fact", "   ")[0] == "skipped")

    print("== [6] brain_group 的个人库/群库必须和 hub 是同一个对象")
    import _srchelper
    src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_group.py")
    seg = src[src.index("def _person_bank"):src.index("def _group_memory_rows")]
    check("个人库向 hub 要实例", "hub.person_scope" in seg, seg[:120])
    check("群库向 hub 要实例", "hub.group_scope" in seg, seg[:120])
    # 兜底分支（hub 缺失）还可以自己 new，但必须先问过 hub
    hub_at = seg.find("hub.person_scope")
    new_at = seg.find("self._person_banks[qq] = MemoryBank(")
    check("先问 hub，最差才自己 new", hub_at >= 0 and (new_at < 0 or hub_at < new_at),
          f"hub@{hub_at} new@{new_at}")

    print("== [7] 调用侧不再把层名当写入名")
    ticks = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
    bad = re.findall(r'hub\.remember\(\s*\n?\s*[a-z_]+,\s*\n?\s*"(\w+)"', ticks)
    check("brain_ticks 里没有 semantic/episodic 写入",
          all(k not in ("semantic", "episodic") for k in bad), str(bad))
    check("brain_ticks 写的是 fact/episode", set(bad) <= {"fact", "episode"}, str(set(bad)))

    print(f"\nPASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())