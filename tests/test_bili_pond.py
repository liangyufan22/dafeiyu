# -*- coding: utf-8 -*-
"""鱼塘桥接测试：读它的记忆/日记、灌进她的记忆、把人格导回去（幂等）。

跑法：
    python tests/test_bili_pond.py
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.bili_pond import (  # noqa: E402
    BLOCK_BEGIN,
    BLOCK_END,
    BiliPond,
    digest_for_reply,
    format_status,
)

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


class FakeBank:
    """记下被写入的东西，模拟 MemoryBank。"""

    def __init__(self) -> None:
        self.knowledge: list[dict] = []
        self.journal: list[dict] = []
        self._core = [{"text": "她最在意的是被记住"}, {"text": "答应过要好好活着"}]

    def add_knowledge(self, topic: str, summary: str, source: str = "", importance: float = 0.6) -> bool:
        self.knowledge.append({"topic": topic, "summary": summary, "source": source})
        return True

    def add_journal(self, text: str, date: str | None = None) -> bool:
        self.journal.append({"text": text, "date": date})
        return True

    def core(self, limit: int = 12):
        return self._core[:limit]

    def journal_recent(self, limit: int = 3):
        return [j.get("text") for j in self.journal[-limit:]]


def build_pond(root: Path) -> BiliPond:
    (root / "out").mkdir(parents=True, exist_ok=True)
    (root / "diary").mkdir(parents=True, exist_ok=True)
    (root / "memory.jsonl").write_text(
        "\n".join([
            json.dumps({"t": "dsh-ntr 能把别的 agent 接进 DSH", "why": "省钱的野路子", "bv": "BV13WHF6VEf7",
                        "d": "2026-10-27 17:42"}, ensure_ascii=False),
            json.dumps({"t": "一个月 4200 块饭钱的账单", "why": "顺序和坑值得抄", "bv": "BV1EoxK6UEnL",
                        "d": "2026-10-27 17:42"}, ensure_ascii=False),
        ]) + "\n",
        encoding="utf-8",
    )
    (root / "out" / "2026-10-27.md").write_text(
        "# B站鱼塘 · 2026-10-27\n\n### BV13WHF6VEf7\n\n**dsh-ntr 发布**\n说走 ACP 协议入口\n",
        encoding="utf-8",
    )
    (root / "diary" / "2026-10-27.md").write_text(
        "今天这一轮没什么可抱怨的，三条关键词刺下来，真能动手的就三样。\n", encoding="utf-8")
    (root / "say.txt").write_text("今天最好的一条，把「不报错的坑」写在标题外。\n", encoding="utf-8")
    (root / "duty.md").write_text("# 值班章程\n\n原来的规则\n", encoding="utf-8")
    (root / "state.json").write_text(json.dumps({"lastRun": "2026-10-27 17:41"}), encoding="utf-8")
    (root / "likes.jsonl").write_text('{"bv":"BV1"}\n{"bv":"BV2"}\n', encoding="utf-8")
    (root / "seen.md").write_text("- BV1\n- BV2\n- BV3\n", encoding="utf-8")
    (root / "bili_credential.json").write_text("{}", encoding="utf-8")
    return BiliPond(root, sync_path=root / "dafeiyu_sync.json")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="pond_"))
    try:
        pond = build_pond(tmp)

        print("== 读它的现状 ==")
        st = pond.status()
        check("能读到状态", st.get("ok") is True, str(st)[:80])
        check("记忆 2 条", st.get("memory") == 2, str(st.get("memory")))
        check("日报和日记都认出来", st.get("report_days") == ["2026-10-27"] and st.get("diary_days") == ["2026-10-27"], str(st))
        check("点赞/看过计数", st.get("likes") == 2 and st.get("seen") == 3, f"{st.get('likes')}/{st.get('seen')}")
        check("认得出已登录", st.get("logged_in") is True)
        check("status 能变成人话", "鱼塘在跑" in format_status(st), format_status(st)[:60])

        print("== 读日报/日记/那句 ==")
        check("日报读得到", "dsh-ntr" in pond.latest_report(), pond.latest_report()[:40])
        check("日记读得到", "没什么可抱怨" in pond.latest_diary(), pond.latest_diary()[:40])
        check("say 读得到", "不报错的坑" in pond.say(), pond.say()[:40])
        digest = digest_for_reply(pond)
        check("近况摘要有日报要点", "dsh-ntr" in digest or "鱼塘日报" in digest, digest[:80])

        print("== 灌进她的记忆（并判重）==")
        bank = FakeBank()
        first = pond.sync_into_memory(bank)
        check("新增 2 条知识", first.get("knowledge") == 2, str(first))
        check("新增 1 篇日记", first.get("journal") == 1, str(first))
        check("知识里有 why", any("省钱的野路子" in k["summary"] for k in bank.knowledge), str(bank.knowledge)[:80])
        check("日记带日期", bank.journal[0]["date"] == "2026-10-27", str(bank.journal))
        again = pond.sync_into_memory(bank)
        check("第二次不重复灌", again.get("knowledge") == 0 and again.get("journal") == 0, str(again))
        check("判重有记账", (tmp / "dafeiyu_sync.json").exists())

        print("== 把人格导回去（幂等）==")
        persona = {
            "name": "大肥鱼",
            "identity": "林小满，广工大二",
            "age": 21,
            "location": {"city": "示例城市", "district": "某区"},
            "school": {"university": "示例大学"},
            "speech": {"style": "短句、口语、句尾不加句号"},
            "traits": {"黏人": 1.0, "嘴硬": 0.9},
            "interests": ["三角洲行动", "龙族"],
            "love_anchor": "无论聊多久都爱阿明",
        }
        out = pond.export_persona(persona, bank=bank, self_model={"concerns": ["MBTI 还没点开"]})
        check("导出成功", out.get("ok") is True, str(out))
        persona_file = tmp / "persona_share.md"
        check("persona_share.md 生成了", persona_file.exists())
        text = persona_file.read_text(encoding="utf-8")
        check("带上她的身份", "林小满" in text, text[:80])
        check("字典被压成人话", "{'city'" not in text and "示例城市" in text, text[:160])
        check("带上核心记忆", "被记住" in text, text[:200])
        check("带上挂心的事", "MBTI" in text, text[:200])
        duty = (tmp / "duty.md").read_text(encoding="utf-8")
        check("duty.md 挂了引用", BLOCK_BEGIN in duty and BLOCK_END in duty, duty[-120:])
        check("原章程没被删", "原来的规则" in duty)

        second = pond.export_persona(persona, bank=bank)
        duty2 = (tmp / "duty.md").read_text(encoding="utf-8")
        check("重复导出不会叠块", duty2.count(BLOCK_BEGIN) == 1, str(duty2.count(BLOCK_BEGIN)))
        check("重复导出仍然 ok", second.get("ok") is True, str(second))

        print("== 目录不在也不炸 ==")
        gone = BiliPond(tmp / "not-here")
        check("available 为假", gone.available() is False)
        check("status 给出人话提示", gone.status().get("ok") is False)
        check("同步直接返回失败", gone.sync_into_memory(bank).get("ok") is False)
        check("导出返回失败", gone.export_persona(persona).get("ok") is False)
        check("近况为空字符串", digest_for_reply(gone) == "")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if FAIL:
        print(f"失败 {FAIL} 项，通过 {PASS} 项")
        return 1
    print(f"鱼塘桥接测试全部通过 [OK] （{PASS} 项）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
