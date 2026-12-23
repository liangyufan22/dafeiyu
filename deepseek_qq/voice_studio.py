"""语音工坊：把"克隆音色"接进她，但**不把模型塞进主进程**。

设计（详见 docs/plan-voice-clone-1113.md）：
- 主进程只做调度：拉起 `tools/voicesrv.py` 子进程（那里才 import torch），跑完留着复用，
  空闲 `idle_exit` 秒后自动退出，显存彻底释放；
- 每次合成前查显存与占用（`nvidia-smi`），不够就降级，绝不跟她抢游戏；
- 单实例文件锁，两个请求排队不并行；
- 任何一步失败都返回 None，让上层退回 edge/sapi，绝不让她哑掉。
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from pathlib import Path
from . import safe_errors as _se  # 会说话（2026-11-15 第 15 批）

log = logging.getLogger(__name__)

DEFAULT_CFG = {
    "enabled": False,
    "backend": "cosy",
    "python": "D:/tts/venv-cosy/Scripts/python.exe",
    "ref": "data/voice/ref/ref_c.wav",
    "server": "tools/voicesrv.py",
    # GPT-SoVITS 后端（2026-11-13 微调落地）：另一个 venv、另一个子进程脚本
    "gsv_python": "D:/tts/venv-gsv/Scripts/python.exe",
    "gsv_server": "tools/voicesrv_gsv.py",
    "gsv_t2s": "GPT_SoVITS/pretrained_models/s1v3.ckpt",
    "gsv_vits": "logs/hly_w/hly_e15_s180.pth",
    "gsv_version": "v2Pro",
    "ref_text": "data/voice/ref/ref_gsv.txt",
    "steps": 32,
    "idle_exit_seconds": 600,
    "threads": 6,
    "timeout_seconds": 180,
    "min_free_vram_mb": 1500,
    "max_gpu_util": 85,
    "max_chars": 60,
    "cache": True,
    # 0.94 略慢一点：CosyVoice 说短句容易赶，慢下来更像"说话"而不是"播报"
    "speed": 0.78,
}

# 情绪 → 用哪份参考音。
# 2026-11-13 实测（_instr_test.py）：CosyVoice2 的 instruct2 会把情绪指令**当成正文念出来**
# （"轻声哄他" 会被念成"親聲哄他,別怕魚在這兒呢。"），所以情绪不能再靠 instruct 文本，
# 只能让"参考音本身"带情绪。这里的值 = data/voice/ref 下的文件名。
EMOTION_REFS = {
    "happy": "ref_speech.wav",
    "sad": "ref_soft2.wav",
    "coquet": "ref_speech.wav",
    "gentle": "ref_soft2.wav",
    "tired": "ref_soft2.wav",
    "angry": "ref_speech.wav",
    "neutral": "",
}
# 兼容旧名字：hint_of() 现在返回"这份情绪用哪份参考音"，返回空串表示用默认参考音。
MAX_HINT = 32


def _cfg(conf: dict | None) -> dict:
    out = dict(DEFAULT_CFG)
    for k, v in (conf or {}).items():
        if k in DEFAULT_CFG:
            out[k] = v
    return out


def hint_of(emotion: str | None) -> str:
    """情绪键 → 参考音文件名（空串 = 用默认参考音）。"""
    e = (emotion or "").strip()
    if not e:
        return ""
    if e in EMOTION_REFS:
        return EMOTION_REFS[e]
    return e[:MAX_HINT]


def ref_for(emotion: str | None, default: str) -> str:
    """挑这次合成要用的参考音：情绪有指定就用它，否则用默认。"""
    name = hint_of(emotion)
    return name or default


def _read_text(path: Path) -> str:
    """读一小段文本（参考音的文字稿），读不到就给空串。"""
    try:
        if path and Path(path).exists():
            return Path(path).read_text(encoding="utf-8", errors="ignore").strip()[:200]
    except Exception as exc:  # noqa: BLE001
        _se.handle("voice_studio.py::_read_text::1", exc, level="silent")
    return ""


def _model_label(conf: dict) -> str:
    """一句话说清"这一版是哪个模型"，面板和日志都用它。"""
    backend = str(conf.get("backend") or "")
    if backend == "gsv":
        vits = Path(str(conf.get("gsv_vits") or "")).stem or "?"
        t2s = Path(str(conf.get("gsv_t2s") or "")).stem or "?"
        return f"GPT-SoVITS v2Pro（{t2s} + 微调 {vits}）"
    if backend == "cosy":
        return "CosyVoice2-0.5B（零样本克隆）"
    return backend or "未开启"


def gpu_state() -> dict | None:
    """读一次 nvidia-smi；没有 GPU 或命令失败返回 None。"""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=8,
        )
        if proc.returncode != 0:
            return None
        line = (proc.stdout or "").strip().splitlines()[0]
        free, util = [p.strip() for p in line.split(",")[:2]]
        return {"free_mb": int(float(free)), "util": int(float(util))}
    except Exception:  # noqa: BLE001
        return None


def gpu_allows(conf: dict) -> tuple[bool, str]:
    st = gpu_state()
    if st is None:
        return True, ""  # 查不到就不拦（可能没有 GPU，CPU 也能跑）
    if st["free_mb"] < int(conf["min_free_vram_mb"]):
        return False, f"显存只剩 {st['free_mb']}MB"
    if st["util"] > int(conf["max_gpu_util"]):
        return False, f"显卡正忙（{st['util']}%）"
    return True, ""


class VoiceStudio:
    """一个后端 = 一个子进程；全项目共用一个实例（见 shared()）。"""

    def __init__(self, root: Path, cfg_getter, *, data_dir: Path | None = None):
        self.root = Path(root)
        self.cfg_getter = cfg_getter
        self.data_dir = Path(data_dir or (self.root / "data"))
        self.cache_dir = self.data_dir / "voice" / "studio"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._proc: subprocess.Popen | None = None
        self._seq = 0
        self._last_used = 0.0
        self._started_at = 0.0
        self._notes: list[str] = []
        self._usage = self.data_dir / "voice" / "usage.jsonl"

    # ---------------------------------------------------------------- 配置
    @property
    def conf(self) -> dict:
        raw = self.cfg_getter() if callable(self.cfg_getter) else (self.cfg_getter or {})
        return _cfg(raw if isinstance(raw, dict) else {})

    # ---------------------------------------------------------------- 进程
    def _alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def _spawn(self) -> bool:
        conf = self.conf
        py = Path(str(conf["python"]))
        srv = self.root / str(conf["server"])
        ref = self.ref_path('neutral')
        if not py.exists():
            self._notes.append(f"没有合成用的 python：{py}")
            return False
        if not srv.exists() or not ref.exists():
            self._notes.append(f"缺文件：{srv} / {ref}")
            return False
        if str(conf["backend"]) == "gsv":
            # GPT-SoVITS：模型/权重都在 D 盘仓库里，脚本自己会 chdir 过去
            py = Path(str(conf["gsv_python"]))
            srv = self.root / str(conf["gsv_server"])
            if not py.exists() or not srv.exists():
                self._notes.append(f"缺文件：{py} / {srv}")
                return False
            reftxt = self.root / str(conf["ref_text"])
            def _abs(p):
                q = Path(str(p))
                return q if q.is_absolute() else (self.root / q)
            cmd = [str(py), str(srv), "--ref", str(ref),
                   "--ref-text", str(reftxt) if reftxt.exists() else "",
                   "--t2s", str(_abs(conf["gsv_t2s"])), "--vits", str(_abs(conf["gsv_vits"])),
                   "--version", str(conf.get("gsv_version") or "v2Pro"),
                   "--steps", str(int(conf["steps"])),
                   "--speed", str(float(conf.get("speed") or 0.95)),
                   "--idle-exit", str(int(conf["idle_exit_seconds"]))]
        else:
            cmd = [str(py), str(srv), "--ref", str(ref),
                   "--idle-exit", str(int(conf["idle_exit_seconds"])),
                   "--threads", str(int(conf["threads"]))]
        try:
            env = dict(os.environ)
            # 子进程在中文 Windows 下会按 cp936 往管道里 print，父进程按 utf-8 解会直接
            # UnicodeDecodeError（'utf-8' codec can't decode byte 0xc5）把整次合成都炸掉。
            # 两边钉成 utf-8，再留 errors="replace" 兜底。
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUTF8"] = "1"
            # stderr 落文件：以前是 DEVNULL，"语音进程中途退出"永远查不到原因
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            self._errlog = (self.cache_dir / "synth.err.log").open("a", encoding="utf-8")
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            name = Path(str(conf.get("gsv_vits") or "")).name
            self._errlog.write(stamp + " " + str(conf.get("backend")) + " " + name + "\n")
            self._errlog.flush()
            self._proc = subprocess.Popen(
                cmd, cwd=str(self.root), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=self._errlog, text=True, encoding="utf-8", errors="replace", bufsize=1,
                env=env,
                # 父进程是 pythonw（无控制台），合成用的 python.exe 是控制台程序，
                # 不显式要 CREATE_NO_WINDOW，Windows 就会给它新开一个控制台窗口（黑框弹窗）
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception as exc:  # noqa: BLE001
            self._notes.append(f"拉不起来：{exc}")
            return False
        self._started_at = time.time()
        # 等它把模型读进来（首包 ready）
        deadline = time.time() + float(conf["timeout_seconds"])
        while time.time() < deadline:
            line = self._proc.stdout.readline() if self._proc.stdout else ""
            if not line:
                if self._proc.poll() is not None:
                    self._notes.append("合成进程刚起就退了")
                    return False
                time.sleep(0.2)
                continue
            try:
                msg = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if msg.get("ready"):
                self._notes.append(f"模型就绪 {msg.get('load_seconds')}s")
                return True
        self._notes.append("等模型超时")
        self.stop()
        return False

    def stop(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    self._proc.terminate()
                    try:
                        self._proc.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        self._proc.kill()
            except Exception as exc:  # noqa: BLE001
                _se.handle("voice_studio.py::VoiceStudio.stop::1", exc, level="silent")
            self._proc = None

    def idle(self) -> None:
        """调度里顺手调：空闲太久就把子进程收掉（显存还回去）。"""
        conf = self.conf
        if self._alive() and self._last_used and (time.time() - self._last_used) > float(conf["idle_exit_seconds"]) + 5:
            log.info("语音进程空闲 %.0f 秒，收掉", time.time() - self._last_used)
            self.stop()

    # ---------------------------------------------------------------- 合成
    def ref_path(self, emotion: str = "neutral") -> Path:
        """这次合成用哪份参考音：情绪指定了就用它，否则用配置里那份。"""
        if str(self.conf.get("backend")) == "gsv":
            # GPT-SoVITS 只吃 3~10 秒参考音，"按情绪换参考音"那套是 CosyVoice 的打法
            want = self.conf.get("ref") or DEFAULT_CFG["ref"]
        else:
            want = ref_for(emotion, self.conf.get("ref") or DEFAULT_CFG["ref"])
        p = Path(want)
        if not p.is_absolute():
            p = self.root / p
        if not p.exists():
            fallback = Path(self.conf.get("ref") or DEFAULT_CFG["ref"])
            if not fallback.is_absolute():
                fallback = self.root / fallback
            return fallback if fallback.exists() else p
        return p

    def synthesize(self, text: str, *, emotion: str = "neutral", timeout: float | None = None) -> Path | None:
        conf = self.conf
        text = (text or "").strip()
        if not conf["enabled"] or not text or len(text) > int(conf["max_chars"]):
            return None
        ok, why = gpu_allows(conf)
        if not ok:
            self._notes.append(f"跳过合成：{why}")
            self._record(text, ok=False, reason=why)
            return None

        key = self._cache_key(text, emotion, Path(str(conf.get("ref") or "")).stem)
        cached = self.cache_dir / f"{key}.wav"
        if conf["cache"] and cached.exists() and cached.stat().st_size > 2000:
            return cached

        # 子进程偶尔会被显卡那边踹下去（显存抖动 / 别的任务抢卡）。以前一次就认输，
        # 上层只能退回晓晓的声音；这里重拉一次再试，两次都不行才算失败。
        for attempt in (1, 2):
            if not self._alive() and not self._spawn():
                self._record(text, ok=False, reason="; ".join(self._notes[-2:]))
                return None
            got = self._request(cached, text, emotion, conf, timeout)
            if got is not None or attempt == 2:
                return got
            log.warning("语音进程第 %d 次没出声，重拉一次", attempt)
            self.stop()
        return None

    def _request(self, cached: Path, text: str, emotion: str, conf: dict,
                 timeout: float | None) -> Path | None:
        self._seq += 1
        rid = self._seq
        req = {"id": rid, "text": text, "out": str(cached), "emotion": emotion,
               "ref": str(self.ref_path(emotion)),
               "speed": float(conf.get("speed") or 1.0)}
        t0 = time.time()
        try:
            assert self._proc and self._proc.stdin and self._proc.stdout
            self._proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()
        except Exception as exc:  # noqa: BLE001
            log.warning("语音进程写入失败：%s", exc)
            self.stop()
            return None

        limit = timeout or float(conf["timeout_seconds"])
        while time.time() - t0 < limit:
            line = self._proc.stdout.readline() if self._proc.stdout else ""
            if not line:
                if self._proc.poll() is not None:
                    log.warning("语音进程中途退出")
                    self.stop()
                    return None
                time.sleep(0.1)
                continue
            try:
                msg = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if msg.get("id") != rid:
                continue
            if msg.get("ok") and cached.exists():
                self._last_used = time.time()
                self._record(text, ok=True, cost=msg.get("cost"), seconds=msg.get("seconds"),
                             emotion=emotion)
                return cached
            self._record(text, ok=False, reason=str(msg.get("error"))[:120])
            return None
        log.warning("语音合成超时（%.0f 秒）", limit)
        self.stop()
        self._record(text, ok=False, reason="超时")
        return None

    # ---------------------------------------------------------------- 杂项
    @staticmethod
    def _cache_key(text: str, emotion: str, ref: str = "") -> str:
        import hashlib

        # 参考音也进 key：换参考音就是换音色，不能拿旧缓存糊弄
        return hashlib.sha1(f"{emotion}|{ref}|{text}".encode("utf-8")).hexdigest()[:16]

    def _record(self, text: str, *, ok: bool, cost=None, seconds=None, reason="", emotion="neutral") -> None:
        try:
            with self._usage.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({
                    "at": time.strftime("%Y-%m-%d %H:%M:%S"), "ok": bool(ok), "emotion": emotion,
                    "chars": len(text), "cost": cost, "seconds": seconds, "reason": reason,
                }, ensure_ascii=False) + "\n")
        except Exception as exc:  # noqa: BLE001
            _se.handle("voice_studio.py::VoiceStudio._record::1", exc, level="silent")

    def status(self) -> dict:
        conf = self.conf
        ok, why = gpu_allows(conf)
        recent = []
        try:
            if self._usage.exists():
                lines = self._usage.read_text(encoding="utf-8", errors="ignore").strip().splitlines()[-8:]
                recent = [json.loads(x) for x in lines if x.strip().startswith("{")]
        except Exception:  # noqa: BLE001
            recent = []
        return {
            "enabled": bool(conf["enabled"]),
            "backend": conf["backend"],
            "ref": str(self.ref_path()),
            "ref_exists": self.ref_path().exists(),
            "running": self._alive(),
            "up_seconds": round(time.time() - self._started_at) if self._alive() else 0,
            "idle_seconds": round(time.time() - self._last_used) if self._last_used else None,
            "gpu": gpu_state(),
            "gpu_allows": ok,
            "gpu_reason": why,
            "notes": self._notes[-4:],
            "recent": recent,
            "config": conf,
            # 面板要看得见"现在用的是哪份权重"，别只藏在 config 里
            "model": _model_label(conf),
            "gsv_t2s": conf.get("gsv_t2s"),
            "gsv_vits": conf.get("gsv_vits"),
            "ref_text": _read_text(self.root / str(conf.get("ref_text") or "")),
            "speed": conf.get("speed"),
            "steps": conf.get("steps"),
        }


_INSTANCE: VoiceStudio | None = None


def shared(root: Path, cfg_getter, *, data_dir: Path | None = None) -> VoiceStudio:
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = VoiceStudio(root, cfg_getter, data_dir=data_dir)
    return _INSTANCE
