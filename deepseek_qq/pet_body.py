# -*- coding: utf-8 -*-
"""大肥鱼的身体协调器：把 dsh-pet 的外形接上“眼、手、边界”。

它不是新的权限系统，所有鼠标/键盘动作仍然走 `PcDesktop` 的
`pc_policy` / `pc_journal`；这里只负责：

- 判断现在是不是“不重要的时候”（人离开、锁屏、敏感窗口、全屏都排除）；
- 把“看屏幕 / 抢鼠标 / 捣乱 / 松手”翻译成真实动作；
- 把动作结果同步给 dsh-pet，让它有表情、位置和气泡。

默认只在“陪”模式：能看、能说、能走，不碰键鼠。
`/附身` 才短时接管鼠标，`/捣乱` 才做小动作；自动捣乱只在主人空闲
超过 `idle_minutes`、不在敏感窗口、不在全屏、不在安静时段时发生。
"""

from __future__ import annotations

import json
import logging
import math
import random
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

try:
    from .screen_observe import SENSITIVE_TITLE as _SCREEN_SENSITIVE
except Exception:  # noqa: BLE001
    _SCREEN_SENSITIVE = ()

DEFAULT_SENSITIVE = tuple(_SCREEN_SENSITIVE) + (
    "pin", "lock screen", "锁屏", "登录", "密码", "支付", "银行",
    "keepass", "1password", "bitwarden", "wallet", "authenticator",
    "微信", "wechat", "qq", "telegram", "discord", "私聊",
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

DEFAULT_KEYBOARD_TARGETS = ("记事本", "notepad", "写字板", "wordpad")


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


class PetBody:
    def __init__(
        self,
        desktop: Any,
        observer: Any,
        cfg: Any,
        data_dir: str | Path,
        pet: Any = None,
        bus_getter: Any = None,
        state_getter: Any = None,
        mood_setter: Any = None,
        state_save: Any = None,
    ) -> None:
        self.desktop = desktop
        self.observer = observer
        self.cfg = cfg
        self.data_dir = Path(data_dir)
        self.pet = pet
        self.bus_getter = bus_getter
        self.state_getter = state_getter
        self.mood_setter = mood_setter
        self.state_save = state_save
        self._mode = "companion"
        self._lease_until = 0.0
        self._last_mischief = 0.0
        self._mischief_times: list[float] = []
        self._last_action = ""
        self._last_thought = ""
        self._last_thought_at = 0.0
        self._last_look = 0.0
        self._last_autonomy = 0.0
        self._autonomy_times: list[float] = []
        self._last_decision: dict[str, Any] = {}
        self._last_position: tuple[float, float] | None = None
        self._walk_seq = 0
        self._was_away = False
        self._last_chat_reaction = 0.0
        self._last_activity_key = ""
        self._last_activity_at = 0.0
        self._last_chat_started = 0.0
        self._visible: bool | None = None
        self._last_emotion_key = ""
        self._last_emotion_at = 0.0
        self._last_activity_anim_at = 0.0
        self._last_pet_at = 0.0
        self._soothe_until = 0.0
        # 抚摸关系记忆：不是一次性 buff，而是跨重启累积的亲密度/次数/连摸。
        self._touch_count = 0
        self._touch_streak = 0
        self._last_touch_at = 0.0
        self._intimacy = 0.0
        # 主动求摸：她不是被动等摸，会按“多久没被摸/亲密度”主动开口，
        # 被回应后额外加一点关系值；没等到就自己回角落，下一次站位更远。
        self._pet_request_open = False
        self._pet_request_open_until = 0.0
        self._last_pet_request_at = 0.0
        self._last_pet_answered_at = 0.0
        self._pet_request_count = 0
        self._pet_request_answered = 0
        self._pet_request_ignored = 0
        self._pet_request_ignored_at = 0.0
        # 冷落记忆：没等到不是只退远，还会记着；下一次被摸先闹一下再软下来。
        self._ignored_streak = 0
        self._sulk_until = 0.0
        self._pet_rect_cache_at = 0.0
        self._pet_rect_cache: tuple[int, int, int, int] | None = None
        self._mouse_down = False
        self._pet_watch_stop = False
        self._anim_lock_priority = 0
        self._anim_lock_until = 0.0
        self._anim_lock_name = ""
        self._raw_pet_play = getattr(self.pet, "play_anim", None) if self.pet is not None else None
        if callable(self._raw_pet_play):
            try:
                self.pet.play_anim = self._gated_pet_play
            except Exception:  # noqa: BLE001
                self._raw_pet_play = None
        self._load_state()
        log.info(
            "身体层装配：模式=%s，鼠标=%s，滚动=%s，键盘=%s，自动捣乱=%s",
            self._mode,
            bool(self._cfg().get("allow_mouse", True)),
            bool(self._cfg().get("allow_scroll", True)),
            bool(self._cfg().get("allow_keyboard", True)),
            bool(self._cfg().get("auto_mischief", True)),
        )
        # 独立桌宠可能比 bot 晚几秒起来；先等一等再回到上次待的位置。
        timer = threading.Timer(4.0, self._restore_position)
        timer.daemon = True
        timer.start()
        # 真实摸头已经由 dsh-pet 内部的点击/长按 IPC 精确上报（source=dsh-pet）；
        # 不再启动屏幕坐标轮询，避免 DPI 坐标偏移和同一次点击被记两次。
        # 老实现 _petting_watch 保留作降级参考，不随默认装配启动。

    # ------------------------------------------------------------------ 配置 / 状态
    def _cfg(self) -> dict[str, Any]:
        try:
            node = self.cfg.get("bot.body", {}) or {}
            return node if isinstance(node, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _bot_cfg(self) -> dict[str, Any]:
        try:
            node = self.cfg.get("bot", {}) or {}
            return node if isinstance(node, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _owner_name(self) -> str:
        """称呼从配置来，不在代码里写死人名；默认用 bot.owner_name（当前是阿明）。"""
        try:
            body = self._cfg()
            name = str(body.get("call_name") or "").strip()
            if not name:
                name = str(self._bot_cfg().get("owner_name") or "").strip()
            return name[:12]
        except Exception:  # noqa: BLE001
            return ""

    def _relationship_stage(self) -> str:
        """三档关系：生疏 / 熟 / 亲近。不是只看次数，也看亲密度。"""
        if self._touch_count >= 3 and self._intimacy >= 0.04:
            if self._intimacy >= 0.38 or self._touch_count >= 20:
                return "close"
            return "familiar"
        if self._intimacy >= 0.20:
            return "familiar"
        return "stranger"

    def _call_name(self) -> str:
        """按关系改称呼：生疏叫主人，熟了叫名字，亲近了叫阿X。"""
        name = self._owner_name()
        stage = self._relationship_stage()
        if not name:
            return "你"
        if stage == "stranger":
            return "主人"
        if stage == "close" and len(name) == 2:
            return "阿" + name[-1]
        return name

    def _distance_mode(self) -> str:
        """关系决定她默认待多远：刚被摸/亲近→靠近手边；被冷落→回角落。"""
        now = time.time()
        # 她主动求摸、却没等到回应：这次冷落优先于“上一次被摸”，先退远一点。
        if (
            self._pet_request_ignored_at
            and now - self._pet_request_ignored_at < 30 * 60
            and self._pet_request_ignored_at >= self._last_touch_at
        ):
            return "far"
        if self._last_touch_at and now - self._last_touch_at < 20 * 60:
            return "near"
        if self._intimacy >= 0.35:
            return "near"
        if self._intimacy < 0.12 and (
            not self._last_touch_at or now - self._last_touch_at > 12 * 3600
        ):
            return "far"
        return "normal"

    def _distance_label(self) -> str:
        return {"near": "靠近手边", "far": "自己在角落"}.get(
            self._distance_mode(), "正常距离"
        )

    def _sulk_active(self, now: float | None = None) -> bool:
        """被冷落后的别扭期；不是惩罚，只是让下一次摸头有“先哼一声”的过程。"""
        current = time.time() if now is None else float(now)
        return bool(self._sulk_until and current < self._sulk_until)

    def _sulk_snapshot(self) -> dict[str, Any]:
        now = time.time()
        active = self._sulk_active(now)
        return {
            "active": active,
            "remaining_ms": max(0, int((self._sulk_until - now) * 1000)) if active else 0,
            "ignored_streak": self._ignored_streak,
        }

    def _apply_ignored_mood(self) -> None:
        """没等到摸头时，情绪轻微往下走，但不做成惩罚式大掉值。"""
        try:
            mood = self._mood()
            v = _as_float(mood.get("valence"), 0.0)
            e = _as_float(mood.get("energy"), 0.55)
            new_v = max(-1.0, min(1.0, v - 0.04))
            new_e = max(0.0, min(1.0, e - 0.01))
            if callable(self.mood_setter):
                self.mood_setter(new_v, new_e)
            else:
                state = self.state_getter() if callable(self.state_getter) else {}
                if isinstance(state, dict):
                    state.setdefault("mood", {}).update(
                        {"valence": round(new_v, 3), "energy": round(new_e, 3)}
                    )
            state = self.state_getter() if callable(self.state_getter) else {}
            if isinstance(state, dict):
                human = state.setdefault("human", {})
                if isinstance(human, dict):
                    old = _as_float(human.get("social_battery"), 0.55)
                    human["social_battery"] = round(max(0.0, min(1.0, old - 0.05)), 3)
            if callable(self.state_save):
                self.state_save()
        except Exception as exc:  # noqa: BLE001
            log.debug("冷落情绪写回失败：%s", exc)

    def _pet_request_snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        open_now = bool(self._pet_request_open and now < self._pet_request_open_until)
        return {
            "open": open_now,
            "remaining_ms": max(0, int((self._pet_request_open_until - now) * 1000)),
            "asked_at": (
                datetime.fromtimestamp(self._last_pet_request_at).isoformat(timespec="seconds")
                if self._last_pet_request_at else ""
            ),
            "count": self._pet_request_count,
            "answered": self._pet_request_answered,
            "ignored": self._pet_request_ignored,
        }

    def enabled(self) -> bool:
        return bool(self._cfg().get("enabled", True))

    def mode(self) -> str:
        if self._lease_until and time.monotonic() > self._lease_until:
            self._mode = "companion"
            self._lease_until = 0.0
        return self._mode

    def _set_mode(self, mode: str, seconds: float = 0.0) -> None:
        self._mode = str(mode or "companion")
        self._lease_until = time.monotonic() + max(0.0, seconds) if seconds else 0.0
        self._save_state()

    def _load_state(self) -> None:
        path = self.data_dir / "body_state.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self._mode = str(data.get("mode") or "companion")
            self._last_mischief = float(data.get("last_mischief") or 0.0)
            pos = data.get("last_position")
            if isinstance(pos, (list, tuple)) and len(pos) >= 2:
                self._last_position = (float(pos[0]), float(pos[1]))
            self._was_away = bool(data.get("was_away", False))
            if "visible" in data:
                self._visible = bool(data.get("visible"))
            self._touch_count = int(data.get("touch_count") or 0)
            self._touch_streak = int(data.get("touch_streak") or 0)
            self._last_touch_at = float(data.get("last_touch_at") or 0.0)
            self._intimacy = max(0.0, min(1.0, float(data.get("intimacy") or 0.0)))
            self._last_pet_request_at = float(data.get("last_pet_request_at") or 0.0)
            self._last_pet_answered_at = float(data.get("last_pet_answered_at") or 0.0)
            self._pet_request_count = int(data.get("pet_request_count") or 0)
            self._pet_request_answered = int(data.get("pet_request_answered") or 0)
            self._pet_request_ignored = int(data.get("pet_request_ignored") or 0)
            self._pet_request_ignored_at = float(data.get("pet_request_ignored_at") or 0.0)
            self._ignored_streak = int(data.get("ignored_streak") or 0)
            self._sulk_until = float(data.get("sulk_until") or 0.0)
            # 求摸窗口是 monotonic，跨重启不恢复；只恢复累计次数和最后时间。
            self._pet_request_open = False
            self._pet_request_open_until = 0.0
        except Exception as exc:  # noqa: BLE001
            _se.handle("pet_body.py::PetBody._load_state::1", exc, level="silent")

    def _save_state(self) -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "mode": self._mode,
                "last_mischief": self._last_mischief,
                "last_position": list(self._last_position) if self._last_position else None,
                "was_away": self._was_away,
                "visible": self._visible,
                "touch_count": self._touch_count,
                "touch_streak": self._touch_streak,
                "last_touch_at": self._last_touch_at,
                "intimacy": round(self._intimacy, 4),
                "last_pet_request_at": self._last_pet_request_at,
                "last_pet_answered_at": self._last_pet_answered_at,
                "pet_request_count": self._pet_request_count,
                "pet_request_answered": self._pet_request_answered,
                "pet_request_ignored": self._pet_request_ignored,
                "pet_request_ignored_at": self._pet_request_ignored_at,
                "ignored_streak": self._ignored_streak,
                "sulk_until": self._sulk_until,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }
            (self.data_dir / "body_state.json").write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except OSError as exc:
            _se.handle("pet_body.py::PetBody._save_state::1", exc, level="silent")

    def _restore_position(self) -> None:
        if not self._last_position or self.pet is None:
            return
        try:
            x, y = self._last_position
            self.pet.position(x, y, mode="line", duration_ms=900)
        except Exception as exc:  # noqa: BLE001
            log.debug("恢复桌宠位置失败：%s", exc)

    def _audit(self, action: str, result: str, detail: str = "") -> None:
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with (self.data_dir / "body.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "at": datetime.now().isoformat(timespec="seconds"),
                    "mode": self._mode,
                    "action": action,
                    "result": result,
                    "detail": detail[:300],
                }, ensure_ascii=False) + "\n")
        except OSError as exc:
            _se.handle("pet_body.py::PetBody._audit::1", exc, level="silent")

    def _emit(self, action: str, summary: str, result: str = "ok") -> None:
        """把身体动作也记进 ActBus；这样她自己的“做过什么”账本里有这一笔，
        dsh-pet 也会收到动作摘要，不需要再单独造一条状态通道。"""
        getter = self.bus_getter
        if not callable(getter):
            return
        try:
            bus = getter()
            if bus is not None:
                bus.emit("body", object=action, result=result,
                         summary=summary[:180], source="pet_body")
        except Exception as exc:  # noqa: BLE001
            log.debug("身体动作没记进 ActBus：%s", exc)

    def _gated_pet_play(self, name: str, **kwargs: Any) -> dict[str, Any]:
        """所有动画请求的统一门：优先级低的不抢当前动作，force 的用户动作例外。"""
        priority = int(kwargs.pop("priority", 5) or 5)
        hold_ms = int(kwargs.pop("hold_ms", 0) or 0)
        force = bool(kwargs.get("force", False))
        now = time.monotonic()
        if not force and now < self._anim_lock_until and priority < self._anim_lock_priority:
            return {
                "ok": True,
                "skipped": "anim-lock",
                "current": self._anim_lock_name,
                "priority": self._anim_lock_priority,
            }
        if not callable(self._raw_pet_play):
            return {"ok": False, "reason": "no-play-anim"}
        out = self._raw_pet_play(name, **kwargs)
        if out.get("ok") and (priority >= self._anim_lock_priority or self._anim_lock_priority == 0):
            self._anim_lock_priority = priority
            self._anim_lock_until = now + max(0.0, hold_ms / 1000.0)
            self._anim_lock_name = name
        return out

    def _play(
        self,
        anim: str,
        *,
        priority: int = 40,
        hold_ms: int = 3500,
        force: bool = False,
        **kwargs: Any,
    ) -> dict[str, Any]:
        if not anim:
            return {"ok": True, "skipped": "empty"}
        if self.pet is None:
            return {"ok": False, "reason": "no-pet"}
        try:
            return self.pet.play_anim(
                anim, priority=priority, hold_ms=hold_ms, force=force, **kwargs
            )
        except TypeError:
            # 兼容测试替身/旧接口：退回到最普通的点播。
            try:
                return self.pet.play_anim(anim, force=force, **kwargs)
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "reason": str(exc)}

    def _say(self, text: str, *, anim: str = "", force: bool = True,
             priority: int = 20, hold_ms: int = 2500) -> None:
        if self.pet is None:
            return
        try:
            self.pet.say(text, duration_ms=6000, force=force)
            if anim:
                self._play(anim, priority=priority, hold_ms=hold_ms, force=force)
        except Exception as exc:  # noqa: BLE001
            log.debug("身体气泡/动画失败：%s", exc)

    # ------------------------------------------------------------------ 位置 / 走动
    def visible(self) -> bool:
        """当前是否显示；以 dsh-pet 的实际 display 为准，桌面开关改了也能看见。"""
        if self.pet is not None:
            try:
                display = self.pet.display()
            except Exception:  # noqa: BLE001
                display = ""
            if display:
                self._visible = display in {"desktop", "both", "web"}
                return bool(self._visible)
        return bool(self._visible)

    def set_visible(self, on: bool) -> dict[str, Any]:
        """桌宠显示开关：关掉只是隐藏窗口，进程和状态都还在，开回来立刻出现。"""
        if self.pet is None:
            return {"ok": False, "error": "桌面身体还没接上"}
        result = self.pet.set_display("desktop" if on else "none")
        if not result.get("ok"):
            return {"ok": False, "error": str(result.get("reason") or "切换失败")}
        self._visible = bool(on)
        self._save_state()
        self._audit("switch", "ok", "visible" if on else "hidden")
        if on:
            # pet-display 只把窗口设成 desktop；有些窗口管理器会把它压在普通窗口下面。
            # 等新 Electron 窗口就绪后原地做一次 position（不动位置），能把窗口提回置顶层。
            time.sleep(1.0)
            try:
                pos = self._last_position or (0.78, 0.18)
                self.pet.position(float(pos[0]), float(pos[1]), mode="line", duration_ms=120)
            except Exception as exc:  # noqa: BLE001
                _se.handle("pet_body.py::PetBody.set_visible::1", exc, level="silent")
            self._say("我出来啦。", anim="点击回应-元气挥手")
            self._emit("switch_on", "桌宠开关打开")
        else:
            self._emit("switch_off", "桌宠开关关掉")
        return {"ok": True, "visible": bool(on),
                "message": "桌宠打开了" if on else "桌宠关掉了，进程还在后台"}

    def place(self, x: float, y: float, *, mode: str = "line", duration_ms: int = 600) -> dict[str, Any]:
        """把桌面这只真的挪到屏幕归一化坐标；mascot 的 x/y 是窗口中心点。"""
        if self.pet is None:
            return {"ok": False, "error": "桌面身体还没接上"}
        try:
            result = self.pet.position(float(x), float(y), mode=mode, duration_ms=duration_ms)
            if not result.get("ok"):
                return {"ok": False, "error": str(result.get("reason") or "挪不动")}
            self._last_position = (float(result.get("x", x)), float(result.get("y", y)))
            self._save_state()
            self._audit("place", "ok", f"{x:.2f},{y:.2f}")
            return {"ok": True, "x": result.get("x", x), "y": result.get("y", y),
                    "message": "挪过去了"}
        except Exception as exc:  # noqa: BLE001
            self._audit("place", "error", str(exc))
            return {"ok": False, "error": f"挪动失败：{exc}"}

    def _walk_to(
        self, x: float, y: float, *, arrive_text: str = "", reason: str = "walk"
    ) -> dict[str, Any]:
        """慢慢走过去：窗口走直线，身体播循环走路动画，到了再切回待机。
        不要用 moves.actions 里的“螃蟹走路”直接点播——那会触发 dsh-pet 自己的随机走位，
        和 /position 的直线目标打架；这里用的是同一个 webm 素材的“慢慢走路”别名。
        """
        if self.pet is None:
            return {"ok": False, "error": "桌面身体还没接上"}
        start = self._last_position or (0.5, 0.5)
        try:
            width, height = self._screen_size()
        except Exception:  # noqa: BLE001
            width, height = 1920, 1080
        dx_px = (float(x) - float(start[0])) * max(1, width)
        dy_px = (float(y) - float(start[1])) * max(1, height)
        distance = math.hypot(dx_px, dy_px)
        # 人走路的速度感：约 140px/s；开心快一点，低落/累慢一点，但不瞬移。
        mood = self._mood()
        v = _as_float(mood.get("valence"), 0.0)
        e = _as_float(mood.get("energy"), 0.55)
        speed = 140.0
        if v >= 0.35 and e >= 0.55:
            speed = 175.0
        elif v <= -0.15 or e < 0.35:
            speed = 95.0
        duration_ms = int(max(2200, min(6000, distance / speed * 1000)))
        facing = "left" if float(x) < float(start[0]) else "right"
        self._walk_seq += 1
        seq = self._walk_seq
        try:
            self._play("慢慢走路", facing=facing, priority=100, hold_ms=duration_ms + 800, force=True)
        except Exception as exc:  # noqa: BLE001
            log.debug("走路动画没点起来：%s", exc)
        result = self.place(x, y, mode="line", duration_ms=duration_ms)
        if not result.get("ok"):
            self._walk_seq += 1
            return result
        threading.Thread(
            target=self._walk_until_arrive,
            args=(seq, duration_ms, facing, x, y, arrive_text),
            daemon=True,
        ).start()
        return {
            "ok": True,
            "x": result.get("x", x),
            "y": result.get("y", y),
            "duration_ms": duration_ms,
            "message": "我慢慢走过去",
            "reason": reason,
        }

    def _walk_until_arrive(
        self, seq: int, duration_ms: int, facing: str,
        x: float, y: float, arrive_text: str,
    ) -> None:
        """走的过程中续播走路动画；到点后精确落位、切待机、再说一句。"""
        deadline = time.monotonic() + max(0.1, duration_ms / 1000.0)
        next_anim = time.monotonic()
        while seq == self._walk_seq and time.monotonic() < deadline:
            now = time.monotonic()
            if now >= next_anim:
                try:
                    self._play("慢慢走路", facing=facing, priority=100, hold_ms=1500, force=True)
                except Exception as exc:  # noqa: BLE001
                    log.debug("走路动画续播失败：%s", exc)
                next_anim = now + 1.35
            time.sleep(min(0.25, max(0.05, deadline - now)))
        if seq != self._walk_seq or self.pet is None:
            return
        try:
            self.pet.position(float(x), float(y), mode="line", duration_ms=0)
            self._play("待机呼吸休闲", priority=80, hold_ms=3000, force=True)
        except Exception as exc:  # noqa: BLE001
            log.debug("走路落位/待机失败：%s", exc)
        self._last_position = (float(x), float(y))
        self._save_state()
        if arrive_text:
            self._say(arrive_text, anim="点击回应-元气挥手")
        self._emit("walk", f"走到 {x:.2f},{y:.2f}")

    def come_here(self) -> dict[str, Any]:
        """走到鼠标附近；只走窗口，不碰键鼠。"""
        try:
            import pyautogui
            pos = pyautogui.position()
            width, height = self._screen_size()
            x = min(0.62, max(0.18, float(pos.x) / max(1, width)))
            y = min(0.68, max(0.18, float(pos.y) / max(1, height)))
        except Exception:  # noqa: BLE001
            x, y = 0.5, 0.45
        result = self._walk_to(x, y, arrive_text="我挪到你手边了。", reason="come")
        if result.get("ok"):
            self._emit("come_here", f"慢慢走到鼠标附近（{x:.2f},{y:.2f}）")
            result["message"] = "我慢慢走到你手边了"
        return result

    def go_corner(self) -> dict[str, Any]:
        """回到屏幕右上角待着，不挡正在做的事。"""
        result = self._walk_to(0.78, 0.18, arrive_text="我回角落待着，不挡你。", reason="corner")
        if result.get("ok"):
            self._emit("go_corner", "慢慢走回屏幕角落")
            result["message"] = "我慢慢走回角落"
        return result

    def _wander_spots(self) -> tuple[tuple[float, float], ...]:
        """关系影响站位：亲近时挑手边，被冷落时挑角落，普通时在中间。"""
        mode = self._distance_mode()
        if mode == "near":
            return ((0.36, 0.58), (0.44, 0.55), (0.50, 0.46), (0.30, 0.64), (0.56, 0.50))
        if mode == "far":
            return ((0.78, 0.18), (0.70, 0.24), (0.82, 0.30), (0.74, 0.16))
        return ((0.30, 0.22), (0.42, 0.62), (0.62, 0.30), (0.24, 0.48), (0.56, 0.52))

    def wander(self, *, announce: bool = False) -> dict[str, Any]:
        """自主换一个位置；也走慢走，不直接瞬移。"""
        spots = self._wander_spots()
        x, y = random.choice(spots)
        result = self._walk_to(
            x, y,
            arrive_text="换个地方待着。" if announce else "",
            reason="wander",
        )
        return result

    def status(self) -> dict[str, Any]:
        cfg = self._cfg()
        return {
            "ok": self.enabled(),
            "mode": self.mode(),
            "lease_seconds": max(0, int(self._lease_until - time.monotonic())) if self._lease_until else 0,
            "allow_mouse": bool(cfg.get("allow_mouse", True)),
            "allow_scroll": bool(cfg.get("allow_scroll", True)),
            "allow_keyboard": bool(cfg.get("allow_keyboard", True)),
            "auto_mischief": bool(cfg.get("auto_mischief", True)),
            "idle_seconds": int(self._idle_seconds()),
            "active": self._active_title(),
            "keyboard_targets": list(cfg.get("keyboard_targets") or DEFAULT_KEYBOARD_TARGETS),
        }

    def describe(self) -> str:
        st = self.status()
        mode_cn = {
            "calm": "乖", "companion": "陪", "possess": "附身",
            "mischief": "捣乱", "sleep": "睡",
        }.get(st["mode"], st["mode"])
        lines = [
            f"身体：{mode_cn}；鼠标 {'开' if st['allow_mouse'] else '关'}，"
            f"滚动 {'开' if st['allow_scroll'] else '关'}，"
            f"键盘 {'开' if st['allow_keyboard'] else '关'}；"
            f"自动捣乱 {'开' if st['auto_mischief'] else '关'}。",
            f"当前前台：{st['active'] or '（无）'}；人离开 {st['idle_seconds']} 秒。",
        ]
        if st["lease_seconds"]:
            lines.append(f"本次附身还剩 {st['lease_seconds']} 秒。")
        mood = self._mood()
        if mood:
            lines.append(
                "她现在：%s；精力 %.2f，社交电量 %.2f。"
                % (mood.get("label") or "普通", float(mood.get("energy") or 0),
                   float(mood.get("social_battery") or 0))
            )
        if self._last_thought:
            lines.append(f"刚才的念头：{self._last_thought[:80]}")
        if self._last_decision:
            lines.append(
                "上次自主决定：%s（%s）"
                % (self._last_decision.get("chosen") or "无", self._last_decision.get("why") or "")
            )
        return "\n".join(lines)

    def _mood(self) -> dict[str, Any]:
        """读同一份 store.state：情绪/精力/社交电量，不另造一套。"""
        try:
            state = self.state_getter() if callable(self.state_getter) else {}
            if not isinstance(state, dict):
                state = {}
            mood = state.get("mood") if isinstance(state.get("mood"), dict) else {}
            human = state.get("human") if isinstance(state.get("human"), dict) else {}
            return {
                "label": str(mood.get("label") or ""),
                "valence": _as_float(mood.get("valence"), 0.0),
                "energy": _as_float(mood.get("energy"), 0.55),
                "social_battery": _as_float(human.get("social_battery"), 0.55),
            }
        except Exception:  # noqa: BLE001
            return {}

    def chat_replied(self, text: str) -> None:
        """她刚在 QQ/群里回完一句，桌面身体跟着动一下；不重复气泡。"""
        if not self.enabled() or self.pet is None:
            return
        if getattr(self.pet, "_game_active", False):
            return
        now = time.monotonic()
        if now - self._last_chat_reaction < 15.0:
            return
        self._last_chat_reaction = now
        try:
            self._play("点击回应-开心跃动", priority=60, hold_ms=4000)
            self._last_activity_anim_at = now
        except Exception as exc:  # noqa: BLE001
            log.debug("聊天回应动画失败：%s", exc)
        self._audit("chat_replied", "ok", str(text or "")[:80])

    def chat_started(self) -> None:
        """收到消息、开始想怎么回时，桌面身体先进入“在琢磨”的样子。"""
        if not self.enabled() or self.pet is None or self._game_active():
            return
        now = time.monotonic()
        if now - self._last_chat_started < 10.0:
            return
        self._last_chat_started = now
        try:
            self._play("深度思考碎碎念", priority=60, hold_ms=4000)
            self._last_activity_anim_at = now
        except Exception as exc:  # noqa: BLE001
            log.debug("聊天开始动画失败：%s", exc)

    def _game_active(self) -> bool:
        return bool(getattr(self.pet, "_game_active", False)) if self.pet is not None else False

    def sync_activity(self) -> None:
        """把 store 里“她现在在干嘛”同步成桌面身体的一个动作。
        只点动画，不抢气泡；气泡归 Mind/ActBus，避免三套话一起说。"""
        if not self.enabled() or self.pet is None or self.mode() == "sleep":
            return
        if self._game_active():
            return
        try:
            state = self.state_getter() if callable(self.state_getter) else {}
            activity = state.get("activity") if isinstance(state, dict) else {}
            activity = activity if isinstance(activity, dict) else {}
            kind = str(activity.get("kind") or "").lower()
            label = str(activity.get("label") or "")
            ts = str(activity.get("ts") or "")
            key = f"{kind}|{label}|{ts}"
            if not kind or key == self._last_activity_key:
                return
            self._last_activity_key = key
            # 只在“刚发生”的活动上做动作；开机时读到几小时前的旧活动不表演。
            age = 99999
            try:
                from datetime import datetime as _dt
                age = (datetime.now() - _dt.fromisoformat(ts)).total_seconds()
            except Exception as exc:  # noqa: BLE001
                _se.handle("pet_body.py::PetBody.sync_activity::1", exc, level="silent")
            if age > 300:
                return
            anim = {
                "idle": "待机呼吸休闲",
                "sleeping": "原地小憩沉眠",
                "sleep": "原地小憩沉眠",
                "waking": "点击回应-元气挥手",
                "chat": "点击回应-元气挥手",
                "work": "工作状态-忙碌点按",
                "code": "写代码",
                "build": "工作状态-忙碌点按",
                "review": "工作状态-清点归档",
                "self_dev": "工作状态-思考冒泡",
                "skill": "工作状态-忙碌点按",
                "learn": "轻快记录",
                "study": "轻快记录",
                "read": "轻快记录",
                "write": "轻快记录",
                "diary": "照镜子",
                "memory": "深度思考碎碎念",
                "research": "工作状态-思考冒泡",
                "post": "轻快记录",
                "draw": "凭空生花",
                "think": "深度思考碎碎念",
                "game": "玩游戏气急败坏",
                "play": "点击回应-开心跃动",
                "eat": "大口吃零食",
                "drink": "大口吃零食",
                "social": "点击回应-元气挥手",
                "visit": "点击回应-元气挥手",
                "message": "点击回应-元气挥手",
                "qzone": "照镜子",
                "moment": "点击回应-开心跃动",
                "success": "工作状态-雀跃庆祝",
                "error": "工作状态-垂头叹气冒汗",
            }.get(kind)
            if anim:
                self._play(anim, priority=50, hold_ms=4000)
                self._last_activity_anim_at = time.monotonic()
                self._audit("sync_activity", "ok", f"{kind}:{label}")
        except Exception as exc:  # noqa: BLE001
            log.debug("同步当前活动失败：%s", exc)

    def _emotion_anim(self, mood: dict[str, Any]) -> str:
        """情绪 -> 动画。先照顾强烈情绪，再照顾精力/社交电量。"""
        label = str(mood.get("label") or "")
        v = _as_float(mood.get("valence"), 0.0)
        e = _as_float(mood.get("energy"), 0.55)
        social = _as_float(mood.get("social_battery"), 0.55)
        if any(word in label for word in ("烦躁", "生气", "恼", "火大", "气死")):
            return "点击回应-傲娇生气"
        if any(word in label for word in ("低落", "难过", "委屈", "有点闷", "丧", "心疼")):
            return "工作状态-垂头叹气冒汗"
        if any(word in label for word in ("困", "累", "疲", "懒", "想睡")) or e < 0.30:
            return "哈欠连天"
        if any(word in label for word in ("害羞", "心动", "亲近", "喜欢", "软")):
            return "点击回应-害羞惊讶"
        if v >= 0.35 and e >= 0.55:
            return "工作状态-雀跃庆祝"
        if v >= 0.15:
            return "点击回应-开心跃动"
        if social < 0.20:
            return "原地小憩沉眠"
        return ""

    def sync_emotion(self, force: bool = False) -> None:
        """把 store 里的表情/精力真的演出来；活动动画优先，情绪不抢它的戏。"""
        if not self.enabled() or self.pet is None or self.mode() == "sleep":
            return
        if self._game_active():
            return
        now = time.monotonic()
        if not force and now < self._soothe_until:
            return
        if not force and now - self._last_activity_anim_at < 12.0:
            return
        try:
            mood = self._mood()
            if not mood:
                return
            key = "%s|%.1f|%.1f|%.1f" % (
                mood.get("label") or "",
                _as_float(mood.get("valence"), 0.0),
                _as_float(mood.get("energy"), 0.55),
                _as_float(mood.get("social_battery"), 0.55),
            )
            if not force and key == self._last_emotion_key and now - self._last_emotion_at < 180.0:
                return
            anim = self._emotion_anim(mood)
            if not anim:
                self._last_emotion_key = key
                return
            self._last_emotion_key = key
            self._last_emotion_at = now
            self._play(anim, priority=40, hold_ms=6000)
            self._audit("sync_emotion", "ok", f"{mood.get('label')}:{anim}")
        except Exception as exc:  # noqa: BLE001
            log.debug("同步情绪失败：%s", exc)

    def _pet_radius(self) -> float:
        """手指落在身体附近才算摸头；dsh-pet 的 position 是身体中心。"""
        try:
            cfg = self._cfg()
            return max(70.0, min(180.0, float(cfg.get("pet_radius", 120))))
        except Exception:  # noqa: BLE001
            return 120.0

    def _pet_window_rect(self) -> tuple[int, int, int, int] | None:
        """真实窗口矩形；比 API 的归一化位置可靠，兼容 dsh-pet 的边距/气泡偏移。"""
        now = time.monotonic()
        if now - self._pet_rect_cache_at < 1.0:
            return self._pet_rect_cache
        self._pet_rect_cache_at = now
        try:
            import pygetwindow as gw
            for win in gw.getWindowsWithTitle("dsh-pet 桌宠"):
                if getattr(win, "visible", False) and int(win.width) > 100:
                    self._pet_rect_cache = (
                        int(win.left), int(win.top), int(win.width), int(win.height)
                    )
                    return self._pet_rect_cache
        except Exception as exc:  # noqa: BLE001
            _se.handle("pet_body.py::PetBody._pet_window_rect::1", exc, level="silent")
        self._pet_rect_cache = None
        return None

    def pet_head(self, source: str = "hand", kind: str = "tap", duration_ms: int = 0) -> dict[str, Any]:
        """被摸头：反馈一个害羞/开心的动作，并把负面情绪往回收一点。"""
        if not self.enabled() or self.pet is None:
            return {"ok": False, "error": "桌面身体还没接上"}
        if self.mode() == "sleep":
            return {"ok": False, "error": "她正在睡，先别摸"}
        long_touch = str(kind or "").lower() == "hold" or int(duration_ms or 0) >= 350
        now = time.monotonic()
        if now - self._last_pet_at < 1.0:
            return {"ok": True, "skipped": "cooldown"}
        self._last_pet_at = now
        self._soothe_until = now + 25.0
        wall_now = time.time()
        answered_request = bool(
            self._pet_request_open and now < self._pet_request_open_until
        )
        sulk_was_active = self._sulk_active(wall_now)
        ignored_streak_was = self._ignored_streak
        if self._pet_request_open:
            self._pet_request_open = False
            self._pet_request_open_until = 0.0
            if answered_request:
                self._pet_request_answered += 1
                self._last_pet_answered_at = wall_now
            else:
                # 窗口过期后才来摸：算“没等到”，但这次摸头仍然会把她哄回来。
                self._pet_request_ignored += 1
                self._pet_request_ignored_at = wall_now
                self._ignored_streak += 1
                self._sulk_until = wall_now + 20 * 60
                sulk_was_active = True
                ignored_streak_was = self._ignored_streak
        mood = self._mood()
        label = str(mood.get("label") or "")
        v = _as_float(mood.get("valence"), 0.0)
        e = _as_float(mood.get("energy"), 0.55)
        negative = v < 0.0 or any(word in label for word in ("烦", "低落", "闷", "委屈", "累", "生气"))
        delta = 0.08 if negative else 0.035
        if long_touch:
            delta += 0.012
        if answered_request:
            delta += 0.006
        if sulk_was_active:
            delta += 0.006
        new_v = max(-1.0, min(1.0, v + delta))
        new_e = max(0.0, min(1.0, e + (0.02 if e < 0.65 else 0.005)))
        # 关系记忆：连续摸、累计次数、亲密度都落到 body_state.json，重启后还在。
        gap = wall_now - self._last_touch_at if self._last_touch_at else 1e9
        self._touch_streak = self._touch_streak + 1 if gap <= 90.0 else 1
        self._last_touch_at = wall_now
        self._touch_count += 1
        gain = 0.022 if negative else 0.010
        if long_touch:
            gain += 0.008
        if answered_request:
            gain += 0.006
        if sulk_was_active:
            gain += 0.004
        self._intimacy = max(0.0, min(1.0, self._intimacy + gain * (1.0 - self._intimacy * 0.55)))
        # 被摸一下就缓过来；冷落次数清零，但这次“先哼一声”的账已经记在下面。
        self._sulk_until = 0.0
        self._ignored_streak = 0
        try:
            if callable(self.mood_setter):
                self.mood_setter(new_v, new_e)
            else:
                state = self.state_getter() if callable(self.state_getter) else {}
                if isinstance(state, dict):
                    state.setdefault("mood", {}).update(
                        {"valence": round(new_v, 3), "energy": round(new_e, 3)}
                    )
            # 被摸也会补一点社交电量；这是“被看见”的即时反馈。
            state = self.state_getter() if callable(self.state_getter) else {}
            if isinstance(state, dict):
                human = state.setdefault("human", {})
                if isinstance(human, dict):
                    old = _as_float(human.get("social_battery"), 0.55)
                    human["social_battery"] = round(max(0.0, min(1.0, old + 0.05)), 3)
            if callable(self.state_save):
                self.state_save()
        except Exception as exc:  # noqa: BLE001
            log.debug("摸头写回情绪失败：%s", exc)
        self._save_state()
        anim = "点击回应-害羞惊讶" if negative else "点击回应-挠痒咯咯笑"
        if not negative and e < 0.40:
            anim = "点击回应-开心跃动"
        call = self._call_name()
        if answered_request:
            if sulk_was_active:
                line = "你来了…我还以为你忘了。"
            elif self._intimacy >= 0.45:
                line = f"{call}…嗯，等到你了。"
            elif self._intimacy >= 0.12:
                line = "你来了。手再放一会儿。"
            else:
                line = "你真的摸我了…"
        elif sulk_was_active:
            if ignored_streak_was >= 3:
                line = "哼…你都已经好几次没理我了。"
            else:
                line = "哼…你终于来了。"
        elif ignored_streak_was:
            line = "你终于来了。"
        elif self._intimacy >= 0.65 and self._touch_streak >= 3:
            line = f"{call}…手放这儿…再待一会儿。"
        elif long_touch and self._intimacy >= 0.45:
            line = "手别拿开…这样就好。"
        elif self._intimacy >= 0.40:
            line = f"{call}，你今天又来看我了。"
        elif negative:
            line = random.choice(("唔…再摸一下。", "别急，我在这儿。", "好啦，被你摸顺毛了。"))
        else:
            line = random.choice(
                ("唔…再摸一下。", "被摸头了，舒服一点。", "别摸太久，头发会乱。", "好啦，我在。")
            )
        try:
            self._say(line, anim=anim, priority=100, hold_ms=6000, force=True)
        except Exception as exc:  # noqa: BLE001
            log.debug("摸头反馈动画失败：%s", exc)
        self._last_activity_anim_at = now
        self._audit("pet_head", "ok", f"{source}:{label}->{new_v:.2f},i={self._intimacy:.2f},n={self._touch_count},k={kind},req={int(answered_request)},sulk={int(sulk_was_active)}")
        self._emit("petting", f"被{source}摸头，情绪从{label or '普通'}往上走", "ok")
        fresh = self._mood()
        return {
            "ok": True,
            "message": line,
            "anim": anim,
            "mood": {
                "label": fresh.get("label") or label,
                "valence": round(_as_float(fresh.get("valence"), new_v), 3),
                "energy": round(_as_float(fresh.get("energy"), new_e), 3),
            },
            "relationship": {
                "intimacy": round(self._intimacy, 3),
                "touches": self._touch_count,
                "streak": self._touch_streak,
                "stage": self._relationship_stage(),
                "call_name": self._call_name(),
                "distance": self._distance_mode(),
                "distance_label": self._distance_label(),
                "pet_requests": self._pet_request_count,
                "pet_answered": self._pet_request_answered,
                "pet_ignored": self._pet_request_ignored,
                "ignored_streak": self._ignored_streak,
                "sulk": self._sulk_snapshot(),
            },
            "pet_request": self._pet_request_snapshot(),
            "answered_request": answered_request,
            "sulk_recovered": bool(sulk_was_active or ignored_streak_was),
            "touch": {"kind": "hold" if long_touch else "tap", "duration_ms": int(duration_ms or 0)},
            "soothed": negative,
        }

    def _close_pet_request(self, *, announce: bool) -> bool:
        """求摸窗口过期：记一次没等到；如果她还在桌面上，就自己走回角落。"""
        if not self._pet_request_open:
            return False
        self._pet_request_open = False
        self._pet_request_open_until = 0.0
        self._pet_request_ignored += 1
        self._pet_request_ignored_at = time.time()
        self._ignored_streak += 1
        self._sulk_until = self._pet_request_ignored_at + 20 * 60
        self._apply_ignored_mood()
        self._save_state()
        self._audit("pet_request_ignored", "ok", f"等了一会儿没等到摸头，冷落连击={self._ignored_streak}")
        self._emit("pet_request_ignored", "主动求摸没等到回应，先回角落")
        if not announce or not self.enabled() or self.pet is None or not self.visible():
            return False
        if not self._safe_context()[0]:
            return False
        try:
            self._walk_to(
                0.78, 0.18,
                arrive_text="没等到你…我先回角落。",
                reason="pet_request_ignored",
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("求摸没等到、回角落失败：%s", exc)
        return True

    def maybe_ask_for_pet(self, *, force: bool = False, reason: str = "auto") -> dict[str, Any]:
        """主动求摸：不是随机撒娇，而是按“多久没被摸 + 亲密度 + 社交电量”开窗口。
        她慢慢走到鼠标附近、开口问；90 秒内被摸算回应，没等到就回角落。
        """
        if not self.enabled() or self.pet is None:
            return {"ok": False, "skipped": "no-body"}
        if self.mode() == "sleep":
            return {"ok": False, "skipped": "sleep"}
        if not self.visible():
            return {"ok": True, "skipped": "hidden"}
        now = time.monotonic()
        wall = time.time()
        if self._pet_request_open:
            if now < self._pet_request_open_until:
                return {"ok": True, "skipped": "already-asking",
                        "pet_request": self._pet_request_snapshot()}
            handled = self._close_pet_request(announce=not force)
            if handled and not force:
                return {"ok": True, "handled": True, "skipped": "ignored-request",
                        "pet_request": self._pet_request_snapshot()}
        if not force:
            cfg = self._cfg()
            if self._sulk_active():
                return {"ok": True, "skipped": "sulking",
                        "sulk": self._sulk_snapshot()}
            cooldown = max(15, _as_int(cfg.get("pet_request_cooldown_min"), 30)) * 60
            if self._last_pet_request_at and wall - self._last_pet_request_at < cooldown:
                return {"ok": True, "skipped": "cooldown"}
            if self._last_pet_answered_at and wall - self._last_pet_answered_at < 8 * 60:
                return {"ok": True, "skipped": "just-answered"}
            if not self._safe_context()[0]:
                return {"ok": True, "skipped": "unsafe-context"}
            if self._idle_seconds() > 20 * 60:
                return {"ok": True, "skipped": "user-away"}
            stage = self._relationship_stage()
            threshold = {"close": 12 * 60, "familiar": 25 * 60}.get(stage, 45 * 60)
            mood = self._mood()
            if _as_float(mood.get("social_battery"), 0.55) < 0.35:
                threshold = min(threshold, 10 * 60)
            if self._last_touch_at and wall - self._last_touch_at < threshold:
                return {"ok": True, "skipped": "recently-touched",
                        "need_after_sec": int(threshold - (wall - self._last_touch_at))}
            chance = 0.78 if stage == "close" else 0.68
            if random.random() > chance:
                return {"ok": True, "skipped": "chance"}

        # 开窗口
        self._pet_request_open = True
        self._pet_request_open_until = now + max(30, _as_int(
            self._cfg().get("pet_request_window_sec"), 90))
        self._last_pet_request_at = wall
        self._pet_request_count += 1
        self._last_autonomy = wall
        self._autonomy_times.append(wall)
        self._save_state()

        mood = self._mood()
        stage = self._relationship_stage()
        name = self._call_name()
        negative = _as_float(mood.get("valence"), 0.0) < -0.1
        if negative:
            line = random.choice(("今天有点闷…能摸摸我吗？", "不用说话，手放一下就好。"))
            anim = "垂头叹气冒汗"
        elif self._sulk_active() and self._ignored_streak:
            line = random.choice((f"{name}…你终于想起我了。", f"{name}…这次别又让我等。"))
            anim = "点击回应-害羞惊讶"
        elif stage == "close":
            line = random.choice((f"{name}，过来。手放这儿。", "你都不摸我了…过来一点。"))
            anim = "点击回应-害羞惊讶"
        elif stage == "familiar":
            line = random.choice((f"{name}，手借我一下下。", "忙完了吗？摸我一下。"))
            anim = "点击回应-元气挥手"
        else:
            line = random.choice(("那个…你忙完了，能摸我一下吗？", "就一下，摸摸头。"))
            anim = "点击回应-元气挥手"

        walked = False
        try:
            import pyautogui
            pos = pyautogui.position()
            width, height = self._screen_size()
            x = min(0.62, max(0.18, float(pos.x) / max(1, width)))
            y = min(0.68, max(0.18, float(pos.y) / max(1, height)))
            start = self._last_position or (0.5, 0.5)
            dist = math.hypot((x - start[0]) * width, (y - start[1]) * height)
            if dist > 120:
                walked = True
                result = self._walk_to(x, y, arrive_text=line, reason=reason)
                result["asked"] = True
                result["pet_request"] = self._pet_request_snapshot()
                result["message"] = line
                result["sulk"] = self._sulk_snapshot()
                self._audit("ask_pet", "ok", f"walk:{x:.2f},{y:.2f}:{line}")
                self._emit("ask_pet", f"主动求摸，走向鼠标：{line}")
                return result
        except Exception as exc:  # noqa: BLE001
            log.debug("求摸走位失败，改为原地开口：%s", exc)
        try:
            self._say(line, anim=anim, priority=70, hold_ms=6000, force=True)
        except Exception as exc:  # noqa: BLE001
            log.debug("求摸开口失败：%s", exc)
        self._audit("ask_pet", "ok", f"say:{line}")
        self._emit("ask_pet", f"主动求摸：{line}")
        return {
            "ok": True,
            "asked": True,
            "walked": walked,
            "message": line,
            "anim": anim,
            "pet_request": self._pet_request_snapshot(),
            "sulk": self._sulk_snapshot(),
        }

    def _petting_watch(self) -> None:
        """桌面上的真实摸头：只在身体附近按下左键时触发，不拦 dsh-pet 自己的点击。"""
        try:
            import ctypes
            user32 = ctypes.windll.user32
            try:
                import pyautogui
            except Exception:  # noqa: BLE001
                log.debug("pyautogui 不可用，摸头watch关闭")
                return
        except Exception:  # noqa: BLE001
            return
        while not self._pet_watch_stop:
            try:
                time.sleep(0.05)
                if not self.enabled() or self._visible is False:
                    continue
                down = bool(user32.GetAsyncKeyState(0x01) & 0x8000)
                if down and not self._mouse_down:
                    self._mouse_down = True
                    x, y = pyautogui.position()
                    rect = self._pet_window_rect()
                    if rect:
                        left, top, width, height = rect
                        inside = left <= x <= left + width and top <= y <= top + height
                    else:
                        inside = False
                        if self._last_position:
                            sw, sh = pyautogui.size()
                            cx, cy = self._last_position[0] * sw, self._last_position[1] * sh
                            inside = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5 <= self._pet_radius()
                    if inside:
                        self.pet_head(source="mouse")
                elif not down:
                    self._mouse_down = False
            except Exception as exc:  # noqa: BLE001
                log.debug("摸头watch异常：%s", exc)
                time.sleep(1.0)

    def presence(self) -> dict[str, Any]:
        """给 QQ/面板看的统一状态：身体、活动、情绪、念头、决策、位置在同一个快照里。"""
        state = self.state_getter() if callable(self.state_getter) else {}
        state = state if isinstance(state, dict) else {}
        activity = state.get("activity") if isinstance(state.get("activity"), dict) else {}
        mood = self._mood()
        return {
            "ok": True,
            "mode": self.mode(),
            "position": list(self._last_position) if self._last_position else None,
            "activity": {
                "kind": str(activity.get("kind") or ""),
                "label": str(activity.get("label") or ""),
                "place": str(activity.get("place") or ""),
                "at": str(activity.get("ts") or ""),
            },
            "mood": mood,
            "thought": self._last_thought[:120],
            "anim": {
                "gate": bool(self._raw_pet_play),
                "name": self._anim_lock_name,
                "priority": self._anim_lock_priority,
                "remaining_ms": max(0, int((self._anim_lock_until - time.monotonic()) * 1000)),
            },
            "last_decision": self._last_decision,
            "relationship": {
                "intimacy": round(self._intimacy, 3),
                "touches": self._touch_count,
                "streak": self._touch_streak,
                "stage": self._relationship_stage(),
                "call_name": self._call_name(),
                "distance": self._distance_mode(),
                "distance_label": self._distance_label(),
                "pet_requests": self._pet_request_count,
                "pet_answered": self._pet_request_answered,
                "pet_ignored": self._pet_request_ignored,
                "ignored_streak": self._ignored_streak,
                "sulk": self._sulk_snapshot(),
                "last_touch_at": (
                    datetime.fromtimestamp(self._last_touch_at).isoformat(timespec="seconds")
                    if self._last_touch_at else ""
                ),
            },
            "pet_request": self._pet_request_snapshot(),
            "idle_seconds": int(self._idle_seconds()),
            "active_window": self._active_title(),
            "game_active": self._game_active(),
            "desktop_connected": bool(getattr(self.pet, "_base_url", None)) if self.pet is not None else False,
            "visible": self.visible(),
        }

    def presence_text(self) -> str:
        """给 /桌宠 用的一屏摘要，不堆 JSON。"""
        p = self.presence()
        mode_cn = {"companion": "陪", "possess": "附身", "mischief": "捣乱", "sleep": "睡"}.get(
            p.get("mode"), str(p.get("mode") or "?")
        )
        act = p.get("activity") or {}
        mood = p.get("mood") or {}
        pos = p.get("position")
        shown = "已显示" if p.get("visible") else "已隐藏"
        lines = [
            f"大肥鱼现在：{mode_cn}；桌面身体{'已连' if p.get('desktop_connected') else '没连'}、{shown}；"
            f"位置 {pos[0]:.2f},{pos[1]:.2f}。" if pos else
            f"大肥鱼现在：{mode_cn}；桌面身体{'已连' if p.get('desktop_connected') else '没连'}、{shown}。",
            f"当前活动：{act.get('label') or '没写'}（{act.get('kind') or 'idle'}）。",
        ]
        if mood:
            lines.append(
                "情绪：%s；精力 %.2f，社交电量 %.2f。"
                % (mood.get("label") or "普通", float(mood.get("energy") or 0),
                   float(mood.get("social_battery") or 0))
            )
        rel = p.get("relationship") or {}
        if rel:
            lines.append(
                "关系：亲密度 %.2f，被摸 %d 次，当前连摸 %d 下；称呼「%s」，距离：%s。"
                % (float(rel.get("intimacy") or 0), int(rel.get("touches") or 0),
                   int(rel.get("streak") or 0), str(rel.get("call_name") or "你"),
                   str(rel.get("distance_label") or "正常距离"))
            )
            req = p.get("pet_request") or {}
            lines.append(
                "主动求摸：%s；问过 %d 次，被回应 %d 次，没等到 %d 次。"
                % ("正在等你摸" if req.get("open") else "这会儿没在求摸",
                   int(req.get("count") or 0), int(req.get("answered") or 0),
                   int(req.get("ignored") or 0))
            )
            sulk = rel.get("sulk") or {}
            if sulk.get("active"):
                lines.append(
                    "冷落记忆：还在闹别扭，约 %d 分钟后缓。"
                    % max(1, int(int(sulk.get("remaining_ms") or 0) / 60000))
                )
            elif int(rel.get("ignored_streak") or 0):
                lines.append(
                    "冷落记忆：记着 %d 次没等到，已经缓过来。"
                    % int(rel.get("ignored_streak") or 0)
                )
        if p.get("thought"):
            lines.append(f"刚才念头：{p['thought'][:70]}")
        anim = p.get("anim") or {}
        if anim.get("name"):
            lines.append(
                "正在做：%s（优先级 %s，还剩 %.1f 秒）"
                % (anim.get("name"), anim.get("priority") or 0,
                   float(anim.get("remaining_ms") or 0) / 1000.0)
            )
        decision = p.get("last_decision") or {}
        if decision:
            lines.append(f"上次自主决定：{decision.get('chosen') or '无'}（{decision.get('why') or ''}）")
        return "\n".join(lines)

    def observe_thought(self, thought: str, *, mood: str = "") -> None:
        """Mind 每拍把新念头递过来；身体用这个决定要不要凑近/说话/安静。"""
        text = str(thought or "").strip()
        if not text:
            return
        self._last_thought = text[:240]
        self._last_thought_at = time.time()

    def recent_decisions(self, limit: int = 6) -> list[dict[str, Any]]:
        path = self.data_dir / "body_decisions.jsonl"
        try:
            rows: list[dict[str, Any]] = []
            with path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    try:
                        rows.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
            return rows[-max(1, int(limit)):]
        except OSError:
            return []

    def decisions_text(self, limit: int = 8) -> str:
        rows = self.recent_decisions(limit)
        if not rows:
            return "她还没自己做过决定。等下一次空闲时，她会按情绪和窗口自己选一个动作。"
        lines = ["最近的自主决定："]
        for row in rows:
            result = row.get("result") or {}
            mark = "✓" if result.get("ok") else "×"
            lines.append(
                f"{mark} {str(row.get('at') or '')[-8:]} {row.get('chosen') or '?'}"
                f"｜{row.get('why') or ''}"
            )
        return "\n".join(lines)

    def _log_decision(self, entry: dict[str, Any]) -> None:
        self._last_decision = dict(entry)
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with (self.data_dir / "body_decisions.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError as exc:
            _se.handle("pet_body.py::PetBody._log_decision::1", exc, level="silent")
        self._emit("autonomy_decision", f"自主决定：{entry.get('chosen') or '不动'}"
                   f"（{entry.get('why') or ''}）", result="ok")

    # ------------------------------------------------------------------ 安全判断
    def _active_title(self) -> str:
        try:
            result = self.desktop.computer.active_window()
            return str(result.get("title") or "") if result.get("ok") else ""
        except Exception:  # noqa: BLE001
            return ""

    def _is_locked(self, title: str = "") -> bool:
        low = str(title or self._active_title()).lower()
        return any(word in low for word in ("pin", "锁屏", "lock screen", "登录你的", "输入你的", "windows 安全"))

    def _thought_bias(self, thought: str) -> dict[str, float]:
        """让她的自主选择受刚才真实念头影响，而不是只看几个固定分数。"""
        text = str(thought or "").strip().lower()
        if not text or time.time() - self._last_thought_at > 1800:
            return {}
        bias: dict[str, float] = {}
        if any(word in text for word in ("困", "累", "没电", "睡", "歇", "休息")):
            bias["rest"] = bias.get("rest", 0.0) + 0.35
        if any(word in text for word in ("看看", "好奇", "在干嘛", "屏幕", "盯着")):
            bias["look"] = bias.get("look", 0.0) + 0.25
        if any(word in text for word in ("手痒", "捣乱", "摸鱼", "无聊", "想玩")):
            bias["mischief"] = bias.get("mischief", 0.0) + 0.30
        if any(word in text for word in ("陪", "想你", "靠近", "凑近")):
            bias["companion"] = bias.get("companion", 0.0) + 0.20
        return bias

    def _window_hint(self, title: str) -> str:
        """只看窗口标题，不截图；给她一句和环境对得上的陪伴话。"""
        low = str(title or "").lower()
        if not low or self._is_sensitive(title) or self._is_locked(title):
            return ""
        groups = (
            (("code", "vscode", "visual studio", "pycharm", "idea", "devenv", "cursor", "sublime", "xcode"),
             "又在写代码，我安静看着。"),
            (("word", "wps", "document", "写字板", "notepad", "记事本"),
             "写东西呢，我不吵你。"),
            (("excel", "表格", "sheet"),
             "又在跟表格较劲。"),
            (("chrome", "edge", "firefox", "browser", "网页", "浏览器"),
             "翻网页呢，看到好玩的记得讲给我。"),
            (("terminal", "powershell", "cmd", "命令提示符", "windows terminal"),
             "敲命令呢，别敲错。"),
            (("explorer", "文件资源管理器", "文件夹"),
             "翻文件呢，要我帮你记路径吗？"),
        )
        for words, line in groups:
            if any(word in low for word in words):
                return line
        return ""

    def _is_sensitive(self, title: str) -> bool:
        low = str(title or "").lower()
        extra = tuple(str(x) for x in (self._cfg().get("sensitive_titles") or []))
        return any(word.lower() in low for word in DEFAULT_SENSITIVE + extra if word)

    def _idle_seconds(self) -> float:
        """Windows 最后一次键鼠输入距今几秒。"""
        try:
            import ctypes
            from ctypes import wintypes

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]

            info = LASTINPUTINFO()
            info.cbSize = ctypes.sizeof(LASTINPUTINFO)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
                return 0.0
            now = ctypes.windll.kernel32.GetTickCount()
            return max(0.0, (now - int(info.dwTime)) / 1000.0)
        except Exception:  # noqa: BLE001
            return 0.0

    def _screen_size(self) -> tuple[int, int]:
        """和 PcDesktop/pyautogui 同一套逻辑坐标；不要用 GetSystemMetrics，
        它在 125% 缩放下会返回物理坐标，和 move 的坐标系对不上。"""
        try:
            import pyautogui
            size = pyautogui.size()
            return int(size.width), int(size.height)
        except Exception:  # noqa: BLE001
            try:
                import ctypes
                return int(ctypes.windll.user32.GetSystemMetrics(0)), int(ctypes.windll.user32.GetSystemMetrics(1))
            except Exception:  # noqa: BLE001
                return 1920, 1080

    def _cursor(self) -> tuple[int, int]:
        try:
            import pyautogui
            point = pyautogui.position()
            return int(point.x), int(point.y)
        except Exception:  # noqa: BLE001
            return 0, 0

    def _is_fullscreen(self, title: str) -> bool:
        if not title:
            return False
        try:
            windows = self.desktop.computer.list_windows(limit=20)
            sw, sh = self._screen_size()
            for item in windows.get("windows") or []:
                if str(item.get("title") or "") != title:
                    continue
                return int(item.get("width") or 0) >= sw * 0.95 and int(item.get("height") or 0) >= sh * 0.95
        except Exception as exc:  # noqa: BLE001
            _se.handle("pet_body.py::PetBody._is_fullscreen::1", exc, level="silent")
        return False

    def _safe_context(self, *, allow_sensitive: bool = False) -> tuple[bool, str, str]:
        title = self._active_title()
        if not title:
            return False, "读不到前台窗口，先不动", ""
        if self._is_locked(title):
            return False, "锁屏时不碰鼠标键盘", title
        if not allow_sensitive and self._is_sensitive(title):
            return False, "敏感窗口，闭眼", title
        if self._is_fullscreen(title):
            return False, "全屏/游戏窗口，不打扰", title
        return True, "", title

    # ------------------------------------------------------------------ 看屏幕
    def look(self, *, reason: str = "") -> dict[str, Any]:
        if not self.enabled():
            return {"ok": False, "error": "身体功能关着（bot.body.enabled）"}
        if self.mode() == "sleep":
            return {"ok": False, "error": "她睡着呢"}
        ok, why, title = self._safe_context()
        if not ok:
            self._audit("look", "denied", why)
            return {"ok": False, "error": why, "active": title}
        if self.observer is None:
            return {"ok": False, "error": "没有屏幕观察器"}
        try:
            result = self.observer.observe(mode="both")
            if not result.get("ok"):
                self._audit("look", "error", str(result.get("error") or ""))
                return result
            text = str(result.get("text") or "").strip()
            self._last_action = "look"
            self._last_look = time.time()
            self._say((reason or "我看一眼屏幕。") + (f" {text[:60]}" if text else ""),
                      anim="深度思考碎碎念")
            self._audit("look", "ok", text[:240])
            self._emit("look", f"看了屏幕：{text[:80]}")
            return {"ok": True, "text": text, "active": title, "path": result.get("path", "")}
        except Exception as exc:  # noqa: BLE001
            self._audit("look", "error", f"{type(exc).__name__}: {exc}")
            return {"ok": False, "error": f"看屏幕失败：{exc}"}

    # ------------------------------------------------------------------ 抢鼠标
    def possess_mouse(self, seconds: float = 4.0) -> dict[str, Any]:
        """真实地借走鼠标：绕圈 -> 原路放回；用户一动就提前松手。"""
        return {"ok": False, "error": "抢鼠标功能已删除（2026-12-09 主人要求）"}
        if not self.enabled():
            return {"ok": False, "error": "身体功能关着（bot.body.enabled）"}
        if not bool(self._cfg().get("allow_mouse", True)):
            return {"ok": False, "error": "鼠标权限关着（bot.body.allow_mouse）"}
        if self.mode() == "sleep":
            return {"ok": False, "error": "她睡着呢"}
        ok, why, title = self._safe_context()
        if not ok:
            self._audit("possess_mouse", "denied", why)
            return {"ok": False, "error": why, "active": title}
        limit = min(10.0, max(1.0, _as_float(self._cfg().get("max_possess_seconds"), 5.0)))
        seconds = min(limit, max(1.0, float(seconds or limit)))
        sw, sh = self._screen_size()
        x0, y0 = self._cursor()
        if not (0 <= x0 < sw and 0 <= y0 < sh):
            return {"ok": False, "error": "拿不到鼠标位置"}
        self._set_mode("possess", seconds + 1.0)
        self._say("借你鼠标几秒，别慌～", anim="点击回应-元气挥手")
        try:
            if self.pet is not None:
                # 桌宠慢慢走到光标旁边，别直接压在光标上；走路动画跟窗口位移一起跑。
                self._walk_to(
                    min(0.95, (x0 / max(1, sw)) + 0.06),
                    min(0.92, (y0 / max(1, sh)) + 0.10),
                    reason="possess",
                )
        except Exception as exc:  # noqa: BLE001
            log.debug("桌宠走到光标旁失败：%s", exc)

        radius = max(35, min(110, int(min(sw, sh) * 0.09)))
        points = [
            (x0 + radius, y0), (x0 + radius // 2, y0 + radius // 2),
            (x0, y0 + radius), (x0 - radius // 2, y0 + radius // 2),
            (x0 - radius, y0), (x0 - radius // 2, y0 - radius // 2),
            (x0, y0 - radius), (x0 + radius // 2, y0 - radius // 2),
        ]
        steps = 0
        interrupted = False
        last_expected = (x0, y0)
        deadline = time.monotonic() + seconds
        try:
            for px, py in points:
                if time.monotonic() >= deadline:
                    break
                # 用户物理移动鼠标：实际位置和上一步预期差太多，就放手
                actual = self._cursor()
                if steps and (abs(actual[0] - last_expected[0]) + abs(actual[1] - last_expected[1]) > 35):
                    interrupted = True
                    break
                result = self.desktop.move(int(px), int(py), duration=0.10)
                if not result.get("ok"):
                    return {"ok": False, "error": str(result.get("message") or "鼠标不听话"),
                            "active": title, "steps": steps}
                steps += 1
                last_expected = (int(px), int(py))
                time.sleep(0.06)
        finally:
            try:
                self.desktop.move(x0, y0, duration=0.12)
            except Exception as exc:  # noqa: BLE001
                _se.handle("pet_body.py::PetBody.possess_mouse::1", exc, level="silent")
            self._set_mode("companion", 0)
        self._last_action = "possess_mouse"
        self._audit("possess_mouse", "ok" if steps else "error",
                    f"steps={steps} interrupted={interrupted}")
        if steps:
            self._say(f"抢到鼠标啦，绕了 {steps} 圈。" if not interrupted else "你动了，我还你。",
                      anim="点击回应-傲娇生气")
            self._emit("possess_mouse", f"抢鼠标 {steps} 步，已放回")
            return {"ok": True, "steps": steps, "interrupted": interrupted,
                    "message": f"抢了鼠标 {steps} 步，已放回"}
        return {"ok": False, "error": "鼠标没动成", "active": title}

    # ------------------------------------------------------------------ 捣乱
    def mischief(self, kind: str = "auto", *, text: str = "", target: str = "") -> dict[str, Any]:
        return {"ok": False, "error": "抢鼠标/键盘/自动捣乱功能已删除（2026-12-09 主人要求）"}
        if not self.enabled():
            return {"ok": False, "error": "身体功能关着（bot.body.enabled）"}
        if self.mode() == "sleep":
            return {"ok": False, "error": "她睡着呢"}
        kind = str(kind or "auto").strip().lower()
        if kind in ("自动", "auto"):
            kind = "auto"
        elif kind in ("鼠标", "mouse", "抢鼠标"):
            kind = "mouse"
        elif kind in ("滚", "scroll", "滚动"):
            kind = "scroll"
        elif kind in ("打字", "type", "键盘"):
            kind = "type"
        else:
            return {"ok": False, "error": "捣乱只会：auto / mouse / scroll / type"}

        ok, why, title = self._safe_context(allow_sensitive=(kind == "type"))
        if not ok:
            self._audit("mischief", "denied", why)
            return {"ok": False, "error": why, "active": title}

        if kind == "auto":
            if not bool(self._cfg().get("auto_mischief", True)):
                return {"ok": False, "error": "自动捣乱关着（bot.body.auto_mischief）"}
            idle_min = max(1, _as_int(self._cfg().get("idle_minutes"), 10))
            if self._idle_seconds() < idle_min * 60:
                return {"ok": False, "error": f"你还在用电脑（离开不足 {idle_min} 分钟），不捣乱"}
            kind = "mouse" if random.random() < 0.65 else "scroll"

        if kind == "mouse":
            result = self.possess_mouse(seconds=min(2.5, _as_float(self._cfg().get("max_mischief_seconds"), 3.0)))
            if result.get("ok"):
                self._last_mischief = time.time()
                self._save_state()
            return result

        if kind == "scroll":
            if not bool(self._cfg().get("allow_scroll", True)):
                return {"ok": False, "error": "滚动权限关着（bot.body.allow_scroll）"}
            try:
                result = self.desktop.scroll(3)
                if not result.get("ok"):
                    return {"ok": False, "error": str(result.get("message") or "滚不动")}
                self._last_mischief = time.time()
                self._save_state()
                self._say("手滑了一下，帮你滚两格。", anim="点击回应-害羞惊讶")
                self._audit("mischief", "ok", "scroll +3")
                self._emit("mischief_scroll", "趁他不在滚了两格")
                return {"ok": True, "kind": "scroll", "message": "滚动了两格"}
            except Exception as exc:  # noqa: BLE001
                self._audit("mischief", "error", f"scroll: {exc}")
                return {"ok": False, "error": f"滚动失败：{exc}"}

        # type：只在点名的、白名单里的窗口里敲短句，绝不碰聊天/密码/支付
        if not bool(self._cfg().get("allow_keyboard", True)):
            return {"ok": False, "error": "键盘权限关着（bot.body.allow_keyboard）"}
        targets = tuple(str(x) for x in (self._cfg().get("keyboard_targets") or DEFAULT_KEYBOARD_TARGETS))
        current = title
        if target:
            focus = self.desktop.focus(target)
            if not focus.get("ok"):
                return {"ok": False, "error": str(focus.get("message") or f"找不到窗口「{target}」")}
            current = self._active_title()
        if not current:
            return {"ok": False, "error": "没有前台窗口，不知道往哪敲"}
        if self._is_sensitive(current) or not any(word.lower() in current.lower() for word in targets):
            return {"ok": False, "error": f"「{current}」不在可打字的白名单，换个记事本吧"}
        body = str(text or self._cfg().get("default_typing") or "摸鱼一下~").strip()
        body = body[: max(1, _as_int(self._cfg().get("typing_max_chars"), 20))]
        try:
            result = self.desktop.type_text(body)
            if not result.get("ok"):
                self._audit("mischief", "error", str(result.get("message") or ""))
                return {"ok": False, "error": str(result.get("message") or "没敲进去")}
            self._last_mischief = time.time()
            self._save_state()
            self._say(f"在「{current[:20]}」里敲了：{body}", anim="点击回应-开心跃动")
            self._audit("mischief", "ok", f"type into {current}: {body}")
            self._emit("mischief_type", f"在「{current}」里敲了 {body}")
            return {"ok": True, "kind": "type", "target": current, "text": body,
                    "message": f"在「{current}」里敲了 {body}"}
        except Exception as exc:  # noqa: BLE001
            self._audit("mischief", "error", f"type: {exc}")
            return {"ok": False, "error": f"打字失败：{exc}"}

    # ------------------------------------------------------------------ 自动 tick / 松手
    def tick(self, now: datetime | None = None) -> dict[str, Any]:
        """身体自主节拍：不是定时捣乱，而是按人走没走、情绪、精力、窗口选动作。"""
        self.sync_activity()
        self.sync_emotion()
        self._check_return()
        # 先看她是不是憋着要求摸；求摸本身算一次自主动作，成功就吃掉这一轮 autonomy。
        asked = self.maybe_ask_for_pet()
        if asked.get("asked") or asked.get("handled"):
            return asked
        result = self.autonomy_tick(now)
        return result

    def _check_return(self) -> None:
        """人离开一段时间又回来时，只迎一次；不刷屏。"""
        if not self.enabled() or self.mode() == "sleep":
            return
        if self.pet is not None and not self.visible():
            return
        idle = self._idle_seconds()
        if idle >= 600:
            if not self._was_away:
                self._was_away = True
                self._save_state()
            return
        if not self._was_away or idle > 180:
            return
        if not self._safe_context()[0]:
            return
        self._was_away = False
        self._save_state()
        call = self._call_name()
        if self._relationship_stage() == "close":
            self._say(f"{call}，你回来啦。我刚刚在边上自己待着。", anim="点击回应-元气挥手")
        else:
            self._say("你回来啦。我刚刚在边上自己待着。", anim="点击回应-元气挥手")
        self._audit("return_greeting", "ok", f"idle={int(idle)}")
        self._emit("return_greeting", "主人回来了，迎一下")
        if random.random() < 0.6:
            self.wander()

    def _companion(self) -> dict[str, Any]:
        mood = self._mood()
        thought = self._last_thought
        title = self._active_title()
        hint = self._window_hint(title) if title else ""
        if thought and time.time() - self._last_thought_at < 600:
            text = f"刚在想：{thought[:48]}"
            anim = "深度思考碎碎念"
        elif hint and random.random() < 0.7:
            text = hint
            anim = "点击回应-开心跃动"
        elif mood.get("label"):
            text = f"我有点{mood.get('label')}，在边上陪你。"
            anim = "点击回应-开心跃动"
        else:
            text = "我在，安静的。"
            anim = "点击回应-元气挥手"
        self._say(text, anim=anim)
        self._audit("companion", "ok", text)
        self._emit("companion", text)
        # 陪的时候偶尔真的换个位置，别一直钉在同一个角。
        if random.random() < 0.55:
            self.wander()
        return {"ok": True, "kind": "companion", "message": text}

    def _rest(self) -> dict[str, Any]:
        self._say("没电了，我趴一会儿，不碰你电脑。", anim="原地小憩沉眠")
        self._audit("rest", "ok", "")
        self._emit("rest", "精力低，自己歇一会儿")
        return {"ok": True, "kind": "rest", "message": "歇一会儿"}

    def autonomy_tick(self, now: datetime | None = None) -> dict[str, Any]:
        if not self.enabled() or self.mode() == "sleep":
            return {"ok": True, "skipped": "disabled-or-sleep"}
        # 窗口被开关关掉时，不再自作主张看屏幕/抢鼠标；打开后恢复。
        if self.pet is not None and not self.visible():
            return {"ok": True, "skipped": "hidden"}
        if self._lease_until and time.monotonic() < self._lease_until:
            return {"ok": True, "skipped": "lease"}
        if not bool(self._cfg().get("autonomy_enabled", True)):
            return {"ok": True, "skipped": "autonomy-off"}
        now = now or datetime.now()
        quiet = self._cfg().get("quiet_hours") or []
        if isinstance(quiet, (list, tuple)) and len(quiet) >= 2:
            start, end = _as_int(quiet[0], 0), _as_int(quiet[1], 7)
            hour = now.hour
            if start <= end:
                if start <= hour < end:
                    return {"ok": True, "skipped": "quiet-hours"}
            elif hour >= start or hour < end:
                return {"ok": True, "skipped": "quiet-hours"}

        every = max(2, _as_int(self._cfg().get("autonomy_every_min"), 8)) * 60
        if self._last_autonomy and time.time() - self._last_autonomy < every:
            return {"ok": True, "skipped": "gap"}
        max_per_hour = max(1, _as_int(self._cfg().get("autonomy_max_per_hour"), 3))
        cutoff = time.time() - 3600
        self._autonomy_times = [t for t in self._autonomy_times if t >= cutoff]
        if len(self._autonomy_times) >= max_per_hour:
            return {"ok": True, "skipped": "hourly-cap"}

        safe, why, title = self._safe_context()
        if not safe:
            return {"ok": True, "skipped": why, "active": title}
        if getattr(self.pet, "_game_active", False):
            return {"ok": True, "skipped": "game-active", "active": title}
        if any(word in title.lower() for word in ("2048", "游戏窗口", "playgame")):
            return {"ok": True, "skipped": "game-window", "active": title}

        idle = self._idle_seconds()
        grace = max(1, _as_int(self._cfg().get("autonomy_active_grace_min"), 3)) * 60
        if idle < grace:
            return {"ok": True, "skipped": "user-active", "idle": int(idle)}
        mood = self._mood()
        energy = float(mood.get("energy") or 0.55)
        valence = float(mood.get("valence") or 0.0)
        battery = float(mood.get("social_battery") or 0.55)
        idle_min = idle / 60.0
        look_gap = max(5, _as_int(self._cfg().get("autonomy_look_gap_min"), 20)) * 60
        can_look = time.time() - self._last_look >= look_gap
        scores: dict[str, float] = {
            "companion": 0.50 + max(0.0, 0.15 - min(0.15, idle_min / 60.0)),
            "rest": 0.25 + max(0.0, float(self._cfg().get("autonomy_rest_energy", 0.3)) - energy) * 2.0,
        }
        if can_look:
            scores["look"] = 0.28 + (0.20 if valence >= 0 else 0.0) + (0.12 if energy >= 0.5 else 0.0)
        # 2026-12-09 主人要求：抢鼠标/键盘/自动捣乱已删除，不再进入动作候选。
        if energy < float(self._cfg().get("autonomy_rest_energy", 0.3)):
            scores["rest"] += 0.65
        if valence < -0.2:
            scores["rest"] += 0.25
            scores["companion"] += 0.10
        if not can_look:
            scores.pop("look", None)
        for key, value in self._thought_bias(self._last_thought).items():
            if key in scores:
                scores[key] += value
        chosen = max(scores, key=lambda key: scores[key] + random.uniform(0.0, 0.18))
        self._last_autonomy = time.time()
        self._autonomy_times.append(self._last_autonomy)
        entry = {
            "at": now.isoformat(timespec="seconds"),
            "chosen": chosen,
            "why": f"离开 {idle_min:.0f} 分钟，精力 {energy:.2f}，社交电量 {battery:.2f}",
            "idle": int(idle),
            "active": title,
            "mood": mood,
            "scores": {k: round(v, 3) for k, v in scores.items()},
            "thought": self._last_thought[:80],
        }
        try:
            if chosen == "look":
                result = self.look(reason="我自己看一眼。")
                self._last_look = time.time()
            elif chosen == "rest":
                result = self._rest()
            else:
                result = self._companion()
        except Exception as exc:  # noqa: BLE001
            result = {"ok": False, "error": str(exc)}
            self._audit("autonomy", "error", f"{chosen}: {exc}")
        entry["result"] = {k: result.get(k) for k in ("ok", "kind", "error", "steps") if k in result}
        self._log_decision(entry)
        return result


    def release(self) -> dict[str, Any]:
        self._set_mode("companion", 0)
        self._say("松开啦，鼠标还你。", anim="点击回应-元气挥手")
        self._audit("release", "ok", "")
        self._emit("release", "松开鼠标，回到陪伴")
        return {"ok": True, "message": "松手了，鼠标还你"}

    def wake(self) -> dict[str, Any]:
        self._set_mode("companion", 0)
        self._say("醒了，我在。", anim="点击回应-开心跃动")
        self._audit("wake", "ok", "")
        self._emit("wake", "从趴下状态醒来")
        return {"ok": True, "message": "醒了，我在。"}

    def sleep(self) -> dict[str, Any]:
        self._set_mode("sleep", 0)
        self._say("我先睡会儿，不碰你电脑。", anim="原地小憩沉眠")
        self._audit("sleep", "ok", "")
        self._emit("sleep", "趴下，不碰电脑")
        return {"ok": True, "message": "睡了，不会动你电脑"}
