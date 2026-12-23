# -*- coding: utf-8 -*-
"""v9：空间写接口 + 结果归因 + 反思措辞的回归测试。"""
from __future__ import annotations
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq.life_agency import LifeAgency
from deepseek_qq.life_kernel import LifeKernel
from deepseek_qq.life_reflect import LifeReflector
from deepseek_qq.qzone_client import QzoneClient, QzoneError, _H5_TOKEN_RE

PASS = 0

def ok(name):
    global PASS
    PASS += 1
    print("  PASS ", name)

class Store:
    def __init__(self): self.state = {}
    def save_state(self): pass

class Events:
    def __init__(self): self.rows = []
    def append(self, *a, **k): self.rows.append((a, k))

class Reflector:
    def __init__(self): self.rows = []
    def micro(self, **k): self.rows.append(k)

class FakeQzone(QzoneClient):
    def __init__(self):
        super().__init__(cookie="p_skey=abc; skey=abc", bkn="123456", uin="10001")
        self.calls_seen = []
    def _get_h5_token(self, *, force=False):
        return "deadbeef"
    def _write_post(self, url, params, *, referer, origin="https://user.qzone.qq.com"):
        self.calls_seen.append((url, dict(params), referer, origin))
        if "publish" in url:
            return {"code": 0, "tid": "tid_1"}
        return {"code": 0}

# 1. H5 token 正则能从真实回包形状里取 token
sample = 'window.shine0callback = (function(){ try{return "abc123def456";} catch(e) {} })();'
m = _H5_TOKEN_RE.search(sample)
assert m and m.group(1) == "abc123def456"
ok("H5 token 正则")

# 2. 发布默认公开，private=True 时 ugc_right=64
q = FakeQzone()
out = q.publish_mood("今晚的雨", private=False)
assert out["ok"] and out["tid"] == "tid_1"
assert q.calls_seen[-1][1]["ugc_right"] == "1"
assert q.calls_seen[-1][1]["con"] == "今晚的雨"
ok("发布公开说说")

out = q.publish_mood("只给自己看", private=True)
assert out["private"] is True
assert q.calls_seen[-1][1]["ugc_right"] == "64"
ok("发布私密说说")

# 3. 删除走 delete 接口，带 tid
q.delete_post("tid_1")
url, params, referer, origin = q.calls_seen[-1]
assert "emotion_cgi_delete_v6" in url
assert params["tid"] == "tid_1" and params["t1_source"] == "1"
ok("删除说说")

# 4. 空正文/空 tid 如实报错，不伪装成功
for bad in ("", "   "):
    try:
        q.publish_mood(bad)
    except QzoneError:
        pass
    else:
        raise AssertionError("空正文应当报错")
try:
    q.delete_post("")
except QzoneError:
    pass
else:
    raise AssertionError("空 tid 应当报错")
ok("写接口空参数报错")

# 5. 结果归因：无关动作不能记到“趴一会儿”头上
store = Store(); agency = LifeAgency(store)
rest = agency.add("curiosity", "趴一会儿，把见底的精力攒回来", why="困")
learn = agency.add("learn", "把8张牌完美洗牌的置换阶手算一遍，弄明白到底几阶", why="想学")
k = object.__new__(LifeKernel)
k.enabled = True; k.data = store.state["life"]; k.agency = agency
k.events = Events(); k.reflector = Reflector(); k.self_agency = None
k._save = lambda: None
k.data["last_selected"] = rest["id"]
k.after_decision({"do": "learn", "learn_topic": "完美洗牌法8张牌的置换阶怎么手算"}, datetime.now())
k.after_outcome("learn", True, "完美洗牌法8张牌的置换阶怎么手算", datetime.now())
assert agency.get(rest["id"])["status"] == "proposed"
assert not (agency.get(rest["id"]).get("last_result") or "")
ok("无关动作不冒领意图")

# 6. 同一话题的动作能正常推进
k2 = object.__new__(LifeKernel)
k2.enabled = True; k2.data = store.state["life"]; k2.agency = agency
k2.events = Events(); k2.reflector = Reflector(); k2.self_agency = None
k2._save = lambda: None
k2.data["last_selected"] = learn["id"]
k2.after_decision({"do": "learn", "learn_topic": "完美洗牌 8张牌 置换阶 手算"}, datetime.now())
k2.after_outcome("learn", True, "完美洗牌 8张牌 置换阶 手算", datetime.now())
assert agency.get(learn["id"])["status"] == "active"
assert "learned" in (agency.get(learn["id"]).get("last_result") or "")
ok("同话题动作推进意图")

# 7. learned 不再被微反思说成“先没做”
r = LifeReflector(store, enabled=True)
row = r.micro(action="learn", item=learn, status="learned", detail="看完一段")
assert "往前挪了一步" in row["text"] and "先没做" not in row["text"]
ok("learned 反思措辞")

# 8. health 明确读写模式
h = FakeQzone().health()
assert h["mode"] == "read-write" and h["write"]["publish"] is True
ok("空间健康检查读写模式")

# 9. “趴一会儿”是 rest，不是 curiosity，不能再被 search 接管
agency2 = LifeAgency(Store())
rest_item = agency2.add("curiosity", "趴一会儿，把见底的精力攒回来", why="困")
agency2._repair_kinds()
assert agency2.get(rest_item["id"])["kind"] == "rest"
assert agency2.get(rest_item["id"])["channel"] == "self"
ok("休息意图归为 rest")

print(f"V9 OK ({PASS} 项)")
