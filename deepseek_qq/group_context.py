"""群聊指代分析：看清这句话是在对谁说、他/她指的是谁。"""

from __future__ import annotations

import re
from typing import Any

from . import safe_errors

PRONOUN = re.compile(r"他|她|它|对方|那个人|楼上|刚刚那个|刚才那个|这人|那位")


def _at_targets(event: Any) -> list[int]:
    raw = getattr(event, "raw", None) or {}
    message = raw.get("message")
    ids: list[int] = []
    if isinstance(message, list):
        for seg in message:
            if not isinstance(seg, dict):
                continue
            if str(seg.get("type") or "") == "at":
                try:
                    qq = int((seg.get("data") or {}).get("qq") or 0)
                except (TypeError, ValueError):
                    qq = 0
                if qq:
                    ids.append(qq)
    raw_message = str(raw.get("raw_message") or "")
    for match in re.finditer(r"\[CQ:at,qq=(\d+)\]", raw_message):
        qq = int(match.group(1))
        if qq not in ids:
            ids.append(qq)
    return ids


def _name_for(qq: int, history: list[dict[str, Any]], fallback: str = "") -> str:
    for row in reversed(history):
        if int(row.get("user_id") or 0) == qq and row.get("name"):
            return str(row["name"])
    return fallback or str(qq)


# 「别插嘴 / 赶人 / 嫌她刷屏」这类话：不是问句，是在制止她说话
STOP_TALKING = re.compile(
    r"(一边玩去|别插嘴|少插嘴|别bb|别BB|闭嘴|别吵|安静点|烦不烦|凑什么热闹|"
    r"你谁啊|关你什么|没问你|不用你管|滚|爬|退群|别刷屏|刷屏了|别冒泡|说到你了么|"
    r"你话真多|别说话)"
)


def is_stop_talking(text: str, addressed_to_self: bool = False) -> bool:
    """对方是不是在让她别说话。@ 她时说这种话，说明是真的在赶人。"""
    raw = str(text or "")
    if not raw.strip():
        return False
    if STOP_TALKING.search(raw):
        return True
    # 连续问号/省略号 + 短句（"？" "。。。"）也是不耐烦的信号，但只在 @ 她时算
    if addressed_to_self and len(raw.strip()) <= 4 and re.fullmatch(r"[?？.。…!！\s]+", raw):
        return True
    return False


def analyze(
    event: Any,
    history: list[dict[str, Any]],
    self_id: int = 0,
    owner_qq: int = 0,
) -> dict[str, Any]:
    text = str(getattr(event, "text", "") or "")
    user_id = int(getattr(event, "user_id", 0) or 0)
    ats = _at_targets(event)
    reply_id = str(getattr(event, "reply_id", "") or "")
    reply_row = None
    if reply_id:
        for row in reversed(history):
            if str(row.get("message_id") or "") == reply_id:
                reply_row = row
                break
    if reply_row:
        reply_user = int(reply_row.get("user_id") or 0)
        reply_name = str(reply_row.get("name") or reply_user)
        quoted_text = str(reply_row.get("text") or "").replace("\n", " ")[:48]
    else:
        reply_user = 0
        reply_name = ""
        quoted_text = ""

    target_qq = 0
    target_name = ""
    basis = ""
    if ats:
        # 同时 @ 了机器人和别人：只要机器人也在被 @ 的名单里，就先按“在叫她”处理；
        # 否则群友顺手 @ 她一下再 @ 另一个人，会被误判成“这句在回别人”。
        if self_id in ats:
            target_qq = self_id
            target_name = "你"
            basis = "@ 你"
        else:
            others = [qq for qq in ats if qq not in (self_id, user_id)]
            if others:
                target_qq = others[0]
                target_name = _name_for(target_qq, history)
                basis = "被 @"
    if not target_qq and reply_user:
        target_qq = reply_user
        target_name = reply_name
        basis = "引用回复"
    if not target_qq:
        # 文本里直接点名的最近参与者
        for row in reversed(history[-12:]):
            row_name = str(row.get("name") or "")
            row_uid = int(row.get("user_id") or 0)
            if row_uid in (user_id, self_id) or len(row_name) < 2:
                continue
            if row_name in text:
                target_qq = row_uid
                target_name = row_name
                basis = "点名"
                break
    if not target_qq and PRONOUN.search(text):
        for row in reversed(history[-10:]):
            row_uid = int(row.get("user_id") or 0)
            if row_uid in (0, user_id, self_id):
                continue
            if str(row.get("role") or "") == "assistant":
                continue
            target_qq = row_uid
            target_name = str(row.get("name") or row_uid)
            basis = "代词回指最近说话的人"
            break

    # @ 了机器人但句子里有“他/她/对方”：回答对象是机器人，
    # 但代词指向的通常是最近另一个说话的人，不能把“他”当成机器人。
    pronoun_qq = 0
    pronoun_name = ""
    if PRONOUN.search(text):
        for row in reversed(history[-10:]):
            row_uid = int(row.get("user_id") or 0)
            if row_uid in (0, user_id, self_id):
                continue
            if str(row.get("role") or "") == "assistant":
                continue
            pronoun_qq = row_uid
            pronoun_name = str(row.get("name") or row_uid)
            break

    if target_qq == self_id:
        addressed = "bot"
    elif target_qq:
        addressed = "someone"
    else:
        addressed = "group"

    recent: list[str] = []
    # 2026-11-23：群聊判断的上下文从 6 条扩到 10 条。她不是客服，
    # 多看到前几句谁在接谁，才不会把别人正在聊的话当成对自己说的。
    for row in history[-10:]:
        who = "你" if int(row.get("user_id") or 0) == self_id else str(row.get("name") or "")
        if not who:
            continue
        content = str(row.get("text") or "").replace("\n", " ")[:40]
        if content:
            recent.append(f"{who}：{content}")

    lines: list[str] = []
    if addressed == "bot":
        lines.append("【群聊指代】这句是在对你说。先回这句，不要接成别人的话。")
        if pronoun_name:
            lines.append(f"句里的“他/她/对方”大概率指：{pronoun_name}，不要把这个代词理解成你自己。")
    elif addressed == "someone":
        lines.append(
            f"【群聊指代】这句主要是对{target_name}说的（{basis}）。"
            "你可以听明白，但不要抢答；除非主人叫你接，或者这句话也在问你。"
        )
        if target_name:
            lines.append(f"这里的“他/她/对方”大概率指：{target_name}。")
    elif PRONOUN.search(text):
        lines.append(
            "【群聊指代】这句话有代词，但没找到明确对象；"
            "优先按最近说话的人理解，不确定就不要乱认人。"
        )
    if recent:
        lines.append("最近发言：\n" + "\n".join(recent))
    if quoted_text:
        lines.append(f"被引用的那句（{reply_name}）：{quoted_text}")
    if addressed == "group":
        try:
            from . import group_topic
            hint = group_topic.topic_hint(history)
            if hint:
                lines.append("【群聊话题】" + hint)
        except Exception as _e_topic:  # noqa: BLE001
            # 话题线只是锦上添花，失败不能影响群判断。
            safe_errors.handle("group_context.analyze::topic", _e_topic)
    return {
        "addressed": addressed,
        "stop_talking": is_stop_talking(text, addressed_to_self=(target_qq == self_id and self_id != 0)),
        "target_qq": target_qq,
        "target_name": target_name,
        "pronoun_qq": pronoun_qq,
        "pronoun_name": pronoun_name,
        "basis": basis,
        "reply_to": reply_name,
        "prompt": "\n".join(lines),
    }
