# -*- coding: utf-8 -*-
"""媒体与文件：语音、图片、表情包、办公文档、查文档、搜索

从 `brain.py` 拆出来的 mixin（纯搬家，逻辑没改）。`Brain` 继承它，
所以这里的每个方法仍然能直接用 `self.xxx` 访问别的模块里的能力。
要改功能就在这里改；别把方法搬回 brain.py——那边只留装配和核心状态。
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import random
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .. import bili_url
from .. import asr, office, video_watch, vision, web
from ..llm import LLMError, parse_json
from .. import office
from ..mcp_client import MCPClient, MCPError
from ..onebot import MessageEvent, OneBotError
from ..persona import build_system_prompt
from ..web import WebError
log = logging.getLogger(__name__)
from ..brain_util import (
    HELP_TEXT,
    clean_reply,
    clean_task_reply,
    compact_chat,
    compute_typing_delay,
    human_gap,
    in_quiet_hours,
    parse_iso,
    split_bubbles,
)
from .. import safe_errors as _se  # 会说话（2026-11-15 第 15 批）


class MediaSticker:
    def _describe_sticker(self, event: MessageEvent) -> None:
        """把表情包也交给视觉看，再用描述去接话。"""
        data = event.sticker or {}
        key = str(data.get("emoji_id") or data.get("file") or data.get("summary") or "unknown")
        seen = dict(self.store.state.get("sticker_seen") or {})
        old = seen.get(key)
        count = int(old.get("count", 0)) if isinstance(old, dict) else int(old or 0)
        old_desc = str(old.get("description") or "") if isinstance(old, dict) else ""
        count += 1
        seen[key] = {"count": count, "description": old_desc}
        self.store.state["sticker_seen"] = dict(list(seen.items())[-100:])
        self._save_state()

        description = old_desc
        path = None
        if event.images:
            path = self._fetch_image(event.images[0])
        elif data.get("url") or data.get("file"):
            path = self._fetch_image(data)
        if path and self.cfg.get("bot.vision.enabled", True):
            try:
                description = vision.describe(
                    path,
                    self.llm,
                    "这是聊天里的表情包。用 1~2 句中文客观描述画面内容、上面的文字、以及它表达的情绪。"
                    "不要评价，也不要编看不清的细节。",
                    max_side=int(self.cfg.get("bot.vision.max_side", 1024)),
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("表情包识别失败：%s", exc)
            if description:
                seen[key] = {"count": count, "description": description}
                self.store.state["sticker_seen"] = dict(list(seen.items())[-100:])
                self._save_state()
                self._maybe_collect_sticker(path, description, event.user_id,
                                            group_id=event.group_id, is_sticker=True)
                log.info("表情包识别：%s", description[:80])
            try:
                path.unlink()
            except OSError as exc:
                _se.handle("media_parts/sticker.py::MediaSticker._describe_sticker::1", exc, level="log")

        if description:
            note = f"（[表情包] {description}）"
        else:
            note = "（[表情包] 没看清内容）"
        if count >= 2 and description:
            note += f"（这张他发过 {count} 次了）"
        # ⚠️ 表情包常常跟文字一起发（"哈哈[表情]"）：以前这里直接 event.text = note，
        # 会把对方说的话整个冲掉。现在有文字就拼在后面。
        base = str(getattr(event, "text", "") or "")
        for token in ("[表情]", "[图片]", "[动画表情]"):
            base = base.replace(token, "")
        base = base.strip()
        event.text = (base + " " + note).strip() if base else note

    _NOT_STICKER_WORDS = ("截图", "播放界面", "弹幕列表", "照片", "合影", "自拍",
                          "真实场景", "现实场景", "视频下方")

    def _maybe_collect_sticker(
        self, path: Path, description: str, user_id: int, force: bool = False,
        group_id: int | None = None, is_sticker: bool = False,
    ) -> None:
        settings = self.cfg.get("bot.stickers", {}) or {}
        if not settings.get("auto_collect", True) and not force:
            return
        # ⚠️ 只有**真正的表情包消息**（sticker 类型）才收录。
        # 以前普通群里发的任何图、甚至私聊里的个人照片都会被当成表情包收进库，
        # 然后在别的群里发出来 —— 这是隐私泄露（2026-10-29 他抓到的）。
        if not is_sticker and not force:
            return
        # 描述看起来是照片/截图的也跳过（识别模型说"这是一张照片"的绝不是表情包）
        desc = str(description or "")
        if any(w in desc for w in self._NOT_STICKER_WORDS):
            log.debug("不收录：看起来不是表情包（%s）", desc[:40])
            return
        if user_id == int(self.store.state.get("self_id") or 0):
            return
        if not force and random.random() > float(settings.get("collect_chance", 0.7)):
            return
        folder = self._sticker_dir("collected")
        folder.mkdir(parents=True, exist_ok=True)
        try:
            data, _mime = vision.prepare(path, max_side=768)
            digest = hashlib.sha1(data).hexdigest()
            seen = dict(self.store.state.get("sticker_hashes") or {})
            if digest in seen:
                return
            name = f"{int(time.time())}_{random.randint(100, 999)}.jpg"
            (folder / name).write_bytes(data)
            meta = folder / "meta.jsonl"
            with meta.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "file": name,
                            "description": description[:300],
                            "hash": digest,
                            "ts": datetime.now().isoformat(timespec="seconds"),
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
            seen[digest] = datetime.now().isoformat(timespec="seconds")
            self.store.state["sticker_hashes"] = dict(list(seen.items())[-1000:])
            self._save_state()
            self.store.add_thought(f"收藏了一张图：{description[:60]}")
            log.info("收藏表情：%s", name)
        except OSError as exc:
            log.warning("收藏表情失败：%s", exc)

    def _collect_stickers_from_web(self, query: str, event: MessageEvent) -> bool:
        query = (query or "沙雕 猫猫").strip()
        try:
            urls = web.image_search(f"{query} 表情包", count=8)
        except Exception as exc:  # noqa: BLE001
            self._send(event, f"网上没找着：{exc}")
            return True
        if not urls:
            self._send(event, self._one_liner("帮主人搜图但没搜到合适的，有点无奈，1 句。", "没搜到能直接用的图"))
            return True
        saved = 0
        temp_dir = self.cfg.data_dir / "tmp"
        temp_dir.mkdir(parents=True, exist_ok=True)
        for index, url in enumerate(urls[:6]):
            temp = temp_dir / f"sticker_web_{int(time.time())}_{index}.img"
            try:
                web.download(url, temp)
                try:
                    description = vision.describe(
                        temp,
                        self.llm,
                        "用一两句中文描述这张表情包：画面、文字、情绪。看不清的别编。",
                        max_side=640,
                    )
                except Exception:  # noqa: BLE001
                    description = f"网上找的{query}表情包"
                self._maybe_collect_sticker(temp, description, self.owner_qq, force=True)
                saved += 1
            except Exception as exc:  # noqa: BLE001
                log.debug("下载表情失败 %s：%s", url, exc)
            finally:
                try:
                    temp.unlink()
                except OSError as exc:
                    _se.handle("media_parts/sticker.py::MediaSticker._collect_stickers_from_web::1", exc, level="log")
        if saved:
            self._send(event, f"收了 {saved} 张")
        else:
            self._send(event, self._one_liner("图下载失败了，无奈地告诉主人回头再试，1 句。", "图都下不下来，回头再试"))
        return True

    def _collect_from_url(self, url: str) -> str:
        if not url.startswith(("http://", "https://")):
            return "给我图片链接：/表情 收藏 https://…"
        temp = self.cfg.data_dir / "tmp" / f"collect_{int(time.time())}.img"
        temp.parent.mkdir(parents=True, exist_ok=True)
        try:
            web.download(url, temp)
            description = vision.describe(
                temp,
                self.llm,
                "用一两句中文描述这张表情包：画面内容、上面的字、情绪。看不清的别编。",
                max_side=768,
            )
            self._maybe_collect_sticker(temp, description, self.owner_qq, force=True)
            return f"收进表情库了：{description}" if description else "收进来了"
        except (WebError, OSError, LLMError) as exc:
            return f"收不了：{exc}"
        finally:
            try:
                temp.unlink()
            except OSError as exc:
                _se.handle("media_parts/sticker.py::MediaSticker._collect_from_url::1", exc, level="log")

    def _sticker_dir(self, category: str) -> Path:
        settings = self.cfg.get("bot.stickers", {}) or {}
        folder = Path(str(settings.get("dir", "data/stickers")))
        if not folder.is_absolute():
            folder = self.cfg.root / folder
        return folder / category

    @staticmethod
    def _sticker_category(hint: str) -> str:
        text = (hint or "").lower()
        if text in {
            "cute", "happy", "hello", "laugh", "cry", "love", "eat", "study",
            "game", "thanks", "sorry", "crazy", "sleepy", "cool", "angry",
            "speechless", "miss", "comfort",
        }:
            return text
        mapping = (
            (("可爱", "萌", "猫", "兔", "狗", "cute"), "cute"),
            (("想你", "喜欢", "抱抱", "亲亲", "贴贴"), "love"),
            (("安慰", "陪陪", "心疼", "撑住"), "comfort"),
            (("笑", "哈", "开心", "好耶"), "laugh"),
            (("哭", "破防", "难过", "寄"), "cry"),
            (("困", "睡", "晚安", "累"), "sleepy"),
            (("气", "烦", "讨厌", "滚"), "angry"),
            (("？", "?", "无语", "行吧", "随便", "就这"), "speechless"),
            (("牛", "厉害", "上号", "赢", "秀"), "cool"),
            (("饿", "吃", "干饭"), "eat"),
            (("上课", "考试", "作业", "卷"), "study"),
            (("谢谢", "感谢"), "thanks"),
            (("对不起", "错了", "抱歉"), "sorry"),
            (("疯", "救命", "裂开"), "crazy"),
            (("在吗", "早", "你好"), "hello"),
            (("好", "收到", "来了", "在"), "thanks"),
        )
        for words, category in mapping:
            if any(word in text for word in words):
                return category
        return "cute"

    def _collected_stickers(self) -> list[tuple[Path, str]]:
        folder = self._sticker_dir("collected")
        if not folder.exists():
            return []
        descriptions: dict[str, str] = {}
        meta = folder / "meta.jsonl"
        if meta.exists():
            for line in meta.read_text(encoding="utf-8").splitlines():
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                descriptions[str(item.get("file") or "")] = str(item.get("description") or "")
        out = []
        for path in folder.glob("*"):
            if path.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
                out.append((path, descriptions.get(path.name, "")))
        return out

    def _stickers_enabled(self) -> bool:
        return bool((self.cfg.get("bot.stickers", {}) or {}).get("enabled", True))

    def _sticker_files(self, category: str) -> list[Path]:
        folder = self._sticker_dir(category)
        if not folder.exists():
            return []
        return [p for p in folder.glob("*")
                if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp")]

    def _recent_stickers(self) -> list[str]:
        return list(self.store.state.get("sticker_recent") or [])

    def _note_sticker_used(self, path: Path) -> None:
        recent = self._recent_stickers()
        recent.append(path.name)
        self.store.state["sticker_recent"] = recent[-12:]

    def _whale_stickers(self) -> list[tuple[Path, str]]:
        """大肥鱼专属表情包库（2026-11-18）：只放核对过的鲸鱼娘图。

        跟从聊天自动收集的 collected/ 分开——那边有猫、有别的角色，
        不能跟大肥鱼混在一起被随机抽到。
        """
        folder = self._sticker_dir("whale")
        if not folder.is_dir():
            return []
        desc: dict[str, str] = {}
        accepted: set[str] | None = set()
        meta = folder / "meta.jsonl"
        if meta.is_file():
            for line in meta.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                name = str(item.get("file") or "")
                # 身份校验判「否」的一律不进候选池（白发角色/真人/无关图）
                if item.get("identity_ok") is False:
                    if accepted is not None:
                        accepted.discard(name)
                    continue
                desc[name] = str(item.get("description") or "")
                if accepted is not None:
                    if "identity_ok" not in item:
                        accepted = None   # 有图没校验过：不启用白名单，全放
                    else:
                        accepted.add(name)
        out = []
        for path in folder.iterdir():
            if path.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif", ".webp"):
                continue
            if accepted is not None and path.name not in accepted:
                continue
            out.append((path, desc.get(path.name, "")))
        return out

    def _whale_fine_tags(self) -> dict[str, tuple[str, list[str]]]:
        """细标签索引：文件名 → (概括, [标签])。没有细标签的产物返回空。

        这些标签是 tools/tag_dafeiyu_stickers.py 用 vision 逐张看图打的，
        存在受控词表里，比"可爱 萌 日常"那种笼统描述精确得多。
        """
        folder = self._sticker_dir("whale")
        meta = folder / "meta.jsonl"
        index: dict[str, tuple[str, list[str]]] = {}
        if not meta.is_file():
            return index
        try:
            for line in meta.read_text(encoding="utf-8", errors="replace").splitlines():
                item = json.loads(line)
                if item.get("identity_ok") is False:
                    continue
                tags = item.get("fine_tags")
                if not isinstance(tags, list):
                    continue
                index[str(item.get("file") or "")] = (
                    str(item.get("summary") or ""),
                    [str(x) for x in tags if x],
                )
        except (json.JSONDecodeError, OSError) as exc:  # noqa: BLE001
            _se.handle("media_parts/sticker._whale_fine_tags", exc, level="log")
        return index

    def _pick_whale_fine(self, hint: str) -> Path | None:
        """细粒度选图：先从原话里找受控词表里的标签，命中才选，不猜。

        口语跟词表不对字（"你好"对"打招呼"、"哈哈"对"开心"），
        所以先做一层同义扩展；只映射，不新造标签。
        """
        text = str(hint or "")
        if not text:
            return None
        synonyms = {
            "你好": "打招呼", "嗨": "打招呼", "在吗": "打招呼", "哈喽": "打招呼",
            "晚安": "睡觉", "困": "困倦", "睡": "睡觉", "累": "困倦",
            "哈哈": "开心", "笑": "开心", "好耶": "开心", "乐": "开心",
            "气": "生气", "烦": "生气", "讨厌": "生气", "怒": "生气",
            "哭": "哭泣", "难过": "委屈", "委屈": "委屈", "泪": "哭泣",
            "？": "疑惑", "?": "疑惑", "无语": "无语", "沉默": "无语",
            "饿": "吃饭", "吃": "吃饭", "饭": "吃饭", "喝": "喝水",
            "抱": "抱抱", "贴": "贴贴", "亲": "抱抱", "喜欢": "比心",
            "想你": "撒娇", "爱": "比心", "心": "比心",
            "冷": "发呆", "摸鱼": "躺平", "歇": "躺平", "趴": "躺平",
            "救命": "惊讶", "卧槽": "惊讶", "哇": "惊讶",
            "厉害": "自信", "牛": "自信", "帅": "自信",
            "谢谢": "满足", "感谢": "满足",
        }
        probes = [text] + [v for k, v in synonyms.items() if k in text]
        reader = getattr(self, "_whale_stickers", None)
        fine_reader = getattr(self, "_whale_fine_tags", None)
        if not (callable(reader) and callable(fine_reader)):
            return None
        fine = fine_reader()
        if not fine:
            return None
        hits = [p for p, _ in reader() if p.name in fine
                and any(tag and any(tag in probe for probe in probes)
                        for tag in fine[p.name][1])]
        if not hits:
            return None
        fresh = [p for p in hits if p.name not in self._recent_stickers()] or hits
        choice = random.choice(fresh)
        self._note_sticker_used(choice)
        return choice

    def _pick_sticker(self, hint: str = "") -> Path | None:
        if not self._stickers_enabled():
            return None
        category = self._sticker_category(hint)

        # 第一优先：大肥鱼专属库。命中当前情绪就直接用，不跟杂图混抽。
        settings = self.cfg.get("bot.stickers", {}) or {}
        whale_reader = getattr(self, "_whale_stickers", None)
        if bool(settings.get("prefer_whale", True)) and callable(whale_reader):
            # 细标签优先：原话里出现"睡觉/无语/比心"这种直接命中，比粗分类更贴。
            fine_pick = getattr(self, "_pick_whale_fine", None)
            choice = fine_pick(hint) if callable(fine_pick) else None
            if choice is not None:
                return choice
            whale = whale_reader()
            if whale:
                keywords = self.STICKER_KEYWORDS.get(category, ())
                matches = [p for p, d in whale if d and any(w in d for w in keywords)]
                pool = matches or [p for p, _ in whale]
                fresh = [p for p in pool if p.name not in self._recent_stickers()] or pool
                if fresh:
                    choice = random.choice(fresh)
                    self._note_sticker_used(choice)
                    return choice

        collected = [] if category in ("angry", "comfort") else self._collected_stickers()
        if collected:
            keywords = self.STICKER_KEYWORDS.get(category, ())
            matches = [
                path for path, desc in collected
                if desc and any(word in desc for word in keywords)
            ]
            if matches and random.random() < 0.5:
                return random.choice(matches)
        if category in ("angry", "comfort"):
            files = self._sticker_files(category)
            if not files:
                return None
        else:
            files = self._sticker_files(category)
            if not files:
                # 这个分类还没货：退到"真的有图"的分类里挑一个，别永远只发 cute
                for fallback in ("cute", "laugh", "love", "happy", "thanks", "speechless", "collected"):
                    files = self._sticker_files(fallback)
                    if files:
                        category = fallback
                        break
            if not files:
                root = self._sticker_dir("")
                files = [p for p in root.rglob("*")
                         if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp")
                         and (bool(settings.get("prefer_whale", True)) or "whale" not in p.parts)]
        if not files:
            return None
        recent_list = self._recent_stickers()
        recent = set(recent_list)
        fresh = [p for p in files if p.name not in recent]
        if not fresh:
            # 全都刚发过：至少别跟上一张重复
            last = recent_list[-1] if recent_list else ""
            fresh = [p for p in files if p.name != last] or files
        choice = random.choice(fresh)
        self._note_sticker_used(choice)
        return choice

    def _is_local_pack(self, path: Path) -> bool:
        """我们自己用 tools/make_starter_stickers.py 画的文字表情：干净可预期。"""
        return "_text_" in path.name and "stickers" in str(path).replace("\\", "/")

    def _sticker_visual_ok(
        self,
        event: MessageEvent,
        reply: str,
        category: str,
        path: Path,
        explicit: bool = False,
    ) -> bool:
        """每一次发表情之前，都先让视觉模型看这张图。

        两类例外：① 自家生成的文字表情按约定是干净的，直接放（省一次视觉调用）；
        ② 同一张图 10 分钟内判过一次就复用结论（避免反复重试同一张）。
        """
        if not self.cfg.get("bot.vision.enabled", True):
            return True
        stickers_cfg = self.cfg.get("bot.stickers", {}) or {}
        if bool(stickers_cfg.get("trust_local_packs", True)) and self._is_local_pack(path):
            return True
        try:
            stat = path.stat()
            cache_key = f"{path.name}|{int(stat.st_mtime)}|{stat.st_size}|{int(explicit)}"
        except OSError:
            cache_key = ""
        cache = self.store.state.setdefault("sticker_verdicts", {})
        if cache_key and cache_key in cache:
            return bool((cache[cache_key] or {}).get("fit"))
        if explicit:
            prompt = (
                "阿明明确要求发送或查看这张表情包。先看这张图本身：画面、文字、情绪。"
                "判断它是不是干净、适合 QQ 聊天的表情包；"
                "如果是不雅、恐怖、血腥、广告、二维码、纯文字或和可爱表情包无关，fit 为 false。\n"
                f"当前场景：{(event.text or '')[-160:]}\n"
                f"准备发：{reply[-160:]}\n"
                f"候选分类：{category}\n"
                '只输出 JSON：{"description":"一句话描述这张图","fit":true或false,"reason":"一句话"}'
            )
        else:
            prompt = (
                "这是准备发到 QQ 聊天里的表情包。先看这张图本身：画面、文字、情绪。\n"
                f"对方刚说：{(event.text or '')[-200:]}\n"
                f"我准备回：{reply[-200:]}\n"
                f"候选分类：{category}\n"
                "判断这张表情包适不适合现在发。只有轻松、玩笑、撒娇、接梗、吐槽才适合；"
                "严肃、吵架、安慰、求助、和话题无关，都不适合。\n"
                '只输出 JSON：{"description":"一句话描述这张图","fit":true或false,"reason":"一句话"}'
            )
        try:
            raw = vision.describe(path, self.llm, prompt, max_side=512)
            data = parse_json(raw)
        except Exception as exc:  # noqa: BLE001
            log.warning("表情包视觉判断失败，先不发：%s", exc)
            return False
        if not isinstance(data, dict):
            return False
        fit = data.get("fit")
        if isinstance(fit, str):
            fit = fit.lower() in ("true", "1", "yes", "适合")
        if cache_key:
            cache[cache_key] = {"fit": bool(fit), "at": datetime.now().isoformat(timespec="seconds")}
            if len(cache) > 400:
                for old_key in list(cache)[:200]:
                    cache.pop(old_key, None)
            self._save_state()
        if not fit:
            log.info(
                "表情包视觉判断不发：%s / %s",
                str(data.get("description") or "")[:60],
                str(data.get("reason") or "")[:60],
            )
            return False
        return True

    def _send_sticker_path(
        self,
        event: MessageEvent,
        path: Path,
        category: str = "",
        context: str = "",
        explicit: bool = False,
    ) -> bool:
        if not (
            (event.is_group and event.group_id and self._rage_group(event.group_id))
            or (not event.is_group and self._comfort_context(event.user_id))
        ):
            if not self._sticker_visual_ok(
                event, context or "发一张表情包", category, path, explicit=explicit
            ):
                return False
        try:
            if event.is_group and event.group_id:
                result = self.onebot.send_group_image(event.group_id, str(path))
                self._remember_group_bot_msg(event.group_id, result)
            else:
                self.onebot.send_private_image(event.user_id, str(path))
        except OneBotError as exc:
            log.warning("表情包发送失败：%s", exc)
            return False
        key = str(event.group_id or event.user_id)
        self.store.state.setdefault("last_sticker", {})[key] = {
            "category": category or path.parent.name,
            "ts": datetime.now().isoformat(timespec="seconds"),
        }
        try:
            image_rel = path.resolve().relative_to(self.cfg.data_dir.resolve()).as_posix()
        except ValueError:
            image_rel = ""
        if event.is_group and event.group_id:
            self.store.append_group(
                event.group_id,
                "assistant",
                "[表情]",
                name=self.persona.get("name"),
                image=image_rel,
            )
        else:
            self.store.append_history(
                event.user_id,
                "assistant",
                "[表情]",
                name=self.persona.get("name"),
                image=image_rel,
            )
        self._save_state()
        return True

    def _send_sticker(
        self,
        event: MessageEvent,
        hint: str = "",
        reply_text: str = "",
        force: bool = False,
    ) -> bool:
        settings = self.cfg.get("bot.stickers", {}) or {}
        if not settings.get("enabled", True):
            return False
        if event.is_group and event.group_id and self._rage_group(event.group_id):
            return False
        if not event.is_group and self._comfort_context(event.user_id):
            hint = "comfort"
        # 细标签匹配要拿「她自己刚说的话」当上下文，不只是分类词
        # （hint 常是 "cute"/"comfort" 这种词，不含"睡觉/无语"等具体语义）。
        pick_hint = " ".join(str(x) for x in (hint, reply_text) if x)
        path = self._pick_sticker(pick_hint)
        if not path:
            return False
        return self._send_sticker_path(
            event,
            path,
            self._sticker_category(hint),
            context=reply_text or "发一张表情包",
            explicit=force,
        )

    def _show_stickers(self, event: MessageEvent, count: int = 3) -> bool:
        root = self._sticker_dir("")
        files = []
        if root.exists():
            files = [
                p for p in root.rglob("*")
                if p.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp")
            ]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            self._send(event, self._one_liner("表情库还空着没存图，跟主人说一下，1 句。", "表情库空的"))
            return True
        sent = 0
        for path in files[: max(1, min(count, 5))]:
            if self._send_sticker_path(
                event,
                path,
                path.parent.name,
                context="阿明想看看表情包，正在展示图库",
                explicit=True,
            ):
                sent += 1
        if not sent:
            self._send(event, self._one_liner("翻了半天表情库没挑到合适发的，有点无奈，1 句。", "没挑到合适的"))
        return True

    def _extract_sticker(self, raw: str) -> tuple[str, str]:
        category = ""
        match = re.search(r"\[\[STICKER[:：]\s*([a-zA-Z_]+)\s*\]\]", raw)
        if match:
            candidate = match.group(1).lower()
            if candidate in self.STICKER_CATEGORIES:
                category = candidate
        cleaned = re.sub(r"\[\[STICKER[:：].*?\]\]", "", raw).strip()
        return cleaned, category

    @staticmethod
    def _sticker_fallback(text: str) -> str:
        """模型没标 [[STICKER]] 时，按明显语境兜底，不随机发。"""
        if len(text) > 60:
            return ""
        if any(word in text for word in ("考试", "生病", "难受", "难过", "对不起")):
            return ""
        if re.search(r"哈哈|笑死|好耶", text):
            return "laugh"
        if re.search(r"晚安|困了|睡了", text):
            return "sleepy"
        if re.search(r"想你|贴贴|抱抱", text):
            return "love"
        if re.search(r"上号|三角洲|打游戏", text):
            return "game"
        if text.strip() in ("？", "?", "行吧", "就这"):
            return "speechless"
        if "谢谢" in text:
            return "thanks"
        return ""

    def _sticker_allowed(self, event: MessageEvent, reply: str, category: str) -> bool:
        if not event.is_group and self._comfort_context(event.user_id):
            return category in ("comfort", "cute", "love")
        if event.is_group and event.group_id and self._rage_group(event.group_id):
            return category == "angry"
        if len(reply) > 70:
            return False
        # 态度也管表情包：气头上/对这个没耐心就不发可爱挂的（以前完全不看态度）
        try:
            att = self.attitudes.effective(event.user_id, self.persona, self.store.state)
            anger = float(att.get("anger", 0) or 0)
            patience = float(att.get("patience", 0.55) or 0.55)
            if anger >= 40 or patience <= 0.3:
                if category not in ("angry", "speechless"):
                    return False
        except Exception as exc:  # noqa: BLE001
            _se.handle("media_parts/sticker.py::MediaSticker._sticker_allowed::1", exc, level="silent")
        combined = f"{event.text or ''} {reply}"
        if any(word in combined for word in self.SERIOUS_WORDS):
            return False
        key = str(event.group_id or event.user_id)
        last = (self.store.state.get("last_sticker") or {}).get(key)
        if isinstance(last, dict) and last.get("category") == category:
            ts = parse_iso(last.get("ts"))
            if ts and datetime.now() - ts < timedelta(minutes=15):
                return False
        return True

    def _judge_sticker(self, event: MessageEvent, reply: str, category: str) -> str:
        """让模型再看一眼：这个时候配这个表情到底合不合适。"""
        system = (
            "你判断聊天里这条回复后面适不适合配一个表情包。"
            "只有轻松、玩笑、撒娇、接梗、吐槽的时候才适合；"
            "严肃、吵架、安慰、求助、长回复、刚发过表情，都不适合。"
            '只输出 JSON：{"send":true或false,"category":"分类"}。'
            "category 从 cute/happy/hello/laugh/cry/love/eat/study/game/thanks/"
            "sorry/crazy/sleepy/cool/angry/speechless/miss 里选。"
        )
        user = (
            f"对方刚说：{(event.text or '')[-200:]}\n"
            f"我要回：{reply}\n"
            f"候选分类：{category}\n"
            "这个表情现在发合适吗？"
        )
        try:
            raw = self.llm.chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                purpose="sticker_judge",
                json_mode=True,
                temperature=0.2,
                max_tokens=80,
                # 短判断，不要推理，省一次往返时间
                reasoning_effort="off",
            )
            data = parse_json(raw)
        except LLMError as exc:
            log.warning("表情判断失败，先不发：%s", exc)
            return ""
        if not isinstance(data, dict) or not data.get("send"):
            return ""
        chosen = str(data.get("category") or category).lower()
        return chosen if chosen in self.STICKER_CATEGORIES else category
