"""后台节奏：按任务重要性和真实耗时分级调度。

优化原则：
- 先跑睡眠、补接、安慰、主动、提醒这些和对话直接相关的快任务
- 记忆整理、群记忆、学习、找书等重任务降低频率，避免每 30 秒抢资源
- 单个任务异常不再中断整轮调度
- 每个任务记录耗时，超过 2 秒写 warning，方便定位卡顿
- 同一时间只允许一个调度 tick，防止堆积

参考：Horvitz (1999) 中断管理；Linux CFS 的分级调度思想。
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Callable

from .brain import Brain
from .config import Config
from .memory import Store
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)


class Scheduler(threading.Thread):
    # 连续失败后的等待（秒）：1 / 2 / 4 / 8 / 16 / 32 / 60 分钟，之后一直 60 分钟
    BACKOFF_STEPS = (60.0, 120.0, 240.0, 480.0, 960.0, 1920.0, 3600.0)

    def __init__(self, brain: Brain, store: Store, cfg: Config, interval: float = 30.0):
        super().__init__(daemon=True, name="scheduler")
        self.brain = brain
        self.store = store
        self.cfg = cfg
        self.interval = max(5.0, float(interval))
        self._stop = threading.Event()
        self._tick_lock = threading.Lock()
        self._last: dict[str, datetime] = {}
        # 慢任务在这里跑，避免把 30 秒一次的心跳卡住
        # 47 个任务里 6 个是重活（记忆/群记忆/B站/mind…），3 个线程会让它们互相饿死
        workers = max(2, int(cfg.get("bot.scheduler.workers", 6) or 6))
        # 2 秒就报警太吵：mind / B站学习本来就要等模型
        self.slow_seconds = float(cfg.get("bot.scheduler.slow_seconds", 8) or 8)
        self.slow_ratio = float(cfg.get("bot.scheduler.slow_ratio", 0.8) or 0.8)
        # 少数任务天生慢（要等模型回话），单独给个阈值，别天天刷"耗时 27 秒"
        overrides = cfg.get("bot.scheduler.slow_overrides") or {}
        self.slow_overrides = {
            str(k): float(v) for k, v in dict(overrides).items() if v
        } if isinstance(overrides, dict) else {}
        self._slow_warned: dict[str, float] = {}
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="slow-task")
        self._running: set[str] = set()
        # 每个任务被跳过多少轮：以前只写 log.debug，等于无声丢轮
        self._skips: dict[str, int] = {}
        # 面板要看的三样：本该多久跑一次、平均跑多久、最近一次失败原因
        self._intervals: dict[str, float] = {}
        self._cost: dict[str, float] = {}
        self._errors: dict[str, dict[str, Any]] = {}
        # 失败退避（P3，2026-11-12）：连着出错就按 1→2→4→8→16→32→60 分钟往后躲
        self._fails: dict[str, int] = {}
        self._retry_at: dict[str, datetime] = {}
        self._backoff_skips: dict[str, int] = {}

    def status(self) -> dict[str, Any]:
        now = datetime.now()
        intervals = dict(getattr(self, "_intervals", None) or {})
        cost = dict(getattr(self, "_cost", None) or {})
        errors = dict(getattr(self, "_errors", None) or {})
        rows = []
        for name, last in self._last.items():
            want = float(intervals.get(name) or 0)
            late = (now - last).total_seconds()
            rows.append({
                "name": name,
                "last": last.isoformat(timespec="seconds"),
                "ago": int(late),
                "every": int(want),
                # 超过应有间隔的 3 倍还没跑（或者压根没排上），面板标黄
                "late": bool(want and late > want * 3),
                "seconds": round(float(cost.get(name) or 0), 2),
                "slow": bool(float(cost.get(name) or 0) >= 2.0),
                "skips": int((getattr(self, "_skips", None) or {}).get(name, 0)),
                "failures": int((errors.get(name) or {}).get("count", 0)),
                "last_error": str((errors.get(name) or {}).get("error") or ""),
                "error_at": str((errors.get(name) or {}).get("at") or ""),
                "running": name in self._running,
                "fails": int((getattr(self, "_fails", None) or {}).get(name, 0)),
                "retry_at": (
                    (getattr(self, "_retry_at", None) or {}).get(name).isoformat(timespec="seconds")
                    if (getattr(self, "_retry_at", None) or {}).get(name) else ""
                ),
                "backoff_skips": int(
                    (getattr(self, "_backoff_skips", None) or {}).get(name, 0)
                ),
            })
        rows.sort(key=lambda r: (-r["failures"], -r["ago"]))
        return {
            "interval": self.interval,
            "last_runs": {
                name: value.isoformat(timespec="seconds")
                for name, value in self._last.items()
            },
            "task_count": len(self._last),
            "skips": dict(getattr(self, "_skips", None) or {}),
            "workers": int(getattr(self._pool, "_max_workers", 0) or 0),
            "running": sorted(self._running),
            "tasks": rows,
            "late": [r["name"] for r in rows if r["late"]],
            "failing": [r["name"] for r in rows if r["failures"]],
        }

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        log.info("调度器启动，每 %.0f 秒检查一次", self.interval)
        while not self._stop.wait(self.interval):
            try:
                self.tick()
            except Exception:  # noqa: BLE001
                log.exception("调度器 tick 出错（已忽略，继续运行）")

    def _run_bg(self, name: str, now: datetime, interval: float, fn: Callable[[], Any]) -> None:
        """慢任务丢线程池：它们动辄 15 秒，同步跑会把整个 tick 卡住。

        游戏模式下直接跳过（他在打游戏，别抢 CPU）。
        """
        if self._game_mode_skip(name):
            return
        # 退避期就别再撞了（测试里的 Stub 没有这个方法，所以用 getattr 兜一下）
        _blocked = getattr(self, "_backoff_blocked", None)
        if _blocked is not None and _blocked(name, now):
            return
        last = self._last.get(name)
        if last and (now - last).total_seconds() < interval:
            return
        if name in self._running:
            # 用 getattr 兜一下：测试里会拿 Stub 当 self 调进来，没有 _skips
            skips = getattr(self, "_skips", None)
            if skips is None:
                skips = self._skips = {}
            skips[name] = int(skips.get(name, 0)) + 1
            hits = skips[name]
            if hits <= 3 or hits % 20 == 0:
                log.warning("任务 %s 上次还没跑完，跳过这一轮（累计 %d 次）", name, hits)
            return
        self._last[name] = now
        self._running.add(name)
        try:
            self._intervals[name] = float(interval)
        except (AttributeError, TypeError, ValueError) as exc:
            _se.handle("scheduler.py::Scheduler._run_bg::1", exc, level="log")

        def worker() -> None:
            started = time.perf_counter()
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                log.exception("后台任务 %s 出错（已隔离）", name)
                self._note_failure(name, exc)
            else:
                _ok = getattr(self, "_note_success", None)
                if _ok is not None:
                    _ok(name)
            finally:
                elapsed = time.perf_counter() - started
                self._running.discard(name)
                try:
                    self._cost[name] = elapsed
                except AttributeError as exc:
                    _se.handle("scheduler.py::Scheduler._run_bg.worker::1", exc, level="log")
                if elapsed >= self._limit_for(name):
                    log.warning("后台任务 %s 耗时 %.1f 秒（超过自己间隔的 %s 倍门槛 %.0f 秒）",
                                name, elapsed, self.slow_ratio, self._limit_for(name))

        self._pool.submit(worker)

    def _game_mode_skip(self, name: str) -> bool:
        gm = getattr(self.brain, "game_mode", None)
        try:
            return bool(gm is not None and gm.skip_task(name))
        except Exception:  # noqa: BLE001
            return False

    def _run(self, name: str, now: datetime, interval: float, fn: Callable[[], Any]) -> None:
        if self._game_mode_skip(name):
            return
        # 退避期就别再撞了（测试里的 Stub 没有这个方法，所以用 getattr 兜一下）
        _blocked = getattr(self, "_backoff_blocked", None)
        if _blocked is not None and _blocked(name, now):
            return
        last = self._last.get(name)
        if last and (now - last).total_seconds() < interval:
            return
        self._last[name] = now
        try:
            self._intervals[name] = float(interval)
        except (AttributeError, TypeError, ValueError) as exc:
            _se.handle("scheduler.py::Scheduler._run::1", exc, level="log")
        started = time.perf_counter()
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            log.exception("调度任务 %s 出错（已隔离）", name)
            self._note_failure(name, exc)
        else:
            _ok = getattr(self, "_note_success", None)
            if _ok is not None:
                _ok(name)
        finally:
            elapsed = time.perf_counter() - started
            try:
                self._cost[name] = elapsed
            except AttributeError as exc:
                _se.handle("scheduler.py::Scheduler._run::2", exc, level="log")
            if elapsed >= self._limit_for(name):
                log.warning("调度任务 %s 耗时 %.1f 秒（超过自己间隔的 %s 倍门槛 %.0f 秒）",
                            name, elapsed, self.slow_ratio, self._limit_for(name))

    def _limit_for(self, name: str) -> float:
        """这个任务多久算慢：**相对它自己的节奏**，不是绝对秒数。

        每 5 分钟跑一次、要等模型 20 秒的任务一点都不慢；
        每 30 秒跑一次却跑了 20 秒才是真问题（下一轮会开始堆）。
        所以门槛 = max(全局下限, 自己的间隔 × slow_ratio)；
        `bot.scheduler.slow_overrides` 点名的仍然优先（留给确实特殊的任务）。
        """
        override = (getattr(self, "slow_overrides", {}) or {}).get(name)
        if override:
            return float(override)
        floor = float(getattr(self, "slow_seconds", 8.0) or 8.0)
        interval = float((getattr(self, "_intervals", {}) or {}).get(name) or 0)
        ratio = float(getattr(self, "slow_ratio", 0.8) or 0.8)
        return max(floor, interval * ratio) if interval else floor

    def _note_failure(self, name: str, exc: BaseException) -> None:
        """记一笔失败，并安排下一次什么时候才准再试（退避）。"""
        try:
            self._errors[name] = {
                "count": int((self._errors.get(name) or {}).get("count", 0)) + 1,
                "error": ("%s: %s" % (type(exc).__name__, exc))[:200],
                "at": datetime.now().isoformat(timespec="seconds"),
            }
        except AttributeError as exc:
            _se.handle("scheduler.py::Scheduler._note_failure::1", exc, level="log")
        try:
            fails = int((getattr(self, "_fails", None) or {}).get(name) or 0) + 1
            if not isinstance(getattr(self, "_fails", None), dict):
                self._fails = {}
            self._fails[name] = fails
            wait = self._backoff_wait(fails)
            if not isinstance(getattr(self, "_retry_at", None), dict):
                self._retry_at = {}
            self._retry_at[name] = datetime.now() + timedelta(seconds=wait)
            if fails <= 3 or fails % 5 == 0:
                log.warning("任务 %s 连续失败 %d 次，%.0f 分钟内先不试了", name, fails, wait / 60)
        except (AttributeError, TypeError) as exc:
            _se.handle("scheduler.py::Scheduler._note_failure::2", exc, level="log")

    def _note_success(self, name: str) -> None:
        """跑成功一次：退避清零（别让一次旧故障永远压着这个任务）。"""
        try:
            fails = int((getattr(self, "_fails", None) or {}).get(name) or 0)
            if fails:
                log.info("任务 %s 恢复了（之前连错 %d 次）", name, fails)
            if isinstance(getattr(self, "_fails", None), dict):
                self._fails[name] = 0
            if isinstance(getattr(self, "_retry_at", None), dict):
                self._retry_at.pop(name, None)
        except (AttributeError, TypeError) as exc:
            _se.handle("scheduler.py::Scheduler._note_success::1", exc, level="log")

    def _backoff_wait(self, fails: int) -> float:
        """连续失败第 N 次要等多久（秒）。"""
        if fails <= 0:
            return 0.0
        steps = self.BACKOFF_STEPS
        return float(steps[min(fails - 1, len(steps) - 1)])

    def _backoff_blocked(self, name: str, now: datetime) -> bool:
        """这一轮是不是还在退避期里。"""
        try:
            until = (self._retry_at or {}).get(name)
            if not until or now >= until:
                return False
            if self._backoff_skips is None:
                self._backoff_skips = {}
            self._backoff_skips[name] = int(self._backoff_skips.get(name) or 0) + 1
            hits = self._backoff_skips[name]
            if hits <= 3 or hits % 20 == 0:
                log.info("任务 %s 在退避期（连错 %d 次，%s 再试，已跳过 %d 轮）",
                         name, int((self._fails or {}).get(name) or 0),
                         until.strftime("%H:%M"), hits)
            return True
        except (AttributeError, TypeError):
            return False

    def _feature(self, name: str) -> bool:
        """某个功能模块是否开启（配置里 bot.<name>.enabled）。关掉就不排它的任务。"""
        node = self.cfg.get(f"bot.{name}", {})
        if isinstance(node, dict):
            return bool(node.get("enabled", True))
        return True

    def tick(self, now: datetime | None = None) -> None:
        if not self._tick_lock.acquire(blocking=False):
            log.warning("上一轮调度还没结束，跳过这一轮")
            return
        try:
            now = now or datetime.now()
            self.store.roll_day(now)
            # 首次启动只跑快任务；重任务等一个完整周期，避免启动时抢资源
            if not self._last:
                for name, interval in (
                    ("reflect", 60), ("consolidate", 120), ("environment", 120),
                    ("memory_hub", 300), ("social_learning", 300),
                ):
                    self._last[name] = now

            # 4. 照 ticks_table.TICKS 跑一轮（加新任务只改那张表，不再手抄这里）
            from . import ticks_table

            for row in ticks_table.TICKS:
                if not ticks_table.feature_on(row, self.cfg):
                    continue
                if not ticks_table.gate_on(row, self.cfg):
                    continue
                every = ticks_table.interval_of(row, self.cfg)
                name = row["name"]
                call = row["call"]
                runner = self._run_bg if row.get("bg") else self._run
                try:
                    runner(name, now, every, lambda call=call, n=now: call(self.brain, n))
                except Exception as exc:  # noqa: BLE001
                    # 单条任务调度失败不该拖垮整轮（记一笔、继续下一个）
                    log.warning("排不进任务 %s：%s", name, exc)
        finally:
            self._tick_lock.release()
