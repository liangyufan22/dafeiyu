"""运行状态与聊天归档；长期记忆交给 MemoryBank。

    data/
      state.json          心情、计数、自我叙事、念头
      moments.json        发过的说说
      history/<qq>.jsonl  原始聊天记录（不设上下文上限）
      memory/             独立记忆库，见 memory_bank.py
"""

from __future__ import annotations

import json
import re

from . import state_store
import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .memory_bank import MemoryBank
from .people import PeopleMemory
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

MAX_HISTORY_LINES = 6000
MAX_SEEN = 400


def default_state(owner_name: str = "主人") -> dict[str, Any]:
    return {
        "owner_name": owner_name,
        "mood": {"valence": 0.1, "energy": 0.6, "label": "平静"},
        "self_narrative": "",
        "thoughts": [],
        "relationship": "熟悉，但还没到无话不谈",
        "last_user_at": None,
        "last_bot_at": None,
        "last_proactive_at": None,
        "last_proactive_check_at": None,
        "last_moment_at": None,
        "last_moment_attempt_at": None,
        "last_consolidate_at": None,
        "unanswered_proactive": 0,
        "daily": {"date": "", "proactive": 0, "moments": 0, "messages": 0},
        "reflection_pending": 0,
        "last_reflect_at": None,
        "muted_until": None,
        "seen_message_ids": [],
        "sent_moments": [],
        "state_mem_errors": 0,
    }


def _load_json(path: Path, fallback: dict[str, Any]) -> dict[str, Any]:
    if not path.exists():
        return fallback
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else fallback
    except (json.JSONDecodeError, OSError):
        backup = path.with_suffix(path.suffix + f".broken-{int(time.time())}")
        try:
            path.replace(backup)
        except OSError:
            log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: memory:L64 副路径，失败不影响本轮结果
        return fallback


def _atomic_write(path: Path, payload: str) -> None:
    """原子写。`tmp.replace` 在 Windows 上会被"别人正开着这个文件"挡下来。

    2026-11-12 实况：`[WinError 5] 拒绝访问：state.json.tmp -> state.json`
    （杀毒/资源管理器/控制台预览都可能短暂占住），以前这一次就直接丢了，
    日志里只留一句"状态没存上"。现在对**非空间不足**的 OSError 重试几轮。
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(payload, encoding="utf-8")
    last: OSError | None = None
    for wait in (0.0, 0.08, 0.25, 0.6):
        try:
            if wait:
                time.sleep(wait)
            tmp.replace(path)
            return
        except PermissionError as exc:   # WinError 5/32：被占用，等一下再试
            last = exc
            continue
        except OSError as exc:
            if getattr(exc, "errno", None) in (28, 112):   # 没空间 / 磁盘已满
                raise
            last = exc
            continue
    if last is not None:
        raise last


class Store:
    def __init__(self, data_dir: Path, owner_name: str = "主人"):
        self.dir = Path(data_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.dir / "state.json"
        self.moments_path = self.dir / "moments.json"
        self.history_dir = self.dir / "history"
        self.history_dir.mkdir(exist_ok=True)
        self.group_dir = self.dir / "groups"
        self.group_dir.mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.fresh = not self.state_path.exists()
        self.state = state_store.dual(_load_json(self.state_path, default_state(owner_name)))
        self.state.setdefault("owner_name", owner_name)
        for key, value in default_state(owner_name).items():
            self.state.setdefault(key, value)

        self._migrate_moments()
        self._sanitize_thoughts()
        self.bank = MemoryBank(self.dir)
        self.people = PeopleMemory(self.dir)
        self.moments: list[dict[str, Any]] = self._load_moments()

    def _sanitize_thoughts(self) -> None:
        """清掉旧版把 rounds 写成"2 次看到底"的念头，并去掉同一条视频的过期"正在看"。"""
        rows = [str(t or "").strip() for t in (self.state.get("thoughts") or []) if str(t or "").strip()]
        if not rows:
            return
        # 先把 "（2 次看到底）" 这种错误计数去掉；rounds 不是观看次数。
        cleaned: list[str] = []
        for text in rows:
            text = re.sub(r"（\s*\d+\s*次看到底\s*）", "", text).strip()
            if text:
                cleaned.append(text)
        # 同一条视频：后面已有"看完了"，前面的"正在看"就是过期状态。
        finished_titles = []
        for text in cleaned:
            m = re.match(r"(?:第\d+遍也)?看完了《(.+?)》", text)
            if m:
                finished_titles.append(m.group(1))
        cleaned = [t for t in cleaned
                   if not (t.startswith("正在看《") and
                           any(t.startswith(f"正在看《{title}》") for title in finished_titles))]
        # 去重、保序、留最后 8 条
        out: list[str] = []
        for text in cleaned:
            if text not in out:
                out.append(text)
        if out != rows:
            self.state["thoughts"] = out[-8:]
            try:
                self.save_state()
            except Exception as exc:  # noqa: BLE001
                _se.handle("memory.py::Store._sanitize_thoughts::1", exc, level="silent")

    def _migrate_moments(self) -> None:
        legacy = self.dir / "memory.json"
        if self.moments_path.exists() or not legacy.exists():
            return
        try:
            data = json.loads(legacy.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        items = data.get("moments") or []
        if items:
            _atomic_write(self.moments_path, json.dumps({"items": items}, ensure_ascii=False, indent=2))

    def _load_moments(self) -> list[dict[str, Any]]:
        if not self.moments_path.exists():
            return []
        try:
            data = json.loads(self.moments_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []
        items = data.get("items") if isinstance(data, dict) else data
        return [i for i in (items or []) if isinstance(i, dict)]

    # ---------- 持久化 ----------
    def _state_payload(self) -> str | None:
        """序列化状态；内存不足时只记故障，不把整个调度打崩。

        MemoryError 不是磁盘满，不能走 `_make_room` 那套；这里只做两件事：
        1. 把 `state_mem_errors` 记进状态，下一次成功后 health_watch 能看见；
        2. 返回 None，让调用方跳过这一轮写盘，保留旧 state.json。
        """
        try:
            return json.dumps(state_store.plain(self.state), ensure_ascii=False, indent=2)
        except MemoryError:
            errors = int(self.state.get("state_mem_errors", 0) or 0) + 1
            self.state["state_mem_errors"] = errors
            log.error("状态序列化内存不足（第 %d 次），本轮跳过写盘；旧 state.json 未动", errors)
            return None

    def save_state(self) -> bool:
        """写盘。失败不再静默：记数、限频告警，下次成功后自报"刚才丢了 N 次"。

        2026-11-10 20:58 起磁盘满，`state.json` 连写 15 次失败，日志里只有 traceback，
        控制台全绿、主人不知道 —— 所以这里必须留下可被 health_watch 看见的痕迹。
        """
        payload = self._state_payload()
        if payload is None:
            self._save_fails = int(getattr(self, "_save_fails", 0) or 0) + 1
            self.state["save_failures"] = self._save_fails
            return False
        with self.lock:
            try:
                _atomic_write(self.state_path, payload)
            except OSError as exc:
                # 先自己救一次：清掉能再生成的东西，腾出地方再写。
                # 2026-11-10 / 11-12 两次磁盘满，都是"写不进去 → 只打日志 → 状态丢了"。
                if self._make_room(exc):
                    try:
                        _atomic_write(self.state_path, payload)
                        self._last_sweep = f"腾了 {self._last_sweep}"
                        log.warning("磁盘满了，清掉临时文件后把状态存上了（%s）", self._last_sweep)
                        return True
                    except OSError as again:
                        exc = again
                self._save_fails = int(getattr(self, "_save_fails", 0) or 0) + 1
                self.state["save_failures"] = self._save_fails
                now = time.time()
                if now - float(getattr(self, "_save_warned_at", 0.0) or 0.0) > 300:
                    self._save_warned_at = now
                    log.warning("状态没存上（第 %d 次）：%s", self._save_fails, exc)
                return False
            if int(getattr(self, "_save_fails", 0) or 0):
                fails = int(self._save_fails)
                self._save_fails = 0
                self.state["save_failures"] = 0
                log.warning("状态又能存上了（之前有 %d 次没存）", fails)
                try:
                    _atomic_write(
                        self.state_path,
                        json.dumps(state_store.plain(self.state), ensure_ascii=False, indent=2),
                    )
                except OSError:
                    log.debug("可选步骤失败，跳过（%s）", __name__)  # silent-ok: memory:L181 副路径，失败不影响本轮结果
            return True

    def _make_room(self, exc: BaseException) -> bool:
        """磁盘写不进去时清掉能再生成的缓存。成功腾出空间返回 True。"""
        try:
            from . import disk_guard

            out = disk_guard.clean(
                self.dir,
                need_bytes=int(disk_guard.GB * 0.5),
                keep_days=2,
                keep_newest_backups=4,
            )
        except Exception as boom:  # noqa: BLE001
            log.warning("腾地方也失败了：%s", boom)
            return False
        self._last_sweep = f"{out.get('removed', 0)} 个文件 / {out.get('freed', 0) / 1048576:.1f} MB"
        if not out.get("freed"):
            return False
        self.state["save_cleanups"] = int(self.state.get("save_cleanups", 0) or 0) + 1
        log.warning("写盘失败（%s），已清理 %s", exc, self._last_sweep)
        return True

    def save_moments(self) -> None:
        with self.lock:
            _atomic_write(self.moments_path, json.dumps({"items": self.moments[-200:]}, ensure_ascii=False, indent=2))

    # ---------- 时间 / 每日计数 ----------
    def roll_day(self, now: datetime | None = None) -> None:
        now = now or datetime.now()
        today = now.date().isoformat()
        with self.lock:
            if self.state["daily"].get("date") != today:
                self.state["daily"] = {"date": today, "proactive": 0, "moments": 0, "messages": 0}
                self.save_state()

    def bump(self, key: str, now: datetime | None = None) -> int:
        self.roll_day(now)
        with self.lock:
            self.state["daily"][key] = int(self.state["daily"].get(key, 0)) + 1
            self.save_state()
            return self.state["daily"][key]

    # ---------- 聊天记录（原始档案） ----------
    def history_path(self, user_id: int) -> Path:
        return self.history_dir / f"{user_id}.jsonl"

    def append_history(self, user_id: int, role: str, text: str, **meta: Any) -> None:
        record = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "role": role,
            "text": text,
            **meta,
        }
        path = self.history_path(user_id)
        with self.lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def history(self, user_id: int, limit: int = 18) -> list[dict[str, Any]]:
        path = self.history_path(user_id)
        if not path.exists():
            return []
        with self.lock:
            lines = path.read_text(encoding="utf-8").splitlines()
        out = []
        for line in lines[-limit:]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    # ---------- 群聊上下文（谁说了什么） ----------
    def group_path(self, group_id: int) -> Path:
        return self.group_dir / f"{group_id}.jsonl"

    def group_ids(self) -> list[int]:
        ids: list[int] = []
        for path in self.group_dir.glob("*.jsonl"):
            try:
                ids.append(int(path.stem))
            except ValueError:
                continue
        return ids

    def append_group(
        self,
        group_id: int,
        role: str,
        text: str,
        name: str = "",
        user_id: int = 0,
        message_id: str = "",
        image: str = "",
        proactive: bool = False,
        reply_id: str = "",
        at_targets: list[int] | None = None,
    ) -> None:
        record = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "role": role,
            "text": text,
            "name": name,
            "user_id": user_id,
            "message_id": str(message_id),
            "proactive": bool(proactive),
            "reply_id": str(reply_id or ""),
            "at_targets": list(at_targets or []),
        }
        if image:
            record["image"] = image
        path = self.group_path(group_id)
        with self.lock:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            lines = path.read_text(encoding="utf-8").splitlines()
            if len(lines) > 1200:
                _atomic_write(path, "\n".join(lines[-800:]) + "\n")

    def group_history(self, group_id: int, limit: int = 16) -> list[dict[str, Any]]:
        path = self.group_path(group_id)
        if not path.exists():
            return []
        with self.lock:
            lines = path.read_text(encoding="utf-8").splitlines()
        out = []
        for line in lines[-limit:]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def history_count(self, user_id: int) -> int:
        path = self.history_path(user_id)
        if not path.exists():
            return 0
        with self.lock:
            return sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())

    def history_slice(self, user_id: int, start: int, limit: int = 400) -> list[dict[str, Any]]:
        """从第 start 条开始取；用于增量整理记忆。"""
        path = self.history_path(user_id)
        if not path.exists():
            return []
        with self.lock:
            lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        out = []
        for line in lines[start : start + limit]:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    def trim_history(self, user_id: int, keep: int = 3000) -> int:
        """裁剪过老的聊天，返回裁掉的行数（同时要把记忆游标往前挪）。"""
        path = self.history_path(user_id)
        if not path.exists():
            return 0
        with self.lock:
            lines = path.read_text(encoding="utf-8").splitlines()
            if len(lines) <= keep:
                return 0
            dropped = len(lines) - keep
            _atomic_write(path, "\n".join(lines[-keep:]) + "\n")
            return dropped

    # ---------- 心情 / 自我叙事 / 念头 ----------
    def set_mood(self, valence: Any, energy: Any, label: str | None = None) -> None:
        with self.lock:
            try:
                v = max(-1.0, min(1.0, float(valence)))
            except (TypeError, ValueError):
                v = float(self.state["mood"].get("valence", 0.0))
            try:
                e = max(0.0, min(1.0, float(energy)))
            except (TypeError, ValueError):
                e = float(self.state["mood"].get("energy", 0.5))
            if not label:
                # valence × energy 二维情绪标签
                if v >= 0.4 and e >= 0.6:
                    label = "开心"
                elif v >= 0.4 and e < 0.4:
                    label = "满足但懒得动"
                elif v >= 0.15 and e >= 0.6:
                    label = "轻快"
                elif v >= 0.15:
                    label = "还不错"
                elif v <= -0.4 and e >= 0.5:
                    label = "烦躁"
                elif v <= -0.4:
                    label = "低落"
                elif v <= -0.15 and e < 0.35:
                    label = "累得不想说话"
                elif v <= -0.15:
                    label = "有点闷"
                elif e < 0.3:
                    label = "犯困"
                else:
                    label = "平静"
            self.state["mood"] = {"valence": round(v, 3), "energy": round(e, 3), "label": label}
            self.save_state()

    def add_thought(self, text: str, *, replace_prefixes: tuple[str, ...] = ()) -> None:
        text = (text or "").strip()
        if not text:
            return
        with self.lock:
            thoughts = self.state.setdefault("thoughts", [])
            if replace_prefixes:
                thoughts = [t for t in thoughts
                            if not any(str(t).startswith(p) for p in replace_prefixes if p)]
            thoughts.append(text[:160])
            self.state["thoughts"] = thoughts[-8:]
            self.save_state()
        # 桌面实体：反思/主动决策里新加进来的念头也同步过去。
        # 失败就算了，不让桌宠拖累记忆写入。
        try:
            from . import desktop_pet

            desktop_pet.for_config().thought_async(text)
        except Exception as exc:  # noqa: BLE001
            _se.handle("memory.py::Store.add_thought::1", exc, level="silent")

    def set_self_narrative(self, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        with self.lock:
            self.state["self_narrative"] = text[:400]
            # v5：唯一自我状态是 life.identity；这里同步写进去，旧字段只留兼容。
            life = self.state.setdefault("life", {})
            if isinstance(life, dict):
                ident = life.setdefault("identity", {})
                if isinstance(ident, dict):
                    ident["narrative"] = text[:400]
                    ident["updated_at"] = datetime.now().isoformat(timespec="seconds")
            self.save_state()

    # ---------- 去重 ----------
    def is_new_message(self, message_id: str | int | None) -> bool:
        if not message_id:
            return True
        key = str(message_id)
        with self.lock:
            seen = self.state.setdefault("seen_message_ids", [])
            if key in seen:
                return False
            seen.append(key)
            self.state["seen_message_ids"] = seen[-MAX_SEEN:]
            return True

    # ---------- 说说 ----------
    def add_moment(self, content: str, tid: str = "", ok: bool = True, error: str = "") -> None:
        record = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "content": content,
            "tid": tid,
            "ok": ok,
            "error": error,
        }
        with self.lock:
            self.moments.append(record)
            self.moments = self.moments[-200:]
            self.save_moments()
            self.state["last_moment_at"] = record["ts"]
            if ok:
                self.state["sent_moments"] = (self.state.get("sent_moments") or [])[-20:] + [content[:80]]
            self.save_state()

    def recent_moment_texts(self, limit: int = 5) -> list[str]:
        with self.lock:
            return [m["content"] for m in self.moments if m.get("ok")][-limit:]

    # ---------- 导出 ----------
    def summary(self) -> dict[str, Any]:
        bank_stats = self.bank.stats()
        with self.lock:
            return {
                "mood": self.state["mood"],
                "relationship": self.state.get("relationship"),
                "self_narrative": self.state.get("self_narrative"),
                "thoughts": self.state.get("thoughts", [])[-5:],
                "facts": bank_stats["facts"],
                "episodes": bank_stats["episodes"],
                "journal": bank_stats["journal"],
                "knowledge": bank_stats["knowledge"],
                "core": bank_stats["core"],
                "profile": bank_stats["profile"],
                "moments": len(self.moments),
                "daily": self.state.get("daily"),
                "last_user_at": self.state.get("last_user_at"),
                "last_bot_at": self.state.get("last_bot_at"),
                "last_proactive_at": self.state.get("last_proactive_at"),
                "last_moment_at": self.state.get("last_moment_at"),
                "last_reflect_at": self.state.get("last_reflect_at"),
                "unanswered_proactive": self.state.get("unanswered_proactive", 0),
                "muted_until": self.state.get("muted_until"),
            }


__all__ = ["Store", "default_state", "MAX_HISTORY_LINES"]
