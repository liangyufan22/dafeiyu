# -*- coding: utf-8 -*-
"""群聊周报图：账算得对、图画得出、命令和接口都能用。

这些检查全部离线跑，不需要网、不需要模型、不需要真 QQ。
"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deepseek_qq import report_card  # noqa: E402

PASS = 0
FAIL = 0
PROBLEMS: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [ok] {name}")
    else:
        FAIL += 1
        PROBLEMS.append(name)
        print(f"  [FAIL] {name} {detail}")


def section(title: str) -> None:
    print(f"\n=== {title} ===")


# 注意：命令那条路（_cmd_week_card）用的是真实时钟，所以这里必须锚在"今天"，
# 以前写死 2026-10-31，到了 11-07 数据全落在 7 天窗口外，测试就红得莫名其妙。
NOW = datetime.now().replace(hour=20, minute=0, second=0, microsecond=0)


def make_data(root: Path) -> None:
    """造一份七天的假数据：群 111 有 4 天在说话，私聊 222 有两天。"""
    (root / "groups").mkdir(parents=True, exist_ok=True)
    (root / "history").mkdir(parents=True, exist_ok=True)
    rows = [
        # 今天
        (0, "user", 1001, "阿甲", 1),
        (0, "user", 1001, "阿甲", 1),
        (0, "user", 1002, "阿乙", 1),
        (0, "assistant", 0, "大肥鱼", 1),
        # 三天前
        (3, "user", 1001, "阿甲", 1),
        (3, "user", 1003, "阿丙", 1),
        # 六天前（还在窗口内）
        (6, "user", 1002, "阿乙", 1),
        # 二十天前（窗口外，不算）
        (20, "user", 1009, "老早", 1),
    ]
    with open(root / "groups" / "111.jsonl", "w", encoding="utf-8") as handle:
        for offset, role, uid, name, _ in rows:
            ts = (NOW - timedelta(days=offset)).strftime("%Y-%m-%dT%H:%M:%S")
            handle.write(
                json.dumps({"ts": ts, "role": role, "text": "x", "name": name, "user_id": uid}, ensure_ascii=False)
                + "\n"
            )
    with open(root / "history" / "222.jsonl", "w", encoding="utf-8") as handle:
        ts = NOW.strftime("%Y-%m-%dT%H:%M:%S")
        handle.write(json.dumps({"ts": ts, "role": "user", "text": "y", "name": "阿明"}, ensure_ascii=False) + "\n")
        handle.write(json.dumps({"ts": ts, "role": "assistant", "text": "z", "name": "大肥鱼"}, ensure_ascii=False) + "\n")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="card_test_"))
    data = tmp / "data"
    make_data(data)

    section("配置")
    check("默认七天", report_card._conf(None)["days"] == 7)
    check("dict 能改天数", report_card._conf({"days": 14})["days"] == 14)
    check("callable 也认", report_card._conf(lambda: {"days": 30})["days"] == 30)
    check("坏值不炸", report_card._conf({"days": "abc"})["days"] == 7)
    check("抛异常的对象不炸", report_card._conf(SimpleNamespace())["days"] == 7)

    section("算账")
    info = report_card.gather(None, data, now=NOW, days=7)
    check("窗口是七天", info["days"] == 7 and len(info["per_day"]) == 7)
    check("消息总数不含窗口外", info["total"] == 9, f"total={info['total']}")
    check("她说的数量", info["mine"] == 2, f"mine={info['mine']}")
    check("你们说的数量", info["theirs"] == 7, f"theirs={info['theirs']}")
    key = lambda back: (NOW - timedelta(days=back)).date().isoformat()  # noqa: E731
    check("今天的桶（含私聊）", info["per_day"][key(0)]["all"] == 6, str(info["per_day"][key(0)]))
    check("三天前的桶", info["per_day"][key(3)]["all"] == 2)
    check("六天前的桶", info["per_day"][key(6)]["all"] == 1)
    check("窗口外那天不在表里", key(20) not in info["per_day"])
    check("她不算进说话最多", all(s["qq"] != "0" for s in info["top_speakers"]))
    check("说话最多按条数排", [s["qq"] for s in info["top_speakers"]][:2] == ["1001", "1002"])
    check("名字取到了", info["top_speakers"][0]["name"] == "阿甲")
    check("最多只看三个人", len(info["top_speakers"]) <= 3)
    check("最热闹的群", info["top_group"]["gid"] in ("111", "222") and info["top_group"]["count"] >= 1)

    section("天数可调")
    info3 = report_card.gather(None, data, now=NOW, days=3)
    check("三天只看三天", len(info3["per_day"]) == 3)
    check("三天只算窗口里的", info3["total"] == 6, f"total={info3['total']}")

    section("画图")
    disabled = report_card.build(None, data, now=NOW, cfg={"enabled": 0})
    check("关掉就不画", disabled.get("ok") is False and "关着" in str(disabled.get("error")))
    empty = report_card.build(None, tmp / "empty", now=NOW)
    check("没数据就说没数据", empty.get("ok") is False)
    got = report_card.build(None, data, now=NOW, out_dir=tmp / "out")
    check("画出来了", bool(got.get("ok")), str(got.get("error")))
    path = Path(str(got.get("path")))
    check("文件真在", path.exists() and path.stat().st_size > 3000)
    check("文件名带天数", "_7d.png" in path.name)
    check("落在 out 里", path.parent == (tmp / "out"))
    from PIL import Image

    with Image.open(path) as image:
        check("尺寸对", image.size == (report_card.W, report_card.H), str(image.size))
        check("是 RGB", image.mode == "RGB")
        colors = image.convert("RGB").getcolors(maxcolors=100000) or []
        check("不是一片白（颜色数够）", len(colors) > 200, f"colors={len(colors)}")

    section("标题")
    titled = report_card.build(None, data, now=NOW, out_dir=tmp / "out2", title="上个月")
    check("自定义标题也能画", bool(titled.get("ok")))

    section("命令 /周报图")
    from deepseek_qq.brain_commands import BrainCommandsMixin
    from deepseek_qq.brain_handlers import BrainHandlersMixin
    from deepseek_qq.onebot import MessageEvent

    class FakeOneBot:
        def __init__(self, boom: str = "") -> None:
            self.calls: list[tuple] = []
            self.boom = boom

        def send_group_image(self, gid, path):
            self.calls.append(("group_image", gid, Path(str(path)).name))
            return {"message_id": 1}

        def send_private_image(self, uid, path):
            self.calls.append(("private_image", uid, Path(str(path)).name))
            if self.boom == "image":
                raise RuntimeError("发不出去")
            return {"message_id": 2}

    class Cfg:
        data_dir = data

        def get(self, dotted, default=None):
            if dotted == "onebot.self_id":
                return 12345
            return default

    class Brain(BrainHandlersMixin, BrainCommandsMixin):
        def __init__(self, onebot) -> None:
            self.onebot = onebot
            self.cfg = Cfg()
            self.store = None
            self.persona = {"name": "大肥鱼"}
            self.owner_qq = 100010001

        def _is_owner(self, uid) -> bool:
            return int(uid or 0) == 100010001

        def _save_state(self) -> None:
            return None

    bot = Brain(FakeOneBot())
    check("控制台里不许画", "聊天里" in bot._cmd_week_card("", None))
    group_ev = MessageEvent(user_id=100010001, text="/周报图", group_id=111)
    out = bot._cmd_week_card("", group_ev)
    check("群里发群图", ("group_image", 111) == tuple(bot.onebot.calls[-1][:2]))
    check("回话里有条数", "条" in out and "天" in out, out)
    private_ev = MessageEvent(user_id=100010001, text="/周报图")
    bot._cmd_week_card("", private_ev)
    check("私聊发私图", bot.onebot.calls[-1][0] == "private_image")
    bot._cmd_week_card("14", private_ev)
    check("数字当天数", bot.onebot.calls[-1][2].count("_14d") == 1, bot.onebot.calls[-1][2])
    bot._cmd_week_card("上周", private_ev)
    check("认「上周」这个词", bot.onebot.calls[-1][2].startswith("weekcard_"))
    bot._cmd_week_card("9999", private_ev)
    check("天数会被夹住", "_60d" in bot.onebot.calls[-1][2], bot.onebot.calls[-1][2])
    bad = Brain(FakeOneBot(boom="image"))
    check("发不出去也回人话", "发不出去" in bad._cmd_week_card("", private_ev))

    section("命令分派")
    dispatched = bot._handle_command("/周报图", private_ev)
    check("分派认得周报图", isinstance(dispatched, str) and ("天" in dispatched or "画" in dispatched), str(dispatched)[:40])
    dispatched2 = bot._handle_command("/weekcard", private_ev)
    check("英文别名也认", isinstance(dispatched2, str) and dispatched2)

    section("接口")
    from deepseek_qq import server as server_mod

    check("/api/report-card 在 EXTRA_GET", "/api/report-card" in server_mod.Handler.EXTRA_GET)
    check("/api/report-cards 在 EXTRA_GET", "/api/report-cards" in server_mod.Handler.EXTRA_GET)

    captured: list[dict] = []
    fake = SimpleNamespace(
        app=SimpleNamespace(
            cfg=Cfg(),
            brain=SimpleNamespace(store=None, owner_qq=0, onebot=FakeOneBot()),
        ),
        _json=lambda payload: captured.append(payload),
    )
    server_mod.Handler._report_cards(fake, {})
    check("列图不炸", captured[-1]["ok"] is True and captured[-1]["count"] >= 1, str(captured[-1])[:80])
    server_mod.Handler._report_card_api(fake, {"days": ["7"]})
    check("画图接口 ok", captured[-1]["ok"] is True, str(captured[-1])[:120])
    check("接口带相对路径", str(captured[-1].get("rel", "")).startswith("report_cards/"))
    server_mod.Handler._report_card_api(fake, {"days": ["乱写"]})
    check("days 乱写退回七天", captured[-1]["days"] == 7)
    server_mod.Handler._report_card_api(fake, {"days": ["999"]})
    check("days 太大会夹住", captured[-1]["days"] == 60)
    server_mod.Handler._report_card_api(fake, {"days": ["7"], "send": ["1"]})
    check("没有主人 QQ 就说明白", captured[-1].get("sent") is False and "主人" in str(captured[-1].get("send_error")))

    shutil.rmtree(tmp, ignore_errors=True)
    print(f"\nPASS {PASS} / FAIL {FAIL}")
    if FAIL:
        print("挂了：" + "、".join(PROBLEMS))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())