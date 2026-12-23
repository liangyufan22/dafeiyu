# -*- coding: utf-8 -*-
"""语音场景化守护：她什么时候该用嘴说，什么时候该打字。

2026-11-14 阿明要求"把每天发语音的限制关了，按不同情况发，和其他系统整合"，
所以这里守三件事：
  ① 没有每日上限（max_per_day=0 时连发 30 条也不拦）；
  ② 判定是"读空气打分"：他难过/要陪 → 说；给方案/长句/链接/他在睡 → 打字；
  ③ 真的和别的系统连着：social_read 的情绪、eq_strategy 的策略都进分数。

跑：$env:PYTHONUTF8='1'; python -X utf8 tests/test_voice_scene.py
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402

import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from deepseek_qq import eq_strategy, social_read, voice_scene  # noqa: E402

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


class Cfg:
    """照她真实 config 的读法：bot.voice.scene / bot.voice.enabled。"""

    def __init__(self, scene: dict | None = None, enabled: bool = True) -> None:
        self.scene = dict(voice_scene.DEFAULT)
        if scene:
            self.scene.update(scene)
        self.enabled = enabled

    def get(self, key: str, default=None):
        if key == "bot.voice.scene":
            return self.scene
        if key == "bot.voice.enabled":
            return self.enabled
        return default


def fresh_state() -> dict:
    return {"human": {"energy": 0.8, "stress": 0.2, "social_battery": 0.8}, "sajiao": 0.6}


def ask(text: str, *, state: dict | None = None, now: datetime | None = None,
        read=None, plan=None, cfg: Cfg | None = None, is_group: bool = False,
        mentioned: bool = False, occasion: str = ""):
    state = fresh_state() if state is None else state
    now = now or datetime(2026, 11, 14, 20, 0)
    return voice_scene.should_voice(
        state=state, now=now, text=text, is_owner=True, is_group=is_group,
        mentioned=mentioned, occasion=occasion, read=read, plan=plan, cfg=cfg or Cfg(),
    )


print("== 一、没有每日上限 ==")
# 连发 30 条"太软"的短句：一次都不该被"今天到上限了"拦住
state = fresh_state()
sends = 0
now = datetime(2026, 11, 14, 20, 0)
for i in range(30):
    ok, why = ask("想你嘛，鱼在呢", state=state, now=now + timedelta(minutes=5 * i))
    if ok:
        sends += 1
        voice_scene.note_sent(state, now + timedelta(minutes=5 * i), why)
check(sends >= 25, f"连发 30 轮基本都放行（实际 {sends} 次）")
check(state["voice_scene"]["count"] >= 25, "计数照常累加（只是不再当上限用）")
check("上限" not in voice_scene.should_voice(
    state=state, now=now + timedelta(minutes=200), text="想你嘛，鱼在呢",
    is_owner=True, cfg=Cfg())[1], "第 26 次之后也不会说'到上限了'")
cfg_cap = Cfg({"max_per_day": 3})
cap_state = fresh_state()
allowed = 0
for i in range(6):
    ok, _ = ask("想你嘛，鱼在呢", state=cap_state, now=now + timedelta(minutes=30 * i), cfg=cfg_cap)
    if ok:
        allowed += 1
        voice_scene.note_sent(cap_state, now + timedelta(minutes=30 * i), "")
check(allowed == 3, f"显式设 max_per_day=3 时仍然遵守（实际放行 {allowed} 次）")

print("== 二、按情况判定 ==")
sad_read = social_read.read_turn("今天真的好累啊，什么都不想干，心里堵得慌")
ok, why = ask("先过来让鱼抱一下好不好", read=sad_read, plan={"strategy": "陪着"})
check(ok, f"他难过 + 她选'陪着' → 出声（{why}）")
advice_plan = {"strategy": "给建议"}
ok, why = ask("你可以先吃点东西再睡，这样会好一点", plan=advice_plan, cfg=Cfg({"threshold": 0.45}))
check(not ok, f"给建议的干货 → 打字（{why}）")
ok, why = ask("步骤是这样：先打开设置，再点同步", read=sad_read, plan={"strategy": "给建议"})
check(not ok and "方案" in why, f"像发清单 → 打字（{why}）")
ok, why = ask("https://example.com/abc 这个你自己看吧")
check(not ok, f"带链接 → 不出声（{why}）")
ok, why = ask("嗯、" * 60)
check(not ok, "太长 → 不出声")
happy_read = social_read.read_turn("哈哈今天面试过了！")
ok, why = ask("哇，那鱼给你抱一个", read=happy_read, plan={"strategy": "接情绪"})
check(ok, f"他高兴 + 接情绪 → 可以说（{why}）")
ok, why = ask("先过来让鱼抱一下被骂了肯定难受", read=social_read.read_turn("我今天被老师骂了"))
check(ok, f"被骂了 → 出声（{why}）")

print("== 三、时段与场合 ==")
ok, why = ask("想你嘛，鱼在呢", now=datetime(2026, 11, 14, 3, 30))
check(not ok and "睡" in why, f"凌晨 3:30 他在睡 → 不出声（{why}）")
ok, why = ask("想你嘛，鱼在呢", now=datetime(2026, 11, 14, 2, 30))
check(not ok and "睡" in why, f"安静时段含凌晨两点半（{why}）")
ok, why = ask("想你嘛，鱼在呢", now=datetime(2026, 11, 14, 0, 30))
check(ok and "深夜" in why, f"过了零点还醒着算深夜加分（{why}）")
ok, why = ask("今天是你生日啊，鱼记着呢", now=datetime(2026, 11, 14, 9, 0), occasion="他的生日")
check(ok, f"纪念日加分（{why}）")
woke_state = fresh_state()
woke_state["sleep"] = {"wake_at": (datetime(2026, 11, 14, 8, 55)).isoformat(timespec="seconds")}
ok, why = ask("鱼刚醒，脑子还是糊的", state=woke_state, now=datetime(2026, 11, 14, 9, 10))
check(ok and "醒" in why, f"刚睡醒更容易开口（{why}）")
ok, why = ask("想你嘛，鱼在呢", state={"sleep": {"active": True}, "human": {}, "sajiao": 0.9})
check(not ok and "睡" in why, f"她睡着了就不说（{why}）")

print("== 四、和别的系统连着 ==")
lonely = social_read.read_turn("一个人在家，有点没意思")
plan = eq_strategy.choose(lonely)
ok, why = ask("那鱼陪你待会儿，别一个人闷着", read=lonely, plan=plan)
check(ok, f"social_read + eq_strategy 真接进分数（{lonely['emotion']}/{plan['strategy']} → {why}）")
calc = social_read.read_turn("72 除以 8 等于几")
plan_calc = eq_strategy.choose(calc)
ok, why = ask("等于 9 呀", read=calc, plan=plan_calc)
check(not ok, f"问算术题 → 打字（{calc['need']}/{plan_calc['strategy']} → {why}）")
s, why = voice_scene.score(state=fresh_state(), now=datetime(2026, 11, 14, 20, 0),
                           text="先过来让鱼抱一下", read=sad_read, plan={"strategy": "陪着"})
check(s > 0.45 and len(why) >= 2, f"分数与理由都能拿到（{s:.2f} / {why}）")
s2, _ = voice_scene.score(state=fresh_state(), now=datetime(2026, 11, 14, 20, 0),
                          text="等于 9 呀", read=calc, plan=plan_calc)
check(s2 < s, f"干货的分数明显低于安慰（{s2:.2f} < {s:.2f}）")

print("== 五、群聊与间隔 ==")
ok, why = ask("想你嘛，鱼在呢", is_group=True)
check(not ok and "群" in why, f"群里默认不发（{why}）")
ok, why = ask("想你嘛，鱼在呢", is_group=True, mentioned=True, cfg=Cfg({"allow_group": True}))
check(ok, f"允许群聊且被点名才可能发（{why}）")
gstate = fresh_state()
voice_scene.note_sent(gstate, datetime(2026, 11, 14, 19, 59), "刚才")
ok, why = ask("想你嘛，鱼在呢", state=gstate, now=datetime(2026, 11, 14, 20, 0))
check(not ok and "分钟" in why, f"刚开口过就等一下（{why}）")

print("== 六、开关与面板 ==")
ok, why = ask("想你嘛，鱼在呢", cfg=Cfg({"enabled": False}))
check(not ok and "关" in why, f"场景关掉就不出声（{why}）")
ok, why = ask("想你嘛，鱼在呢", cfg=Cfg(enabled=False))
check(not ok, f"语音总开关关掉也不出声（{why}）")
st = voice_scene.status(state, Cfg())
check(st["unlimited"] is True and st["max_per_day"] == 0, "面板显示'不限次数'")
check(isinstance(st["reasons"], list) and "threshold" in st, "面板带阈值与原因统计")
check(set(voice_scene.DEFAULT) >= {"max_per_day", "threshold", "quiet_hours", "allow_group", "soft_max_chars"},
      "默认配置键齐全（旧 chance 已不再需要）")

cfg_real = __import__("json").loads(
    ((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))["bot"]["voice"]["scene"]
import _adaptive_fixture  # noqa: E402
live = _adaptive_fixture.cfg("config.json")
check(int(live.get("bot.voice.scene.max_per_day", -1)) == 0, "真实 config 的上限已经关掉")
check(float(live.get("bot.voice.scene.threshold", 0)) > 0, "真实 config 有打分阈值")
check(not bool(cfg_real.get("allow_group", True)), "真实 config 群里不发语音")
import inspect  # noqa: E402

src = inspect.getsource(voice_scene.should_voice)
check("read" in src and "plan" in src, "should_voice 接受 read/plan（和读空气层连着）")
import json  # noqa: E402

reply = _srchelper.combine(ROOT / "deepseek_qq" / "brain_reply.py")
check("read=getattr(self, \"_turn_read\", None)" in reply and "plan=getattr(self, \"_turn_plan\", None)" in reply,
      "brain_reply 真把读空气结果传进去")
check("voice_scene.note_typed(" in reply, "打字也会记账（避免连着发语音）")

print()
print(f"通过 {PASS} 项，失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
