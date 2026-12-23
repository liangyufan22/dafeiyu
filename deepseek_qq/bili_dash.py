# -*- coding: utf-8 -*-
"""B 站 DASH 流的地基：取视频信息 / 取播放地址 / 带 cookie 和 Referer 的会话。

为什么有这个模块（2026-11-06 整合）：
`bili_vision.py`（看画面）和 `bili_audio.py`（听声音）各自写了一遍同样的东西——
UA、`API_VIEW`、`API_PLAYURL`、`REFERER`、读 `bili_credential.json` 拼 cookie、
建带 UA/Referer/Cookie 的 session、`x/web-interface/view` + `x/player/playurl` 两步取流、
`baseUrl`/`backupUrl` 兜底、`http→https`。审计量出来两份**逐字节相同的 102 行**，
改一个 B 站接口要改两个文件，迟早改漏一个。现在这条只留在这里一份。

踩过的坑（都保留在代码里）：
- 下载/播放地址必须带 `Referer: https://www.bilibili.com/` 和她的 cookie，否则 CDN 403；
- 这台机器没有系统 ffmpeg，用 `tools/ffmpeg/ffmpeg.exe` 或 `imageio_ffmpeg` 自带那份；
- `playurl` 要 `fnval=4048` 才给 DASH（音频在 `data.dash.audio[]`，视频在 `data.dash.video[]`）。
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
LOCAL_FFMPEG = ROOT / "tools" / "ffmpeg" / "ffmpeg.exe"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
)
API_VIEW = "https://api.bilibili.com/x/web-interface/view"
API_PLAYURL = "https://api.bilibili.com/x/player/playurl"
REFERER = "https://www.bilibili.com/"

# playurl 的固定参数：fnval=4048 才是 DASH 格式
PLAYURL_PARAMS = {"fnval": 4048, "qn": 64, "fnver": 0, "fourk": 1}

# 两种流的中文说法，报错时给她人话
STREAM_LABEL = {"audio": "音频", "video": "视频"}


def default_credential() -> Path:
    """她 B 站账号的登录凭据（dsh 的 bili-duty 那一份）。"""
    return Path.home() / ".dsh" / "bili-duty" / "bili_credential.json"


class BiliDash:
    """一条 B 站视频的 DASH 流：谁都不认识的公共部分。

    子类只管「拿到流之后干什么」：`BiliVideo` 抽帧、`BiliAudio` 认字。
    """

    def __init__(
        self,
        credential: str | Path | None = None,
        ffmpeg: str | None = None,
        timeout: float = 180.0,
    ) -> None:
        self.credential = Path(credential) if credential else default_credential()
        self._ffmpeg = str(ffmpeg or "")
        self.timeout = float(timeout or 180.0)

    # ------------------------------------------------------------ 基础环境
    def ffmpeg(self) -> str:
        """本机 ffmpeg 的路径；都没有就空串（调用方要能安静降级）。"""
        if self._ffmpeg:
            return self._ffmpeg
        if LOCAL_FFMPEG.exists():
            self._ffmpeg = str(LOCAL_FFMPEG)
            return self._ffmpeg
        try:
            import imageio_ffmpeg

            self._ffmpeg = str(imageio_ffmpeg.get_ffmpeg_exe())
        except Exception as exc:  # noqa: BLE001
            log.debug("拿不到 ffmpeg：%s", exc)
            self._ffmpeg = ""
        return self._ffmpeg

    def has_credential(self) -> bool:
        return self.credential.exists()

    def cookie(self) -> str:
        try:
            cred = json.loads(self.credential.read_text("utf-8"))
        except Exception as exc:  # noqa: BLE001
            log.debug("读凭据失败：%s", exc)
            return ""
        return "; ".join([
            f"SESSDATA={cred.get('sessdata', '')}",
            f"bili_jct={cred.get('bili_jct', '')}",
            f"buvid3={cred.get('buvid3', '')}",
            f"DedeUserID={cred.get('dedeuserid', '')}",
        ])

    def _session(self):
        import requests

        session = requests.Session()
        session.headers.update({
            "User-Agent": UA,
            "Referer": REFERER,
            "Cookie": self.cookie(),
        })
        return session

    # ------------------------------------------------------------ 取流
    def meta_stream(self, bvid: str, kind: str = "audio") -> dict[str, Any]:
        """取标题、时长和 DASH 流地址。

        `kind="audio"` 取码率最高的音轨；`kind="video"` 取清晰度最低的画面
        （抽帧只需要看得清，越小的流下载越快）。
        """
        kind = "video" if str(kind) == "video" else "audio"
        label = STREAM_LABEL[kind]
        bvid = str(bvid or "").strip()
        if not bvid:
            return {"ok": False, "error": "没有 bvid"}
        try:
            session = self._session()
            view = session.get(API_VIEW, params={"bvid": bvid}, timeout=15).json()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"取视频信息失败：{exc}"}
        if view.get("code") != 0:
            return {"ok": False, "error": f"取视频信息失败：{view.get('message')}"}
        data = view.get("data") or {}
        cid = data.get("cid")
        if not cid:
            pages = data.get("pages") or []
            cid = (pages[0] or {}).get("cid") if pages else None
        if not cid:
            return {"ok": False, "error": "拿不到 cid"}
        try:
            play = session.get(
                API_PLAYURL,
                params={"bvid": bvid, "cid": cid, **PLAYURL_PARAMS},
                timeout=20,
            ).json()
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"取播放地址失败：{exc}"}
        if play.get("code") != 0:
            return {"ok": False, "error": f"取播放地址失败：{play.get('message')}"}
        dash = ((play.get("data") or {}).get("dash") or {})
        tracks = [item for item in (dash.get(kind) or []) if item]
        if not tracks:
            return {"ok": False, "error": f"这条拿不到 DASH {label}流（可能要点播/直播/付费）"}
        if kind == "audio":
            tracks.sort(key=lambda item: (item.get("bandwidth") or 0))
            picked = tracks[-1]           # 码率最高
        else:
            tracks.sort(key=lambda item: (item.get("height") or 0))
            picked = tracks[0]            # 最小的一张就够看
        url = str(picked.get("baseUrl") or "")
        if not url and picked.get("backupUrl"):
            url = str((picked.get("backupUrl") or [""])[0])
        url = url.replace("http://", "https://")
        if not url:
            return {"ok": False, "error": f"{label}地址是空的"}
        out: dict[str, Any] = {
            "ok": True,
            "bvid": bvid,
            "cid": cid,
            "title": str(data.get("title") or ""),
            "minutes": float(data.get("duration") or 0) / 60.0,
            "url": url,
        }
        if kind == "audio":
            out["bandwidth"] = picked.get("bandwidth")
        else:
            out["height"] = picked.get("height")
        return out