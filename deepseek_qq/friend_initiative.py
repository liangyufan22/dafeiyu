"""她自己决定今天想找谁聊天。

不是“到点给好友发一条”那种定时问候（那是 `brain_ticks._friend_daily_tick`
干的活，纯按时间表推进，跟她在想什么没关系），而是：

1. 先看**有没有由头**——上次聊天没接完的话、记忆里关于他的新鲜事、
   她自己今天想说的东西、或者单纯很久没见了；
2. 有由头才给他打分，分最高且过了门槛的那个人才开口；
3. 她不想说话的时候（累、生气、低电量）就不找，宁可不说；
4. 找到人之后记账，同一个人几天内不重复骚扰；连着两次没回就不再找。

这一层是纯逻辑（读文件、算分、记账），不碰网络也不调模型；
生成和发送在 `brain_ticks.friend_initiative_tick()` 里，复用好友消息那套管线。
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
from . import adaptive

log = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "per_day": 20,           # 一天最多主动找几个人（阿明 11-06：要 20 个）
    "min_gap_hours": 0.6,    # 两次主动之间至少隔这么久（20 人/天，约 36 分钟一个）
    "per_friend_days": 1,    # 同一个人几天内不重复找
    "min_idle_hours": 3,     # 对方上次说话到现在，至少隔这么久
    "quiet_hours": "0-8",    # 她自己的安静时段，不主动
    "max_unanswered": 2,     # 连着几次没回就不再找他
    "need_score": 0.42,      # 低于这个分就不开口（由头够就开口，别太挑剔）
    "max_chars": 200,
    # 好感度对"想找谁"的影响：0.55 表示 warmth 从 0→1 能带来 ±0.275 分
    "warmth_weight": 0.55,
    # 不再追着他上次没接的话头——阿明嫌她"总追着之前的事不放"
    "follow_unfinished": False,
    # 分享素材箱最多给多少字（塞进提示词当"你手边能聊的"）
    "share_chars": 240,
}

# 由头的类型；每种给一个基础分，剩下的靠关系和状态加减
REASON_BASE = {
    "share": 0.66,        # 她手边正好有新东西想分享（刷到的、玩到的、写下的）
    "topic": 0.56,        # 她想带个新话题、顺嘴吐槽两句
    "quiet": 0.50,        # 他很久没出现了
    "memory": 0.48,       # 记忆里关于他的事——当话题引子，不当追问
    "missing": 0.44,      # 纯想念，要聊很久才有资格
    "own_news": 0.52,     # 兼容旧账本里的记录
    "unfinished": 0.34,   # 上次没接完的话头：默认不用，阿明嫌她追旧事
}

REASON_LABEL = {
    "share": "手边正好有想分享的",
    "topic": "想带个新话题、顺嘴吐槽两句",
    "quiet": "他好久没动静了",
    "memory": "想起他之前提过的事，拿去当话题引子",
    "missing": "就是想他了",
    "own_news": "自己今天有点想说的",
    "unfinished": "上次的话还没接完",
}

_QUESTION_TAIL = ("?", "？", "吗", "呢", "嘛", "吧")


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _quiet_now(now: datetime, spec: Any) -> bool:
    """安静时段判断：支持 "0-8"、"23-7"、[[0,8]] 这类写法。"""
    spans: list[tuple[int, int]] = []
    if isinstance(spec, str) and "-" in spec:
        try:
            start, end = [int(x) for x in spec.split("-", 1)]
            spans.append((start, end))
        except ValueError:
            return False
    elif isinstance(spec, (list, tuple)):
        for item in spec:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                try:
                    spans.append((int(item[0]), int(item[1])))
                except (TypeError, ValueError):
                    continue
    hour = now.hour
    for start, end in spans:
        if start <= end:
            if start <= hour < end:
                return True
        elif hour >= start or hour < end:  # 跨零点
            return True
    return False


class FriendInitiative:
    """想找谁聊——纯本地逻辑，能单独测。"""

    def __init__(
        self,
        data_dir: Path,
        cfg: Any = None,
        plans: Any = None,
        people: Any = None,
        hub: Any = None,
        store: Any = None,
        attitudes: Any = None,
    ):
        self.data_dir = Path(data_dir)
        self.cfg = cfg
        self.plans = plans
        self.people = people
        self.hub = hub
        self.store = store
        self.attitudes = attitudes  # 好感度（Attitudes）——好感越高越愿意主动找他
        self.path = self.data_dir / "friend_initiative.jsonl"
        self._cache: list[dict[str, Any]] | None = None

    # 发不出去的人（对方没加她 / 把我删了）：记下来，别每天撞门
    UNREACHABLE_KEY = "friend_unreachable"
    UNREACHABLE_HOURS = 24 * 14

    # 偶发送不出去（QQ 那边风控/EventChecker 抖动）：连着失败就不硬撞，先凉几小时
    SEND_FAIL_KEY = "friend_send_fails"
    SEND_FAIL_HOURS = 6.0
    SEND_FAILS_TO_SKIP = 2

    def send_fails(self, now: datetime | None = None) -> dict[int, dict[str, Any]]:
        """最近这阵子发失败过的号：{qq: {count, at, why}}（过期的自动不算）。"""
        now = now or datetime.now()
        raw = (getattr(self.store, "state", {}) or {}).get(self.SEND_FAIL_KEY) or {}
        out: dict[int, dict[str, Any]] = {}
        for key, row in dict(raw).items():
            try:
                qq = int(key)
            except (TypeError, ValueError):
                continue
            if not isinstance(row, dict):
                continue
            at = _parse_iso(row.get("at"))
            if at and (now - at).total_seconds() > self.SEND_FAIL_HOURS * 3600:
                continue          # 凉够了，可以再试
            out[qq] = row
        return out

    def mark_send_failed(self, qq: int, *, why: str = "", now: datetime | None = None) -> dict[str, Any]:
        """记一笔"这条没发出去"。连着失败到阈值，`candidates()` 就会先跳过这个人。"""
        now = now or datetime.now()
        state = getattr(self.store, "state", None)
        if not isinstance(state, dict):
            return {}
        book = state.setdefault(self.SEND_FAIL_KEY, {})
        if not isinstance(book, dict):
            book = {}
            state[self.SEND_FAIL_KEY] = book
        key = str(int(qq))
        row = book.get(key) if isinstance(book.get(key), dict) else {}
        count = int((row or {}).get("count") or 0) + 1
        book[key] = {
            **(row or {}),
            "count": count,
            "at": now.isoformat(timespec="seconds"),
            "why": (why or "发送失败")[:120],
        }
        return book[key]

    def note_send_ok(self, qq: int) -> None:
        """发出去了：把失败记账清掉（下次照常能找他）。"""
        state = getattr(self.store, "state", None)
        if not isinstance(state, dict):
            return
        book = state.get(self.SEND_FAIL_KEY)
        if isinstance(book, dict):
            book.pop(str(int(qq)), None)

    def unreachable(self, now: datetime | None = None) -> dict[int, dict[str, Any]]:
        now = now or datetime.now()
        raw = (getattr(self.store, "state", {}) or {}).get(self.UNREACHABLE_KEY) or {}
        out: dict[int, dict[str, Any]] = {}
        for key, row in dict(raw).items():
            try:
                qq = int(key)
            except (TypeError, ValueError):
                continue
            at = _parse_iso((row or {}).get("at")) if isinstance(row, dict) else None
            if at and (now - at).total_seconds() > self.UNREACHABLE_HOURS * 3600:
                continue  # 隔两周再试一次
            out[qq] = row if isinstance(row, dict) else {}
        return out

    def mark_unreachable(self, qq: int, *, why: str = "", now: datetime | None = None) -> None:
        """记一笔"这个号发不出去"，之后 candidates() 不会再挑他。"""
        now = now or datetime.now()
        state = getattr(self.store, "state", None)
        if not isinstance(state, dict):
            return
        book = state.setdefault(self.UNREACHABLE_KEY, {})
        if not isinstance(book, dict):
            book = {}
            state[self.UNREACHABLE_KEY] = book
        row = book.get(str(int(qq))) if isinstance(book.get(str(int(qq))), dict) else {}
        book[str(int(qq))] = {
            **(row or {}),
            "at": now.isoformat(timespec="seconds"),
            "why": (why or "发不出去")[:120],
            "tries": int((row or {}).get("tries") or 0) + 1,
        }

    # ---------- 配置 ----------
    def settings(self) -> dict[str, Any]:
        merged = dict(DEFAULTS)
        block: Any = None
        if self.cfg is not None:
            try:
                block = self.cfg.get("bot.friend_initiative")
            except Exception:  # noqa: BLE001 - 配置读不到就用默认
                block = None
        if isinstance(block, dict):
            merged.update({k: v for k, v in block.items() if v is not None})
        return merged

    # ---------- 账本 ----------
    def rows(self) -> list[dict[str, Any]]:
        if self._cache is not None:
            return self._cache
        out: list[dict[str, Any]] = []
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError:
            text = ""
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                out.append(item)
        self._cache = out
        return out

    def _append(self, row: dict[str, Any]) -> None:
        self.rows().append(row)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError as exc:
            log.warning("记主动聊天账本失败：%s", exc)

    def sent_today(self, now: datetime) -> int:
        today = now.date().isoformat()
        return sum(1 for r in self.rows() if str(r.get("date") or "") == today)

    def last_sent_at(self, now: datetime | None = None) -> datetime | None:
        latest: datetime | None = None
        for row in self.rows():
            ts = _parse_iso(row.get("at"))
            if ts and (latest is None or ts > latest):
                latest = ts
        return latest

    def last_to(self, qq: int) -> datetime | None:
        latest: datetime | None = None
        for row in self.rows():
            if int(row.get("qq") or 0) != int(qq):
                continue
            ts = _parse_iso(row.get("at"))
            if ts and (latest is None or ts > latest):
                latest = ts
        return latest

    def unanswered(self, qq: int) -> int:
        """他连着几次没回她——从最近一条往后数，直到遇到他回过的标记。"""
        items = [r for r in self.rows() if int(r.get("qq") or 0) == int(qq)]
        count = 0
        for row in reversed(items):
            if row.get("replied"):
                break
            count += 1
        return count

    def mark_sent(self, qq: int, name: str, reason: str, now: datetime, detail: str = "") -> None:
        self._append(
            {
                "at": now.isoformat(timespec="seconds"),
                "date": now.date().isoformat(),
                "qq": int(qq),
                "name": str(name or qq)[:40],
                "reason": str(reason)[:20],
                "detail": str(detail or "")[:120],
                "replied": False,
            }
        )

    def note_replied(self, qq: int, now: datetime | None = None) -> bool:
        """他回了——把最近一次没回的主动标记成已回，计数器自然清零。"""
        rows = self.rows()
        for row in reversed(rows):
            if int(row.get("qq") or 0) != int(qq):
                continue
            if row.get("replied"):
                break
            row["replied"] = True
            row["replied_at"] = (now or datetime.now()).isoformat(timespec="seconds")
            self._rewrite(rows)
            return True
        return False

    def _rewrite(self, rows: list[dict[str, Any]]) -> None:
        try:
            text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
            self.path.write_text(text, encoding="utf-8")
        except OSError as exc:
            log.warning("重写主动聊天账本失败：%s", exc)

    # ---------- 素材 ----------
    def _history(self, qq: int, limit: int = 12) -> list[dict[str, Any]]:
        if self.store is None:
            return []
        try:
            return list(self.store.history(qq, limit) or [])
        except Exception:  # noqa: BLE001
            return []

    def _history_count(self, qq: int) -> int:
        if self.store is None:
            return 0
        try:
            return int(self.store.history_count(qq) or 0)
        except Exception:  # noqa: BLE001
            return 0

    def _name_of(self, qq: int, friends: dict[int, dict[str, Any]] | None = None) -> str:
        friend = (friends or {}).get(int(qq)) or {}
        name = friend.get("remark") or friend.get("nickname")
        if not name and self.plans is not None:
            try:
                name = (self.plans.get(qq) or {}).get("name")
            except Exception:  # noqa: BLE001
                name = ""
        return str(name or qq)[:40]

    def _person_bank(self, qq: int):
        if self.hub is None:
            return None
        try:
            return self.hub.person_scope(qq).bank
        except Exception:  # noqa: BLE001
            return None

    def _warmth_of(self, qq: int) -> float:
        """对某个人的好感度（0~1）。好感高的人，她更愿意主动去找。"""
        att = getattr(self, "attitudes", None)
        if att is None:
            return 0.55
        try:
            entry = att.get(int(qq)) or {}
            return max(0.0, min(1.0, float(entry.get("warmth", 0.55))))
        except Exception:  # noqa: BLE001
            return 0.55

    def _share_box(self, now: datetime) -> list[str]:
        """她手边能拿去聊的东西。

        2026-11-07：以前这里自己抄了一遍"B站 + 游戏 + 念头"的取料逻辑，
        跟主人那条线（`talk_material`）各写各的，于是两边能聊到的东西不一样。
        现在统一走 `talk_material.collect()`：B站/游戏/日记/代码/书/群/记忆/约定
        八路素材，一处维护。取不到再退回"心里冒出来的念头"。
        """
        bits: list[str] = []
        try:
            from . import talk_material

            cards = talk_material.collect(
                now,
                store=self.store,
                cfg=self.cfg,
                persona=None,
                limit_hours=48,
            )
            for card in talk_material.pick(cards, now, state=(getattr(self.store, "state", {}) or {}), k=3):
                bits.append(card.line(now).lstrip("- ").strip()[:120])
        except Exception as exc:  # noqa: BLE001
            log.debug("取素材失败：%s", exc)
        if bits:
            return bits[:3]
        state = getattr(self.store, "state", {}) if self.store is not None else {}
        mind = state.get("mind") or {}
        for thought in list(mind.get("thoughts") or [])[:3]:
            text = str(thought or "").strip()
            if 10 <= len(text) <= 100:
                bits.append(text)
        return bits[:3]

    def _share_hook(self, now: datetime) -> tuple[str, str] | None:
        """手边有想分享的东西——这是他现在最想要的那种主动。"""
        bits = self._share_box(now)
        if not bits:
            return None
        return ("share", bits[0])

    def _memory_hook(self, qq: int, now: datetime) -> tuple[str, str] | None:
        """记忆里关于他的、还热着的事。"""
        bank = self._person_bank(qq)
        if bank is None:
            return None
        best: tuple[float, str, str] | None = None
        for tier in ("facts", "episodes"):
            for row in getattr(bank, tier, []) or []:
                ts = _parse_iso(row.get("ts") or row.get("at"))
                if not ts:
                    continue
                age_days = (now - ts).total_seconds() / 86400.0
                if age_days > 10 or age_days < 0:
                    continue
                importance = float(row.get("importance") or 0.4)
                if importance < 0.5:
                    continue
                text = str(row.get("text") or row.get("summary") or "").strip()
                if len(text) < 6:
                    continue
                score = importance + max(0.0, 0.3 - age_days / 40.0)
                if best is None or score > best[0]:
                    best = (score, tier, text[:120])
        if best is None:
            return None
        return ("memory", f"他之前说过：{best[2]}")

    def _unfinished_hook(self, qq: int) -> tuple[str, str] | None:
        """上次她问了他一句，他没接——由头最自然。"""
        items = [m for m in self._history(qq, 12) if str(m.get("text") or "").strip()]
        if len(items) < 2:
            return None
        last = items[-1]
        if str(last.get("role") or "") != "assistant":
            return None
        text = str(last.get("text") or "").strip()
        if not text.endswith(_QUESTION_TAIL):
            return None
        return ("unfinished", f"上次我问了他：{text[:80]}")

    def _own_news_hook(self, now: datetime) -> tuple[str, str] | None:
        """她自己今天有没有想分享的事——日记、玩的游戏、心里挂着的话。"""
        state = getattr(self.store, "state", {}) if self.store is not None else {}
        thoughts: list[str] = []
        mind = state.get("mind") or {}
        for item in (mind.get("thoughts") or [])[:4]:
            text = str(item or "").strip()
            if 6 <= len(text) <= 100:
                thoughts.append(text)
        for goal in (mind.get("goals") or [])[:4]:
            text = str((goal or {}).get("text") or "").strip()
            if str((goal or {}).get("kind") or "") == "expression" and 4 <= len(text) <= 80:
                thoughts.append(text)
        if not thoughts:
            return None
        return ("topic", thoughts[0])

    def _idle_hours(self, qq: int, now: datetime) -> float:
        items = self._history(qq, 6)
        last_ts = None
        for item in reversed(items):
            ts = _parse_iso(item.get("ts"))
            if ts:
                last_ts = ts
                break
        if last_ts is None:
            return 24.0 * 30
        return max(0.0, (now - last_ts).total_seconds() / 3600.0)

    # ---------- 候选与打分 ----------
    def _pool(self, friends: dict[int, dict[str, Any]] | None) -> list[int]:
        pool: set[int] = set()
        owner = 0
        if self.store is not None:
            try:
                owner = int(getattr(self.store, "state", {}).get("owner_qq") or 0)
            except Exception:  # noqa: BLE001
                owner = 0
            self_id = 0
            try:
                self_id = int(getattr(self.store, "state", {}).get("self_id") or 0)
            except Exception:  # noqa: BLE001
                self_id = 0
        else:
            self_id = 0
        history_dir = self.data_dir / "history"
        if self.store is not None:
            alt = getattr(self.store, "history_dir", None)
            if alt:
                history_dir = Path(alt)
        try:
            for path in history_dir.glob("*.jsonl"):
                try:
                    qq = int(path.stem)
                except ValueError:
                    continue
                if qq and qq != owner and qq != self_id:
                    pool.add(qq)
        except OSError as exc:
            _se.handle("friend_initiative.py::FriendInitiative._pool::1", exc, level="log")
        if self.plans is not None:
            try:
                for key in (self.plans.all() or {}):
                    try:
                        qq = int(key)
                    except (TypeError, ValueError):
                        continue
                    if qq and qq != owner and qq != self_id:
                        pool.add(qq)
            except Exception as exc:  # noqa: BLE001
                _se.handle("friend_initiative.py::FriendInitiative._pool::1", exc, level="silent")
        # 好友名单是"能不能私聊"的唯一真相：拿得到就跟它取交集，
        # 别等发失败了再记账（那是治标）。空名单 = 接口没拿到，只能退化成旧行为。
        if friends:
            known = {int(qq) for qq in friends if qq}
            known.discard(owner)
            known.discard(self_id)
            pool &= known
        for qq in (friends or {}):
            if qq and qq != owner and qq != self_id:
                pool.add(int(qq))
        # 被她关掉的人不找
        if self.plans is not None:
            blocked = set()
            for qq in pool:
                try:
                    if not self.plans.chat_enabled(qq):
                        blocked.add(qq)
                except Exception:  # noqa: BLE001
                    continue
            pool -= blocked
        return sorted(pool)

    def candidates(
        self,
        now: datetime | None = None,
        *,
        friends: dict[int, dict[str, Any]] | None = None,
        drives: dict[str, Any] | None = None,
        attitude: dict[str, Any] | None = None,
        attitudes: Any = None,
        top: int = 8,
    ) -> list[dict[str, Any]]:
        """列出她现在想找的人，按分排序；被挡掉的人不出现在结果里。"""
        now = now or datetime.now()
        settings = self.settings()
        result: list[dict[str, Any]] = []
        drive_levels = (drives or {}).get("levels") or {}
        warmth = float((attitude or {}).get("warmth") or 0.55)
        anger = float((attitude or {}).get("anger") or 0)
        if attitudes is None:
            attitudes = getattr(self, "attitudes", None)
        rest = float(drive_levels.get("rest") or 0)
        affiliation = float(drive_levels.get("affiliation") or 0)
        expression = float(drive_levels.get("expression") or 0)

        unreachable = self.unreachable(now)
        # 连续发不出去的先凉着：QQ 那边 EventChecker 一抖动，硬撞只会刷一屏失败日志
        cooling = {
            qq for qq, row in self.send_fails(now).items()
            if int((row or {}).get("count") or 0) >= self.SEND_FAILS_TO_SKIP
        }
        for qq in self._pool(friends):
            if int(qq) in unreachable:
                continue  # 对方没加她 / 把她删了，别再撞门
            if int(qq) in cooling:
                continue  # 刚连着发失败两次，过几小时再说
            idle_hours = self._idle_hours(qq, now)
            if idle_hours < float(settings.get("min_idle_hours", 5)):
                continue
            last_to = self.last_to(qq)
            if last_to and (now - last_to) < timedelta(days=float(settings.get("per_friend_days", 2))):
                continue
            if self.unanswered(qq) >= int(settings.get("max_unanswered", 2)):
                continue
            # 顺序就是"她心里先想到什么"：手边的分享 > 带个新话题 > 记忆里的引子
            # （"上次没接完的话头"放到最后，还要显式开 follow_unfinished 才用）
            hook = self._share_hook(now)
            if hook is None:
                hook = self._own_news_hook(now)
            if hook is None:
                hook = self._memory_hook(qq, now)
            if hook is None and settings.get("follow_unfinished"):
                hook = self._unfinished_hook(qq)
            if hook is None and idle_hours >= 24 * 7:
                hook = ("quiet", "他好久没来了")
            if hook is None and idle_hours >= 24 * 3 and affiliation >= 0.25:
                hook = ("missing", "有点想他")
            if hook is None:
                continue
            kind, detail = hook
            mine = self._warmth_of(qq)
            s = adaptive.signals()
            score = adaptive.initiative_reason_base(
                kind,
                affiliation=affiliation,
                expression=expression,
                relationship=s["relationship"],
            )
            # 亲密度本身是一条底线：很想他时，哪怕没有新鲜事也不该被算成“没由头”。
            score = max(score, 0.18 + 0.40 * affiliation)
            # 历史互动不是固定 +0.12 封顶，而是饱和增长；关系越深，熟悉度越值钱。
            score += (0.10 + 0.10 * s["relationship"]) * (1.0 - math.exp(-max(0, self._history_count(qq)) / 50.0))
            score += max(0.0, affiliation - 0.3) * (0.15 + 0.30 * s["relationship"])
            score += max(0.0, expression - 0.4) * (0.10 + 0.25 * s["need"])
            score -= max(0.0, rest - 0.6) * (0.35 + 0.60 * adaptive.pressure(s))
            if anger >= 40:
                score -= 0.10 + 0.25 * s["anger"]
            # 好感度：越高越想找他；权重由当前关系深度决定，不是固定 0.55。
            score += (mine - 0.5) * (0.15 + 0.70 * s["relationship"])
            if mine >= 0.7:
                score += 0.02 + 0.10 * s["relationship"]
            if idle_hours > 24 * 14:
                score += 0.02 + 0.06 * s["affiliation"]  # 太久没见，补一点
            name = self._name_of(qq, friends)
            result.append(
                {
                    "qq": int(qq),
                    "name": name,
                    "reason": kind,
                    "reason_label": REASON_LABEL.get(kind, "想找他聊聊"),
                    "detail": detail,
                    "score": round(max(0.0, min(1.0, score)), 3),
                    "warmth": round(mine, 3),
                    "idle_hours": round(idle_hours, 1),
                    "unanswered": self.unanswered(qq),
                }
            )
        result.sort(key=lambda item: (item["score"], item["idle_hours"]), reverse=True)
        return result[: max(1, int(top))]

    def blocked_reason(self, now: datetime | None = None) -> str:
        """现在为什么不能主动找人（给命令和日志看）。返回空串表示可以。"""
        now = now or datetime.now()
        settings = self.settings()
        if not settings.get("enabled", True):
            return "功能关了"
        if _quiet_now(now, settings.get("quiet_hours")):
            return "她在安静时段"
        if self.sent_today(now) >= int(settings.get("per_day", 3)):
            return "今天找的人够多了"
        last = self.last_sent_at(now)
        if last and (now - last) < timedelta(hours=float(settings.get("min_gap_hours", 2.5))):
            return "刚找过人，缓一缓"
        return ""

    def decide(
        self,
        now: datetime | None = None,
        *,
        friends: dict[int, dict[str, Any]] | None = None,
        drives: dict[str, Any] | None = None,
        attitude: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """决定现在就找谁；没有像样的由头就不找（返回 None）。"""
        now = now or datetime.now()
        if self.blocked_reason(now):
            return None
        settings = self.settings()
        for item in self.candidates(now, friends=friends, drives=drives, attitude=attitude):
            if item["score"] >= float(settings.get("need_score", 0.42)):
                return item
        return None

    def recent(self, limit: int = 20) -> list[dict[str, Any]]:
        return list(reversed(self.rows()))[: max(1, int(limit))]