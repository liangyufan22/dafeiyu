"""她别复读、别追问、别翻旧账（阿明 2026-11-06 提的三条）。

测试分三块：
1. `deepseek_qq/variety.py` 本身（去重判定、记日志、换说法、提示词块）；
2. 接线（persona 塞提示词、brain_reply 出口兜底、prompt_lite 归位、配置旋钮关小）；
3. persona.json 的说话节奏/口吻参考真的换了。
"""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import json
import re
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import variety  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global PASS, FAIL
    if ok:
        PASS += 1
        print(f"  OK   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name}  {detail}")


def src(name: str) -> str:
    return _srchelper.combine(ROOT / "deepseek_qq" / name)


# ---------------------------------------------------------------- 1. 模块本身
print("[1] variety 的去重判定")
now = datetime(2026, 11, 6, 20, 0)
st: dict = {}
variety.note("爸，鱼刚才把脑袋搁屏幕边上了", st, now - timedelta(minutes=3))
check("刚说过的那句算重复", variety.dup_of("爸，鱼刚才把脑袋搁屏幕边上了", st, now) != "")
check("换了颜文字也算重复", variety.dup_of("爸，鱼刚才把脑袋搁屏幕边上了 (｡•́︿•̀｡)", st, now) != "")
check("差一个字也算重复", variety.dup_of("爸，鱼刚才把脑袋搁在屏幕边上了", st, now) != "")
check("完全另一句不算", variety.dup_of("今天天气挺好，出去走走不", st, now) == "")
check("太短的不算重复（好嘞）", variety.dup_of("好嘞好嘞", st, now) == "", variety.dup_of("好嘞好嘞", st, now))

print("[1b] 时间窗口")
old = {"say_log": [{"text": "这句是十小时前的口水话", "at": (now - timedelta(hours=10)).isoformat(), "scope": "dm:1"}]}
check("超过 6 小时的不算重复", variety.dup_of("这句是十小时前的口水话", old, now) == "")
check("窗口内仍然算", variety.dup_of("这句是十小时前的口水话", old, now - timedelta(hours=9)) != "")

print("[1c] 记日志")
st2: dict = {}
for i in range(40):
    variety.note(f"第{i}句测试用的话", st2, now)
check("最多只留 30 条", len(st2["say_log"]) == 30, str(len(st2["say_log"])))
check("留下的是最近的那些", st2["say_log"][-1]["text"] == "第39句测试用的话")
check("空话不记账", variety.note("", st2, now) is None and len(st2["say_log"]) == 30)

print("[1d] 换说法")
check("颜文字能换成另一个", "(*/ω＼*)" in variety.vary("好耶 (｡･ω･｡)", ["(｡･ω･｡)", "(*/ω＼*)"]))
out = variety.vary("鱼在呢", [])
check("没颜文字可换就加个语气词", out != "鱼在呢" and out.endswith("鱼在呢"), out)

print("[1e] 提示词块")
empty = {"say_log": []}
check("没说过话就不生成块", variety.prompt_hint(empty, now) == "")
st3: dict = {}
variety.note("爸——鱼想你了，你理我一下嘛", st3, now - timedelta(minutes=2))
hint = variety.prompt_hint(st3, now)
check("块里有标题", "【你刚说过的】" in hint, hint[:40])
check("块里点名别重复", "别照抄" in hint and "同一件事" in hint, hint[:40])
check("块里带着原话", "鱼想你了" in hint)
check("长句会被截断", len(hint.splitlines()[-1]) <= variety.HINT_CHARS + 4)

# ---------------------------------------------------------------- 2. 接线
print("[2] 接线")
persona_src = src("persona.py")
reply_src = src("brain_reply.py")
lite_src = src("prompt_lite.py")
# 2026-11-12（P2）：去重不再散在 brain_reply 里，收进 speech_out 出口管线
hook_src = src("speech_out.py")
check("persona 会塞去重块", "variety.prompt_hint" in persona_src)
check("persona 的塞入在【此刻】之前", persona_src.index("variety.prompt_hint") < persona_src.index("【此刻】现在是"))
check("出口闸用 dup_of", "variety.dup_of" in hook_src)
check("出口闸记账用 note", "variety.note" in hook_src)
check("撞车不再直接不说（先请模型换一句）", "rewrite_once" in hook_src and "撞复读" in hook_src)
check("换不出来还有 vary 兜一层", "variety.vary" in hook_src)
check("出口管线排在发送之前",
      reply_src.index("speech_out.run(") < reply_src.index("self.onebot.send_group("))
check("prompt_lite 认得这个标题", '"你刚说过的": "最近"' in lite_src)
check("前缀归位到最近", '("你刚说过", "最近")' in lite_src)

print("[2b] 提示词里真的出现，且【此刻】仍是最后")
from deepseek_qq import persona as persona_mod  # noqa: E402


class _Bank:
    def __init__(self) -> None:
        self.calls = 0

    def context_for_prompt(self, *a, **k):
        self.calls += 1
        return ""


pf = json.loads(((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json")).read_text(encoding="utf-8"))
state = {"say_log": [], "relationship": "熟悉"}
for i, line in enumerate(["爸——鱼想你了，你理我一下嘛", "行吧你去忙，鱼不吵你"]):
    state["say_log"].append({"text": line, "at": (now - timedelta(minutes=5 - i)).isoformat(), "scope": "dm:1"})
prompt = persona_mod.build_system_prompt(pf, state, _Bank(), now)
check("去重提醒进了提示词", "别换个词说同一件事" in prompt, str(len(prompt)))
check("原话进了提示词", "鱼想你了" in prompt)
check("归位到【最近】而不是【其他】", "【最近】" in prompt and "【其他】" not in prompt)
sections = re.findall(r"【[^】]{1,20}】", prompt)
check("【此刻】依然在最后", sections[-1] == "【此刻】", str(sections[-3:]))
check("去重那块排在【此刻】之前", prompt.index("别换个词说同一件事") < prompt.index("【此刻】"))
check("总长仍在上限内", len(prompt) <= 8200, str(len(prompt)))

print("[2c] 配置旋钮关小")
import _adaptive_fixture
cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
comfort = (cfg.get("bot") or {}).get("comfort") or {}
ledger = (cfg.get("bot") or {}).get("life_ledger") or {}
live = _adaptive_fixture.cfg("config.json")
check("追问间隔 ≥30 分钟", int(live.get("bot.comfort.followup_minutes")) >= 30,
      str(live.get("bot.comfort.followup_minutes")))
check("追问次数 ≤1", int(live.get("bot.comfort.max_followups")) <= 1,
      str(live.get("bot.comfort.max_followups")))
check("催办次数 ≤1", int(live.get("bot.life_ledger.max_reminders")) <= 1,
      str(live.get("bot.life_ledger.max_reminders")))
example = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
ec = (example.get("bot") or {}).get("comfort") or {}
example_live = _adaptive_fixture.cfg("config.example.json")
check("示例配置同款", int(example_live.get("bot.comfort.followup_minutes")) >= 30,
      str(example_live.get("bot.comfort.followup_minutes")))

# ---------------------------------------------------------------- 3. 人设
print("[3] persona.json 的说话节奏")
speech = pf.get("speech") or {}
rhythm = speech.get("rhythm") or []
samples = speech.get("samples") or []
joined = " ".join(rhythm)
check("节奏至少 6 条", len(rhythm) >= 6, str(len(rhythm)))
check("节奏里说了要撒娇", "撒娇" in joined, joined[:60])
check("节奏里说了别追问", "追问" in joined)
check("节奏里说了别复读", "第二遍" in joined)
check("节奏里说了别翻旧账", "翻篇" in joined)
check("口吻参考至少 3 条", len(samples) >= 3, str(len(samples)))
check("口吻参考里有撒娇样本", any("嘛" in s or "呀" in s for s in samples))
check("口吻参考不再教她盘问", not any("你在干嘛" in s and "别" not in s for s in samples))
check("颜文字池还在", len(speech.get("kaomoji") or []) >= 8)
check("底线没被改动（还是 6 条以上）", len(speech.get("bans") or []) >= 6)

print(f"\nPASS {PASS} / FAIL {FAIL}")
raise SystemExit(1 if FAIL else 0)