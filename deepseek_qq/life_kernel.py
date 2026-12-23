# -*- coding: utf-8 -*-
"""L7 自主性内核 v5（SelfCore）：把感知、意图、行动、反思、身份接成一条闭环。

v5 的根修（2026-12-09，阿明要求“从根源接入自主意识”）：

1. **感知不再空转**：私聊/群聊（含没叫她的旁听）、动作总线、日记、B 站、项目、
   空间、电脑、人物图都从同一个 `LifeEventLog` 进来；工作区不再只看见念头。
2. **意图不再被搜索冒充完成**：社交意图（contact/care/open_loop/promise）走
   `message`，只有对方回了才翻篇；`search` 只是 `searched`，不是 `done`。
3. **不再用疲劳撤意图**：重复话题只降优先级，不把正在推进的事直接拿下板。
4. **一个自我**：`LifeIdentity` 是唯一身份；`SelfModel` 读写同一张表；
   `Mind.reflect` 不再另写一份 self_narrative。
5. **群聊/私聊隐私**：身份/工作区渲染带 audience，群聊永远拿不到 private 档。
6. **全量接入**：12 个子系统按绿/黄/红/蓝四色进入 `sources`，红区永不自主，
   黄区只提案，蓝区只读感知。

它仍然不是“全自动乱发消息”：真正的发送仍走 `outbound` 总闸、睡眠/静音/频率
限制；这里只决定“此刻最值得推进什么”，并把结果写回同一本账。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .act_bus import ActBus
from . import autonomy_v6
from .cross_chat import CrossChatBoard
from .life_agency import LifeAgency, _similar, _bigrams, _topic, ACTIVE_STATUS
from .life_events import LifeEventLog
from .life_identity import LifeIdentity
from .life_reflect import LifeReflector
from .life_workspace import LifeWorkspace

log = logging.getLogger(__name__)

# 12 个子系统的接入级别。绿=可自主；黄=只提案/需确认；红=永不自主；蓝=只读感知。
SOURCE_LEVELS: dict[str, str] = {
    "kernel": "green",
    "dialog": "green",
    "persona": "green",
    "memory": "blue",
    "life": "green",
    "social": "blue",
    "senses": "blue",
    "output": "yellow",
    # 项目/写作是黄档：能推进自己的小项目，动主人仓库/发版仍需确认；
    # 与 autonomy_v5.CAPABILITIES 的 project 黄档保持一致。
    "selfdev": "green",
    "mindloop": "green",
    "ops": "red",
    "pc": "blue",
}

# 具体数据源 → 子系统
SOURCE_MAP: dict[str, str] = {
    "qq.private": "dialog",
    "qq.group": "dialog",
    "act_bus": "kernel",
    "diary": "life",
    "bili": "senses",
    "project": "selfdev",
    "social": "social",
    "qzone": "senses",
    "pc": "pc",
    "memory": "memory",
    "cross_chat": "mindloop",
}

_DEFAULT_PERMISSIONS = {
    "search": True,
    "learn": True,
    "message": True,
    "moment": False,
    "self_edit": False,
    "pc_action": False,
    "game": False,
    "mouse": False,
    "keyboard": False,
}

# 动作类型 ↔ 意图类型：只有对得上才允许把结果记到意图上。
ACTION_ITEM_KINDS = {
    "message": {"contact", "care", "open_loop", "promise", "expression"},
    "send": {"contact", "care", "open_loop", "promise", "expression"},
    "reply": {"contact", "care", "open_loop", "promise", "expression"},
    "search": {"project", "curiosity", "learn", "life"},
    "research": {"project", "curiosity", "learn", "life"},
    "lookup": {"project", "curiosity", "learn", "life"},
    "learn": {"project", "curiosity", "learn", "life"},
    "study": {"project", "curiosity", "learn", "life"},
    "read": {"project", "curiosity", "learn", "life"},
    "edit": {"project", "curiosity", "learn", "life"},
    "write": {"project", "curiosity", "learn", "life"},
    "project": {"project", "curiosity", "learn", "life"},
    "act": {"project", "curiosity", "learn", "life"},
    "moment": {"expression", "life"},
    "post": {"expression", "life"},
    "speak": {"expression", "life"},
    "note": {"life"},
    "rest": {"rest"},
}


def _now_iso(now: datetime | None = None) -> str:
    return (now or datetime.now()).isoformat(timespec="seconds")


def _parse(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def _clean(text: Any, limit: int = 500) -> str:
    return str(text or "").replace("\x00", "").strip()[:limit]


class LifeKernel:
    """自主性内核：每个 tick 只做“感知 → 选一件事 → 交出去/不做 → 写结果”。"""

    def __init__(
        self,
        store: Any,
        cfg: Any,
        *,
        self_agency: Any = None,
        llm: Any = None,
        persona: dict[str, Any] | None = None,
        self_model: Any = None,
        events: Any = None,
        memory_hub: Any = None,
        act_bus: Any = None,
        social_graph: Any = None,
        project_book: Any = None,
        diary: Any = None,
        bili_watch: Any = None,
        pc_world: Any = None,
        qzone: Any = None,
    ):
        self.store = store
        self.cfg = cfg
        self.self_agency = self_agency
        self.llm = llm
        self.persona = persona or {}
        self.self_model = self_model
        self.memory_hub = memory_hub
        self.act_bus = act_bus
        self.social_graph = social_graph
        self.project_book = project_book
        self.diary = diary
        self.bili_watch = bili_watch
        self.pc_world = pc_world
        self.qzone = qzone

        conf = cfg.get("bot.life_kernel", {}) if cfg is not None else {}
        if not isinstance(conf, dict):
            conf = {}
        self.enabled = bool(conf.get("enabled", True))
        self.shadow = bool(conf.get("shadow", False))
        self.context_inject = bool(conf.get("context_inject", True))
        self.agency_takeover = bool(conf.get("agency_takeover", True))
        self.reflection_structured = bool(conf.get("reflection_structured", True))
        # v6：权限不再只用于面板展示。max 模式把“自主”落成可执行白名单；
        # bot.life_kernel.permissions 仍可逐项覆盖，false 优先。
        self.mode = str(conf.get("mode") or autonomy_v6.config(cfg).get("mode") or "max").strip().lower()
        self.permissions = autonomy_v6.permissions(cfg)
        if isinstance(conf.get("permissions"), dict):
            self.permissions.update({k: bool(v) for k, v in conf["permissions"].items() if k in self.permissions})
        self.permissions.update({
            "game": False, "mouse": False, "keyboard": False,
        })

        data_dir = getattr(store, "dir", None) or "data"
        self.data_dir = Path(data_dir)
        self.data = store.state.setdefault("life", {})
        if not isinstance(self.data, dict):
            self.data = {}
            store.state["life"] = self.data
        self.data.setdefault("last_selected", "")
        self.data.setdefault("last_outcome", {})
        self.data.setdefault("last_tick_at", "")
        self.data.setdefault("last_daily_at", "")
        self.data.setdefault("source_seen", {})
        self.data.setdefault("last_decision", {})

        self.events = events or LifeEventLog(self.data_dir, enabled=self.enabled)
        self.workspace = LifeWorkspace(store, enabled=self.enabled)
        self.agency = LifeAgency(store, enabled=self.enabled)
        self.identity = LifeIdentity(
            store, persona=self.persona, self_model=self.self_model,
            agency=self.agency, enabled=self.enabled,
        )
        self.reflector = LifeReflector(
            store, llm=llm, memory_hub=memory_hub, events=self.events,
            agency=self.agency, identity=self.identity, enabled=self.enabled,
            )
        self.cross_chat = CrossChatBoard(
            store, cfg, events=self.events, memory_hub=memory_hub,
        )
        if self.project_book is None:
            try:
                from .project_book import ProjectBook

                self.project_book = ProjectBook(self.data_dir, {})
            except Exception as exc:  # noqa: BLE001
                log.debug("项目册初始化失败（不影响内核）：%s", exc)
                self.project_book = None
        # 让 SelfAgency 适配层共用同一张意图板，不再各建一个 LifeAgency。
        if self_agency is not None and hasattr(self_agency, "agency"):
            try:
                self_agency.agency = self.agency
            except Exception:  # noqa: BLE001
                pass
        # 同一个 tick 内只算一次工作区，避免重复存盘。
        self._winners_cache: list[dict[str, Any]] | None = None
        self._winners_at = ""
        if self.enabled:
            self.events.subscribe(self._on_event)
            self._release_legacy()

    # ------------------------------------------------------------------ 兼容
    def _release_legacy(self) -> None:
        """旧 SelfAgency/ Mind.goals 的一次性迁入；迁完不维护第二本账。"""
        if self.self_agency is not None:
            try:
                loops = list(getattr(self.self_agency, "data", {}).get("open_loops") or [])
                if loops:
                    self.agency.sync_from_self_agency(self.self_agency)
            except Exception as exc:  # noqa: BLE001
                log.debug("旧 SelfAgency 迁入失败：%s", exc)

    def _save(self) -> None:
        self.store.state["life"] = self.data
        try:
            self.store.save_state()
        except Exception as exc:  # noqa: BLE001
            log.debug("内核存盘失败（不阻塞）：%s", exc)

    # ------------------------------------------------------------------ 感知
    def _on_event(self, event: dict[str, Any]) -> None:
        """事件流 append 的统一监听：只让世界事件进工作区，不让念头回流。"""
        if not self.enabled or not isinstance(event, dict):
            return
        kind = str(event.get("type") or "")
        if kind.startswith(("thought", "reflection", "intention", "tick.", "note")):
            return
        try:
            self.workspace.ingest_events([event], max_items=1)
        except Exception as exc:  # noqa: BLE001
            log.debug("实时感知失败：%s", exc)

    def record_message(self, direction: str, event: Any, text: str | None = None,
                       *, ambient: bool = False) -> dict[str, Any]:
        """统一记录私聊/群聊入站或出站；群聊旁听也记，只是低 urgency。"""
        if not self.enabled or event is None:
            return {}
        direction = "out" if str(direction).lower() in ("out", "outgoing", "reply") else "in"
        if direction == "in" and getattr(event, "_life_logged", False):
            return getattr(event, "_life_event", {}) or {}
        text = _clean(text if text is not None else getattr(event, "text", ""), 1200)
        if not text:
            return {}
        try:
            uid = int(getattr(event, "user_id", 0) or 0)
        except (TypeError, ValueError):
            uid = 0
        try:
            gid = int(getattr(event, "group_id", 0) or 0)
        except (TypeError, ValueError):
            gid = 0
        is_group = bool(gid or getattr(event, "is_group", False))
        owner_qq = int(self.store.state.get("owner_qq") or 0)
        is_owner = bool(uid and uid == owner_qq)
        nickname = str(getattr(event, "nickname", "") or "").strip()
        direction = "out" if str(direction).lower() in ("out", "outgoing", "reply") else "in"
        if direction == "out":
            kind = "message.out"
        elif is_group:
            kind = "group.message"
        else:
            kind = "message.in"
        body = f"{nickname}: {text}" if (is_group and nickname) else text
        privacy = "group" if is_group else "private"
        source = f"qq.group:{gid}" if is_group else f"qq.private:{uid}"
        meta = {
            "user_id": uid,
            "group_id": gid,
            "ambient": bool(ambient),
            "is_owner": is_owner,
            "nickname": nickname,
            "direction": direction,
        }
        ev = self.events.append(
            kind, source=source, actor=("self" if direction == "out" else f"qq:{uid}"),
            text=body, evidence=[f"qq:{uid}"], privacy=privacy, meta=meta,
        )
        if ev:
            self.data.setdefault("source_seen", {})[
                "qq.group" if is_group else "qq.private"
            ] = _now_iso()
            self._save()
            try:
                if direction == "in":
                    event._life_logged = True
                    event._life_event = ev
                else:
                    event._life_out_logged = True
                    event._life_out_event = ev
            except Exception:  # noqa: BLE001
                pass
            # 主人私聊回话：等待中的社交意图翻篇。
            if direction == "in" and is_owner and not is_group:
                try:
                    self.agency.mark_replied(uid)
                except Exception:  # noqa: BLE001
                    pass
        return ev

    def record_note(self, text: str, *, now: datetime | None = None) -> dict[str, Any]:
        """把“她决定记一笔”写进生活流；note 不是待办，也不是完成证明。"""
        if not self.enabled:
            return {}
        text = _clean(text, 300)
        if not text:
            return {}
        ev = self.events.append(
            "note", source="self", actor="self", text=text,
            evidence=["life_kernel:note"], privacy="private",
            meta={"kind": "note"}, now=now,
        )
        if ev:
            try:
                self.workspace.ingest_events([ev], max_items=1)
            except Exception as exc:  # noqa: BLE001
                log.debug("note 进工作区失败：%s", exc)
        return ev

    def record_act(self, event: dict[str, Any]) -> dict[str, Any]:
        """ActBus.on_emit 的回调：把“她刚做完的事”写进生活流。"""
        if not self.enabled or not isinstance(event, dict):
            return {}
        verb = str(event.get("verb") or "").strip()
        summary = _clean(event.get("summary") or event.get("object") or "", 300)
        if not verb or not summary:
            return {}
        # 刷空间空转不写进生活流，避免把“看了 0 条”当经历。
        if verb == "touch_qzone" and ("0 条" in summary or "没新" in summary):
            return {}
        result = str(event.get("result") or "ok").lower()
        if result in ("ok", "success", "done", "sent"):
            kind = "action.sent" if verb == "send_message" else "action.done"
        elif result in ("blocked", "denied", "skip"):
            kind = "action.blocked"
        else:
            kind = "action.failed"
        act_id = str(event.get("id") or "")
        ev = self.events.append(
            kind, source="act_bus", actor="self", text=summary,
            evidence=[act_id] if act_id else [], privacy="private",
            meta={"verb": verb, "result": result, "object": event.get("object"), "act_id": act_id},
        )
        if act_id:
            self.data.setdefault("source_seen", {})[f"act:{act_id}"] = _now_iso()
            self._save()
        return ev

    def record_percept(self, kind: str, text: str, *, source: str = "world",
                       privacy: str = "private", key: str = "") -> dict[str, Any]:
        """外部世界感知统一入口；key 相同只记一次。"""
        if not self.enabled or not _clean(text):
            return {}
        key = str(key or f"{kind}:{source}:{_clean(text, 60)}")
        seen = self.data.setdefault("source_seen", {})
        if seen.get(key):
            return {}
        seen[key] = _now_iso()
        # source_seen 只留 7 天，避免状态无限涨
        cutoff = datetime.now() - timedelta(days=7)
        seen = {k: v for k, v in seen.items() if (_parse(v) or datetime.now()) >= cutoff}
        seen[key] = _now_iso()
        self.data["source_seen"] = seen
        ev = self.events.append(
            kind, source=source, actor="world", text=_clean(text, 700), privacy=privacy,
            meta={"source": source},
        )
        if ev:
            self.workspace.set_world(
                _clean(text, 500), source=source,
                urgency=0.6 if privacy == "private" else 0.45, privacy=privacy,
            )
        self._save()
        return ev

    # ------------------------------------------------------------------ 世界同步
    def maintain(self, now: datetime | None = None, *, deep: bool = False) -> dict[str, Any]:
        """常驻维护：把各子系统的新变化吸进事件流；不调用 LLM（除非每日反思到点）。"""
        if not self.enabled:
            return {}
        now = now or datetime.now()
        self._sync_project(now)
        self._sync_diary(now)
        self._sync_bili(now)
        self._sync_social(now)
        self._sync_memory(now)
        self._sync_act_bus(now)
        self._sync_pc(now)
        self._sync_qzone(now)
        try:
            self.cross_chat.refresh(now)
        except Exception as exc:  # noqa: BLE001
            log.debug("跨聊天刷新失败：%s", exc)
        if deep:
            try:
                self.daily_reflect(now)
            except Exception as exc:  # noqa: BLE001
                log.debug("每日反思失败：%s", exc)
        self.data["last_tick_at"] = _now_iso(now)
        self._save()
        return {"at": _now_iso(now), "events": len(self.events.recent(limit=20))}

    def _sync_project(self, now: datetime) -> None:
        if self.project_book is None:
            return
        try:
            item = self.project_book.current()
            if not item:
                return
            pid = str(item.get("id") or "")
            status = str(item.get("status") or "")
            text = self.project_book.brief(item) if hasattr(self.project_book, "brief") else ""
            if not text:
                text = f"当前项目：{item.get('title')}；计划：{' → '.join(item.get('plan') or [])[:240]}"
            self.record_percept(
                "percept.project", text, source=f"project:{pid}", key=f"project:{pid}:{status}",
            )
            self.workspace.set_project(str(text)[:400], source=f"project:{pid}")
        except Exception as exc:  # noqa: BLE001
            log.debug("同步项目失败：%s", exc)

    def _sync_diary(self, now: datetime) -> None:
        if self.diary is None:
            return
        try:
            rows = self.diary.entries(limit=1) if hasattr(self.diary, "entries") else []
            if not rows:
                return
            row = rows[0] if isinstance(rows[0], dict) else {}
            day = str(row.get("date") or row.get("day") or "")
            text = str(row.get("text") or row.get("content") or "").strip()
            if not text:
                return
            self.record_percept(
                "percept.diary", f"日记 {day}：{text}", source="diary", key=f"diary:{day}",
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("同步日记失败：%s", exc)

    def _sync_bili(self, now: datetime) -> None:
        watch = self.bili_watch
        if watch is None:
            return
        try:
            cur = watch.current() if hasattr(watch, "current") else None
            if not cur:
                return
            bvid = str(cur.get("bvid") or "")
            title = str(cur.get("title") or "")
            pct = int(watch.progress() if hasattr(watch, "progress") else 0)
            bucket = pct // 25
            self.record_percept(
                "percept.bili", f"正在看 B 站《{title}》进度 {pct}%",
                source=f"bili:{bvid}", key=f"bili:{bvid}:{bucket}",
            )
        except Exception as exc:  # noqa: BLE001
            log.debug("同步 B 站失败：%s", exc)

    def _sync_social(self, now: datetime) -> None:
        graph = self.social_graph
        if graph is None:
            return
        try:
            people = graph.top_people(limit=4) if hasattr(graph, "top_people") else []
            facts = graph.recent_facts(limit=3) if hasattr(graph, "recent_facts") else []
            names = "、".join(str(x.get("name") or "") for x in people if x.get("name"))
            fact_text = "；".join(str(x.get("text") or "")[:60] for x in facts if x.get("text"))
            text = ""
            if names:
                text = f"最近联系最多的人：{names}"
            if fact_text:
                text += ("；" if text else "") + f"最近记下的事：{fact_text}"
            if text:
                key = f"social:{now.date().isoformat()}:{now.hour // 4}"
                self.record_percept("percept.social", text, source="social", key=key)
                self.workspace.set_social(text[:350], source="social")
        except Exception as exc:  # noqa: BLE001
            log.debug("同步人物图失败：%s", exc)

    def _sync_memory(self, now: datetime) -> None:
        """每小时把和当前挂念相关的记忆捞一小把进工作区；不是每拍都翻记忆库。"""
        hub = self.memory_hub
        if hub is None:
            return
        bucket = now.strftime("%Y%m%d%H")
        if str(self.data.get("memory_bucket") or "") == bucket:
            return
        self.data["memory_bucket"] = bucket
        try:
            item = self.agency.get(str(self.data.get("last_selected") or ""))
            query = " ".join(
                x for x in (
                    str(item.get("title") or "") if item else "",
                    self.identity.chapter(),
                ) if x
            ).strip() or "最近在意的事"
            scope = hub.owner_scope()
            hits = hub.recall(scope, query[:80], now=now, limit=3)
            texts = []
            for hit in hits or []:
                text = str(getattr(hit, "text", "") or "").strip()
                if text and text not in texts:
                    texts.append(text[:180])
            if texts:
                self.workspace.set_memory(texts)
                self.record_percept(
                    "percept.memory", "想起：" + "；".join(texts),
                    source="memory", privacy="private", key=f"memory:{bucket}",
                )
        except Exception as exc:  # noqa: BLE001
            log.debug("同步记忆失败：%s", exc)

    def _sync_act_bus(self, now: datetime) -> None:
        bus = self.act_bus
        if bus is None:
            return
        try:
            rows = bus.events(days=1, limit=20) if hasattr(bus, "events") else []
            seen = self.data.get("source_seen") or {}
            for row in rows[-8:]:
                if not isinstance(row, dict):
                    continue
                aid = str(row.get("id") or "")
                if aid and f"act:{aid}" in seen:
                    continue
                # 监听器已经写过的就跳过；这里只补历史/重启前漏掉的。
                summary = str(row.get("summary") or row.get("object") or "").strip()
                if not summary or str(row.get("verb") or "") == "touch_qzone" and "0 条" in summary:
                    continue
                self.record_act(row)
        except Exception as exc:  # noqa: BLE001
            log.debug("同步动作总线失败：%s", exc)

    def _sync_pc(self, now: datetime) -> None:
        if self.pc_world is None:
            return
        try:
            text = self.pc_world.prompt_block() if hasattr(self.pc_world, "prompt_block") else ""
            if text:
                key = f"pc:{now.date().isoformat()}:{now.hour // 2}"
                self.record_percept("percept.pc", _clean(text, 350), source="pc", key=key)
        except Exception as exc:  # noqa: BLE001
            log.debug("同步电脑感知失败：%s", exc)

    def _sync_qzone(self, now: datetime) -> None:
        qzone = self.qzone
        if qzone is None:
            return
        try:
            text = qzone.hint(now) if hasattr(qzone, "hint") else ""
            if text:
                self.record_percept(
                    "percept.qzone", _clean(text, 300), source="qzone",
                    key=f"qzone:{now.date().isoformat()}:{now.hour // 2}",
                )
        except Exception as exc:  # noqa: BLE001
            log.debug("同步空间失败：%s", exc)

    # ------------------------------------------------------------------ 主循环
    def before_tick(self, now: datetime | None = None, *, mind: Any = None) -> str:
        """每 8 分钟（或 Mind 每次 tick）调用：同步世界、竞争工作区、返回注入。"""
        if not self.enabled:
            return ""
        now = now or datetime.now()
        self.maintain(now, deep=True)
        self._sync_body(now, mind=mind)
        selected = self.agency.select(now, uid=int(self.store.state.get("owner_qq") or 0) or None)
        self.data["last_selected"] = str((selected or {}).get("id") or "")
        self.workspace.set_goal(selected)
        self._winners_cache = None
        winners = self.compete()
        self.data["last_tick_at"] = _now_iso(now)
        self._save()
        return self.render_context(selected, winners=winners, audience="private")

    def _sync_body(self, now: datetime, *, mind: Any = None) -> None:
        drives = getattr(mind, "drives", None) if mind is not None else None
        mood = self.store.state.get("mood") if isinstance(self.store.state, dict) else None
        human = self.store.state.get("human") if isinstance(self.store.state, dict) else None
        self.workspace.set_body(drives, mood if isinstance(mood, dict) else None,
                                human if isinstance(human, dict) else None)

    def compete(self) -> list[dict[str, Any]]:
        if self._winners_cache is not None:
            return self._winners_cache
        self._winners_cache = self.workspace.compete()
        return self._winners_cache

    def render_context(
        self,
        selected: dict[str, Any] | None = None,
        *,
        winners: list[dict[str, Any]] | None = None,
        audience: str = "private",
    ) -> str:
        if not self.enabled or not self.context_inject:
            return ""
        winners = winners if winners is not None else self.compete()
        parts: list[str] = []
        ident = self.identity.render(max_chars=1300, audience=audience)
        if ident:
            parts.append(ident)
        ws = self.workspace.render(winners, audience=audience, max_chars=1500)
        if ws:
            parts.append(ws)
        # 上一拍真的做了什么、卡在哪：下一拍要看得见，不能“做完就忘”。
        last = self.data.get("last_outcome") or {}
        if isinstance(last, dict) and str(last.get("detail") or "").strip():
            at = _parse(last.get("at"))
            if at and (datetime.now() - at).total_seconds() < 12 * 3600:
                parts.append("【我上一拍试过】" + _clean(last.get("detail"), 260))
        if audience != "group":
            try:
                cross = self.cross_chat.render_for_private(max_chars=600)
                if cross:
                    parts.append(cross)
            except Exception:  # noqa: BLE001
                pass
        return "\n\n".join(parts)[:3200]

    def render_reply_context(self, event: Any = None, *, audience: str | None = None) -> str:
        """普通回复用的统一上下文：身份 + 工作区 + 跨聊天；群聊自动降私密。"""
        if not self.enabled or not self.context_inject:
            return ""
        is_group = bool(getattr(event, "is_group", False) or getattr(event, "group_id", 0))
        if audience is None:
            audience = "group" if is_group else "private"
        if audience == "group":
            gid = int(getattr(event, "group_id", 0) or 0)
            parts = [self.identity.render(max_chars=700, audience="group")]
            ws = self.workspace.render(self.compete(), audience="group", max_chars=900)
            if ws:
                parts.append(ws)
            try:
                cross = self.cross_chat.render_for_group(gid, max_chars=350)
                if cross:
                    parts.append(cross)
            except Exception:  # noqa: BLE001
                pass
            return "\n\n".join(p for p in parts if p)[:1500]
        return self.render_context(audience="private")

    def _reflection_context(self) -> str:
        lines: list[str] = []
        try:
            for ev in self.events.recent(limit=120):
                text = str(ev.get("text") or "").strip()
                if text:
                    lines.append(f"[{ev.get('type')}] {text[:180]}")
        except Exception:  # noqa: BLE001
            pass
        try:
            lines.append("【意图板】" + json.dumps(self.agency.snapshot(), ensure_ascii=False)[:2200])
        except Exception:  # noqa: BLE001
            pass
        try:
            lines.append("【工作区】" + json.dumps(self.workspace.snapshot(), ensure_ascii=False)[:1200])
        except Exception:  # noqa: BLE001
            pass
        if self.project_book is not None:
            try:
                cur = self.project_book.current()
                if cur:
                    lines.append("【项目】" + str(self.project_book.brief(cur))[:600])
            except Exception:  # noqa: BLE001
                pass
        try:
            cross = self.cross_chat.snapshot()
            lines.append("【跨聊天】" + json.dumps(cross, ensure_ascii=False)[:1000])
        except Exception:  # noqa: BLE001
            pass
        return "\n".join(lines)[:7000]

    def daily_reflect(self, now: datetime | None = None, *, mind: Any = None) -> dict[str, Any]:
        if not self.enabled or not self.reflection_structured:
            return {}
        now = now or datetime.now()
        last = _parse(self.data.get("last_daily_at"))
        if last and (now - last).total_seconds() < 8 * 3600:
            return {}
        row = self.reflector.daily(now, context=self._reflection_context())
        self.data["last_daily_at"] = _now_iso(now)
        self._save()
        return row

    # ------------------------------------------------------------------ 决策接管
    def _draft_contact(self, item: dict[str, Any]) -> str:
        """给社交意图生成一句能直接发的话；LLM 失败用按类型的短句兜底。"""
        title = str(item.get("title") or "").strip()
        why = str(item.get("why") or "").strip()
        nxt = str(item.get("next_action") or "").strip()
        if self.llm is not None and hasattr(self.llm, "chat"):
            prompt = (
                "你是大肥鱼，现在想主动给阿明发一句私聊。\n"
                f"你心里挂着的事：{title}\n"
                f"为什么现在想起：{why or '就是突然想起来了'}\n"
                f"你原本的下一步：{nxt or '接一句，别追问'}\n"
                "要求：只输出一句话，8~30 个汉字；用你自己的口吻；不要解释；"
                "不要提时间、定时、任务、系统、意图板；不要连续追问；不要编没发生的事。"
            )
            try:
                raw = self.llm.chat(
                    [{"role": "user", "content": prompt}],
                    purpose="life_contact",
                    temperature=0.95,
                    max_tokens=80,
                    timeout=30,
                )
                text = str(raw or "").strip().strip("“”\"'`")
                # 只取第一行，防止模型带解释
                text = text.splitlines()[0].strip() if text else ""
                if 4 <= len(text) <= 80 and "意图" not in text and "定时" not in text:
                    return text[:80]
            except Exception as exc:  # noqa: BLE001
                log.debug("接触草稿生成失败，用兜底：%s", exc)
        # 兜底：按标题里的具体事，不写万能问候。
        if any(w in title for w in ("群里", "喊人", "喊一声", "捎话", "带话")):
            return "群里有人让我喊你一声——我喊了，你在吗？"
        if "面试" in title:
            return "面试那边有下文了吗？"
        if "期末" in title or "考试" in title:
            return "期末那事，你那边定下来了吗？"
        if "日记" in title:
            return "我翻到之前写的那篇日记了，突然想跟你说一声。"
        if "老林" in title or "小说" in title:
            return "老林那条线我又想起来了，你后来看到哪了？"
        if "吃" in title or "饭" in title:
            return "你吃饭了没？别又忙到忘了。"
        if "睡" in title or "熬夜" in title:
            return "你今天别又熬太晚，我盯着呢。"
        return f"刚想起你之前说的「{title[:18]}」，现在怎么样了？"

    def takeover_decision(self, decision: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
        """把“none/空转”接管成一件具体的事。

        - 社交意图（contact/care/open_loop/promise/expression）→ 生成一句私聊话；
        - 项目 → 排工程计划/跑纯文件步骤；学习/好奇 → 真学一轮或搜一小步；
        不碰已经由其他路径决定好的动作，避免双发。
        """
        if not self.enabled or not self.agency_takeover or not isinstance(decision, dict):
            return decision
        if str(decision.get("do") or "none") != "none" or decision.get("skipped"):
            return decision
        item = self.agency.get(str(self.data.get("last_selected") or ""))
        if not item or str(item.get("status") or "") not in ACTIVE_STATUS:
            item = self.agency.select(now, uid=int(self.store.state.get("owner_qq") or 0) or None)
        if not item:
            return decision
        kind = str(item.get("kind") or "")
        title = str(item.get("title") or "")
        if kind in ("contact", "care", "open_loop", "promise", "expression"):
            if not self.permissions.get("message", True):
                return decision
            # 社交意图：由内核生成一句具体的话，再交给统一外发闸。
            # 旧 proactive_tick 在 mind 开启时已经不再跑，这里是唯一主动联系人路径。
            owner = int(self.store.state.get("owner_qq") or 0)
            if int(item.get("target_group") or 0):
                return decision
            if int(item.get("uid") or 0) not in (0, owner):
                return decision
            due = _parse(item.get("due_at"))
            if due and now and now < due:
                return decision
            if not self.agency.claim(str(item.get("id") or ""), "life_kernel", now=now):
                return decision
            draft = self._draft_contact(item)
            if not draft:
                self.agency.release(str(item.get("id") or ""))
                return decision
            return {
                **decision,
                "do": "message",
                "message": draft,
                "target_uid": owner,
                "reason": f"意图板到期：{item.get('title')}",
                "intent_id": item.get("id"),
            }
        if kind == "rest" and self.permissions.get("life", True):
            return {
                **decision,
                "do": "rest",
                "rest": title[:120],
                "message": "",
                "reason": f"意图板上的休息：{title[:40]}。这一拍不查东西，先歇一会儿。",
                "intent_id": item.get("id"),
            }
        if kind not in ("project", "curiosity", "learn", "life"):
            return decision
        nxt = str(item.get("next_action") or "")
        query = f"{title} {nxt}".strip()
        # v6：不同意图走不同动作，不再一律“搜一下”冒充推进。
        # v8：project 意图不再只搜一步，接到 Mind 的 project 动作；
        # 动作内部只排计划/跑纯文件步骤，键鼠和浏览器仍被硬边界挡住。
        if kind == "project" and self.permissions.get("project", True):
            return {
                **decision,
                "do": "project",
                "project": title[:160],
                "message": "",
                "reason": f"意图板上的工程：{title[:40]}。先排计划，纯文件步骤可以自己跑一小步。",
                "intent_id": item.get("id"),
            }
        if kind == "learn" and self.permissions.get("learn", True):
            return {
                **decision,
                "do": "learn",
                "learn_topic": title[:120],
                "message": "",
                "reason": f"意图板上的学习：{title[:40]}。去 B 站真学一轮，记下结果。",
                "intent_id": item.get("id"),
            }
        if kind == "life" and self.permissions.get("life", True):
            return {
                **decision,
                "do": "note",
                "note": f"记一下：{title[:100]}",
                "message": "",
                "reason": f"生活里这件事值得留一笔：{title[:40]}。",
                "intent_id": item.get("id"),
            }
        if not self.permissions.get("search", True):
            return decision
        return {
            **decision,
            "do": "search",
            "search": query[:160],
            "message": "",
            "reason": f"意图板还有一件事没推进：{title[:40]}。先查一小步，不是刷存在感。",
            "intent_id": item.get("id"),
        }

    @staticmethod
    def _outcome_mentions(item: dict[str, Any], text: str) -> bool:
        """动作文本有没有真的提到这件事。防止“学洗牌”被记到“趴一会儿”头上。"""
        title = str((item or {}).get("title") or "").strip()
        body = str(text or "").strip()
        if not title or not body:
            return False
        topic = _topic(title)
        if topic and _topic(body) == topic:
            return True
        title_grams = _bigrams(title)
        body_grams = _bigrams(body)
        if not title_grams or not body_grams:
            return False
        # 标题里的字有多少在动作文本里出现过。只覆盖 1/3 也算“说到同一件事”，
        # 但“趴一会儿”对“完美洗牌”这种完全不沾的会直接落到 0。
        return len(title_grams & body_grams) / len(title_grams) >= 0.34

    def after_decision(self, decision: dict[str, Any], now: datetime | None = None) -> None:
        if not self.enabled or not isinstance(decision, dict):
            return
        item_id = str(self.data.get("last_selected") or "")
        intent_id = str(decision.get("intent_id") or "").strip()
        self.data["last_decision"] = {
            "at": _now_iso(now),
            "do": str(decision.get("do") or "none"),
            "item_id": item_id,
            "intent_id": intent_id,
            "message": _clean(decision.get("message"), 200),
            "search": _clean(decision.get("search"), 200),
            "reason": _clean(decision.get("reason"), 200),
            "learn_topic": _clean(decision.get("learn_topic"), 200),
            "project": _clean(decision.get("project"), 200),
            "sing": _clean(decision.get("sing"), 200),
            "note": _clean(decision.get("note"), 200),
            "draw": _clean(decision.get("draw"), 200),
        }
        self._save()

    def after_outcome(
        self,
        do: str,
        ok: bool,
        detail: str = "",
        now: datetime | None = None,
        *,
        item_id: str = "",
        status: str = "",
    ) -> None:
        """行动结果回流：写意图板、生活流、微反思；sent/search 都不算完成。"""
        if not self.enabled:
            return
        now = now or datetime.now()
        do = str(do or "").strip().lower()
        decision = self.data.get("last_decision") or {}
        trusted = bool(str(item_id or "").strip())
        if not item_id:
            # 接管决策自带 intent_id 的，是内核明确点的名，直接信；
            # Mind 自己决定、没有点名的，只能拿 last_selected 做候选，
            # 还必须过后面的“文本真的提到这件事”检查。
            item_id = str(decision.get("intent_id") or "").strip()
            trusted = bool(item_id)
        if not item_id:
            item_id = str(self.data.get("last_selected") or "")
        item = self.agency.get(item_id) if item_id else None
        if item and str(item.get("status") or "") not in ACTIVE_STATUS:
            item = None
        if item and not trusted:
            outcome_text = " ".join(
                str(decision.get(key) or "")
                for key in (
                    "message", "search", "reason", "learn_topic",
                    "project", "sing", "note", "draw",
                )
            )
            if not self._outcome_mentions(item, f"{detail} {outcome_text}"):
                item = None
        # 只有“这次动作”和意图类型对得上，才把结果算到它头上；否则会把无关动作
        # 误记成某件事完成（v3 的售价：发一条说说也能把“问面试”结掉）。
        if item:
            _kind = str(item.get("kind") or "")
            # 只有“动作类型 ↔ 意图类型”对得上才归因；否则会把“发说说/发空间”
            # 误算成“期末复习完成”。v5.1 把 moment/post/speak 也纳入白名单，
            # 不在表里的动作一律不归因。
            if _kind not in ACTION_ITEM_KINDS.get(do, set()):
                item = None
        if item is None:
            item_id = ""
        status = str(status or "").strip().lower()
        if not status:
            if do in ("message", "send", "reply"):
                status = "sent" if ok else "no_send"
            elif do in ("search", "research", "lookup"):
                status = "searched" if ok else "failed"
            elif do in ("learn", "study", "read"):
                status = "learned" if ok else "failed"
            elif do in ("edit", "write", "project", "act"):
                status = "progress" if ok else "failed"
            else:
                status = "done" if ok else "failed"
        if item:
            try:
                self.agency.record_outcome(item_id, status, detail, now=now)
            except Exception as exc:  # noqa: BLE001
                log.debug("意图结果写入失败：%s", exc)
            # 兼容旧 FakeSelfAgency/外部适配器：它没有共享 agency 时，替它更新旧账。
            if self.self_agency is not None and not hasattr(self.self_agency, "agency"):
                loop_id = str(item.get("source_loop_id") or "")
                if loop_id:
                    try:
                        self.self_agency.consume(
                            {"id": loop_id, "_intent_id": item_id},
                            sent=(status == "sent"), now=now,
                        )
                    except Exception:  # noqa: BLE001
                        pass
        # 生活流留一条 outcome；文本里必须有真实 detail，不能只写“完成”。
        kind = "outcome.completed" if ok else "outcome.blocked"
        if do in ("message", "send", "reply") and ok:
            kind = "outcome.replied" if "回" in detail else "action.sent"
        elif do in ("search", "research", "lookup") and ok:
            kind = "outcome.completed"
        try:
            self.events.append(
                kind, source="life_kernel", actor="self",
                text=f"{do}: {_clean(detail, 240)}",
                evidence=[item_id] if item_id else [],
                privacy="private", meta={"do": do, "ok": bool(ok), "status": status},
            )
        except Exception:  # noqa: BLE001
            pass
        # 修复 v3 的字段错位：以前存 detail，render 却读 text，导致“上次结果”永远空。
        self.data["last_outcome"] = {
            "at": _now_iso(now),
            "do": do,
            "ok": bool(ok),
            "status": status,
            "detail": _clean(detail, 300),
            "text": _clean(detail, 300),
            "item_id": item_id,
        }
        self._save()
        if item:
            try:
                self.reflector.micro(
                    action=do, item=item, status=status, detail=detail, now=now,
                )
            except Exception as exc:  # noqa: BLE001
                log.debug("微反思失败：%s", exc)

    # ------------------------------------------------------------------ 状态
    def _source_status(self) -> list[dict[str, Any]]:
        seen = self.data.get("source_seen") or {}
        rows = []
        for name, subsystem in SOURCE_MAP.items():
            last = ""
            for key, value in seen.items():
                if key.startswith(name.split(".")[0]) or key.startswith(name):
                    if str(value) > last:
                        last = str(value)
            rows.append({
                "name": name,
                "subsystem": subsystem,
                "level": SOURCE_LEVELS.get(subsystem, "blue"),
                "connected": bool(getattr(self, {
                    "act_bus": "act_bus", "diary": "diary", "bili": "bili_watch",
                    "project": "project_book", "social": "social_graph",
                    "pc": "pc_world", "qzone": "qzone",
                    "memory": "memory_hub", "cross_chat": "cross_chat",
                }.get(name, ""), None)),
                "last_seen": last,
            })
        return rows

    def status(self) -> dict[str, Any]:
        selected = str(self.data.get("last_selected") or "")
        if selected:
            item = self.agency.get(selected)
            if not item or str(item.get("status") or "") not in ACTIVE_STATUS:
                selected = ""
        last_outcome = dict(self.data.get("last_outcome") or {})
        # v9 旧账清理：早期把“学洗牌”记到了“趴一会儿”头上。展示时再做一次
        # 文本核对，不匹配就把 item_id 摘掉，别让面板继续显示假归因。
        old_item_id = str(last_outcome.get("item_id") or "")
        if old_item_id:
            old_item = self.agency.get(old_item_id)
            old_do = str(last_outcome.get("do") or "").strip().lower()
            old_kind = str((old_item or {}).get("kind") or "")
            allowed = ACTION_ITEM_KINDS.get(old_do, set())
            if old_item and old_kind not in allowed:
                # 旧动作和意图类型根本对不上（例如把“趴一会儿”记成 search），
                # 这是旧 bug 的假结果，不展示。
                last_outcome = {}
            elif old_item and not self._outcome_mentions(
                old_item,
                str(last_outcome.get("detail") or last_outcome.get("text") or ""),
            ):
                last_outcome["item_id"] = ""
        return {
            "enabled": self.enabled,
            "mode": self.mode,
            "shadow": self.shadow,
            "context_inject": self.context_inject,
            "agency_takeover": self.agency_takeover,
            "reflection_structured": self.reflection_structured,
            "last_tick_at": self.data.get("last_tick_at") or "",
            "last_selected": selected,
            "last_outcome": last_outcome,
            "events": self.events.stats(),
            "workspace": self.workspace.snapshot(),
            "agency": self.agency.snapshot(),
            "identity": self.identity.snapshot(),
            "reflection": self.reflector.snapshot(),
            "cross_chat": self.cross_chat.snapshot(),
            "sources": self._source_status(),
            "permissions": dict(self.permissions),
        }
