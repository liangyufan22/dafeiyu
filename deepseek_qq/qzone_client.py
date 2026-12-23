# -*- coding: utf-8 -*-
"""QQ 空间客户端（读 + 发/删说说）。

2026-12-09 重新探针（v9）：
- 旧的 PC 页面 `window.g_qzonetoken` 确实还是空串，但 H5 页面
  `https://h5.qzone.qq.com/mqzone/index` 的
  `window.shine0callback = (function(){ try{return "<token>"; }...` 里有真 token。
  必须用移动端 UA 才能拿到这个页面，PC UA 会返回没有 token 的版本。
- 发说说走 `emotion_cgi_publish_v6`（POST），参数按 2019 年那套 `con/format=fs/...`
  能通，`code=0`，响应里带 `tid`。
- 删说说走 `emotion_cgi_delete_v6`（POST），不是 `delmsg_v6`；`emotion_cgi_delmsg_v6`
  会回 500。参数用 `hostuin/tid/t1_source=1/code_version=1/format=fs`。
- 读还是老样子：`emotion_cgi_msglist_v6` / `emotion_cgi_msgdetail_v6` /
  `cgi_userinfo_get_all`。`uin` 换成好友 QQ 就能读好友的说说。
- Cookie 仍从 NapCat `get_cookies` 拿，`bkn` 就是 g_tk；H5 token 每次写之前
  重新取或缓存 20 分钟，别把 token 写死。

限制：图片说说还没接 H5 上传，当前写接口只发纯文字；配图路径仍走 NapCat 的
旧 `send_qzone_msg`，失败就退回纯文字，不冒充带图成功。
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
UA_MOBILE = (
    "Mozilla/5.0 (Linux; Android 13; SM-G981B) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36"
)
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）
BASE = "https://user.qzone.qq.com/proxy/domain"
MSGLIST = BASE + "/taotao.qq.com/cgi-bin/emotion_cgi_msglist_v6"
MSGDETAIL = BASE + "/taotao.qq.com/cgi-bin/emotion_cgi_msgdetail_v6"
USERINFO = BASE + "/base.qzone.qq.com/cgi-bin/user/cgi_userinfo_get_all"
PUBLISH = BASE + "/taotao.qzone.qq.com/cgi-bin/emotion_cgi_publish_v6"
DELETE = BASE + "/taotao.qzone.qq.com/cgi-bin/emotion_cgi_delete_v6"
H5_INDEX = "https://h5.qzone.qq.com/mqzone/index"

COOKIE_TTL = 3000.0      # NapCat 拿一次用 50 分钟，过期自动续
H5_TOKEN_TTL = 1200.0    # H5 qzonetoken 缓存 20 分钟，写之前失效就重取
REQUEST_TIMEOUT = 20.0
WRITE_TIMEOUT = 30.0
MAX_PAGES = 10           # 最多翻 10 页（200 条），别一次拉穿

_CALLBACK_RE = re.compile(r"^\s*(?:_Callback|_preloadCallback)\s*\((.*)\)\s*;?\s*$", re.S)
_WRITE_CALLBACK_RE = re.compile(r"frameElement\.callback\((.*)\);\s*</script>", re.S)
_H5_TOKEN_RE = re.compile(r'window\.shine0callback.*?return\s*"([0-9a-f]+?)"', re.S)
_EMOJI_RE = re.compile(r"\[em\](e\d+)\[/em\]")
_AT_RE = re.compile(r"@\{uin:(\d+),nick:([^,}]*)[^}]*\}")


def clean_text(raw: str) -> str:
    """把说说正文收拾成能读的话：去 [em]e166[/em]、把 @{uin:1,nick:张三} 变 @张三、压空白。"""
    body = str(raw or "")
    body = _AT_RE.sub(lambda m: "@" + (m.group(2) or m.group(1)), body)
    body = _EMOJI_RE.sub("", body)
    body = re.sub(r"<[^>]{1,40}>", "", body)
    body = body.replace("\u00a0", " ")
    body = re.sub(r"[ \t]{2,}", " ", body)
    body = re.sub(r"\n{3,}", "\n\n", body)
    return body.strip()


def _unescape(body: str) -> str:
    """空间接口会把中文再转义一次（\\u5f20 之类），解一层，但别把正常反斜杠吃掉。"""
    if "\\u" not in body and "\\/" not in body:
        return body
    try:
        return body.encode("utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8")
    except (UnicodeDecodeError, UnicodeEncodeError):
        try:
            return json.loads('"' + body.replace('"', '\\"') + '"')
        except json.JSONDecodeError:
            return body


def _g_tk(key: str) -> int:
    value = 5381
    for char in str(key or ""):
        value += (value << 5) + ord(char)
    return value & 0x7FFFFFFF


@dataclass
class Post:
    tid: str
    uin: str
    name: str
    content: str
    created: int
    comments: int
    secret: int
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def when(self) -> str:
        try:
            return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.created))
        except (OSError, ValueError):
            return "?"

    def brief(self, limit: int = 80) -> str:
        head = self.content.replace("\n", " ")
        if len(head) > limit:
            head = head[:limit] + "…"
        return f"[{self.when}] {self.name or self.uin}：{head}"


@dataclass
class Comment:
    uin: str
    name: str
    content: str
    tid: str = ""

    def brief(self) -> str:
        return f"{self.name or self.uin}：{clean_text(self.content)[:60]}"


class QzoneError(Exception):
    """带分类的失败，方便上层按 kind 决定要不要停。"""

    def __init__(self, message: str, kind: str = "transient"):
        super().__init__(message)
        self.kind = kind


class QzoneClient:
    """只读 QQ 空间客户端。Cookie 从 NapCat 自动拿，也可以手工塞。"""

    def __init__(
        self,
        onebot: Any = None,
        *,
        data_dir: Path | str | None = None,
        uin: str = "",
        cookie: str = "",
        bkn: str = "",
    ):
        self.onebot = onebot
        self.dir = Path(data_dir) if data_dir else None
        self.uin = str(uin or "").strip()
        self._cookie = str(cookie or "").strip()
        self._bkn = str(bkn or "").strip()
        self._fetched_at = 0.0
        self._h5_token_value = ""
        self._h5_token_at = 0.0
        self.last_error = ""
        self.calls = 0

    # ---------- cookie ----------
    def _cookie_file(self) -> Path | None:
        return (self.dir / "cookie.txt") if self.dir else None

    def cookie(self, *, force: bool = False) -> tuple[str, str]:
        """返回 (cookie, g_tk)。缓存 50 分钟；NapCat 拿不到时退回磁盘那份。"""
        fresh = self._cookie and self._bkn and (time.time() - self._fetched_at) < COOKIE_TTL
        if fresh and not force:
            return self._cookie, self._bkn
        if self.onebot is not None:
            try:
                data = self.onebot.call("get_cookies", {"domain": "user.qzone.qq.com"})
                raw = str((data or {}).get("cookies") or "").strip()
                bkn = str((data or {}).get("bkn") or "").strip()
                if raw and bkn:
                    self._cookie, self._bkn = raw, bkn
                    self._fetched_at = time.time()
                    self._remember(raw, bkn)
                    return self._cookie, self._bkn
                self.last_error = "NapCat 没返回 cookies/bkn"
            except Exception as exc:  # noqa: BLE001 - NapCat 可能离线
                self.last_error = f"从 NapCat 取 Cookie 失败：{exc}"
                log.warning("%s", self.last_error)
        if self._cookie and self._bkn:
            return self._cookie, self._bkn
        path = self._cookie_file()
        if path and path.is_file():
            raw, bkn = self._parse_file(path)
            if raw and bkn:
                self._cookie, self._bkn, self._fetched_at = raw, bkn, time.time()
                return raw, bkn
        raise QzoneError(self.last_error or "没有 QQ 空间 Cookie", kind="auth")

    def _remember(self, raw: str, bkn: str) -> None:
        path = self._cookie_file()
        if not path:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{raw.rstrip('; ')}; bkn={bkn}; uin=o{self.uin}", encoding="utf-8")
        except OSError as exc:
            log.warning("存 QQ 空间 Cookie 失败：%s", exc)

    @staticmethod
    def _parse_file(path: Path) -> tuple[str, str]:
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            return "", ""
        bkn = ""
        for part in text.split(";"):
            key, _, value = part.partition("=")
            if key.strip() == "bkn":
                bkn = value.strip()
        return text, bkn

    # ---------- http ----------
    def _get(self, url: str) -> dict:
        import requests

        cookie, _ = self.cookie()
        headers = {
            "User-Agent": UA,
            "Cookie": cookie,
            "Referer": f"https://user.qzone.qq.com/{self.uin}",
            "Accept": "*/*",
        }
        self.calls += 1
        try:
            resp = requests.get(url, headers=headers, timeout=REQUEST_TIMEOUT, allow_redirects=False)
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"网络不通：{exc}"
            raise QzoneError(self.last_error, kind="transient") from exc
        if resp.status_code in (401, 403):
            self.last_error = f"HTTP {resp.status_code}（Cookie 可能失效或被风控）"
            self._fetched_at = 0.0
            raise QzoneError(self.last_error, kind="auth")
        if resp.status_code == 429:
            raise QzoneError("HTTP 429 被限流", kind="rate")
        if resp.status_code != 200:
            self.last_error = f"HTTP {resp.status_code}"
            raise QzoneError(self.last_error, kind="transient")
        body = resp.text
        match = _CALLBACK_RE.match(body)
        payload = match.group(1) if match else body
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            if "页面找不回来了" in body or "<html" in body[:200]:
                raise QzoneError("接口回了一个网页（多半是 Cookie 不对）", kind="auth")
            raise QzoneError(f"返回不是 JSON：{body[:80]}", kind="request")
        code = data.get("code")
        if code not in (0, None):
            sub = data.get("subcode")
            self.last_error = f"code={code} subcode={sub} {data.get('message') or ''}".strip()
            raise QzoneError(self.last_error, kind="request")
        return data

    # ---------- 写 ----------
    def _get_h5_token(self, *, force: bool = False) -> str:
        """从 H5 空间首页拿 qzonetoken。必须移动端 UA，PC 页面给的是空串。"""
        import requests

        now = time.time()
        if self._h5_token_value and not force and (now - self._h5_token_at) < H5_TOKEN_TTL:
            return self._h5_token_value
        cookie, _ = self.cookie()
        headers = {
            "User-Agent": UA_MOBILE,
            "Cookie": cookie,
            "Referer": "https://h5.qzone.qq.com/",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        self.calls += 1
        try:
            resp = requests.get(H5_INDEX, headers=headers, timeout=REQUEST_TIMEOUT,
                                allow_redirects=True)
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"H5 空间首页网络不通：{exc}"
            raise QzoneError(self.last_error, kind="transient") from exc
        if resp.status_code != 200:
            self.last_error = f"H5 空间首页 HTTP {resp.status_code}"
            raise QzoneError(self.last_error, kind="auth" if resp.status_code in (401, 403) else "transient")
        match = _H5_TOKEN_RE.search(resp.text or "")
        if not match:
            self.last_error = "H5 空间首页没有 qzonetoken（Cookie 可能失效或被风控）"
            raise QzoneError(self.last_error, kind="auth")
        self._h5_token_value = match.group(1)
        self._h5_token_at = now
        return self._h5_token_value

    def _write_post(self, url: str, params: dict[str, Any], *, referer: str,
                    origin: str = "https://user.qzone.qq.com") -> dict[str, Any]:
        import requests

        cookie, _ = self.cookie()
        headers = {
            "User-Agent": UA,
            "Cookie": cookie,
            "Referer": referer,
            "Origin": origin,
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "Accept": "*/*",
        }
        self.calls += 1
        try:
            resp = requests.post(url, headers=headers, data=params,
                                 timeout=WRITE_TIMEOUT, allow_redirects=False)
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"空间写接口网络不通：{exc}"
            raise QzoneError(self.last_error, kind="transient") from exc
        if resp.status_code in (401, 403):
            self.last_error = f"HTTP {resp.status_code}（空间写接口风控/Cookie 失效）"
            self._fetched_at = 0.0
            self._h5_token_value = ""
            raise QzoneError(self.last_error, kind="auth")
        if resp.status_code != 200:
            self.last_error = f"HTTP {resp.status_code}"
            raise QzoneError(self.last_error, kind="transient")
        body = resp.text or ""
        match = _WRITE_CALLBACK_RE.search(body)
        payload = match.group(1) if match else body
        try:
            data = json.loads(payload)
        except json.JSONDecodeError:
            self.last_error = f"写接口返回不是 JSON：{body[:100]}"
            raise QzoneError(self.last_error, kind="request")
        code = data.get("code")
        if code not in (0, None):
            self.last_error = (
                f"code={code} subcode={data.get('subcode')} "
                f"{data.get('message') or ''}"
            ).strip()
            raise QzoneError(self.last_error, kind="request")
        return data

    def publish_mood(self, content: str, *, private: bool = False,
                     sync_weibo: bool = False) -> dict[str, Any]:
        """发一条纯文字说说。成功返回 tid；失败抛 QzoneError，不伪装成功。"""
        text = str(content or "").strip()
        if not text:
            raise QzoneError("说说正文不能为空", kind="request")
        if len(text) > 2000:
            raise QzoneError("说说正文超过 2000 字", kind="request")
        cookie, bkn = self.cookie()
        token = self._get_h5_token()
        gtk = str(bkn or "").strip()
        if not gtk.isdigit():
            skey = re.search(r"(?:^|;\s*)(?:p_skey|skey)=([^;]+)", cookie)
            gtk = str(_g_tk(skey.group(1))) if skey else "0"
        params = {
            "syn_tweet_verson": "1",
            "paramstr": "1",
            "pic_template": "",
            "richtype": "",
            "richval": "",
            "special_url": "",
            "subrichtype": "",
            "who": "1",
            "con": text,
            "feedversion": "1",
            "ver": "1",
            "ugc_right": "64" if private else "1",
            "to_sign": "0",
            "issyncweibo": "1" if sync_weibo else "0",
            "hostuin": str(self.uin or ""),
            "code_version": "1",
            "format": "fs",
            "qzreferrer": f"https%3A%2F%2Fuser.qzone.qq.com%2F{self.uin or ''}",
        }
        url = f"{PUBLISH}?qzonetoken={token}&g_tk={gtk}"
        data = self._write_post(
            url, params, referer=f"https://user.qzone.qq.com/{self.uin or ''}",
        )
        tid = str(data.get("tid") or "").strip()
        if not tid:
            self.last_error = "发布返回 code=0 但没有 tid"
            raise QzoneError(self.last_error, kind="request")
        return {
            "ok": True,
            "tid": tid,
            "private": bool(private),
            "sync_weibo": bool(sync_weibo),
            "content": text,
        }

    def delete_post(self, tid: str) -> dict[str, Any]:
        """删自己的一条说说。tid 来自发布返回或说说列表。"""
        tid = str(tid or "").strip()
        if not tid:
            raise QzoneError("tid 不能为空", kind="request")
        cookie, bkn = self.cookie()
        token = self._get_h5_token()
        gtk = str(bkn or "").strip()
        if not gtk.isdigit():
            skey = re.search(r"(?:^|;\s*)(?:p_skey|skey)=([^;]+)", cookie)
            gtk = str(_g_tk(skey.group(1))) if skey else "0"
        params = {
            "hostuin": str(self.uin or ""),
            "tid": tid,
            "t1_source": "1",
            "code_version": "1",
            "format": "fs",
            "qzreferrer": f"https://user.qzone.qq.com/{self.uin or ''}/311",
        }
        url = f"{DELETE}?qzonetoken={token}&g_tk={gtk}"
        data = self._write_post(
            url, params, referer=f"https://user.qzone.qq.com/{self.uin or ''}/311",
        )
        return {"ok": True, "tid": tid, "raw": data}

    # ---------- 读 ----------
    def fetch_posts(self, uin: str = "", *, num: int = 20, pos: int = 0) -> list[Post]:
        target = str(uin or self.uin).strip()
        _, bkn = self.cookie()
        url = f"{MSGLIST}?uin={target}&num={int(num)}&g_tk={bkn}&format=json"
        if pos:
            url += f"&pos={int(pos)}"
        data = self._get(url)
        out: list[Post] = []
        for item in data.get("msglist") or []:
            try:
                out.append(
                    Post(
                        tid=str(item.get("tid") or ""),
                        uin=str(item.get("uin") or target),
                        name=clean_text(str(item.get("name") or "")),
                        content=clean_text(_unescape(str(item.get("content") or ""))),
                        created=int(item.get("created_time") or 0),
                        comments=int(item.get("cmtnum") or 0),
                        secret=int(item.get("secret") or 0),
                        raw=item,
                    )
                )
            except (TypeError, ValueError):
                continue
        return out

    def fetch_all_posts(self, uin: str = "", *, pages: int = 3, num: int = 20) -> list[Post]:
        """翻几页。页数有上限，别一次把人家的空间拉穿。"""
        out: list[Post] = []
        seen: set[str] = set()
        for page in range(max(1, min(int(pages), MAX_PAGES))):
            try:
                batch = self.fetch_posts(uin, num=num, pos=page * num)
            except QzoneError as exc:
                if page == 0:
                    raise
                log.warning("翻页第 %d 页失败：%s", page + 1, exc)
                break
            if not batch:
                break
            for post in batch:
                if post.tid in seen:
                    continue
                seen.add(post.tid)
                out.append(post)
            if len(batch) < num:
                break
        return out

    def fetch_comments(self, tid: str, uin: str = "", *, num: int = 20) -> list[Comment]:
        target = str(uin or self.uin).strip()
        _, bkn = self.cookie()
        url = (
            f"{MSGDETAIL}?uin={target}&tid={tid}&num={int(num)}"
            f"&g_tk={bkn}&format=json"
        )
        data = self._get(url)
        out: list[Comment] = []
        for item in data.get("commentlist") or []:
            out.append(
                Comment(
                    uin=str(item.get("uin") or ""),
                    name=clean_text(str(item.get("name") or "")),
                    content=_unescape(str(item.get("content") or "")),
                    tid=str(item.get("tid") or tid),
                )
            )
        return out

    def userinfo(self, uin: str = "") -> dict:
        target = str(uin or self.uin).strip()
        _, bkn = self.cookie()
        url = f"{USERINFO}?uin={target}&vuin={target}&fupdate=1&g_tk={bkn}"
        data = self._get(url)
        return dict(data.get("data") or {})

    # ---------- 便捷 ----------
    def my_posts(self, *, pages: int = 1) -> list[Post]:
        return self.fetch_all_posts(self.uin, pages=pages)

    def health(self) -> dict:
        # 别只信内存里的标记：进程刚起来、或者面板先问一句再干活时，
        # Cookie 还没取过会误报 has_cookie=False，面板上就变成"没登录"。
        if not (self._cookie and self._bkn):
            try:
                self.cookie()
            except QzoneError as exc:
                _se.handle("qzone_client.py::QzoneClient.health::1", exc, level="log")
        cookie = bool(self._cookie and self._bkn)
        return {
            "ok": cookie,
            "uin": self.uin,
            "has_cookie": cookie,
            "cookie_age_seconds": int(time.time() - self._fetched_at) if cookie else None,
            "calls": self.calls,
            "last_error": self.last_error,
            "mode": "read-write",
            "write": {
                "publish": True,
                "delete": True,
                "photos": False,
                "note": "纯文字说说可发可删；带图仍走旧 NapCat 通道",
            },
        }


