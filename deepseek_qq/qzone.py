"""QQ 空间动态：用自己的 QQ 登录态读取说说列表。"""

from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any

FEED_API = (
    "https://user.qzone.qq.com/proxy/domain/taotao.qq.com/cgi-bin/"
    "emotion_cgi_msglist_v6"
)


def _g_tk(key: str) -> int:
    value = 5381
    for char in key or "":
        value += (value << 5) + ord(char)
    return value & 0x7FFFFFFF


def _clean_html(raw: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?</\1>", "", raw or "")
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


def _cookie_value(cookies: str, name: str) -> str:
    match = re.search(r"(?:^|;\s*)" + re.escape(name) + r"=([^;]+)", cookies or "")
    return match.group(1) if match else ""


def _parse_payload(raw: str) -> list[dict[str, Any]]:
    text = (raw or "").strip()
    if text.startswith("_Callback("):
        text = text[len("_Callback("):]
    if text.endswith(");"):
        text = text[:-2]
    elif text.endswith(")"):
        text = text[:-1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    posts: list[dict[str, Any]] = []
    for item in data.get("msglist") or []:
        if not isinstance(item, dict):
            continue
        created = item.get("created_time")
        try:
            when = datetime.fromtimestamp(int(created)).isoformat(timespec="seconds")
        except (TypeError, ValueError, OSError):
            when = ""
        images: list[dict[str, str]] = []
        for pic in item.get("pic") or []:
            if not isinstance(pic, dict):
                continue
            url = str(pic.get("url2") or pic.get("url1") or pic.get("url") or "")
            if url.startswith(("http://", "https://")):
                images.append({"url": url, "small": str(pic.get("url1") or url)})
        comments = []
        for comment in (item.get("commentlist") or [])[:5]:
            if isinstance(comment, dict):
                comments.append(
                    {
                        "name": str(comment.get("name") or ""),
                        "text": _clean_html(str(comment.get("content") or "")),
                    }
                )
        posts.append(
            {
                "id": str(item.get("tid") or ""),
                "author": str(item.get("name") or ""),
                "uin": str(item.get("uin") or ""),
                "time": when,
                "text": _clean_html(str(item.get("content") or item.get("rt_con") or "")),
                "images": images,
                "comments": comments,
                "likes": int(item.get("likes") or item.get("likecount") or 0),
                "source": str(item.get("source_name") or ""),
                "raw": item,
            }
        )
    return posts


def fetch_feed(onebot: Any, uin: int, count: int = 10, timeout: float = 20.0) -> list[dict[str, Any]]:
    """抓自己的 QQ 空间说说；失败抛异常，不返回假数据。"""
    data = onebot.call("get_cookies", {"domain": "qzone.qq.com"}, timeout=timeout)
    cookies = str((data or {}).get("cookies") or "")
    if not cookies:
        raise RuntimeError("NapCat 没有返回 QQ 空间 Cookie")
    skey = _cookie_value(cookies, "p_skey") or _cookie_value(cookies, "skey")
    if not skey:
        raise RuntimeError("QQ 空间 Cookie 缺少 skey")
    params = {
        "uin": int(uin),
        "ftype": 0,
        "sort": 0,
        "pos": 0,
        "num": max(1, min(int(count), 30)),
        "replynum": 20,
        "g_tk": _g_tk(skey),
        "code": 0,
        "format": "json",
    }
    url = FEED_API + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(
        url,
        headers={
            "Cookie": cookies,
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
            "Referer": f"https://user.qzone.qq.com/{uin}/main",
            "Accept": "application/json, text/plain, */*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    return _parse_payload(raw)
