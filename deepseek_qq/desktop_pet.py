# -*- coding: utf-8 -*-
"""大肥鱼的桌面实体：把 qq-deepseek 的念头、动作和游戏实时投到 dsh-pet。

dsh-pet 是 DeepSeek Harness 里的桌面宠物插件，除了它自己会碎碎念，还留了
几个给外部程序用的接口：

    GET  /dsh-pet-7340/state       读当前状态
    POST /dsh-pet-7340/broadcast   让宠物说一句外部给的文本（不调模型）
    POST /dsh-pet-7340/anim        点播一段宠物动画
    POST /dsh-pet-7340/work-status 写“正在想 / 正在做 / 做完了”

这个模块只做搬运，不生成台词、不伪造游戏结果：
- 她脑子里真冒出的念头（mind.tick / memory.add_thought）原样送过去；
- 她真做过的动作（act_bus.emit）摘要送过去；
- 2048 真窗口每走一步时，把当前步数/分数/最大块送过去，并让她在桌面上
  真的播“玩游戏”“思考”“庆祝/叹气”的动画。

HTTP 地址默认自动发现：DSH 桌面应用每次启动的本地端口不固定，先读缓存，
再探测本机监听端口里的 /dsh-pet-7340/state。这样 DSH 重启后不用改配置。
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.error import URLError
from urllib.request import Request, urlopen
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CACHE_PATH = PROJECT_ROOT / "data" / "desktop_pet_url.txt"
ROUTE = "/dsh-pet-7340"

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "base_url": "auto",       # auto / http://127.0.0.1:54460
    "pet_id": "main",
    "surface": "desktop",     # web / desktop / both / any
    "timeout": 2.0,
    "thoughts": True,
    "activity": True,
    "game": True,
    "work_status": True,
    "say_gap_sec": 20.0,      # 同一只宠物两次气泡的最小间隔
    "game_anim_gap_sec": 9.0, # 游戏里两次换动画的最小间隔
    "game_status_gap_sec": 5.0,
    "thought_anim": True,
}

_GLOBAL_CFG: Any = None
_CLIENT: "DesktopPet | None" = None
_CLIENT_KEY: Any = None
_LOCK = threading.RLock()

# 游戏动画只用默认配置里确实存在的名字（点播端点会校验，不存在会 404 到没反应）。
_GAME_ANIMS = (
    "玩游戏气急败坏",
    "原地专心玩魔方",
    "深度思考碎碎念",
    "鲸鱼吐泡泡特效",
)
_GAME_CALM_ANIMS = ("深度思考碎碎念", "原地漂浮踏步", "悠闲哼歌")
_WIN_ANIMS = ("工作状态-雀跃庆祝", "点击回应-开心跃动")
_LOSE_ANIMS = ("工作状态-垂头叹气冒汗", "原地小憩沉眠")


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _raw_conf(cfg: Any = None) -> dict[str, Any]:
    """接受 Config 对象、配置函数或 bot.desktop_pet 字典，统一成扁平字典。"""
    source = cfg if cfg is not None else _GLOBAL_CFG
    raw: Any = {}
    if source is not None:
        try:
            if callable(source):
                raw = source()
            elif isinstance(source, dict):
                if "bot" in source:
                    raw = ((source.get("bot") or {}).get("desktop_pet") or {})
                else:
                    raw = source
            elif hasattr(source, "get"):
                raw = source.get("bot.desktop_pet", {}) or {}
        except Exception:  # noqa: BLE001
            raw = {}
    out = dict(DEFAULTS)
    if isinstance(raw, dict):
        out.update({k: v for k, v in raw.items() if k in DEFAULTS})
    return out


def configure(cfg: Any) -> None:
    """由 Brain 在启动时注入真实配置；之后 memory/act_bus 的钩子也能用对开关。"""
    global _GLOBAL_CFG, _CLIENT, _CLIENT_KEY
    with _LOCK:
        _GLOBAL_CFG = cfg
        _CLIENT = None
        _CLIENT_KEY = None


def for_config(cfg: Any = None) -> "DesktopPet":
    """按配置取单例。配置对象没变就复用，避免每次游戏都重新探测端口。"""
    global _CLIENT, _CLIENT_KEY
    with _LOCK:
        key = id(cfg) if cfg is not None else id(_GLOBAL_CFG)
        if _CLIENT is None or _CLIENT_KEY != key:
            _CLIENT = DesktopPet(cfg)
            _CLIENT_KEY = key
        return _CLIENT


class DesktopPet:
    def __init__(self, cfg: Any = None) -> None:
        self.cfg = _raw_conf(cfg)
        self._base_url: str | None = None
        self._down_until = 0.0
        self._last_say_at = 0.0
        self._last_say_text = ""
        self._last_game_anim_at = 0.0
        self._last_game_status_at = 0.0
        self._last_activity_at = 0.0
        self._game_active = False
        self._game_name = ""
        self._game_started_at = 0.0
        self._last_game_turn = 0
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ 配置
    @property
    def enabled(self) -> bool:
        return _as_bool(self.cfg.get("enabled"), True)

    @property
    def pet_id(self) -> str:
        return str(self.cfg.get("pet_id") or "main")

    @property
    def surface(self) -> str:
        value = str(self.cfg.get("surface") or "desktop").strip().lower()
        return value if value in {"web", "desktop", "both", "any"} else "desktop"

    @property
    def timeout(self) -> float:
        return max(0.3, _as_float(self.cfg.get("timeout"), 2.0))

    def _standalone_token(self) -> str:
        """独立模式的本地口令：从运行时文件读，不把 token 写进 config。
        DSH 内运行没有这个文件，返回空字符串，行为不变。"""
        explicit = str(self.cfg.get("token") or "").strip()
        if explicit and explicit.lower() not in {"auto", "none"}:
            return explicit
        env = str(os.environ.get("DSH_PET_TOKEN") or "").strip()
        if env:
            return env
        candidates: list[str] = []
        runtime = str(os.environ.get("DSH_PET_STANDALONE_RUNTIME") or "").strip()
        if runtime:
            candidates.append(runtime)
        home_env = str(os.environ.get("DSH_HOME") or "").strip()
        if home_env:
            candidates.append(str(Path(home_env) / "dsh-pet" / "standalone-runtime.json"))
        project_root = Path(__file__).resolve().parent.parent
        candidates.append(str(project_root / "vendor" / "dsh-pet-standalone" / "dsh-pet" / "standalone-runtime.json"))
        candidates.append(str(Path.home() / ".dsh-pet-standalone" / "dsh-pet" / "standalone-runtime.json"))
        candidates.append(str(Path.home() / ".dsh" / "dsh-pet" / "standalone-runtime.json"))
        for path in candidates:
            try:
                data = json.loads(Path(path).read_text(encoding="utf-8"))
                token = str(data.get("token") or "").strip()
                if token:
                    return token
            except (OSError, json.JSONDecodeError):
                continue
        return ""

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json; charset=utf-8", "Accept": "application/json"}
        token = self._standalone_token()
        if token:
            headers["X-DSH-Pet-Token"] = token
        return headers

    # ------------------------------------------------------------------ HTTP
    def _url(self, path: str, query: dict[str, str] | None = None) -> str:
        base = self._ensure_base()
        if not base:
            return ""
        out = f"{base}{ROUTE}/{path.lstrip('/')}"
        if query:
            from urllib.parse import urlencode

            out += "?" + urlencode(query)
        return out

    def _ensure_base(self) -> str | None:
        if self._base_url:
            return self._base_url
        if time.monotonic() < self._down_until:
            return None
        explicit = str(self.cfg.get("base_url") or "").strip()
        candidates: list[str] = []
        if explicit and explicit.lower() != "auto":
            candidates.append(explicit.rstrip("/"))
        env = str(os.environ.get("DSH_PET_API") or "").strip()
        if env:
            candidates.append(env.rstrip("/"))
        if CACHE_PATH.exists():
            try:
                cached = CACHE_PATH.read_text(encoding="utf-8").strip()
                if cached:
                    candidates.append(cached.rstrip("/"))
            except OSError as exc:
                _se.handle("desktop_pet.py::DesktopPet._ensure_base::1", exc, level="silent")
        # 已知常见端口先试，省得每次扫一大圈
        for port in (54460, 3080, 3000, 8080):
            candidates.append(f"http://127.0.0.1:{port}")
        candidates.extend(self._listening_candidates())

        seen: set[str] = set()
        for base in candidates:
            if not base or base in seen:
                continue
            seen.add(base)
            if self._probe(base):
                self._base_url = base
                try:
                    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
                    CACHE_PATH.write_text(base + "\n", encoding="utf-8")
                except OSError as exc:
                    _se.handle("desktop_pet.py::DesktopPet._ensure_base::2", exc, level="silent")
                log.info("dsh-pet 桌面接口已连接：%s", base)
                return base
        log.debug("没有找到 dsh-pet 的本地接口（DSH 桌面应用可能没开）")
        self._down_until = time.monotonic() + 30.0
        return None

    def _listening_candidates(self) -> list[str]:
        """从 netstat 里拿本机监听端口；只探测 127.0.0.1 的。"""
        ports: list[int] = []
        try:
            flags = 0
            if os.name == "nt":
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            out = subprocess.run(
                ["netstat", "-ano", "-p", "tcp"],
                capture_output=True,
                text=True,
                encoding="mbcs",
                errors="replace",
                timeout=4,
                creationflags=flags,
            ).stdout
            for line in out.splitlines():
                parts = line.split()
                if len(parts) < 4 or parts[-2].upper() != "LISTENING":
                    continue
                local = parts[1]
                if not local.startswith("127.0.0.1:"):
                    continue
                try:
                    port = int(local.rsplit(":", 1)[1])
                except (TypeError, ValueError):
                    continue
                if 80 < port < 65536 and port not in ports:
                    ports.append(port)
        except Exception as exc:  # noqa: BLE001
            log.debug("列监听端口失败：%s", exc)
        # 只给 12 个并发，别把本机打满；常见端口已在前面先试过。
        results: list[str] = []
        if not ports:
            return results
        with ThreadPoolExecutor(max_workers=12) as pool:
            jobs = {
                pool.submit(self._probe, f"http://127.0.0.1:{p}"): f"http://127.0.0.1:{p}"
                for p in ports[:180]
            }
            for future, base in jobs.items():
                try:
                    if future.result():
                        results.append(base)
                except Exception:  # noqa: BLE001
                    continue
        return results

    def _probe(self, base: str) -> bool:
        try:
            body = self._get_json(f"{base.rstrip('/')}{ROUTE}/state", timeout=0.45)
            return isinstance(body, dict) and "sections" in body
        except Exception:  # noqa: BLE001
            return False

    def _get_json(self, url: str, timeout: float | None = None) -> Any:
        req = Request(url, method="GET", headers=self._headers())
        with urlopen(req, timeout=timeout or self.timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}

    def _post(self, path: str, payload: dict[str, Any], query: dict[str, str] | None = None) -> dict[str, Any]:
        url = self._url(path, query)
        if not url:
            return {"ok": False, "reason": "pet-unreachable"}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = Request(
            url,
            data=data,
            method="POST",
            headers=self._headers(),
        )
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                out = json.loads(raw) if raw.strip() else {}
                if isinstance(out, dict) and out.get("ok") is False:
                    log.debug("dsh-pet 拒绝 %s：%s", path, out.get("reason") or out)
                return out if isinstance(out, dict) else {"ok": True}
        except Exception as exc:  # noqa: BLE001
            log.debug("dsh-pet %s 请求失败：%s", path, exc)
            # 端口可能随 DSH 重启变了，下一次重新发现；短时间内先别反复探测，免得卡游戏。
            self._base_url = None
            self._down_until = time.monotonic() + 30.0
            return {"ok": False, "reason": type(exc).__name__}

    def state(self) -> dict[str, Any]:
        try:
            out = self._get_json(self._url("state"))
            return out if isinstance(out, dict) else {}
        except Exception as exc:  # noqa: BLE001
            log.debug("读取 dsh-pet 状态失败：%s", exc)
            self._base_url = None
            self._down_until = time.monotonic() + 30.0
            return {}

    def set_display(self, display: str = "desktop") -> dict[str, Any]:
        """桌面宠物的显示开关：desktop 显示 / none 隐藏（进程仍在，随时可回来）。"""
        value = str(display or "").strip().lower()
        if value in ("on", "show", "开", "显示", "出来"):
            value = "desktop"
        if value in ("off", "hide", "关", "隐藏", "藏起来"):
            value = "none"
        if value not in {"desktop", "none", "both", "web"}:
            return {"ok": False, "reason": "bad-display"}
        raw = self._post("pet-display", {"id": self.pet_id, "display": value})
        if isinstance(raw, dict) and raw.get("main"):
            main = raw.get("main") if isinstance(raw.get("main"), dict) else {}
            for pet in (main.get("pets") or []):
                if isinstance(pet, dict) and str(pet.get("id") or "") == self.pet_id:
                    return {"ok": True, "display": str(pet.get("display") or value)}
            return {"ok": True, "display": value}
        return raw if isinstance(raw, dict) else {"ok": False, "reason": "bad-response"}

    def display(self) -> str:
        """读当前显示位置；读不到时返回空串，不把开关状态猜死。"""
        try:
            cfg = self._get_json(self._url("config"))
            main = cfg.get("main") if isinstance(cfg, dict) else {}
            pets = main.get("pets") if isinstance(main, dict) else []
            if isinstance(pets, list):
                for pet in pets:
                    if isinstance(pet, dict) and str(pet.get("id") or "") == self.pet_id:
                        return str(pet.get("display") or "")
        except Exception as exc:  # noqa: BLE001
            log.debug("读取桌宠显示开关失败：%s", exc)
        return ""

    def available(self) -> bool:
        return bool(self.state().get("sections") is not None)

    # ------------------------------------------------------------------ 动作
    def say(
        self,
        text: str,
        *,
        duration_ms: int = 8000,
        anim: bool = False,
        force: bool = False,
    ) -> dict[str, Any]:
        """让桌面大肥鱼说一句外部给定的文本；不调模型。"""
        if not self.enabled:
            return {"ok": False, "reason": "disabled"}
        text = _clean_text(text)
        if not text:
            return {"ok": False, "reason": "empty"}
        now = time.monotonic()
        with self._lock:
            if not force and text == self._last_say_text and now - self._last_say_at < 30.0:
                return {"ok": True, "skipped": "same"}
            gap = max(0.0, _as_float(self.cfg.get("say_gap_sec"), 20.0))
            if not force and now - self._last_say_at < gap:
                return {"ok": True, "skipped": "gap"}
            self._last_say_at = now
            self._last_say_text = text
        return self._post(
            "broadcast",
            {"text": text, "duration": max(0, int(duration_ms)), "anim": bool(anim)},
            {"pet": self.pet_id, "surface": self.surface},
        )

    def play_anim(self, name: str, *, facing: str | None = None, force: bool = False) -> dict[str, Any]:
        if not self.enabled or not name:
            return {"ok": False, "reason": "disabled"}
        payload: dict[str, Any] = {"name": name}
        if facing in {"left", "right"}:
            payload["facing"] = facing
        return self._post("anim", payload, {"pet": self.pet_id, "surface": self.surface})

    def position(
        self,
        x: float,
        y: float,
        *,
        mode: str = "line",
        duration_ms: int = 600,
    ) -> dict[str, Any]:
        """把桌宠挪到屏幕归一化坐标（中心点 0~1）；用于“走到鼠标旁边”。"""
        if not self.enabled:
            return {"ok": False, "reason": "disabled"}
        try:
            x = max(0.02, min(0.98, float(x)))
            y = max(0.02, min(0.98, float(y)))
        except (TypeError, ValueError):
            return {"ok": False, "reason": "bad-position"}
        payload: dict[str, Any] = {"x": x, "y": y, "mode": mode}
        if mode == "line":
            payload["duration"] = max(100, int(duration_ms))
        return self._post("position", payload, {"pet": self.pet_id, "surface": self.surface})

    def status(self, state: str, task: str = "") -> dict[str, Any]:
        if not self.enabled or not _as_bool(self.cfg.get("work_status"), True):
            return {"ok": False, "reason": "work-status-off"}
        allowed = {"thinking", "working", "result", "waiting", "success", "error"}
        state = str(state or "").strip()
        if state not in allowed:
            return {"ok": False, "reason": "bad-state"}
        payload: dict[str, Any] = {"state": state}
        task = _clean_text(task, limit=80)
        if task:
            payload["task"] = task
        return self._post("work-status", payload)

    def clear_status(self) -> dict[str, Any]:
        if not self.enabled:
            return {"ok": False, "reason": "disabled"}
        url = self._url("work-status")
        if not url:
            return {"ok": False, "reason": "pet-unreachable"}
        try:
            req = Request(url, method="DELETE", headers={"Accept": "application/json"})
            with urlopen(req, timeout=self.timeout) as resp:
                return {"ok": 200 <= resp.status < 300}
        except Exception as exc:  # noqa: BLE001
            log.debug("清空桌宠工作状态失败：%s", exc)
            return {"ok": False, "reason": type(exc).__name__}

    # ------------------------------------------------------------------ 念头 / 动作
    def warmup(self) -> None:
        """启动时后台探一次端口，别让第一次发言/游戏开局卡在发现接口上。"""
        def _run() -> None:
            try:
                self.available()
            except Exception as exc:  # noqa: BLE001
                _se.handle("desktop_pet.py::DesktopPet.warmup._run::1", exc, level="silent")

        timer = threading.Thread(target=_run, name="dsh-pet-warmup", daemon=True)
        timer.start()

    def thought(self, text: str, *, mood: str = "", force: bool = False) -> dict[str, Any]:
        if not self.enabled or not _as_bool(self.cfg.get("thoughts"), True):
            return {"ok": False, "reason": "thoughts-off"}
        if self._game_active and not force:
            return {"ok": False, "reason": "playing"}
        out = self.say(text, anim=_as_bool(self.cfg.get("thought_anim"), True), force=force)
        anim = _mood_anim(mood)
        if anim:
            self.play_anim(anim)
        return out

    def thought_async(self, text: str, *, mood: str = "") -> None:
        """给对话/记忆热路径用：不阻塞当前回复，失败了也不影响主流程。"""
        timer = threading.Thread(
            target=lambda: self.thought(text, mood=mood),
            name="dsh-pet-thought",
            daemon=True,
        )
        timer.start()

    def activity(self, summary: str, verb: str = "", *, force: bool = False) -> dict[str, Any]:
        """动作总线里做成的事，给桌面宠物一个短气泡 + 对应动作。"""
        if not self.enabled or not _as_bool(self.cfg.get("activity"), True):
            return {"ok": False, "reason": "activity-off"}
        if self._game_active and not force:
            return {"ok": False, "reason": "playing"}
        now = time.monotonic()
        if not force and now - self._last_activity_at < 45.0:
            return {"ok": True, "skipped": "gap"}
        self._last_activity_at = now
        text = _clean_text(summary or _verb_label(verb), limit=50)
        if not text:
            return {"ok": False, "reason": "empty"}
        out = self.say(text, anim=True, force=force)
        anim = _verb_anim(verb)
        if anim:
            self.play_anim(anim)
        return out

    def activity_async(self, summary: str, verb: str = "") -> None:
        timer = threading.Thread(
            target=lambda: self.activity(summary, verb),
            name="dsh-pet-activity",
            daemon=True,
        )
        timer.start()

    # ------------------------------------------------------------------ 游戏联动
    def game_start(self, game: str, *, note: str = "") -> dict[str, Any]:
        if not self.enabled or not _as_bool(self.cfg.get("game"), True):
            return {"ok": False, "reason": "game-off"}
        with self._lock:
            self._game_active = True
            self._game_name = str(game or "")
            self._game_started_at = time.monotonic()
            self._last_game_anim_at = 0.0
            self._last_game_status_at = 0.0
            self._last_game_turn = 0
        self.status("working", f"正在玩 {self._game_name or '小游戏'}")
        self.play_anim("玩游戏气急败坏")
        intro = note or f"{self._game_name or '游戏'}开局，我坐好了。"
        self.say(intro, anim=True, force=True)
        return {"ok": True}

    def game_event(self, kind: str, data: dict[str, Any] | None = None) -> None:
        """real_play 每一步回调；kind = ready/move/end/error。"""
        if not self.enabled or not _as_bool(self.cfg.get("game"), True):
            return
        data = data or {}
        if kind == "ready":
            self.say("坐好了，先看看棋盘。", force=True, duration_ms=5000)
            return
        if kind == "move":
            now = time.monotonic()
            turn = int(data.get("turns") or 0)
            score = int(data.get("score") or 0)
            biggest = int(data.get("biggest") or 0)
            gained = int(data.get("gained") or 0)
            empty = int(data.get("empty") or 0)
            gap_status = max(0.0, _as_float(self.cfg.get("game_status_gap_sec"), 5.0))
            if now - self._last_game_status_at >= gap_status:
                self._last_game_status_at = now
                self.status("working", f"玩 {self._game_name or '游戏'}：第 {turn} 步 · {score} 分")

            gap_anim = max(0.0, _as_float(self.cfg.get("game_anim_gap_sec"), 9.0))
            if now - self._last_game_anim_at >= gap_anim:
                self._last_game_anim_at = now
                if biggest >= 128 and biggest >= int(data.get("biggest_before") or 0):
                    self.play_anim("工作状态-雀跃庆祝")
                elif empty <= 4:
                    self.play_anim("工作状态-垂头叹气冒汗")
                else:
                    self.play_anim(_GAME_ANIMS[int(now) % len(_GAME_ANIMS)])

            comment = _game_comment(data)
            if comment and now - self._last_say_at >= max(4.0, _as_float(self.cfg.get("say_gap_sec"), 20.0) * 0.35):
                # 游戏里的短评已经按步数节流；这里直接投放，不再被通用 say_gap 挡住。
                self.say(comment, duration_ms=6000, force=True)
            return
        if kind == "end":
            self.game_end(self._game_name or str(data.get("game") or ""), data)
            return
        if kind == "error":
            self.status("error", str(data.get("error") or "游戏窗口没开成")[:60])
            self.say("这局没开起来……", force=True, duration_ms=6000)

    def game_end(self, game: str, result: dict[str, Any] | None = None) -> dict[str, Any]:
        result = result or {}
        with self._lock:
            self._game_active = False
            self._game_name = str(game or self._game_name or "")
        ok = bool(result.get("ok", True))
        score = int(result.get("score") or 0)
        record = bool(result.get("record"))
        mode = str(result.get("mode") or "")
        if not ok:
            self.status("error", f"{self._game_name or '游戏'}没开成")
            self.say(f"{self._game_name or '游戏'}没开起来，先不玩了。", force=True, duration_ms=7000)
            self.play_anim("工作状态-垂头叹气冒汗")
        else:
            label = f"{self._game_name or '游戏'}打完了：{score} 分"
            if record:
                label += "，破纪录"
            self.status("success", label)
            self.say(label + ("！" if record else "。"), force=True, duration_ms=9000)
            self.play_anim(_WIN_ANIMS[0] if record else _WIN_ANIMS[1])
        # 结果展示一会儿再收回外部槽，避免一直占着“成功”；新一局已经开始时不要清掉它。
        def _clear_if_idle() -> None:
            if not self._game_active:
                self.clear_status()

        timer = threading.Timer(18.0, _clear_if_idle)
        timer.daemon = True
        timer.start()
        return {"ok": ok}

    def game_failed(self, error: str) -> None:
        self.status("error", str(error or "游戏失败")[:60])
        self.say("这局没开起来……", force=True, duration_ms=6000)


def _clean_text(text: Any, limit: int = 80) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    value = value.replace("**", "").replace("`", "")
    if len(value) > limit:
        value = value[: limit - 1].rstrip() + "…"
    return value


def _mood_anim(mood: str) -> str:
    value = str(mood or "")
    if any(word in value for word in ("开心", "高兴", "雀跃", "轻松", "满足")):
        return "点击回应-开心跃动"
    if any(word in value for word in ("生气", "烦", "炸毛", "不爽")):
        return "点击回应-傲娇生气"
    if any(word in value for word in ("累", "困", "低落", "丧", "闷")):
        return "原地小憩沉眠"
    return ""


def _verb_anim(verb: str) -> str:
    mapping = {
        "edit_code": "写代码",
        "run_tests": "写代码",
        "write_test": "写代码",
        "learn": "轻快记录",
        "search": "深度思考碎碎念",
        "draw": "凭空生花",
        "play": "玩游戏气急败坏",
        "write_diary": "照镜子",
        "write_memory": "深度思考碎碎念",
        "send_message": "点击回应-元气挥手",
        "touch_qzone": "照镜子",
    }
    return mapping.get(str(verb or ""), "深度思考碎碎念")


def _verb_label(verb: str) -> str:
    mapping = {
        "edit_code": "刚改完代码",
        "run_tests": "刚跑完测试",
        "learn": "刚学了点东西",
        "search": "刚查了资料",
        "draw": "刚画了张图",
        "play": "刚玩了一局",
        "write_diary": "刚写了日记",
        "write_memory": "刚记了点东西",
        "send_message": "刚发了条消息",
    }
    return mapping.get(str(verb or ""), "")


def _game_comment(data: dict[str, Any]) -> str:
    gained = int(data.get("gained") or 0)
    biggest = int(data.get("biggest") or 0)
    empty = int(data.get("empty") or 0)
    score = int(data.get("score") or 0)
    turn = int(data.get("turns") or 0)
    if gained >= 128:
        return f"合出 {gained} 分，这步不亏。"
    if biggest >= 512 and biggest >= int(data.get("biggest_before") or 0):
        return f"{biggest} 出来了，先护着它。"
    if empty <= 3:
        return "快没空格了，别堵死我。"
    if score >= int(data.get("best_before") or 0) > 0:
        return "好像要破纪录了，别催。"
    if turn and turn % 25 == 0:
        return "我还在看棋盘，手别抖。"
    if empty >= 10:
        return "地方还宽，先铺开。"
    return ""


def _cfg_for_hooks() -> DesktopPet:
    return for_config(_GLOBAL_CFG)
