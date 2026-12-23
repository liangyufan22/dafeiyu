# -*- coding: utf-8 -*-
"""B 站链接识别：一个地方认 BV 号、认 b23.tv 短链。

为什么单独拎出来（2026-11-06 子系统整合，审计 media §1）：
同一个 BV 号正则以前抄了 **6 份**——`bili_feed.py:39`、`bili_learn.py:31`、
`bili_voice.py:372`（还写成 `{8,12}`，宽了一截）、`brain_commands.py:172,183`、
`brain_media.py:1264,1279`；b23 短链的跟跳转也各写各的。用户换一种分享格式
（bv1xxxx 小写、带参数的 URL、b23.tv 短链）就有一半认不出来。

这里只认链接，不做网络请求的业务判断；跟跳转是唯一例外（短链必须跟一次才知道是哪个视频）。
"""

from __future__ import annotations

import re
from typing import Any

# BV 号：固定 10 位（旧版 B 站号是 8~12，宽匹配会把后面的话也吃进来，这里从严）
BV_RE = re.compile(r"[Bb][Vv]1[0-9A-Za-z]{9}")
# 分享文案里的链接（b23.tv 短链、bili2233.cn、带参数的完整地址都算）
URL_RE = re.compile(r"https?://[^\s，。、）)」』\"']+")
SHORT_HOSTS = ("b23.tv", "bili2233", "bili2233.cn")
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


def bvid_in(text: Any) -> str:
    """从任意文本里认出 BV 号；认不出返回空串。大小写统一成 BV 开头。"""
    raw = str(text or "")
    hit = BV_RE.search(raw)
    if not hit:
        return ""
    bv = hit.group(0)
    return "BV" + bv[2:]


def is_short(url: str) -> bool:
    low = str(url or "").lower()
    return any(host in low for host in SHORT_HOSTS)


def expand(url: str, *, timeout: float = 8.0) -> str:
    """跟一次短链跳转，返回真实地址（跟不动就原样返回）。

    以前这段在 brain_commands 与 brain_media 里各写一遍，且都不带 UA —— 部分短链会 403。
    """
    url = str(url or "").strip()
    if not url or not is_short(url):
        return url
    try:
        import requests

        resp = requests.get(
            url,
            headers={"User-Agent": UA},
            timeout=timeout,
            allow_redirects=True,
        )
        real = str(resp.url or "")
        if bvid_in(real):
            return real
        if bvid_in(resp.text):
            return bvid_in(resp.text)
        return real or url
    except Exception:  # noqa: BLE001 - 跟不动就当没这个链接
        return url


def from_text(text: Any, *, follow_short: bool = True) -> str:
    """一句话 → BV 号（认 BV 号本身，也认 b23 短链）；认不出返回空串。"""
    bv = bvid_in(text)
    if bv:
        return bv
    if not follow_short:
        return ""
    for url in URL_RE.findall(str(text or "")):
        if is_short(url):
            bv = bvid_in(expand(url))
            if bv:
                return bv
    return ""


def page_url(bvid: str) -> str:
    return f"https://www.bilibili.com/video/{bvid}"