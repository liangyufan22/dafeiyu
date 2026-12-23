# -*- coding: utf-8 -*-
"""联动重做守护：驱力别名 / 安静时段解析 / 外发闸 / 自己刷B站 / 态度系统。

这一轮修的都是"看着有、其实没生效"的东西：
1. `drives.satisfy("好奇")` 用中文名调用，而 DRIVES 只认英文键 → 4 条联动静默失效；
2. 配置写 `["2-6"]`，`in_quiet_hours` 只认 `["01:00","08:00"]` → 所有安静闸恒 False；
3. 主动外发没有统一闸，睡眠中还会发 B 站内容；
4. attitudes 只影响提示词里的数字，模型基本无视 → 加"可执行说法"；
5. 她说"自己刷 B 站"其实每次都在搜关键词 → 新增 bili_feed 推荐流。
"""

from __future__ import annotations

import random
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import drives as drives_mod  # noqa: E402
from deepseek_qq.attitudes import Attitudes  # noqa: E402
from deepseek_qq.bili_feed import BiliFeed, normalize  # noqa: E402
from deepseek_qq.brain_util import in_quiet_hours, quiet_range  # noqa: E402
from deepseek_qq.drives import Drives, key_of  # noqa: E402
from deepseek_qq.human_brain import HumanBrain  # noqa: E402
from deepseek_qq.outbound import Outbound  # noqa: E402
from _adaptive_fixture import cfg as _adaptive_cfg  # noqa: E402

# 外发队列的重试/补发阈值现在是 adaptive 现算；绑定固定假状态。
_adaptive_cfg()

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


# --------------------------------------------------------------------- 假零件
class FakeCfg:
    def __init__(self, conf: dict | None = None):
        self.conf = conf or {}

    def get(self, key, default=None):
        node = self.conf
        for part in str(key).split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node


class FakeStore:
    def __init__(self):
        self.state = {}

    def save_state(self):
        return None

    def add_thought(self, text):
        self.state.setdefault("thoughts", []).append(text)

    def append_history(self, *a, **k):
        return None


class FakeBrain:
    def __init__(self, conf=None):
        self.store = FakeStore()
        self.cfg = FakeCfg(conf or {"bot": {"proactive": {"quiet_hours": ["00:30", "08:00"]}}})
        self.owner_qq = 100010001
        self.owner_name = "阿明"
        self.drives = Drives(self.store, self.cfg)
        self.sent = []
        data_dir = Path(tempfile.mkdtemp())
        self.attitudes = Attitudes(data_dir, owner_qq=self.owner_qq)
        self.outbound = Outbound(self)

    # 外发闸用到的几个钩子
    def _sleep_active(self, now=None):
        return bool((self.store.state.get("sleep") or {}).get("active"))

    def _send_owner_plain(self, text):
        self.sent.append(text)
        return True

    def _send_plain(self, user_id, text, proactive=False, kind=""):
        # flush() 现在按"每个主人各发一条"走这个入口
        self.sent.append(text)
        return True

    def _send_owners_plain(self, text, kind="notice"):
        self.sent.append(text)
        return True


# --------------------------------------------------------------------- 一、驱力别名
print("\n【一、驱力：中文名也能 satisfy（以前静默 return）】")
st = FakeStore()
dr = Drives(st, FakeCfg())
check("中文名解析成英文键", key_of("好奇") == "curiosity" and key_of("想靠近") == "affiliation")
check("未知名字返回空", key_of("瞎写的") == "")
dr.state()["levels"] = {k: 0.8 for k in drives_mod.DRIVES}
dr.satisfy("好奇", 0.3)
check("satisfy('好奇') 真的降了", dr.level("curiosity") < 0.8,
      f"got {dr.level('curiosity')}")
dr.satisfy("想歇会儿", 0.2)
check("satisfy('想歇会儿') 真的降了", dr.level("rest") < 0.8)
check("satisfy 计数记进 state", st.state["drives"]["satisfied"].get("curiosity") == 1)
dr.state()["levels"] = {k: 0.3 for k in drives_mod.DRIVES}
dr.state()["updated_at"] = (datetime.now() - timedelta(hours=4)).isoformat(timespec="seconds")
dr.tick()
lvl = dr.levels()
check("上涨放缓：4 小时也没飙到 1.0", max(lvl.values()) < 1.0, str(lvl))
check("tick 后仍有区分度（哪根最紧看得出来）", len(set(round(v, 3) for v in lvl.values())) > 1,
      str(lvl))

# --------------------------------------------------------------------- 二、安静时段解析
print("\n【二、安静时段：各种写法都得认】")
check("['2-6'] 能解析", quiet_range(["2-6"]) is not None)
check("凌晨 3 点在 2-6 里", in_quiet_hours(datetime(2026, 10, 29, 3, 0), ["2-6"]))
check("中午 12 点不在 2-6 里", not in_quiet_hours(datetime(2026, 10, 29, 12, 0), ["2-6"]))
check("['01:00','08:00'] 照旧", in_quiet_hours(datetime(2026, 10, 29, 7, 0), ["01:00", "08:00"]))
check("中文写法也行", in_quiet_hours(datetime(2026, 10, 29, 3, 0), ["凌晨两点", "早上八点"]))
check("空配置 = 不静默", not in_quiet_hours(datetime(2026, 10, 29, 3, 0), []))
check("跨零点区间", in_quiet_hours(datetime(2026, 10, 29, 23, 30), ["22-6"]))

# --------------------------------------------------------------------- 三、外发闸
print("\n【三、外发闸：睡觉/安静时段排队，醒来补一句】")
brain = FakeBrain()
now = datetime.now()
brain.store.state["sleep"] = {"active": True, "wake_at": (now + timedelta(hours=3)).isoformat()}
ok, why = brain.outbound.check(now)
check("睡觉时不许主动发", not ok and "睡" in why, why)
sent = brain.outbound.send("睡前刷到个视频", kind="bili_share", now=now)
check("睡着时 send 返回 False 且没真发", sent is False and not brain.sent)
check("改进了队列", brain.outbound.pending() == 1)
brain.outbound.defer("第二条", kind="reminder", now=now)
check("队列累积", brain.outbound.pending() == 2)
check("睡着时 flush 不发", brain.outbound.flush(now) is False and not brain.sent)

brain.store.state["sleep"] = {"active": False}
after = datetime(2026, 10, 29, 9, 0)
brain.store.state["last_user_at"] = (after - timedelta(hours=5)).isoformat()
brain.store.state["last_proactive_at"] = ""
check("醒来（白天）可以发", brain.outbound.flush(after) is True)
check("补发生成了一条合并消息", len(brain.sent) == 1 and "睡前刷到个视频" in brain.sent[0],
      str(brain.sent))
check("合并时每一条都带上（以前只拼前两条）",
      "睡前刷到个视频" in brain.sent[0] and "第二条" in brain.sent[0], str(brain.sent))
check("补发后队列清空", brain.outbound.pending() == 0)

quiet_day = datetime(2026, 10, 29, 3, 0)
brain.store.state["last_user_at"] = (quiet_day - timedelta(hours=2)).isoformat()
ok, why = brain.outbound.check(quiet_day)
check("安静时段也不许发", not ok and "安静" in why, why)
brain.store.state["last_user_at"] = (quiet_day - timedelta(minutes=3)).isoformat()
ok, why = brain.outbound.check(quiet_day)
# 2026-11-16：这个闸只服务主动消息。以前「他刚说过话就放行」实际只放行了主动，
# 他熬夜时她整夜都能发（实测 0-6 点 36 条）。现在主动在安静时段没有例外。
check("主动：他刚说过话也不能发", not ok and "安静" in why, why)
from deepseek_qq.outbound import _quiet_reason  # noqa: E402
check("被动：他刚说过话就放行（他要回话）", _quiet_reason(brain, quiet_day, proactive=False) == "")

brain.store.state["mute_until"] = (quiet_day + timedelta(hours=1)).isoformat()
check("说好别打扰时不发", not brain.outbound.can_ping(quiet_day))
brain.store.state.pop("mute_until", None)
for i in range(40):
    brain.outbound.defer(f"攒{i}", now=quiet_day)
check("队列有上限（不会无限涨）", brain.outbound.pending() <= 20)
check("status 能看出当前能不能发", "can_ping_now" in brain.outbound.status())

# --------------------------------------------------------------------- 四、自己刷B站
print("\n【四、自己刷B站：从推荐流里挑，不是每次搜关键词】")
raw = {"data": {"list": [
    {"bvid": "BV1xx411c7mD", "title": "三角洲行动 新版本压枪", "author": "老王",
     "duration": "12:30", "play": 120000, "desc": "讲讲后坐力", "owner": {"mid": 123}},
    {"bvid": "BV1yy411c7mE", "title": "直播预告 抽奖", "author": "x", "duration": "02:00"},
]}}
norm = normalize(raw, "hot")
check("能掏出视频数组", len(norm) == 2, str(len(norm)))
check("字段统一", norm[0]["bvid"] == "BV1xx411c7mD" and norm[0]["mid"] == 123)
check("分区映射", "game" in BiliFeed.zones_for(["三角洲", "王者"]))
feed = BiliFeed(learn=None, data_dir=Path(tempfile.mkdtemp()))
vids = [dict(v) for v in norm]
feed.mark_seen([vids[0]])
check("看过的会被记住", feed.is_seen("BV1xx411c7mD"))
picked = feed.pick(vids, ["三角洲"])
check("看过的不再推", all(v["bvid"] != "BV1xx411c7mD" for v in picked))
check("广告/直播预告被过滤", all("直播" not in v["title"] for v in picked))
check("status 有统计", feed.status()["seen"] >= 1)
feed2_same = BiliFeed(learn=None, data_dir=feed.path.parent)
check("看过的会落盘（重启后还记得，不然会反复刷同一条）",
      feed2_same.is_seen("BV1xx411c7mD"))
feed.push_log({"at": "2026-10-29T03:00:00", "title": "刷到的", "bvid": "BV1"})
check("最近刷到的能列出来", feed.recent(3)[0]["title"] == "刷到的")


class FakeLearn:
    """假的 B 站通道：只实现 feed 会用到的那几个。"""

    def __init__(self):
        self.calls = []

    def call(self, tool, args=None):
        self.calls.append(tool)
        if tool == "bili_rank":
            return {"data": [{"bvid": "BV1aa411c7mF", "title": "金铲铲 上分思路",
                              "author": "阿明", "duration": "15:00", "play": 80000}]}
        if tool == "bili_hot_videos":
            return {"data": [{"bvid": "BV1bb411c7mG", "title": "数码 新机上手 实测",
                              "author": "数码区", "duration": "18:00", "play": 200000}]}
        if tool == "bili_comments":
            return {"comments": [{"content": "这个真有用"}, {"content": "学到了"}]}
        return {}

    def subtitle(self, bvid, limit=6000):
        return "这是一段字幕内容，讲了压枪和走位。" * 20

    def info(self, bvid):
        return {"title": "金铲铲 上分思路", "desc": "阵容与节奏"}


learn = FakeLearn()
feed2 = BiliFeed(learn, Path(tempfile.mkdtemp()))
session = feed2.browse(["金铲铲", "数码"], want=3, rng=random.Random(3))
check("browse 能拿到候选", bool(session.get("videos")), str(session))
check("browse 真的走了推荐源（不是搜索）", any(t in ("bili_rank", "bili_hot_videos") for t in learn.calls),
      str(learn.calls))
check("没用 bili_search", "bili_search" not in learn.calls)
watched = feed2.watch(session["videos"][0])
check("watch 读到了字幕", len(watched["material"]) > 100)
check("watch 顺手翻了评论", len(watched["comments"]) == 2)
check("看完标记为 watched", feed2.status()["watched"] >= 1)

# --------------------------------------------------------------------- 五、态度系统
print("\n【五、态度：会变、也会真的改说法】")
att_dir = Path(tempfile.mkdtemp())
att = Attitudes(att_dir, owner_qq=100010001)
base = att.get(100010001, "阿明")
warm_before = float(base["warmth"])
check("默认对主人是暖的", warm_before > 0.9)
att.shift(100010001, {"warmth": -0.05, "patience": -0.08}, reason="他没理我")
want_after = float(att.get(100010001)["warmth"])
check("shift 真的改了值", want_after < warm_before, f"{warm_before}->{want_after}")
check("变化有历史可查", len(att.history(100010001)) >= 1)
pat_before = float(att.get(100010001)["patience"])
att.note_event(100010001, "ignore")
check("note_event('ignore') 会降耐心",
      float(att.get(100010001)["patience"]) < pat_before)
block = att.behavior_block(100010001, {"traits": {}}, {"mood": {"valence": -0.5, "energy": 0.3},
                                                       "human": {"energy": 0.3, "stress": 0.8}})
check("低耐心/高火气会给出可执行说法", "耐心" in block or "气头" in block, block[:60])
att.update(999, {"warmth": 0.9, "patience": 0.9, "anger": 0})
check("好感高的会给出亲近的说法",
      "软" in att.behavior_block(999, {"traits": {}}, {"mood": {}, "human": {}}))

# --------------------------------------------------------------------- 六、人脑动机
print("\n【六、人脑式总控：动机读五根驱力（以前只读旧的 social_need/boredom）】")
hb_store = FakeStore()
hb_store.state["drives"] = {"levels": {"affiliation": 0.9, "curiosity": 0.8,
                                       "expression": 0.7, "competence": 0.6, "rest": 0.2},
                            "social_need": 0.0, "boredom": 0.0}
hb_store.state["human"] = {"energy": 0.9}
hb = HumanBrain(hb_store)
mot = hb._motivation()
check("social 跟着 affiliation 走", abs(mot["social"] - 0.9) < 1e-6, str(mot))
check("curiosity 跟着五根弦走", abs(mot["curiosity"] - 0.8) < 1e-6)
check("expression/competence 也在", mot["expression"] == 0.7 and mot["competence"] == 0.6)

print(f"\n联动重做测试全部通过 [OK] （{PASS} 项）" if FAIL == 0 else f"\n失败 {FAIL} 项")
sys.exit(1 if FAIL else 0)
