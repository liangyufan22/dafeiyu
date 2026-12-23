"""记忆库单元测试：去重、检索、强化、持久化、遗忘。"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.memory_bank import MemoryBank  # noqa: E402

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    failures: list[str] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        print(("  PASS  " if ok else "  FAIL  ") + name + (f"  [{detail}]" if detail and not ok else ""))
        if not ok:
            failures.append(name)

    tmp = Path(tempfile.mkdtemp(prefix="memory-test-"))
    try:
        bank = MemoryBank(tmp)
        check("写入事实", bank.add_fact("他喜欢喝冰美式", category="偏好", importance=0.7))
        check("重复事实被合并", not bank.add_fact("他喜欢喝冰美式。"))
        check("写入第二条事实", bank.add_fact("他对芒果过敏", category="边界", importance=1.0))
        check("写入核心记忆", bank.add_core("他答应过戒烟"))
        check("写入档案", bank.update_profile({"工作": "写代码", "作息": "晚睡"}) == 2)
        check("写入经历", bank.add_episode("他加班到十点，抱怨组长临时改需求", topics=["加班"], importance=0.8))
        check("写入日记", bank.add_journal("今天陪他加班，风扇声像下雨。"))
        check(
            "写入知识",
            bank.add_knowledge("深海鱼", "一千米以下几乎没有光，鱼长得比较随意。", "https://example.com", 0.6),
        )

        results = bank.search("美式")
        check("关键词检索", bool(results) and "美式" in results[0]["text"], str(results[:2]))

        results = bank.search("过敏")
        check("按语义片段命中", any("过敏" in r["text"] for r in results), str(results[:3]))

        context = bank.context_for_prompt("今天喝什么")
        check("核心记忆始终注入", "戒烟" in context)
        check("档案始终注入", "写代码" in context)
        # 2026-11-10 改：日记也只在她问到相关的事时才进提示词
        # （阿明："几乎每一次都提到我之前随口说的事情"）
        check("无关问题时日记不进来", "风扇声" not in context)
        check("问到了才给日记", "风扇声" in bank.context_for_prompt("那天加班风扇响不响"))

        knowledge_results = bank.search("深海")
        check("知识可检索", any("深海" in r["text"] or "深海" in str(r.get("topics")) for r in knowledge_results))
        check("知识进入上下文", "一千米" in bank.context_for_prompt("深海鱼"))

        stats = bank.stats()
        check(
            "统计正确",
            stats["facts"] == 2 and stats["core"] == 1 and stats["journal"] == 1 and stats["knowledge"] == 1,
            str(stats),
        )

        cursor = bank.get_cursor(10001)
        bank.set_cursor(10001, 7)
        check("记忆游标", bank.get_cursor(10001) == 7, str(cursor))

        reopened = MemoryBank(tmp)
        check("重启后记忆还在", reopened.stats()["facts"] == 2)
        check("重启后检索仍可用", any("过敏" in r["text"] for r in reopened.search("芒果")))

        removed = reopened.forget("芒果")
        check("遗忘事实", removed["facts"] == 1, str(removed))
        check("遗忘后检索不到", not any("芒果" in r["text"] for r in reopened.search("芒果")))

        # 回忆强化：多次被检索后强度应上升
        before = next(f["strength"] for f in reopened.facts if "美式" in f["text"])
        for _ in range(3):
            reopened.search("美式")
        after = next(f["strength"] for f in reopened.facts if "美式" in f["text"])
        check("回忆会强化记忆", after > before, f"{before} -> {after}")

        reopened.add_core("临时置顶")
        check("取消置顶", reopened.remove_core("临时置顶") == 1)

        check("经历可归档", len(reopened.consolidation_candidates(10)) >= 1)
        target = reopened.consolidation_candidates(10)[0]["id"]
        check("归档接口", reopened.archive_episodes([target]) == 1 and not any(
            e["id"] == target for e in reopened.active_episodes()
        ))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if failures:
        print("\n失败项：" + "、".join(failures))
        return 1
    print("\n记忆库测试全部通过 [OK]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
