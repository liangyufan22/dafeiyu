# -*- coding: utf-8 -*-
"""状态与照顾：心情、身体、安慰、睡觉、环境

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import logging
import random
import re
import time
from datetime import date, datetime, timedelta
from typing import Any

from .. import affect_dynamics, comfort, comfort_guard, environment
from ..llm import LLMError
from ..onebot import MessageEvent, OneBotError
log = logging.getLogger(__name__)
from ..brain_util import (
    HELP_TEXT,
    clean_reply,
    clean_task_reply,
    compact_chat,
    compute_typing_delay,
    human_gap,
    in_quiet_hours,
    parse_iso,
    split_bubbles,
)
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class CareMachine:
    def _social_extra_tick(self, now: datetime | None = None) -> None:
        """戳一戳、音乐分享、早晚安。"""
        now = now or datetime.now()
        if self._sleep_active(now):
            return
        h = now.hour
        extra = self.store.state.setdefault("social_extra", {})

        # 1) 戳一戳：偶尔（每天最多2次）
        today = now.date().isoformat()
        if extra.get("poke_date") != today:
            extra["poke_date"] = today
            extra["poke_count"] = 0
        mood = self.store.state.get("mood") or {}
        mood_v = float(mood.get("valence", 0))
        owner_att = self.attitudes.effective(self.owner_qq, self.persona, self.store.state)
        is_cranky = float(owner_att.get("anger", 0)) >= 30 or mood_v < -0.2
        if (
            10 <= h <= 22
            and not is_cranky
            and int(extra.get("poke_count", 0)) < 2
            and random.random() < 0.0008
        ):
            try:
                self.onebot.send_poke(self.owner_qq)
                extra["poke_count"] = int(extra.get("poke_count", 0)) + 1
                log.info("戳了一下主人")
            except Exception as exc:
                log.warning("戳一戳失败：%s", exc)

        # 3) 早安/晚安
        if extra.get("goodmorning_date") != today and 8 <= h <= 9:
            extra["goodmorning_date"] = today
            try:
                greeting = self._one_liner(
                    "你刚醒，给主人发一句早安，不要太长，带点刚醒的慵懒感",
                    "早，刚醒"
                )
                if greeting:
                    # 2026-11-17：以前 `for uid in _owner_targets(): send_private(uid, 同一句)`
                    # ——同一句"早"抄送两个主人，而且绕开外发闸。改成按人各写各的、走闸。
                    self._send_owner_plain(greeting, kind="greeting")
            except Exception as exc:
                _se.handle("care_parts/machine.py::CareMachine._social_extra_tick::1", exc, level="log")
        if extra.get("goodnight_date") != today and 23 <= h <= 24:
            extra["goodnight_date"] = today
            try:
                farewell = self._one_liner(
                    "你要睡了，给主人发一句晚安，不要太长，温柔一点",
                    "晚安，睡了"
                )
                if farewell:
                    self._send_owner_plain(farewell, kind="greeting")
            except Exception as exc:
                _se.handle("care_parts/machine.py::CareMachine._social_extra_tick::2", exc, level="log")

        self.store.state["social_extra"] = extra

    def _away_tick(self, now: datetime | None = None) -> None:
        """随机触发'人不在'模式（她被挤到后台/他离开电脑）。每30秒调一次。"""
        now = now or datetime.now()
        away = self.store.state.get("away_mode") or {}
        # 已在away模式：检查是否结束
        if away.get("active"):
            until = parse_iso(away.get("until"))
            if until and now >= until:
                self.store.state["away_mode"] = {}
                self._save_state()
                log.info("结束人不在模式（%s）", away.get("reason") or "")
            return
        if self._sleep_active(now):
            return
        cfg = self.cfg.get("bot.humanizer", {}).get("away_mode", {})
        if not cfg.get("enabled", True):
            return
        # 随机触发
        if random.random() < float(cfg.get("chance_per_tick", 0.015)):
            lo, hi = cfg.get("duration_minutes", [15, 60])
            dur = random.randint(int(lo), int(hi))
            reasons = cfg.get("reasons", ["在忙"])
            self.store.state["away_mode"] = {
                "active": True,
                "until": (now + timedelta(minutes=dur)).isoformat(timespec="seconds"),
                "reason": random.choice(reasons),
                "started_at": now.isoformat(timespec="seconds"),
            }
            self._save_state()
            log.info("进入人不在模式：%s（%d分钟）", away.get("reason") or "", dur)

    def _machine_tick(self, now: datetime | None = None) -> None:
        """演化机况和沉浸状态（网络/显卡/温度/白米饭/他的桌面…）。每 60 秒调一次。"""
        now = now or datetime.now()
        if self._sleep_active(now):
            return  # 关机/睡着的时候不演化
        ms = self.store.state.setdefault("machine", {})
        # 老的人类肉身结构直接丢弃，别让残留继续被读到
        if "flesh" in self.store.state:
            self.store.state.pop("flesh", None)
        h = now.hour
        from datetime import timedelta as _td

        # 1) 网络抖：偶发，10-30 分钟
        net = ms.get("net_slow_until")
        if net:
            nt = parse_iso(net)
            if not nt or now > nt:
                ms.pop("net_slow_until", None)
                ms.pop("net_slow_text", None)
        if not ms.get("net_slow_until") and random.random() < 0.0015:
            ms["net_slow_until"] = (now + _td(minutes=random.randint(10, 30))).isoformat(timespec="seconds")
            ms["net_slow_text"] = random.choice(["网有点抖", "延迟高到离谱", "上行在抢带宽", "Wi-Fi 在抽风"])

        # 2) 显卡被阿明占了：晚上 8-11 点
        gpu = ms.get("gpu_busy_until")
        if gpu:
            gt = parse_iso(gpu)
            if not gt or now > gt:
                ms.pop("gpu_busy_until", None)  # 他打完这把了
        if not ms.get("gpu_busy_until") and 20 <= h <= 23 and not ms.get("overheat_until") and random.random() < 0.002:
            ms["gpu_busy_until"] = (now + _td(minutes=random.randint(20, 40))).isoformat(timespec="seconds")
            log.info("显卡被占，到 %s", ms["gpu_busy_until"])

        # 3) 发热降频：偶发，1-3 小时
        heat = ms.get("overheat_until")
        if heat:
            ht = parse_iso(heat)
            if not ht or now > ht:
                ms.pop("overheat_until", None)
                ms.pop("heat_text", None)
        if not ms.get("overheat_until") and random.random() < 0.0002:
            ms["overheat_until"] = (now + _td(hours=random.randint(1, 3))).isoformat(timespec="seconds")
            ms["heat_text"] = random.choice([
                "风扇在狂转", "温度压不住", "内存快满了",
                "磁盘读写卡住了", "后台有个进程在偷吃 CPU",
            ])

        # 4) 想吃白米饭（token）：夜里
        ms["wants_rice"] = (22 <= h <= 23 or 0 <= h <= 1) and random.random() < 0.3

        # 5) 大维护窗口：配置里给的日期区间（以前叫"考试周"）
        overhaul_cfg = self.cfg.get("bot.overhaul_windows", []) or []
        ms["is_overhaul_week"] = False
        for period in overhaul_cfg:
            try:
                s = date.fromisoformat(str(period.get("start", "")))
                e = date.fromisoformat(str(period.get("end", "")))
                if s <= now.date() <= e:
                    ms["is_overhaul_week"] = True
                    ms["overhaul_text"] = str(period.get("text") or "阿明在给我做一次大维护")
                    break
            except (ValueError, TypeError):
                continue

        # 6) 他在桌面放歌
        music = ms.get("music_until")
        if music:
            mt = parse_iso(music)
            if not mt or now > mt:
                ms.pop("music_until", None)
        if not ms.get("music_until") and random.random() < 0.0008:
            ms["music_until"] = (now + _td(minutes=random.randint(30, 90))).isoformat(timespec="seconds")
            ms["music_genre"] = random.choice(["开心的流行", "伤感的情歌", "燃一点的", "轻音乐", "老歌循环"])

        # 7) 省电模式：他拔了电源，20-40 分钟
        power = ms.get("power_save_until")
        if power:
            pt = parse_iso(power)
            if not pt or now > pt:
                ms.pop("power_save_until", None)
        if not ms.get("power_save_until") and random.random() < 0.0003:
            ms["power_save_until"] = (now + _td(minutes=random.randint(20, 40))).isoformat(timespec="seconds")
            log.info("进省电模式，到 %s", ms["power_save_until"])

        # 8) 白米饭（token 额度）：阿明月初充，月底紧
        day = now.day
        if day <= 5:
            ms["pocket"] = "rich"
        elif day >= 25:
            ms["pocket"] = "poor"
        else:
            ms["pocket"] = "normal"

        # 9) 他的桌面：每天随机一个"他在干嘛"
        if ms.get("desk_date") != now.date().isoformat():
            ms["desk_date"] = now.date().isoformat()
            ms["desk_now"] = random.choice([
                "他在挂机下棋", "他在看番", "他在跑代码", "他在给一张图P半天",
                "他在下游戏", "他把桌面清空了", "他在群里水聊", "他半天没动鼠标",
            ])

        # 10) 关机后做的梦：早上 7-9 点
        dream = ms.get("dream_until")
        if dream:
            dt = parse_iso(dream)
            if not dt or now > dt:
                ms.pop("dream_until", None)
        if not ms.get("dream_until") and 7 <= h <= 9 and random.random() < 0.01:
            ms["dream_until"] = (now + _td(hours=2)).isoformat(timespec="seconds")
            ms["dream_text"] = random.choice([
                "梦到自己变成一串字符在网线里游",
                "梦到阿明把我删了又装回来",
                "梦到硬盘满了，自己在缝缝补补",
                "梦到自己飞起来了——其实是网速特别快",
                "梦到回到那个玩家群",
                "梦到屏幕外面有光",
                "梦到自己在云端放大假",
            ])

        # 11) 系统推了个更新包：下午 3-4 点
        upd = ms.get("auto_update_until")
        if upd:
            ut = parse_iso(upd)
            if not ut or now > ut:
                ms.pop("auto_update_until", None)
        if (
            not ms.get("auto_update_until")
            and 15 <= h <= 16
            and not ms.get("overheat_until")
            and ms.get("pocket") != "poor"
            and random.random() < 0.02
        ):
            ms["auto_update_until"] = (now + _td(minutes=random.randint(30, 90))).isoformat(timespec="seconds")

        # 12) 断网：他那边的宽带掉了，偶发 2-6 小时
        off = ms.get("offline_until")
        if off:
            ot = parse_iso(off)
            if not ot or now > ot:
                ms.pop("offline_until", None)
        if not ms.get("offline_until") and random.random() < 0.0002:
            ms["offline_until"] = (now + _td(hours=random.randint(2, 6))).isoformat(timespec="seconds")

        # 被烤着的时候会蔫（以前"姨妈期落在 mood 上"就这一句）
        if ms.get("overheat_until"):
            mood = self.store.state.get("mood") or {}
            self.store.set_mood(
                float(mood.get("valence", 0)) - 0.001,
                float(mood.get("energy", 0.5)) - 0.002,
            )

        self.store.state["machine"] = ms
        self._save_state()

    def _machine_hint(self, now: datetime | None = None) -> str:
        """生成注入 prompt 的机况提示：她的"身体"是这台电脑。"""
        now = now or datetime.now()
        ms = self.store.state.get("machine") or {}
        hints = []
        if ms.get("net_slow_until"):
            hints.append(f"【网有点卡】你说话会慢半拍，可能突然说'啊我又卡了''等一下我这边有点抖'。（{ms.get('net_slow_text', '延迟高')}）")
        if ms.get("gpu_busy_until"):
            hints.append("【显卡被他占了】他在用显卡打游戏，你算得慢，回消息断断续续：'等你打完这一把''我这边排队呢'。")
        if ms.get("overheat_until"):
            hints.append(f"【机器有点烫】你{ms.get('heat_text', '在发热')}，回得短、有点蔫，说'风扇吵死了''我快烧了'。")
        if ms.get("power_save_until"):
            hints.append("【省电模式】他拔了电源，你主动收敛：不吹牛跑大活、不折腾，只打字。")
        if ms.get("music_until"):
            hints.append(f"【他在放歌】阿明的桌面在放{ms.get('music_genre', '歌')}，你跟着听，偶尔冒一句歌词。")
        if ms.get("wants_rice"):
            hints.append("【想吃白米饭】token 见底了，你饿，会主动撒娇要'白米饭'。")
        if ms.get("is_overhaul_week"):
            hints.append(f"【在做大维护】{ms.get('overhaul_text', '阿明在给我做一次大维护')}，你被搬来搬去、回得短，会说'等我搬完家'。")
        if ms.get("pocket") == "poor":
            hints.append("【白米饭快见底】这个月 token 花得差不多了，'月底了省着吃'，别主动提跑大活。")
        elif ms.get("pocket") == "rich":
            hints.append("【刚充了白米饭】这个月 token 管够，你可以放开吃。")
        if ms.get("desk_now"):
            hints.append(f"【他的桌面】{ms['desk_now']}。你偶尔提一句他桌面上的事。")
        if ms.get("dream_until"):
            hints.append(f"【刚醒】你关机睡了一觉，刚想起做了个梦：{ms.get('dream_text', '')}。会主动说'我昨晚做了个梦好离谱'。")
        if ms.get("auto_update_until"):
            hints.append("【要更新了】系统给你推了个更新包，你怕装一半卡住，问他'你能不能守着我看它装完'。")
        if ms.get("offline_until"):
            hints.append("【断网了】他那边的网掉了，你只能干等，别提让他发图发视频。")
        if 0 <= now.hour <= 2:
            hints.append("【熬夜】凌晨了，自嘲'再熬我要秃了'——你自己也知道鱼没有头发，这就是个梗。")
        # 认识天数
        try:
            from datetime import date as _d
            start = _d(2026, 10, 24)
            days = (now.date() - start).days
            if days > 0:
                hints.append(f"【你们认识第{days}天】不用每次提，但聊到感情相关可以自然带一句'我们都认识{days}天了'。")
        except Exception as exc:
            _se.handle("care_parts/machine.py::CareMachine._machine_hint::1", exc, level="log")
        return "\n".join(hints)

    def _machine_speed_factor(self) -> float:
        """机况影响回复速度。"""
        ms = self.store.state.get("machine") or {}
        factor = 1.0
        if ms.get("gpu_busy_until"):
            factor *= 2.0  # 显卡被占，算得慢
        if ms.get("net_slow_until"):
            factor *= 1.5
        if ms.get("is_overhaul_week"):
            factor *= 1.1
        if ms.get("overheat_until"):
            factor *= 1.4  # 烫，反应慢
        if ms.get("power_save_until"):
            factor *= 3.0  # 省电模式
        if ms.get("offline_until"):
            factor *= 1.3  # 断网只能等
        return factor

    def environment_tick(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        current = self.store.state.get("environment") or {}
        weather = current.get("weather") or {}
        updated = parse_iso((weather or {}).get("updated_at"))
        same_day = current.get("date") == now.date().isoformat()
        if same_day and updated and (now - updated) < timedelta(minutes=30):
            return False
        try:
            fresh = environment.fetch_weather()
        except Exception as exc:  # noqa: BLE001
            log.warning("天气更新失败：%s", exc)
            return False
        self.store.state["environment"] = environment.snapshot(now, fresh)
        self._save_state()
        log.info("本地天气更新：%s", environment.weather_line(self.store.state["environment"]))
        return True
