# -*- coding: utf-8 -*-
"""验证：多模态消息不再被砍、施工播报能被挡、群聊配置已收回。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq.llm import DeepSeekLLM  # noqa: E402

PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {extra}")


print("== 图片消息（list + base64）不能再被砍成文字 ==")
llm = DeepSeekLLM("x", max_prompt_chars=32000, system_mode="merge")
encoded = "A" * 200000          # 200KB 假 base64
msgs = [
    {"role": "system", "content": "你负责客观描述图片。"},
    {"role": "user", "content": [
        {"type": "text", "text": "描述这张图"},
        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}},
    ]},
]
out = llm._fit_messages(msgs)
user = out[-1]
check("图片消息还是 list（没被转成字符串）", isinstance(user.get("content"), list), str(type(user.get("content"))))
check("图片还在里面", any(
    isinstance(p, dict) and p.get("type") == "image_url" for p in (user.get("content") or [])
))
check("base64 没被截断", encoded in json.dumps(user, ensure_ascii=False))

print("== 纯文字超长时该压还是压 ==")
plain = [{"role": "user", "content": "啊" * 80000}]
out2 = llm._fit_messages(plain)
size = llm._content_chars(out2[-1]["content"])
check("纯文字被压到预算内", size <= 32000 + 100, str(size))
check("压过之后有省略标记", "中间省略" in str(out2[-1]["content"]))

print("== 图片不参与文字预算计数 ==")
check("一张图按 1200 计", llm._content_chars([{"type": "image_url", "image_url": {"url": encoded}}]) == 1200)
check("文字照实算", llm._content_chars("你好") == 2)

print("== 施工播报的人话保险 ==")
from deepseek_qq.brain_reply import BrainReplyMixin  # noqa: E402


class Stub:
    _BUILD_JARGON = BrainReplyMixin._BUILD_JARGON
    _human_build_line = BrainReplyMixin._human_build_line


stub = Stub()
check("技术词被换掉",
      stub._human_build_line("弄好了，看了 14 步没动手（连续 14 步只读）", "我动手了但没改成") == "我动手了但没改成")
check("人话原样保留",
      stub._human_build_line("弄好啦，下次说话就是新版的我", "兜底") == "弄好啦，下次说话就是新版的我")
check("空话走兜底", stub._human_build_line("", "兜底") == "兜底")

print("== 群聊闸门收回来了 ==")
import _adaptive_fixture
cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))["bot"]
live = _adaptive_fixture.cfg("config.json")
# 分工：**要不要说**交给模型（group_judge.judge），**多久说一次**必须像人。
# 2026-10-28 晚上他反馈"回得太快一直在刷屏"，所以这些值必须有非零上限。
check("开口概率不像复读机（≤0.6）", float(live.get("bot.group_reply_chance")) <= 0.6,
      str(live.get("bot.group_reply_chance")))
check("有冷却（同一群两次开口有间隔）", float(live.get("bot.group_cooldown_minutes")) > 0,
      str(live.get("bot.group_cooldown_minutes")))
check("同一人连说有上限", int(live.get("bot.group_same_person_turns")) > 0,
      str(live.get("bot.group_same_person_turns")))
check("每群每小时有上限（配置驱动，不超过 500）", 0 < int((cfg.get("group_rate") or {}).get("max_per_hour") or 0) <= 500,
      str(cfg.get("group_rate")))
check("history_limit ≥ 20", int(cfg["history_limit"]) >= 20, str(cfg["history_limit"]))

print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
raise SystemExit(0 if FAIL == 0 else 1)
