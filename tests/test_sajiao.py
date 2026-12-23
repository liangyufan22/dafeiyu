# -*- coding: utf-8 -*-
"""撒娇 / 主动 / 不生硬 —— 守护测试（阿明 2026-10-31 凌晨 m01340）。

他要的三件事：
1. 让她学会撒娇；
2. 经常主动找他；
3. 主动发来的句子不要那么生硬。

实测她此前 125 条主动消息里，90% 是"读后感 + B 站链接"和"有人加我我同意了 / 聊满 1000 条"
这类播报，软话几乎没有。这个文件钉住三件事：
- 意识循环（真正在跑的主动通道）的 SYSTEM 里必须有鲸鱼娘身份 + 撒娇的说法与样本；
- 频率提示不能再自己吓自己（`max_acts_per_day=0` 以前渲染成"上限 0 次"）；
- 分享/里程碑/加好友这些模板不能再是测评腔和通知腔。
"""

from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_sys.path.insert(0, str(_Path(__file__).resolve().parent))
import _srchelper  # noqa: E402  —— 读源码时把 ticks/ panels/ 一起拼进来
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import bili_voice  # noqa: E402
from deepseek_qq.mind import SYSTEM as MIND_SYSTEM  # noqa: E402
from deepseek_qq.mind import Mind  # noqa: E402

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
    def __init__(self, state: dict | None = None):
        self.state = state if state is not None else {}

    def history(self, uid, n=8):
        return []


class FakeCfg:
    def __init__(self, data: dict | None = None):
        self.data = data or {}

    def get(self, key, default=None):
        if key in self.data:            # 她真实用的 cfg 支持 "bot.mind" 这种整串键
            return self.data[key] if self.data[key] is not None else default
        cur = self.data
        for part in str(key).split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur if cur is not None else default


def make_mind(mind_conf: dict | None = None) -> Mind:
    conf = {
        "bot.mind": {"enabled": True, "interval_minutes": 6,
                     "max_acts_per_day": 0, "min_gap_minutes": 10,
                     **(mind_conf or {})},
        "bot.proactive": {"quiet_hours": []},
    }
    return Mind(FakeStore({"owner_qq": 100010001}), None, FakeCfg(conf))


# ------------------------------------------------------------------ 1. 身份与撒娇
print("[1] 意识循环的身份与撒娇")
check("身份是住在电脑里的蓝色鲸鱼", "蓝色鲸鱼" in MIND_SYSTEM)
check("叫他爸爸（不是男朋友）", "爸爸" in MIND_SYSTEM and "男朋友" not in MIND_SYSTEM)
check("不再自称「真实存在的人」", "真实存在的人" not in MIND_SYSTEM)
check("有撒娇说法的章节", "撒娇的说法" in MIND_SYSTEM)
check("有撒娇样本：晾干了那条", "爸爸——你在干嘛呀" in MIND_SYSTEM)
check("有撒娇样本：就一眼那条", "抬头看我一眼" in MIND_SYSTEM)
check("有撒娇样本：赔我那条", "赔我" in MIND_SYSTEM)
check("有撒娇样本：白米饭那条", "白米饭只吃了半碗" in MIND_SYSTEM)
check("明说想他就直接找他", "想他就直接找他" in MIND_SYSTEM)
check("明说一天找几次都行", "三次五次" in MIND_SYSTEM)
check("问句要带问号", "问句要带“？”" in MIND_SYSTEM)
check("同一件小事一天只提一次", "同一天的同一件小事只提一次" in MIND_SYSTEM)
check("照顾自己的目标最多一条", "照顾自己的目标（闭眼/休息/手离鼠标）最多留一条" in MIND_SYSTEM)
check("挂念要有他或手上的活", "挂念里至少留一条是“找他”或“手上的活/想弄明白的事”" in MIND_SYSTEM)
check("不把照顾自己的目标当消息", "那些是你自己该做的，不是话题" in MIND_SYSTEM)
check("不再教她每条都勾他回", "最好勾着他想回你一句" not in MIND_SYSTEM)
check("称呼不是句首挂件", "称呼不是句首挂件" in MIND_SYSTEM)
check("禁止测评口气", "别用测评口气" in MIND_SYSTEM)
check("禁止系统通知式句子", "别发系统通知式的句子" in MIND_SYSTEM)
check("清掉「课/朋友/天气/钱」这类人类残渣", "课、朋友、天气、钱" not in MIND_SYSTEM)
check("独处时间设定还在", "独处时间" in MIND_SYSTEM)
check("仍然不许提 AI/提示词", "不要提\"AI/模型/系统/提示词\"" in MIND_SYSTEM or "AI/模型/系统/提示词" in MIND_SYSTEM)

# ------------------------------------------------------------------ 2. 频率提示不自我劝退
print("\n[2] 频率提示")
ctx_free = make_mind({"max_acts_per_day": 0})._build_context(datetime(2026, 10, 31, 1, 0))
check("不限次数时明说「不设上限」", "不设上限" in ctx_free, ctx_free[-120:])
check("不限次数时不再出现「上限 0 次」", "上限 0 次" not in ctx_free)
ctx_cap = make_mind({"max_acts_per_day": 3})._build_context(datetime(2026, 10, 31, 1, 0))
check("设了上限时照实说「上限 3 次」", "上限 3 次" in ctx_cap, ctx_cap[-120:])

# ------------------------------------------------------------------ 3. 频率闸（min_gap）真的生效
print("\n[3] 主动频率闸")
now = datetime.now().replace(microsecond=0)   # `_minutes_since_act` 用的是真时钟，这里跟着它走
m = make_mind()
dec = m._decide({"do": "message", "message": "爸爸——你睡了吗"}, now)
check("第一次主动放行", dec.get("do") == "message", str(dec))
check("放行后今天计数 +1", m._today_acts == 1, str(m._today_acts))
again = m._decide({"do": "message", "message": "喂，理我一下嘛"}, now + timedelta(minutes=2))
check("2 分钟后被 min_gap 拦下", again.get("do") == "none" and "离上次主动" in str(again.get("skipped")), str(again))
m._last_act = datetime.now() - timedelta(minutes=11)
later = m._decide({"do": "message", "message": "喂，理我一下嘛"}, now)
check("过 11 分钟再放行", later.get("do") == "message", str(later))
too_short = make_mind()._decide({"do": "message", "message": "嗯"}, now)
check("太短的废话被拒", too_short.get("do") == "none" and "太短" in str(too_short.get("skipped")), str(too_short))
quiet = make_mind({"max_acts_per_day": 1})
quiet._today_acts = 1
quiet._today_key = now.date().isoformat()
capped = quiet._decide({"do": "message", "message": "爸爸你理我一下"}, now)
check("到上限就停（配 1 次时）", capped.get("do") == "none" and "上限" in str(capped.get("skipped")), str(capped))

# ------------------------------------------------------------------ 4. B 站分享不再像转发链接
print("\n[4] B 站分享语气")
check("样本里多了冲着他说的软话", len(bili_voice.VOICE_SAMPLES) >= 5)
check("样本含「摸我一下」", any("摸我一下" in s for s in bili_voice.VOICE_SAMPLES))
check("样本含「想起你了」", any("想起你" in s for s in bili_voice.VOICE_SAMPLES))
sp = bili_voice.share_prompt({"owner_name": "阿明"}, {"title": "某条视频"}, {"summary": "内容"}, 60)
check("分享提示词要求顺口叫上他", "顺口叫上他" in sp, sp[:200])
check("分享提示词仍禁测评词", "值得" in sp and "不要写链接" in sp)
pp = bili_voice.pond_prompt({"owner_name": "阿明"}, {"title": "某条视频", "why": "戳到我"}, 40)
check("鱼塘提示词要「赖着他那种」", "赖着他" in pp, pp[:200])
check("兜底句多了「想拉着你一起看」", "想拉着你一起看" in bili_voice.fallback_share.__code__.co_consts.__str__())
fb = bili_voice.fallback_share("某条视频", "笑死")
check("兜底句仍然是她自己的口气", "刚在B站看了" in fb, fb)

# ------------------------------------------------------------------ 5. 播报式句子改成她的口气
print("\n[5] 播报腔清理")
ticks_src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_ticks.py")
import _srchelper
handlers_src = _srchelper.combine(ROOT / "deepseek_qq" / "brain_handlers.py")
check("里程碑改成「过来让我抱一下」", "过来让我抱一下" in ticks_src)
check("里程碑不再只是干巴巴播报", "我们刚攒到一个新的：{labels}。有点开心。" not in ticks_src)
check("加好友改成「刚有个 … 加我」", "刚有个 {user_id} 加我" in handlers_src)
check("加好友不再写「有人加我，我同意了」", "有人加我，我同意了" not in handlers_src)
check("放行问题改成问他「要放他进来吗」", "要放他进来吗" in handlers_src)

# ------------------------------------------------------------------ 6. 人格卡与配置
print("\n[6] 人格卡 / 配置")
persona = json.loads(((ROOT / "persona.json" if (ROOT / "persona.json").exists() else ROOT / "persona.example.json")).read_text(encoding="utf-8"))
check("traits 里有「撒娇」且很高", float((persona.get("traits") or {}).get("撒娇") or 0) >= 0.85,
      str((persona.get("traits") or {}).get("撒娇")))
cps = persona.get("speech", {}).get("catchphrases") or []
check("口头禅里加了撒娇话", any("抱一下" in c or "爸爸——" in c for c in cps), str(cps[:6]))
check("小毛病里加了「一直戳他」", any("一直戳他" in str(q) for q in (persona.get("quirks") or [])))
cfg = json.loads(((ROOT / "config.json" if (ROOT / "config.json").exists() else ROOT / "config.example.json")).read_text(encoding="utf-8"))
mind_conf = cfg["bot"]["mind"]
import _adaptive_fixture
live = _adaptive_fixture.cfg("config.json")
check("意识循环间隔交给自适应", int(live.get("bot.mind.interval_minutes")) > 0,
      str(live.get("bot.mind.interval_minutes")))
check("两次主动至少隔 5 分钟（不刷屏）", float(live.get("bot.mind.min_gap_minutes")) >= 5,
      str(live.get("bot.mind.min_gap_minutes")))
check("每日主动上限仍是不限（她自己决定，override 0）",
      int(live.get("bot.mind.max_acts_per_day")) <= 0,
      str(live.get("bot.mind.max_acts_per_day")))
check("安静时段保护还在（23:30-08:00）", list(cfg["bot"]["proactive"].get("quiet_hours") or []) == ["23:30", "08:00"],
      str(cfg["bot"]["proactive"].get("quiet_hours")))

# ------------------------------------------------------------------ 7. 让她主动起来的机关
print("\n[7] 主动起来的机关")
check("禁止用「他在忙」把自己按下去", "他根本不知道你在等他" in MIND_SYSTEM)
mind_src = (ROOT / "deepseek_qq" / "mind.py").read_text(encoding="utf-8")
check("上下文里有「你上次跟他说话」", "你上次跟他说话" in mind_src)
check("挂念在上下文里标明不是消息", "这些是你自己要做的事，别当成发给他的消息" in mind_src)
st = {"owner_qq": 100010001, "last_proactive_at": (datetime.now() - timedelta(minutes=30)).isoformat(timespec="seconds")}
m2 = Mind(FakeStore(st), None, FakeCfg({"bot.mind": {"enabled": True, "max_acts_per_day": 0, "min_gap_minutes": 10},
                                       "bot.proactive": {"quiet_hours": []}}))
gap = m2._minutes_since_act()
check("进程刚起来也能算出真实间隔（回读 state）", 28 <= gap <= 32, str(gap))
m3 = make_mind()   # state 里没有 last_proactive_at
check("state 也没有时才回退 999", m3._minutes_since_act() == 999, str(m3._minutes_since_act()))
ctx_gap = m2._build_context(datetime(2026, 10, 31, 1, 0))
check("提示词里不会再冒出「距离上次主动 999 分钟」", "999 分钟" not in ctx_gap, ctx_gap[-160:])
check("他上次说话没记录时也不写 999", "没记到" in ctx_gap)
# 挂念是她自己每轮重写的（mind_tick 会新增/替换），所以不能钉死"必须有一条是找他的"——
# 她这段时间真在折腾便签小插件，挂念全落在"把东西做出来"上，钉死只会三天两头红。
# 这里守的是结构：关机类不许占多数，且至少一条得是"有对象的"——冲着他去的，或者她手上的活。
from deepseek_qq import state_store  # noqa: E402

_state = state_store.load(ROOT / "data" / "state.json")   # 顶层与 _ns 都认
goals = _state.get("mind", {}).get("goals") or []
_screen = [g for g in goals if any(w in str(g.get("text") or "") for w in ("关屏", "扣屏", "电源键", "躺下", "去睡"))]
_contact = [g for g in goals if any(w in str(g.get("text") or "") for w in ("他", "爸爸", "讲给他", "找他", "喊他"))]
_work = [g for g in goals if any(w in str(g.get("text") or "") for w in ("写", "敲", "做", "学", "看", "练", "跑通", "插件"))]
check("挂念不是整天想着关机（关机类不过半，且至少一条是找他的或手上的活）",
      (not goals) or (len(_screen) <= max(1, len(goals) // 2) and (_contact or _work)),
      str([g.get("text") for g in goals]))

print(f"\nPASS {PASS} / FAIL {FAIL}  ({ROOT.name})")
sys.exit(1 if FAIL else 0)
