# -*- coding: utf-8 -*-
"""好友申请 / 入群申请 / 待同意（2026-11-15 从 brain_handlers.py 机械拆出，方法体没改）"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from ..onebot import OneBotError
from ..brain_util import (
    parse_iso,
)
from ..brain_handlers import _spam_hint, log


class RequestHandlers:
    def handle_request(self, payload: dict[str, Any]) -> None:
        # NapCat 有时会把同一个请求重复上报，串行 + 去重，避免连续刷屏
        with self._request_lock:
            self._handle_request(payload)
    def _handle_request(self, payload: dict[str, Any]) -> None:
        if not self.owner_qq:
            return
        request_type = str(payload.get("request_type") or "")
        flag = str(payload.get("flag") or "")
        if request_type not in ("friend", "group") or not flag:
            return
        user_id = int(payload.get("user_id") or 0)
        comment = str(payload.get("comment") or "").strip()
        group_id = int(payload.get("group_id") or 0) if payload.get("group_id") else 0
        sub_type = str(payload.get("sub_type") or "")
        now = datetime.now()
        flags = list(self.store.state.get("request_flags") or [])
        if flag in flags:
            log.info("重复的好友/群请求，已忽略：%s", flag)
            return
        flags.append(flag)
        self.store.state["request_flags"] = flags[-120:]
        request_key = f"{request_type}:{user_id or group_id or flag}"
        notices = dict(self.store.state.get("request_notices") or {})
        last_notice = parse_iso(notices.get(request_key))
        cooldown = timedelta(minutes=float(self.cfg.get("bot.request_notice_cooldown_minutes", 30)))
        if last_notice and (now - last_notice) < cooldown:
            log.info("短时间内重复请求通知，已静默：%s", request_key)
            self._save_state()
            return
        notices[request_key] = now.isoformat(timespec="seconds")
        self.store.state["request_notices"] = dict(list(notices.items())[-100:])
        self._save_state()

        if request_type == "friend":
            auto = bool(self.cfg.get("bot.friend_auto_accept", False))
            if auto:
                try:
                    self.onebot.set_friend_add_request(flag, True)
                except OneBotError as exc:
                    log.warning("自动同意好友失败：%s", exc)
                    auto = False
            if auto:
                message = f"刚有个 {user_id} 加我，我点同意啦" + (f"（他说：{comment}）" if comment else "")
            else:
                pending = self.store.state.setdefault("pending_requests", [])
                if not any(item.get("flag") == flag for item in pending):
                    pending.append(
                        {
                            "type": "friend",
                            "flag": flag,
                            "user_id": user_id,
                            "comment": comment,
                            "ts": datetime.now().isoformat(timespec="seconds"),
                        }
                    )
                    self.store.state["pending_requests"] = pending[-20:]
                    self._save_state()
                message = (
                    f"刚有个 {user_id} 加我" + (f"，他说「{comment}」" if comment else "")
                    + "。要放他进来吗？回 /同意 或 /拒绝"
                )
        else:
            # 「群」这一类请求其实是两件事，以前混成一件处理，结果把卖广告的放进了群：
            #   sub_type == "invite"：有人请她进他的群（她可以自己去，自动同意没问题）
            #   sub_type == "add"   ：有人申请加入**她在管的群**（必须阿明点头，永不自动）
            # 认不出的 sub_type 一律当"申请入群"——宁可多问一句，也不能替阿明放人。
            join_apply = sub_type != "invite"
            kind = "join" if join_apply else "invite"
            auto = False
            if not join_apply:
                auto = bool(self.cfg.get("bot.group_invite_auto_accept", False))
            elif bool(self.cfg.get("bot.group_join_auto_accept", False)) and not _spam_hint(comment):
                # 显式开了才允许自动放普通申请人；带广告味的永远要人点头
                auto = True
            if not group_id:
                # 没有群号就没法真的放人/进群，别在回话里说自己同意了
                auto = False
            if auto and group_id and not join_apply:
                try:
                    self.onebot.set_group_add_request(flag, True, "invite")
                    self._schedule_group_greet(int(group_id))
                except OneBotError as exc:
                    log.warning("自动同意群邀请失败：%s", exc)
                    auto = False
            if auto and join_apply:
                try:
                    self.onebot.set_group_add_request(flag, True, "add")
                    auto_note = {
                        "kind": "join",
                        "group_id": group_id,
                        "user_id": user_id,
                        "comment": comment,
                        "at": now.isoformat(timespec="seconds"),
                    }
                    self.store.state["request_auto"] = (
                        list(self.store.state.get("request_auto") or []) + [auto_note]
                    )[-40:]
                    self._save_state()
                except OneBotError as exc:
                    log.warning("自动同意入群申请失败：%s", exc)
                    auto = False
            if auto:
                if join_apply:
                    message = f"我刚把 {user_id} 放进了群 {group_id}（{comment or '没写验证语'}）"
                else:
                    message = f"有人请我进群 {group_id}，我进去了" + (f"（{comment}）" if comment else "")
            else:
                pending = self.store.state.setdefault("pending_requests", [])
                if not any(item.get("flag") == flag for item in pending):
                    pending.append(
                        {
                            "type": "group",
                            "kind": kind,
                            "flag": flag,
                            "group_id": group_id,
                            "user_id": user_id,
                            "comment": comment,
                            "sub_type": sub_type or ("add" if join_apply else "invite"),
                            "ts": datetime.now().isoformat(timespec="seconds"),
                        }
                    )
                    self.store.state["pending_requests"] = pending[-20:]
                    self._save_state()
                hint = _spam_hint(comment)
                if join_apply:
                    message = (
                        f"{user_id} 申请加入群 {group_id}"
                        + (f"，说「{comment}」" if comment else "，没写验证语")
                        + (f"。{hint}" if hint else "")
                        + "。我没动他，等你点头：/同意 序号 或 /拒绝 序号"
                    )
                else:
                    message = (
                        f"有人请我进群 {group_id}" + (f"（{comment}）" if comment else "")
                        + "。要我去吗？/同意 序号 或 /拒绝 序号"
                    )

        try:
            outbound = getattr(self, "outbound", None)
            if outbound is not None:
                ok, why = outbound.check(kind="request")
                if not ok:
                    # 加群/加好友请求是给阿明的待办，不是闲聊；半夜不能把他叫醒。
                    # 先排队，醒来 flush 时会一起发出来，pending_requests 已经落盘。
                    outbound.defer(message, kind="request")
                    return
            self.onebot.send_private(self.owner_qq, message)
            self.store.append_history(
                self.owner_qq, "assistant", message, name=self.persona.get("name"), proactive=True
            )
            self.store.state["last_bot_at"] = datetime.now().isoformat(timespec="seconds")
            self._save_state()
        except OneBotError as exc:
            log.warning("请求通知发送失败：%s", exc)
    def _handle_pending(self, approve: bool, arg: str) -> str:
        pending = list(self.store.state.get("pending_requests") or [])
        if not pending:
            return "没有待处理的请求"
        if arg.strip():
            try:
                picked = int(arg.strip())
            except ValueError:
                return "序号不对，得是数字：/同意 1"
            if picked < 1 or picked > len(pending):
                return f"只有 {len(pending)} 条待处理，序号得在 1~{len(pending)} 里；先 /待同意 看清单"
            index = picked - 1
        elif len(pending) > 1:
            # 以前默认动"最后一条"——那一刻他多半以为在处理好友申请，命中的却是入群申请。
            # 多条就必须点名，宁可让他多打一个字。
            return (
                f"现在有 {len(pending)} 条待处理，得点序号：/同意 2 或 /拒绝 2；"
                "先 /待同意 看清单"
            )
        else:
            index = 0
        item = pending.pop(index)
        self.store.state["pending_requests"] = pending
        self._save_state()
        kind = self._pending_kind(item)
        flag = str(item.get("flag") or "")
        try:
            if kind == "friend":
                self.onebot.set_friend_add_request(flag, approve)
            elif kind == "join":
                # 入群申请：sub_type 必须是 "add"，写错 QQ 那边会不认
                self.onebot.set_group_add_request(
                    flag, approve, str(item.get("sub_type") or "add")
                )
            else:
                self.onebot.set_group_add_request(
                    flag, approve, str(item.get("sub_type") or "invite")
                )
        except OneBotError as exc:
            return f"操作失败：{exc}"
        label = self._pending_label(item)
        out = f"{'同意了' if approve else '拒绝了'}：{label}"
        if kind == "join" and approve:
            hint = _spam_hint(str(item.get("comment") or ""))
            if hint:
                out += "。这条" + hint
        return out
    @staticmethod
    def _pending_kind(item: dict[str, Any]) -> str:
        """friend / invite / join。老数据没有 kind，按 type+sub_type 推。"""
        kind = str(item.get("kind") or "").strip()
        if kind in ("friend", "invite", "join"):
            return kind
        if str(item.get("type")) == "friend":
            return "friend"
        return "invite" if str(item.get("sub_type")) == "invite" else "join"
    def _pending_label(self, item: dict[str, Any]) -> str:
        kind = self._pending_kind(item)
        uid = item.get("user_id") or "?"
        gid = item.get("group_id") or "?"
        comment = str(item.get("comment") or "").strip()
        tail = f"（说「{comment}」）" if comment else ""
        if kind == "friend":
            return f"加好友 {uid}{tail}"
        if kind == "join":
            return f"{uid} 加入群 {gid}{tail}"
        return f"我进群 {gid}{tail}"
