"""OneBot 11（NapCat）客户端：HTTP API 调用 + 事件解析。"""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from html import unescape as html_unescape
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

CQ_PATTERN = re.compile(r"\[CQ:([a-zA-Z_]+)((?:,[^\]]*)?)\]")


class OneBotError(RuntimeError):
    pass


class OneBotNotFriend(OneBotError):
    """对方不是好友 / 没加过 —— 重试一万次也发不出去。"""


# NapCat 的原话：「发送失败，请先添加对方为好友」（result 16）
NOT_FRIEND_CODES = {16}          # result/retcode 码：这不是好友，重试一万次也没用
_FAIL_CODE_RE = re.compile(r'["\']?(?:result|retcode)["\']?\s*:\s*(-?\d+)')


def failure_code(text: str) -> int | None:
    """从 NapCat 的 EventRet / 返回体里取结构化失败码；取不到返回 None。

    为什么不用文案判断：``result: 16`` 换成别的措辞就失配了，
    而失败码是接口契约的一部分。
    """
    m = _FAIL_CODE_RE.search(str(text or ""))
    try:
        return int(m.group(1)) if m else None
    except (TypeError, ValueError):
        return None


NOT_FRIEND_MARKERS = ("请先添加对方为好友", "不是对方好友", "对方不是你的好友", "result\":16", "result\": 16")


@dataclass
class MessageEvent:
    user_id: int
    text: str
    message_id: str = ""
    nickname: str = ""
    group_id: int | None = None
    self_id: int = 0
    batched: int = 0
    voice: dict[str, Any] | None = None
    sticker: dict[str, Any] | None = None
    images: list[dict[str, Any]] = field(default_factory=list)
    mentioned: bool = False
    reply_id: str = ""
    forward_id: str = ""   # 合并转发的聊天记录 id
    forward_text: str = ""  # 解析后的聊天记录文本
    files: list[dict[str, Any]] = field(default_factory=list)  # 群友发来的文件
    videos: list[dict[str, Any]] = field(default_factory=list)  # 群友发来的视频
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_private(self) -> bool:
        return self.group_id is None

    @property
    def is_group(self) -> bool:
        return self.group_id is not None


def _as_int(value: Any) -> Any:
    """message_id 有时是字符串，OneBot 接口要数字；转不了就原样返回。"""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return value


def _cq_to_text(message: str) -> str:
    def repl(match: re.Match[str]) -> str:
        kind, args = match.group(1), match.group(2)
        if kind == "at":
            qq = re.search(r"qq=(\d+)", args)
            return f"@{qq.group(1)}" if qq else "@某人"
        if kind == "face":
            return ""
        if kind == "image":
            return "[图片]"
        if kind in ("record", "video"):
            return "[语音]" if kind == "record" else "[视频]"
        return ""

    return CQ_PATTERN.sub(repl, message)


def _card_content(kind: str, data: dict[str, Any]) -> tuple[str, list[dict[str, Any]]]:
    """解析 QQ 空间/新闻分享卡片，尽量拿到标题、描述和预览图。"""
    raw = str(data.get("data") or data.get("content") or data.get("xml") or "").strip()
    text = ""
    images: list[dict[str, Any]] = []
    if kind == "json" and raw:
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            obj = {}
        prompt = str(obj.get("prompt") or "").strip()
        meta = obj.get("meta") or {}
        pieces: list[str] = []
        preview = ""
        if isinstance(meta, dict):
            for section in meta.values():
                if not isinstance(section, dict):
                    continue
                title = str(section.get("title") or "").strip()
                desc = str(section.get("desc") or section.get("description") or "").strip()
                if title:
                    pieces.append(title)
                if desc:
                    pieces.append(desc)
                for key in ("preview", "image", "pic", "cover", "thumb", "thumbnail"):
                    value = str(section.get(key) or "").strip().replace("\\/", "/")
                    if value.startswith(("http://", "https://")):
                        preview = value
                        break
        if prompt:
            pieces.insert(0, prompt)
        text = " ".join(dict.fromkeys(p for p in pieces if p))[:500]
        if preview:
            images.append({"url": preview, "summary": "分享预览图"})
    elif kind == "xml" and raw:
        title = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", raw, re.S)
        summary = re.search(r"<summary>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</summary>", raw, re.S)
        picture = re.search(r"<picture>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</picture>", raw, re.S)
        parts = [html_unescape(x.group(1)).strip() for x in (title, summary) if x]
        text = " ".join(dict.fromkeys(p for p in parts if p))[:500]
        if picture:
            url = html_unescape(picture.group(1)).strip().replace("\\/", "/")
            if url.startswith(("http://", "https://")):
                images.append({"url": url, "summary": "分享预览图"})
    if text:
        text = "[分享] " + text
    elif images:
        text = "[分享]"
    return text, images


def extract_text(segment: Any) -> str:
    """兼容 string / array 两种消息格式。"""
    if isinstance(segment, str):
        return _cq_to_text(segment).strip()
    if not isinstance(segment, list):
        return ""
    parts: list[str] = []
    for item in segment:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        data = item.get("data") or {}
        if kind == "text":
            parts.append(str(data.get("text", "")))
        elif kind == "at":
            parts.append(f"@{data.get('qq', '')}")
        elif kind == "image":
            parts.append("[图片]")
        elif kind in ("json", "xml"):
            card, _ = _card_content(kind, data)
            if card:
                parts.append(card)
        elif kind in ("mface", "marketface"):
            parts.append("[表情]")
        elif kind in ("record", "video"):
            parts.append("[语音]" if kind == "record" else "[视频]")
        elif kind == "file":
            parts.append("[文件]")
        elif kind == "face":
            continue
        elif kind == "reply":
            continue
    return "".join(parts).strip()


def _video_segments(message: Any) -> list[dict[str, Any]]:
    """只有视频、没有文字的消息，以前会被整条丢掉。"""
    if not isinstance(message, list):
        return []
    out: list[dict[str, Any]] = []
    for segment in message:
        if isinstance(segment, dict) and segment.get("type") == "video":
            data = dict(segment.get("data") or {})
            if data:
                out.append(data)
    return out


def _file_segments(message: Any) -> list[dict[str, Any]]:
    """从原始 message 里挑出文件段（只有文件、没有文字的消息以前会被整条丢掉）。"""
    if not isinstance(message, list):
        return []
    out: list[dict[str, Any]] = []
    for segment in message:
        if isinstance(segment, dict) and segment.get("type") == "file":
            data = dict(segment.get("data") or {})
            if data:
                out.append(data)
    return out


def parse_event(payload: dict[str, Any]) -> MessageEvent | None:
    if payload.get("post_type") != "message":
        return None
    msg_type = payload.get("message_type")
    if msg_type not in ("private", "group"):
        return None
    if payload.get("sub_type") == "self":
        return None
    text = extract_text(payload.get("message", payload.get("raw_message", "")))
    if not text and _file_segments(payload.get("message")):
        text = "[文件]"
    if not text and _video_segments(payload.get("message")):
        text = "[视频]"
    if not text:
        return None
    voice = None
    sticker = None
    images: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []
    videos: list[dict[str, Any]] = []
    reply_id = ""
    forward_id = ""
    message = payload.get("message")
    if isinstance(message, list):
        for segment in message:
            if not isinstance(segment, dict):
                continue
            kind = segment.get("type")
            data = dict(segment.get("data") or {})
            if kind == "record":
                voice = data
            elif kind in ("mface", "marketface"):
                sticker = data
            elif kind == "reply":
                reply_id = str(data.get("id") or data.get("message_id") or "")
            elif kind == "image":
                images.append(data)
                summary = str(data.get("summary") or "")
                if "表情" in summary or str(data.get("sub_type")) in ("1", "sticker"):
                    sticker = data
            elif kind == "file":
                files.append(data)
            elif kind == "video":
                videos.append(data)
            elif kind in ("json", "xml"):
                _, card_images = _card_content(kind, data)
                images.extend(card_images)
            if not forward_id:
                from .chat_records import forward_id_from_segments as _fid
                forward_id = _fid([segment])
    sender = payload.get("sender") or {}
    return MessageEvent(
        user_id=int(payload.get("user_id") or 0),
        text=text,
        message_id=str(payload.get("message_id") or ""),
        nickname=str(sender.get("card") or sender.get("nickname") or ""),
        group_id=int(payload["group_id"]) if msg_type == "group" else None,
        self_id=int(payload.get("self_id") or 0),
        voice=voice,
        sticker=sticker,
        images=images,
        reply_id=reply_id,
        forward_id=forward_id,
        files=files,
        videos=videos,
        raw=payload,
    )


def split_text(text: str, limit: int = 700) -> list[str]:
    """把长消息切成几条，尽量在换行/句号处断开。"""
    text = (text or "").strip()
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = max(window.rfind("\n"), window.rfind("。"), window.rfind("！"), window.rfind("？"), window.rfind("，"))
        if cut < limit // 2:
            cut = limit
        chunks.append(remaining[:cut].strip())
        remaining = remaining[cut:].strip()
    if remaining:
        chunks.append(remaining)
    return [c for c in chunks if c]


class OneBotClient:
    def __init__(
        self,
        api_base: str = "http://127.0.0.1:3000",
        access_token: str = "",
        timeout: int = 20,
    ):
        self.api_base = api_base.rstrip("/")
        self.access_token = access_token
        self.timeout = timeout
        self._health: tuple[float, dict[str, Any]] | None = None
        # 群聊点名自动 @：由 Brain 注入 {群号 -> {名字: QQ}} 的解析器。
        # onebot 是纯网络层，自己不读 people.json；没注入时行为跟以前完全一样。
        self.mention_resolver: Callable[[int], dict[str, int]] | None = None
        # 掉线退避：连不上就安静几秒，别每个任务都去撞一次 socket、刷一条日志
        self._offline_until = 0.0
        self._offline_logged_at = 0.0

    def set_online_status(self, status: int) -> dict[str, Any]:
        """设置在线状态：10在线 30离开 40隐身 50忙碌 60Q我吧 70请勿打扰 80听歌中 90睡觉。"""
        return self.call("set_online_status", {"status": int(status), "ext_status": 0, "battery_status": 100})

    def set_diy_online_status(self, wording: str, face_id: int = 0) -> dict[str, Any]:
        """设置自定义在线状态文案。"""
        return self.call("set_diy_online_status", {"face_id": int(face_id), "face_type": 0, "wording": str(wording), "font_id": 0})

    def set_profile(self, nickname: str = "", personal_note: str = "") -> dict[str, Any]:
        """修改 QQ 昵称 / 个性签名。nickname 是 set_qq_profile 的必填项，只改签名时先取当前昵称。"""
        nick = str(nickname or "").strip()
        note = str(personal_note or "").strip()
        if not note:
            return self.call("set_qq_profile", {"nickname": nick})
        if not nick:
            nick = self.get_current_nickname()
        if not nick:
            raise OneBotError("set_qq_profile 需要昵称，但没取到当前昵称")
        return self.call("set_qq_profile", {"nickname": nick, "personal_note": note})

    def get_current_nickname(self) -> str:
        """取当前登录账号昵称，给 set_qq_profile 的 nickname 必填项兜底。"""
        try:
            result = self.call("get_login_info")
        except Exception:  # noqa: BLE001 - 取不到就当空串，让上层给出可读失败
            return ""
        if isinstance(result, dict):
            data = result.get("data") if isinstance(result.get("data"), dict) else result
            return str(data.get("nickname") or "").strip()
        return ""

    @property
    def offline(self) -> bool:
        return time.time() < self._offline_until

    def call(self, action: str, params: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        if self.offline:
            raise OneBotError(f"NapCat 掉线中（{self.api_base}），稍后自动重试")
        url = f"{self.api_base}/{action.lstrip('/')}"
        body = json.dumps(params or {}, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        request = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                raw = response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            raise OneBotError(f"{action} HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            # 退避 15 秒：正常任务不会因为 NapCat 重启而疯狂重试
            self._offline_until = time.time() + 15.0
            raise OneBotError(f"连不上 NapCat（{self.api_base}）：{exc}") from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise OneBotError(f"{action} 返回非 JSON：{raw[:200]}") from exc
        if data.get("status") == "failed" or data.get("retcode") not in (0, None):
            raise OneBotError(f"{action} 失败：{data.get('message') or data.get('wording') or data}")
        return data.get("data", data)

    def get_forward_msg(self, forward_id: str) -> Any:
        """按 id 取合并转发的聊天记录。NapCat 认 id / message_id 两种写法。"""
        fid = str(forward_id or "").strip()
        if not fid:
            raise OneBotError("没有聊天记录 id")
        last_exc: Exception | None = None
        for key in ("id", "message_id"):
            try:
                return self.call("get_forward_msg", {key: fid}, timeout=30)
            except OneBotError as exc:
                last_exc = exc
        raise last_exc or OneBotError("取聊天记录失败")

    @staticmethod
    def _prepared(text: str, where: str, channel: str = "chat") -> str:
        """出口闸：收拾一遍再说。不改脏话、不删颜文字/动作；收拾完没内容就不发。

        长文本（命令回执、清单、多行说明）不按聊天那 220 字砍——那是给闲聊设的，
        砍它等于把 `/待同意` 这种东西砍瘸。

        `channel="pc"`：电脑回执走独立通道，只做 1400 字上限，不删路径、
        不删“白名单/仓库”等施工词、不去括号动作、不截确认提示。
        """
        body = str(text or "")
        if channel == "pc":
            body = body.strip()
            if len(body) > 1400:
                body = body[:1397] + "…"
            return body
        try:
            from . import voice_guard

            body = str(text or "")
            long_form = body.count("\n") >= 2 or len(body) > 300
            cfg = {"max_chars": 1400} if long_form else None
            res = voice_guard.guard(body, where=where, cfg=cfg)
            if not res.ok:
                return ""
            body = res.text
            # 第二道闸：问句预算 / 不许拿问句开场（主动开口、群聊、好友主动都走这里）。
            # 长文本（命令回执、清单、多行说明）不拦——那不是聊天语气，删句会把回执砍瘸。
            if not long_form:
                from . import eq_guard

                kind = "group" if where == "group" else "chat"
                trimmed, _acts = eq_guard.guard(body, kind=kind)
                # 2026-11-17 修：语气闸把整条删空时**不能静默不发**。
                # 以前这里 return ""，上游 `send_private` 拿到空串直接返回 []，
                # `_send` 却当成"发成功了"照样写历史——面板显示她说了，QQ 上什么也没有。
                # 宁可多留一句（可能带个问号），也不能整条凭空消失。
                if trimmed.strip():
                    body = trimmed
                else:
                    log.info("语气闸把整条删空了，保留原文发（%s）：%s", kind, body[:40])
            return body
        except Exception as exc:  # noqa: BLE001
            log.debug("出口闸出错，按原样发：%s", exc)
            return text

    def send_private(self, user_id: int, text: str, channel: str = "chat") -> list[Any]:
        text = (self._prepared(text, "private", channel=channel)
                if channel != "chat" else self._prepared(text, "private"))
        if not text:
            return []
        results = []
        for chunk in split_text(text, limit=1400 if channel == "pc" else 700):
            results.append(
                self._call_retry(
                    "send_private_msg",
                    {"user_id": int(user_id), "message": [{"type": "text", "data": {"text": chunk}}]},
                )
            )
            time.sleep(0.4)
        return results

    # 只有这些错误说明消息确实没发出去，重试才安全（超时/未知状态不重试，避免重复发）
    RETRY_MARKERS = ("EventChecker", "NTEvent", "retcode", "失败：", "timeout of")

    def _call_retry(self, action: str, params: dict[str, Any], retries: int = 1) -> Any:
        attempt = 0
        while True:
            try:
                return self.call(action, params)
            except OneBotError as exc:
                text = str(exc)
                code = failure_code(text)
                if code in NOT_FRIEND_CODES or any(m in text for m in NOT_FRIEND_MARKERS):
                    # 对方没加她：重试只是刷日志，直接标成"发不出去"
                    log.info("对方不是好友（失败码 %s），这条私聊发不出去：%s", code, text[:60])
                    raise OneBotNotFriend(text) from None
                if attempt >= retries or self.offline or (
                    code is None and not any(m in text for m in self.RETRY_MARKERS)
                ):
                    log.warning("发消息最终失败（%s，重试 %d 次）：%s", action, attempt, text[:80])
                    raise
                attempt += 1
                log.info("发消息没成功，%s 重试第 %d 次：%s", action, attempt, text[:60])
                if "NTEvent" in text or "EventChecker" in text:
                    time.sleep(1.5 + 1.0 * attempt)
                else:
                    time.sleep(0.6)

    def send_group(self, group_id: int, text: str, channel: str = "chat") -> list[Any]:
        text = (self._prepared(text, "group", channel=channel)
                if channel != "chat" else self._prepared(text, "group"))
        if not text:
            return []
        chunks = split_text(text)
        # 2026-11-18 根源修复：群聊里点名要 @，不能只写名字。
        # 统一在出口做，11 个 send_group 调用点（模型回复/问候/面板/主动）
        # 全都自动覆盖，不再逐个模块打补丁。onebot 不读数据，由 Brain 注入解析器。
        first_segments: list[dict[str, Any]] = [
            {"type": "text", "data": {"text": chunks[0]}}
        ]
        resolver = getattr(self, "mention_resolver", None)
        if callable(resolver) and chunks:
            try:
                from . import group_mention as gm

                names = resolver(int(group_id)) or {}
                if names:
                    mentioned = gm.mentionize(
                        chunks[0], names,
                        self_qq=int(getattr(self, "self_id", 0) or 0),
                    )
                    if mentioned:
                        first_segments = mentioned
            except Exception as exc:  # noqa: BLE001 - @ 失败不能挡住发消息
                log.debug("群聊名字转 @ 失败，按原文发：%s", exc)
        results = []
        all_chunks = [first_segments] + [
            [{"type": "text", "data": {"text": chunk}}] for chunk in chunks[1:]
        ]
        for message in all_chunks:
            results.append(
                self._call_retry(
                    "send_group_msg",
                    {"group_id": int(group_id), "message": message},
                )
            )
            time.sleep(0.4)
        return results

    def send_group_reply(self, group_id: int, user_id: int, text: str,
                         channel: str = "chat", at_qq: int | None = None) -> list[Any]:
        """在群里回复并 @ 指定的人。

        at_qq 不传时维持老行为：@ 当前说话人。
        传 0 表示不 @ 任何人（例如对方让“喊你主人”，但主人不在本群，
        这时宁可不 @，也不能把 @ 落到传话人头上）。
        """
        text = (self._prepared(text, "group", channel=channel)
                if channel != "chat" else self._prepared(text, "group"))
        if not text:
            return []
        target = int(user_id if at_qq is None else (at_qq or 0) or 0)
        results = []
        chunks = split_text(text, limit=1400 if channel == "pc" else 700)
        for index, chunk in enumerate(chunks):
            message: list[dict[str, Any]] = []
            if index == 0 and target:
                message.append({"type": "at", "data": {"qq": str(target)}})
                message.append({"type": "text", "data": {"text": " " + chunk}})
            else:
                message.append({"type": "text", "data": {"text": chunk}})
            results.append(
                self._call_retry(
                    "send_group_msg",
                    {"group_id": int(group_id), "message": message},
                    retries=2,
                )
            )
            time.sleep(0.4)
        return results

    @staticmethod
    def _image_segment(path: str) -> dict[str, Any]:
        posix = Path(path).resolve().as_posix()
        return {"type": "image", "data": {"file": f"file:///{posix.lstrip('/')}"}}

    def send_private_image(self, user_id: int, path: str) -> Any:
        return self.call(
            "send_private_msg",
            {"user_id": int(user_id), "message": [self._image_segment(path)]},
        )

    def upload_private_file(self, user_id: int, path: str, name: str = "") -> Any:
        """私聊发文件（NapCat / OneBot 的 upload_private_file）。"""
        return self.call(
            "upload_private_file",
            {
                "user_id": int(user_id),
                "file": str(Path(path).resolve()),
                "name": name or Path(path).name,
            },
            timeout=120,
        )

    def upload_group_file(self, group_id: int, path: str, name: str = "") -> Any:
        """群文件（NapCat 的 upload_group_file，部分实现需要 folder）。"""
        target = str(Path(path).resolve())
        try:
            return self.call(
                "upload_group_file",
                {"group_id": int(group_id), "file": target, "name": name or Path(path).name},
                timeout=120,
            )
        except OneBotError:
            # 有的版本要求显式给 folder_id，退一步用根目录
            return self.call(
                "upload_group_file",
                {
                    "group_id": int(group_id),
                    "file": target,
                    "name": name or Path(path).name,
                    "folder": "/",
                },
                timeout=120,
            )

    def group_member(self, group_id: int, user_id: int) -> dict[str, Any] | None:
        """查群成员信息，用来判断某个人是不是在这个群里。"""
        try:
            result = self.call(
                "get_group_member_info",
                {"group_id": int(group_id), "user_id": int(user_id), "no_cache": True},
                timeout=15,
            )
        except OneBotError:
            return None
        if isinstance(result, dict) and result.get("user_id"):
            return result
        return None

    def send_group_image(self, group_id: int, path: str) -> Any:
        return self.call(
            "send_group_msg",
            {"group_id": int(group_id), "message": [self._image_segment(path)]},
        )

    @staticmethod
    def _record_segment(path: str) -> dict[str, Any]:
        posix = Path(path).resolve().as_posix()
        return {"type": "record", "data": {"file": f"file:///{posix.lstrip('/')}"}}

    def send_private_voice(self, user_id: int, path: str) -> Any:
        return self.call(
            "send_private_msg",
            {"user_id": int(user_id), "message": [self._record_segment(path)]},
        )

    def send_group_voice(self, group_id: int, path: str) -> Any:
        return self.call(
            "send_group_msg",
            {"group_id": int(group_id), "message": [self._record_segment(path)]},
        )

    def get_record(
        self,
        file: str | None = None,
        file_id: str | None = None,
        out_format: str = "wav",
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"out_format": out_format}
        if file:
            params["file"] = file
        if file_id:
            params["file_id"] = file_id
        data = self.call("get_record", params, timeout=90)
        return data if isinstance(data, dict) else {}

    def get_image(self, file: str | None = None, file_id: str | None = None) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if file:
            params["file"] = file
        if file_id:
            params["file_id"] = file_id
        data = self.call("get_image", params, timeout=60)
        return data if isinstance(data, dict) else {}

    def get_file(
        self,
        file: str | None = None,
        file_id: str | None = None,
        base64: bool = False,
    ) -> dict[str, Any]:
        """取群友发来的文件（NapCat 的 get_file）：可能回本地路径、URL 或 base64。"""
        params: dict[str, Any] = {"base64": bool(base64)}
        if file:
            params["file"] = file
        if file_id:
            params["file_id"] = file_id
        data = self.call("get_file", params, timeout=90)
        return data if isinstance(data, dict) else {}

    def get_msg(self, message_id: str) -> dict[str, Any]:
        """按 message_id 取回整条消息（引用回复时用来拿那张图/那个文件）。"""
        data = self.call("get_msg", {"message_id": _as_int(message_id)}, timeout=30)
        payload = data if isinstance(data, dict) else {}
        return payload if isinstance(payload, dict) else {}

    def set_friend_add_request(self, flag: str, approve: bool = True) -> Any:
        return self.call(
            "set_friend_add_request", {"flag": str(flag), "approve": bool(approve)}
        )

    def set_group_add_request(
        self, flag: str, approve: bool = True, sub_type: str = "invite"
    ) -> Any:
        return self.call(
            "set_group_add_request",
            {"flag": str(flag), "sub_type": sub_type, "approve": bool(approve)},
        )

    def set_group_kick(
        self, group_id: int, user_id: int, reject_add_request: bool = False
    ) -> Any:
        """把人踢出群。`reject_add_request` 顺手拒绝他再加群。"""
        return self.call(
            "set_group_kick",
            {
                "group_id": int(group_id),
                "user_id": int(user_id),
                "reject_add_request": bool(reject_add_request),
            },
            timeout=15,
        )

    def set_group_ban(self, group_id: int, user_id: int, duration: int = 1800) -> Any:
        """禁言某人（秒）。`duration=0` 就是解禁；`user_id=0` 是全员禁言。"""
        return self.call(
            "set_group_ban",
            {
                "group_id": int(group_id),
                "user_id": int(user_id),
                "duration": int(duration),
            },
            timeout=15,
        )

    def set_group_whole_ban(self, group_id: int, enable: bool = True) -> Any:
        return self.call(
            "set_group_whole_ban",
            {"group_id": int(group_id), "enable": bool(enable)},
            timeout=15,
        )

    def send_group_notice(self, group_id: int, content: str) -> Any:
        """发群公告（NapCat 的 _send_group_notice）。"""
        return self.call(
            "send_group_notice",
            {"group_id": int(group_id), "content": str(content)},
            timeout=20,
        )

    def get_group_member_info(self, group_id: int, user_id: int) -> dict[str, Any]:
        """群成员信息（含 role：owner/admin/member）。"""
        data = self.call(
            "get_group_member_info",
            {"group_id": int(group_id), "user_id": int(user_id), "no_cache": False},
            timeout=15,
        )
        return data if isinstance(data, dict) else {}

    def get_group_list(self) -> list[dict[str, Any]]:
        data = self.call("get_group_list", {}, timeout=20)
        return data if isinstance(data, list) else []

    FRIEND_CACHE_SECONDS = 600.0

    def get_friend_list(self, cache_seconds: float | None = None) -> list[dict[str, Any]]:
        """好友列表（默认缓存 10 分钟，``cache_seconds=0`` 强制刷新）。

        "这个人到底加没加我"要拿它当唯一真相：主动找人前先比对名单，
        而不是发失败了再猜（2026-11-10 修的就是这个）。
        """
        ttl = self.FRIEND_CACHE_SECONDS if cache_seconds is None else float(cache_seconds)
        cache = getattr(self, "_friend_cache", None)
        now = time.time()
        if cache and ttl > 0 and now - cache[0] < ttl:
            return list(cache[1])
        data = self.call("get_friend_list", {}, timeout=20)
        rows = data if isinstance(data, list) else []
        self._friend_cache = (now, list(rows))
        return rows

    def is_friend(self, qq: int) -> bool | None:
        """他在不在好友名单里。名单取不到返回 None（别当成"不是好友"）。"""
        try:
            rows = self.get_friend_list()
        except OneBotError as exc:
            log.debug("好友名单取不到：%s", exc)
            return None
        for item in rows:
            try:
                if int(item.get("user_id") or 0) == int(qq):
                    return True
            except (TypeError, ValueError):
                continue
        return False

    def send_qzone(
        self,
        content: str,
        images: list[str] | None = None,
        ugc_right: int = 1,
        target_uins: list[int] | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"content": content, "ugc_right": int(ugc_right)}
        if images:
            params["images"] = images
        if target_uins:
            params["target_uins"] = target_uins
        return self.call("send_qzone_msg", params)

    def set_typing(self, user_id: int, typing: bool = True) -> Any:
        """给对方显示「正在输入」。失败不影响正常发消息。"""
        try:
            return self.call(
                "set_input_status",
                {"user_id": str(user_id), "event_type": 1 if typing else 0},
                timeout=5,
            )
        except OneBotError as exc:
            log.debug("输入状态设置失败（忽略）：%s", exc)
            return None

    def delete_msg(self, message_id: int) -> Any:
        """撤回一条自己发的消息。"""
        try:
            return self.call("delete_msg", {"message_id": int(message_id)}, timeout=5)
        except OneBotError as exc:
            log.debug("撤回失败（忽略）：%s", exc)
            return None

    def set_avatar(self, file: str) -> Any:
        return self.call("set_qq_avatar", {"file": str(file)}, timeout=90)

    def send_poke(self, user_id: int, group_id: int | None = None) -> Any:
        params: dict[str, Any] = {"user_id": int(user_id)}
        if group_id:
            params["group_id"] = int(group_id)
        return self.call("send_poke", params, timeout=15)

    def login_info(self, cache_seconds: float = 30.0) -> dict[str, Any]:
        now = time.time()
        if self._health and now - self._health[0] < cache_seconds:
            return self._health[1]
        try:
            info = self.call("get_login_info", {}, timeout=5)
            if not isinstance(info, dict):
                info = {}
            info["reachable"] = True
        except OneBotError as exc:
            info = {"reachable": False, "error": str(exc)}
        self._health = (now, info)
        return info
