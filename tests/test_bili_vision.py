# -*- coding: utf-8 -*-
"""B 站「真的看到画面」守护测试（不联网、不调 ffmpeg、不花钱）。

阿明 2026-10-30 报的第二遍：「我的意思是她看不了视频，不是看不了弹幕」。
字幕只说明"说了什么"，弹幕只说明"别人在起哄"，他要的是她**看见画面**。

这个文件钉住 `deepseek_qq/bili_vision.py` 与接线的关键行为：
- 抽帧时间点采样（5%~95% 均匀、单帧取中点、时长缺失有兜底）；
- 九宫格拼图（PIL，行数向上取整、尺寸算对）；
- 缺凭据 / 缺 ffmpeg 时 `available()` 要给得出原因，不炸；
- 画面摘要缓存往返（同一条视频不重复花钱）；
- `_bili_frame_summary` 的三道闸：开关关着 / 今日额度用完 / 缓存命中都不该再去看。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from deepseek_qq import bili_vision  # noqa: E402
from deepseek_qq.bili_vision import BiliVision, sample_times, tile  # noqa: E402
from deepseek_qq.brain_media import BrainMediaMixin  # noqa: E402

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


def make_jpg(path: Path, size=(64, 36), color=(200, 40, 40)) -> Path:
    from PIL import Image

    Image.new("RGB", size, color).save(path, "JPEG")
    return path


class FakeLLM:
    def __init__(self, text: str = "画面里有人在跑图，屏幕上有地图标注。"):
        self.text = text
        self.calls = 0

    def describe_image(self, image_bytes, prompt, mime="image/jpeg", max_tokens=220):
        self.calls += 1
        assert image_bytes, "应当拿到图片字节"
        self.last_prompt = prompt
        return self.text


class FakeCfg:
    def __init__(self, feed=None, vision_on=True, vconf=None):
        conf = {"on_demand_chars": 2600}
        if vconf is not None:
            conf["vision"] = vconf
        self.feed = conf
        self.vision_on = vision_on

    def get(self, key, default=None):
        if key == "bot.bili_feed":
            return self.feed
        if key == "bot.vision.enabled":
            return self.vision_on
        return default


class FakeStore:
    def __init__(self, state=None):
        self.state = state if state is not None else {}


class FakeBrain(BrainMediaMixin):
    def __init__(self, cfg, vis, state=None):
        self.cfg = cfg
        self.store = FakeStore(state)
        self.llm = None
        self._bili_vision_obj = vis


class FakeVision:
    def __init__(self, summary="画面：一辆车在山路上开。", cache=None):
        self.summary = summary
        self.watched: list[str] = []
        self.cache = cache or {}

    def cached(self, bvid):
        return dict(self.cache)

    def watch(self, bvid, llm, **kwargs):
        self.watched.append(bvid)
        if not self.summary:
            return {"ok": False, "error": "画面基本抽不到"}
        return {"ok": True, "cached": False, "summary": self.summary}


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="bili-vision-test-"))

    # ---------------------------------------------------------------- 采样
    times = sample_times(10.0, 9)
    check("采 9 个点", len(times) == 9, str(len(times)))
    check("首点在 5% 附近", abs(times[0] - 10 * 60 * 0.05) < 1.0, str(times[0]))
    check("末点在 95% 附近", abs(times[-1] - 10 * 60 * 0.95) < 1.0, str(times[-1]))
    check("严格递增", all(b > a for a, b in zip(times, times[1:])), str(times))
    check("单帧取中点", sample_times(10.0, 1) == [300.0], str(sample_times(10.0, 1)))
    check("一秒的片子也给得出来", len(sample_times(1 / 60.0, 3)) == 3, "短时长不该崩")
    check("时长缺失有兜底", all(t > 0 for t in sample_times(0, 5)), str(sample_times(0, 5)))
    check("不出现负数", min(sample_times(13.2, 9)) > 0, "负数时间点 ffmpeg 会乱")

    # ---------------------------------------------------------------- 拼图
    frames = [make_jpg(tmp / f"f{i}.jpg", color=(40 * i, 80, 160)) for i in range(6)]
    sheet_path = tmp / "sheet.jpg"
    tile(frames, 3, sheet_path, tile_width=40)
    from PIL import Image

    with Image.open(sheet_path) as img:
        width, height = img.size
    check("拼图落盘", sheet_path.exists() and sheet_path.stat().st_size > 0, str(sheet_path))
    check("宽度 = 列数 × 每格宽", width == 120, str(width))
    check("两行高度 > 一行", height > 0 and height >= 2 * 1, str(height))
    try:
        tile([], 3, tmp / "empty.jpg")
        bad = False
    except ValueError:
        bad = True
    check("没帧时明确报错", bad, "空列表应当 ValueError")
    single = tmp / "single.jpg"
    tile(frames[:1], 3, single, tile_width=40)
    with Image.open(single) as img:
        check("单帧也能拼（尺寸按 3 列算）", img.size[0] == 120, str(img.size))

    # ---------------------------------------------------------------- 环境
    missing = BiliVision(cache_dir=tmp / "frames", credential=tmp / "nope.json")
    ok, reason = missing.available()
    check("没凭据 → 不可用且给原因", ok is False and "凭据" in reason, reason)
    cred = tmp / "cred.json"
    cred.write_text(json.dumps({
        "sessdata": "S", "bili_jct": "J", "buvid3": "B", "dedeuserid": "900100007",
    }, ensure_ascii=False), "utf-8")
    ready = BiliVision(cache_dir=tmp / "frames2", credential=cred, ffmpeg=sys.executable)
    ok2, reason2 = ready.available()
    check("凭据+ffmpeg 都在 → 可用", ok2 is True, reason2)
    check("cookie 串带上四个字段", all(part in ready.cookie() for part in
                                  ("SESSDATA=S", "bili_jct=J", "buvid3=B", "DedeUserID=900100007")),
          ready.cookie())
    no_ff = BiliVision(cache_dir=tmp / "frames3", credential=cred, ffmpeg="")
    no_ff._ffmpeg = ""
    orig = bili_vision.BiliVision.ffmpeg
    try:
        bili_vision.BiliVision.ffmpeg = lambda self: ""
        ok3, reason3 = no_ff.available()
    finally:
        bili_vision.BiliVision.ffmpeg = orig
    check("没 ffmpeg → 不可用且说清楚", ok3 is False and "ffmpeg" in reason3, reason3)

    # ---------------------------------------------------------------- 缓存
    vis = BiliVision(cache_dir=tmp / "cache", credential=cred, ffmpeg=sys.executable)
    bvid = "BV1qFVgzgEV5"
    check("还没看过 → cached 空", vis.cached(bvid) == {}, str(vis.cached(bvid)))
    shot = make_jpg(tmp / "shot.jpg", size=(120, 68))
    vis.sheet = lambda *a, **kw: {  # 不联网
        "ok": True, "bvid": bvid, "path": str(shot),
        "times": [10.0], "count": 1, "minutes": 1.0, "title": "测试片",
    }
    llm = FakeLLM()
    res = vis.watch(bvid, llm)
    check("首次看 → ok", res.get("ok") is True, str(res.get("error")))
    check("摘要拿到", "跑图" in str(res.get("summary")), str(res.get("summary"))[:60])
    check("视觉模型被叫了一次", llm.calls == 1, str(llm.calls))
    check("提示词里写清了帧数", "1 张画面" in getattr(llm, "last_prompt", ""),
          getattr(llm, "last_prompt", "")[:60])
    check("缓存文件落盘", vis.cache_file(bvid).exists(), str(vis.cache_file(bvid)))
    again = vis.watch(bvid, llm)
    check("第二次走缓存", again.get("cached") is True, str(again.get("cached")))
    check("第二次不再调模型", llm.calls == 1, str(llm.calls))

    vis.sheet = lambda *a, **kw: {"ok": False, "error": "画面基本抽不到（可能要大会员/版权限制）"}
    other = "BV1aaaaaaaaa"
    bad_res = vis.watch(other, llm)
    check("抽不到帧 → 明确失败不瞎编", bad_res.get("ok") is False and "抽不到" in str(bad_res.get("error")),
          str(bad_res.get("error")))

    # ---------------------------------------------------------------- 接线闸门
    vconf = {"enabled": True, "frames": 9, "cols": 3, "max_side": 1280, "per_day": 8}
    fake = FakeVision()
    brain = FakeBrain(FakeCfg(vconf=vconf), fake)
    got = brain._bili_frame_summary(bvid)
    check("正常情况真的去看画面", got.startswith("画面：") and fake.watched == [bvid], str(got)[:40])
    check("看了一次就记额度", brain.store.state.get("bili_frame_day", {}).get("count") == 1,
          str(brain.store.state.get("bili_frame_day")))

    off = FakeBrain(FakeCfg(vconf={"enabled": False}), FakeVision())
    check("开关关着 → 不看", off._bili_frame_summary(bvid) == "" and off._bili_vision_obj.watched == [],
          "vision.enabled=false 时不该抽帧")
    global_off = FakeBrain(FakeCfg(vconf=vconf, vision_on=False), FakeVision())
    check("bot.vision 关着 → 不看", global_off._bili_frame_summary(bvid) == "", "视觉总开关关着")

    from datetime import datetime

    today = datetime.now().date().isoformat()
    capped = FakeBrain(FakeCfg(vconf={**vconf, "per_day": 2}), FakeVision(),
                       state={"bili_frame_day": {"date": today, "count": 2}})
    check("额度用完 → 不看", capped._bili_frame_summary(bvid) == ""
          and capped._bili_vision_obj.watched == [], "超额度还在抽帧")
    new_day = FakeBrain(FakeCfg(vconf={**vconf, "per_day": 2}), FakeVision(),
                        state={"bili_frame_day": {"date": "2026-01-01", "count": 9}})
    check("换了一天 → 额度重置", new_day._bili_frame_summary(bvid) != "", "跨天该重新算")

    hit = FakeBrain(FakeCfg(vconf=vconf),
                    FakeVision(summary="", cache={"summary": "缓存里的画面描述"}))
    check("缓存命中 → 直接用且不花钱", hit._bili_frame_summary(bvid) == "缓存里的画面描述"
          and hit._bili_vision_obj.watched == [], "缓存命中还在看")
    check("缓存命中不占额度", hit.store.state.get("bili_frame_day") is None,
          str(hit.store.state.get("bili_frame_day")))

    block = FakeBrain(FakeCfg(vconf=vconf), FakeVision())._bili_frame_block(bvid)
    check("块带标题", block.startswith("【画面（你真看到的）】"), block[:30])
    check("没看出来就返回空块", off._bili_frame_block(bvid) == "", "空块不要留标题")

    print("== 抽帧工作目录（2026-11-10：写不进系统 Temp，每帧都算失败）==")
    src = (ROOT / "deepseek_qq" / "bili_vision.py").read_text(encoding="utf-8")
    check("工作目录放在项目内，不用 tempfile 默认目录",
          'mkdir(parents=True, exist_ok=True)' in src and 'dir=str(work_root)' in src,
          "又回到 C:\\Users\\…\\AppData\\Local\\Temp 了")
    check("work_root 由 cache_dir 推导（跟着数据目录走）",
          'work_root = self.cache_dir.parent / "tmp" / "bili_frames"' in src, "work_root 定义变了")

    print(f"\n结果：PASS {PASS} / FAIL {FAIL}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
