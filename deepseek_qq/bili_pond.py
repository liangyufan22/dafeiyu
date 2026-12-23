# -*- coding: utf-8 -*-
"""把 DSH 的「B站鱼塘」(dsh-bili-pond) 和她接成一套记忆、一套人格。

鱼塘是独立进程/插件，数据都在 `~/.dsh/bili-duty/`：
- `memory.jsonl`  它觉得值得记的（一条 = 一个视频 + 为什么值得）→ 进她的知识/经历
- `diary/日期.md`  它用第一人称写的日记 → 进她的 journal
- `out/日期.md`    每天的日报 → 她随时能读
- `say.txt`        当天最想说的那一句 → 说说素材
- `seen.md`/`likes.jsonl` 判重与点赞记账（它自己管，这里不碰）

反方向：把她的人格与核心记忆导出成 `persona_share.md` 放进鱼塘目录，
并在它的 `duty.md` 里挂一段带标记的引用（幂等，可重复执行），
这样鱼塘跑一轮时读到的是**她**的人格，而不是一份通用设定。
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

BLOCK_BEGIN = "<!-- dafeiyu-persona-begin（自动生成，勿手改） -->"
BLOCK_END = "<!-- dafeiyu-persona-end -->"


def _friendly(value: Any, depth: int = 0) -> str:
    """把人设里的字典压成一句人话（{'city': '示例城市'} → '示例城市'），别把 raw dict 塞给模型。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        if depth >= 2:
            return "、".join(str(v) for v in value.values() if isinstance(v, str))[:200]
        parts = []
        for key in ("city", "province", "district", "primary", "middle", "high", "university",
                    "college", "style", "school", "name", "text"):
            item = value.get(key)
            if isinstance(item, str) and item.strip():
                parts.append(item.strip())
        if not parts:
            parts = [str(v).strip() for v in value.values() if isinstance(v, (str, int, float))]
        return "、".join(p for p in parts if p)[:300]
    if isinstance(value, (list, tuple)):
        return "、".join(_friendly(v, depth) for v in value[:12])[:300]
    return str(value).strip()


def _read_text(path: Path, limit: int = 4000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit]
    except OSError:
        return ""


class BiliPond:
    """鱼塘数据的读写门面。任何一步失败都只返回空，不抛。"""

    def __init__(self, root: Path, sync_path: Path | None = None):
        self.root = Path(root).expanduser()
        self.sync_path = Path(sync_path) if sync_path else self.root / "dafeiyu_sync.json"

    # ------------------------------------------------------------------ 基本
    def available(self) -> bool:
        return self.root.is_dir()

    def _date_files(self, sub: str) -> list[Path]:
        folder = self.root / sub
        if not folder.is_dir():
            return []
        return sorted(
            (p for p in folder.glob("*.md") if p.is_file()),
            key=lambda p: p.stem,
        )

    def latest(self, sub: str, limit: int = 3000) -> tuple[str, str]:
        files = self._date_files(sub)
        if not files:
            return "", ""
        newest = files[-1]
        return newest.stem, _read_text(newest, limit)

    def status(self) -> dict[str, Any]:
        if not self.available():
            return {"ok": False, "error": "没找到鱼塘数据目录", "root": str(self.root)}
        memory = self.memory_items()
        diaries = [p.stem for p in self._date_files("diary")]
        reports = [p.stem for p in self._date_files("out")]
        state = {}
        try:
            from . import state_store

            state = state_store.load(self.root / "state.json")  # 双读：顶层与 _ns 都认
        except Exception as exc:  # noqa: BLE001
            _se.handle("bili_pond.py::status::1", exc, level="log")
            state = {}
        return {
            "ok": True,
            "root": str(self.root),
            "memory": len(memory),
            "diary_days": diaries[-5:],
            "report_days": reports[-5:],
            "say": self.say()[:120],
            "likes": len(_read_text(self.root / "likes.jsonl", 200_000).splitlines()),
            "seen": len(_read_text(self.root / "seen.md", 200_000).splitlines()),
            "last_round": str(state.get("lastRun") or state.get("updatedAt") or ""),
            "logged_in": (self.root / "bili_credential.json").exists(),
        }

    def say(self) -> str:
        return _read_text(self.root / "say.txt", 400).strip()

    def latest_report(self, limit: int = 2500) -> str:
        return self.latest("out", limit)[1]

    def latest_diary(self, limit: int = 1500) -> str:
        return self.latest("diary", limit)[1]

    def memory_items(self) -> list[dict[str, Any]]:
        raw = _read_text(self.root / "memory.jsonl", 2_000_000)
        items = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict) and (row.get("t") or row.get("text")):
                items.append(row)
        return items

    # ------------------------------------------------------------------ 让鱼塘立刻跑一轮
    def _dsh_cache(self) -> Path:
        return self.sync_path.parent / "bili_pond_dsh.json"

    def _probe(self, base: str, timeout: float = 1.2) -> bool:
        """光看 HTTP 200 不够：别的本地服务对任何路径都回 200。
        只有真的返回鱼塘状态（带 home/config 字段）才算找对了。"""
        try:
            with urllib.request.urlopen(f"{base}/api/bili-pond/status", timeout=timeout) as resp:
                if resp.status != 200:
                    return False
                data = json.loads(resp.read().decode("utf-8", "replace"))
            return isinstance(data, dict) and "home" in data and "config" in data
        except Exception:  # noqa: BLE001
            return False

    def dsh_base(self, remember: bool = True) -> str:
        """找出 DSH 宿主的地址（端口每次重启会变，所以先试缓存再扫监听端口）。"""
        cached = ""
        try:
            data = json.loads(self._dsh_cache().read_text(encoding="utf-8"))
            cached = str(data.get("base") or "")
        except (OSError, json.JSONDecodeError):
            cached = ""
        if cached and self._probe(cached, 0.8):
            return cached
        ports: list[int] = []
        try:
            out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, timeout=20,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            for line in out.splitlines():
                if "LISTENING" not in line or "127.0.0.1:" not in line:
                    continue
                try:
                    port = int(line.split("127.0.0.1:")[1].split()[0])
                except (IndexError, ValueError):
                    continue
                if 1024 < port < 65536 and port not in ports:
                    ports.append(port)
        except Exception:  # noqa: BLE001
            return ""
        for port in ports[:80]:
            base = f"http://127.0.0.1:{port}"
            if self._probe(base, 0.35):
                if remember:
                    try:
                        self._dsh_cache().write_text(
                            json.dumps({"base": base, "at": datetime.now().isoformat(timespec="seconds")}),
                            encoding="utf-8")
                    except OSError as exc:
                        _se.handle("bili_pond.py::BiliPond.dsh_base::1", exc, level="log")
                return base
        return ""

    def run_progress(self) -> dict[str, Any]:
        base = self.dsh_base()
        if not base:
            return {"ok": False, "error": "找不到 DSH 宿主（鱼塘跑不起来）"}
        try:
            with urllib.request.urlopen(f"{base}/api/bili-pond/runlog?n=6", timeout=5) as resp:
                return {"ok": True, **json.loads(resp.read().decode("utf-8", "replace"))}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}

    def run_round(self, reason: str = "", timeout: float = 900.0) -> dict[str, Any]:
        """按一下「立刻跑一轮」。返回这一轮的结果（含日报尾巴和服务端给的说法）。"""
        base = self.dsh_base()
        if not base:
            return {"ok": False, "error": "找不到 DSH 宿主，鱼塘跑不起来（DSH 是不是没开？）"}
        try:
            req = urllib.request.Request(f"{base}/api/bili-pond/run", data=b"{}", method="POST")
            req.add_header("Content-Type", "application/json")
            with urllib.request.urlopen(req, timeout=30) as resp:
                start = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": f"触发失败：{exc}"}
        if not start.get("ok", True):
            return {"ok": False, "error": str(start.get("error") or start)}

        started = time.time()
        last_stage = ""
        while time.time() - started < float(timeout):
            time.sleep(8.0)
            prog = self.run_progress()
            if not prog.get("ok"):
                break
            last_stage = str(prog.get("stage") or last_stage)
            if not prog.get("running") and not prog.get("finalizing"):
                break
        elapsed = int(time.time() - started)
        report = self.latest_report(1500)
        return {
            "ok": True,
            "base": base,
            "elapsed": elapsed,
            "stage": last_stage,
            "why": start.get("why"),
            "report_tail": report[-800:] if report else "",
        }

    # ------------------------------------------------------------------ 同步进她的记忆
    def _sync_state(self) -> dict[str, Any]:
        try:
            data = json.loads(self.sync_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, json.JSONDecodeError) as exc:
            _se.handle("bili_pond.py::BiliPond._sync_state::1", exc, level="log")
        return {"done_bv": [], "done_diary": [], "at": ""}

    def _save_sync_state(self, state: dict[str, Any]) -> None:
        state["at"] = datetime.now().isoformat(timespec="seconds")
        state["done_bv"] = list(state.get("done_bv") or [])[-800:]
        state["done_diary"] = list(state.get("done_diary") or [])[-200:]
        try:
            self.sync_path.parent.mkdir(parents=True, exist_ok=True)
            self.sync_path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError as exc:
            _se.handle("bili_pond.py::BiliPond._save_sync_state::1", exc, level="log")

    def sync_into_memory(self, bank: Any) -> dict[str, Any]:
        """把鱼塘的新记忆/新日记灌进她的 MemoryBank（按 BV 和日期判重）。"""
        result = {"ok": True, "knowledge": 0, "journal": 0, "skipped": 0}
        if bank is None or not self.available():
            result["ok"] = False
            return result
        state = self._sync_state()
        done_bv = set(state.get("done_bv") or [])

        for item in self.memory_items():
            bv = str(item.get("bv") or "").strip()
            text = str(item.get("t") or item.get("text") or "").strip()
            if not text:
                continue
            key = bv or text[:40]
            if key in done_bv:
                result["skipped"] += 1
                continue
            topic = str(item.get("topic") or text.split("：")[0])[:40]
            why = str(item.get("why") or "").strip()
            summary = text if not why else f"{text}（值得记：{why}）"
            ok = False
            try:
                ok = bool(bank.add_knowledge(topic=topic, summary=summary,
                                             source="b站鱼塘", importance=0.55))
            except TypeError:
                try:
                    ok = bool(bank.add_knowledge(topic, summary, "b站鱼塘", 0.55))
                except Exception:  # noqa: BLE001
                    ok = False
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                done_bv.add(key)
                result["knowledge"] += 1
            else:
                result["skipped"] += 1

        done_diary = set(state.get("done_diary") or [])
        for path in self._date_files("diary"):
            if path.stem in done_diary:
                continue
            text = _read_text(path, 4000).strip()
            if not text:
                continue
            ok = False
            try:
                ok = bool(bank.add_journal(text, date=path.stem))
            except TypeError:
                try:
                    ok = bool(bank.add_journal(text))
                except Exception:  # noqa: BLE001
                    ok = False
            except Exception:  # noqa: BLE001
                ok = False
            if ok:
                done_diary.add(path.stem)
                result["journal"] += 1

        self._save_sync_state({"done_bv": sorted(done_bv), "done_diary": sorted(done_diary)})
        return result

    # ------------------------------------------------------------------ 把人格导给鱼塘
    def export_persona(self, persona: dict[str, Any], bank: Any = None,
                       self_model: Any = None, store: Any = None) -> dict[str, Any]:
        """生成 persona_share.md，并在 duty.md 里挂一段幂等引用。"""
        if not self.available():
            return {"ok": False, "error": "没找到鱼塘数据目录"}

        name = str((persona or {}).get("name") or "大肥鱼")
        lines = [f"# {name} 的人格与近期记忆（由大肥鱼本体自动导出，勿手改）", ""]
        for key, label in (
            ("identity", "我是谁"),
            ("name", "对外名字"),
            ("age", "年龄"),
            ("location", "所在地"),
            ("school", "学校"),
            ("speech", "说话方式"),
            ("value_note", "在意的"),
            ("love_anchor", "底线"),
        ):
            value = _friendly((persona or {}).get(key))
            if value:
                lines.append(f"- **{label}**：{value[:400]}")
        traits = (persona or {}).get("traits") or {}
        if isinstance(traits, dict) and traits:
            top = sorted(traits.items(), key=lambda kv: -float(kv[1] or 0))[:8]
            lines.append("- **性格**：" + "、".join(f"{k}{float(v):.1f}" for k, v in top))
        interests = (persona or {}).get("interests") or []
        if interests:
            lines.append("- **兴趣**：" + "、".join(str(x) for x in list(interests)[:14]))

        core = []
        # MemoryBank 的方法叫 core_items()（不是 core()），老代码取不到就退化成空，这里兼容两种
        for getter in ("core_items", "core"):
            fn = getattr(bank, getter, None)
            if fn is None:
                continue
            try:
                core = list(fn(limit=12) or [])
            except TypeError:
                try:
                    core = list(fn() or [])
                except Exception:  # noqa: BLE001
                    core = []
            except Exception:  # noqa: BLE001
                core = []
            if core:
                break
        texts = []
        for item in core:
            if isinstance(item, dict):
                texts.append(str(item.get("text") or item.get("reason") or "").strip())
            else:
                texts.append(str(item).strip())
        texts = [t for t in texts if t]
        if texts:
            lines += ["", "## 我会记住的事", ""] + [f"- {t[:200]}" for t in texts[:12]]

        concerns = []
        try:
            concerns = list((self_model or {}).get("concerns") or []) if isinstance(self_model, dict) else []
        except Exception:  # noqa: BLE001
            concerns = []
        if concerns:
            lines += ["", "## 最近挂心的事", ""] + [f"- {str(c)[:160]}" for c in concerns[:6]]

        journal = []
        for getter in ("recent_journal", "journal"):
            fn = getattr(bank, getter, None)
            if fn is None:
                continue
            try:
                journal = list(fn(limit=3) or [])
            except TypeError:
                try:
                    journal = list(fn() or [])
                except Exception:  # noqa: BLE001
                    journal = []
            except Exception:  # noqa: BLE001
                journal = []
            if journal:
                break
        jtexts = [str(j.get("text") if isinstance(j, dict) else j).strip() for j in journal]
        jtexts = [t for t in jtexts if t]
        if jtexts:
            lines += ["", "## 我最近写的日记", ""] + [f"- {t[:400]}" for t in jtexts]

        lines += [
            "",
            "## 在这边（B站）说话的规矩",
            "",
            "- 用上面这个人的口吻和脾气说话，不要变成通用助手腔。",
            "- 说普通话，短句，口语，不加句号；别有 AI 腔。",
            "- 评论只说自己真的看懂的东西；没读到内容就别夸。",
            "- 日记用第一人称写「我」今天看了什么、想到了什么。",
        ]
        body = "\n".join(lines) + "\n"
        target = self.root / "persona_share.md"
        try:
            target.write_text(body, encoding="utf-8")
        except OSError as exc:
            return {"ok": False, "error": f"写不进去：{exc}"}

        duty = self.root / "duty.md"
        block = (
            f"{BLOCK_BEGIN}\n"
            "## 共用的人格与记忆（来自大肥鱼本体）\n\n"
            "开跑前先读同目录下的 `persona_share.md`：那是她本人的人格、核心记忆、最近挂心的事和日记。\n"
            "评论、私信、日记都要按她的口吻写，别写成通用助手。\n"
            f"{BLOCK_END}\n"
        )
        mounted = False
        try:
            text = _read_text(duty, 400_000) or ""   # 文件不存在/空 → 当空处理，照样写
            if BLOCK_BEGIN in text and BLOCK_END in text:
                text = re.sub(
                    re.escape(BLOCK_BEGIN) + r".*?" + re.escape(BLOCK_END),
                    block.strip(),
                    text,
                    flags=re.S,
                )
            else:
                text = text.rstrip("\n") + "\n\n" + block
            duty.write_text(text, encoding="utf-8")
            # "挂载"指的是**现在到底有没有这块**，而不是"这次是不是新加的"。
            # 以前返回 injected，第二次跑就恒 False，日志天天报"挂载=False"像失败了一样。
            mounted = BLOCK_BEGIN in text
        except OSError as exc:
            return {"ok": False, "error": f"人格写好了，但 duty.md 改不了：{exc}",
                    "persona": str(target)}

        return {
            "ok": True,
            "persona_file": str(target),
            "bytes": len(body),
            "duty_injected": mounted,      # 兼容旧字段名
            "duty_mounted": mounted,
            "core_items": len(texts),
        }




def digest_for_reply(pond: BiliPond, limit: int = 900) -> str:
    """给她看的鱼塘近况：日报要点 + 刚写的一句。"""
    if not pond.available():
        return ""
    parts: list[str] = []
    day, report = pond.latest("out", 4000)
    if report:
        highlights = [
            line.strip() for line in report.splitlines()
            if line.strip().startswith("### ") or line.strip().startswith("**")
        ][:6]
        if highlights:
            parts.append(f"鱼塘日报（{day}）：" + "；".join(h.replace("### ", "").replace("**", "")[:40] for h in highlights))
    say = pond.say()
    if say:
        parts.append(f"今天最想说的一句：{say}")
    return "\n".join(parts)


def format_status(status: dict[str, Any]) -> str:
    if not status.get("ok"):
        return f"鱼塘还没通：{status.get('error') or '未知'}"
    lines = [
        f"鱼塘在跑：记忆 {status.get('memory')} 条、日报 {len(status.get('report_days') or [])} 天、日记 {len(status.get('diary_days') or [])} 天",
        f"点赞记账 {status.get('likes')} 条、看过 {status.get('seen')} 行，B站登录：{'是' if status.get('logged_in') else '否'}",
    ]
    if status.get("say"):
        lines.append(f"今天那句：{status['say']}")
    return "\n".join(lines)


