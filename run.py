#!/usr/bin/env python3
"""DeepSeek × QQ 启动入口。

    python run.py                 # 启动机器人和控制台
    python run.py --check         # 体检：配置 / DeepSeek / NapCat
    python run.py --send "在吗"    # 用机器人给你的 QQ 发一条
    python run.py --moment        # 让机器人发一条说说
"""

from __future__ import annotations

import argparse
import logging
import re
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from deepseek_qq.brain import Brain  # noqa: E402
from deepseek_qq.config import Config  # noqa: E402
from deepseek_qq import adaptive  # noqa: E402
from deepseek_qq.keepawake import keep_awake  # noqa: E402
from deepseek_qq import llm_factory  # noqa: E402
from deepseek_qq.llm import DeepSeekLLM, MockLLM  # noqa: E402
from deepseek_qq.memory import Store  # noqa: E402
from deepseek_qq.onebot import OneBotClient, OneBotError  # noqa: E402
from deepseek_qq.persona import load_persona  # noqa: E402
from deepseek_qq.scheduler import Scheduler  # noqa: E402
from deepseek_qq.server import App, BotServer  # noqa: E402

log = logging.getLogger("qqbot")


class ThrottleFilter(logging.Filter):
    """同一类告警在窗口内只放第一条。

    为什么要它：NapCat 掉线时，"好友列表读取失败／QQ 动态读取失败／好友日常发送失败"
    这类告警会每 30 秒各来一条，一天能刷两千多条，把真正有用的日志埋掉。
    """

    # 这些消息里有变化的数字/路径，去掉之后才能正确归为"同一类"
    _volatile = re.compile(r"\d+|\[[^\]]*\]|\([^)]*\)|[A-Za-z]:\\[^\s）)]*")
    # 上游故障：同一次故障会被 4~6 个模块各报一条，按"错误类别"合并成一条。
    # 以前 key 里带 record.name，等于每个模块各算一类，怎么节流都刷不完。
    _upstream = re.compile(r"HTTP\s*(\d{3})|熔断|上游不可用|insufficient|balance", re.I)
    _errname = re.compile(r'"?(?:code|type)"?\s*:\s*"([A-Za-z_]{4,40})"')

    def __init__(self, window: float = 300.0) -> None:
        super().__init__()
        self.window = window
        self._seen: dict[str, float] = {}
        self._suppressed: dict[str, int] = {}

    def _key(self, record: logging.LogRecord) -> str:
        try:
            message = record.getMessage()[:120]
        except Exception:  # noqa: BLE001
            message = str(record.msg)[:120]
        hit = self._upstream.search(message)
        if hit:
            code = hit.group(1) or ""
            names = self._errname.search(message)
            return f"upstream|{record.levelno}|{code}|{names.group(1) if names else ''}"
        return f"{record.name}|{record.levelno}|{self._volatile.sub('#', message)}"

    _MARK = "_throttle_verdict"

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno < logging.WARNING:
            return True
        # 这个 filter 同时挂在控制台和文件两个 handler 上：
        # 同一条记录会被问两遍，判两次就会把"已合并 N 条"数成双份、
        # 还会在消息尾巴上叠出两个"（同类告警已合并 1 条）"。第一遍的结论记在记录上。
        decided = getattr(record, self._MARK, None)
        if decided is not None:
            return decided
        key = self._key(record)
        now = time.time()
        last = self._seen.get(key)
        if last is not None and now - last < self.window:
            self._suppressed[key] = self._suppressed.get(key, 0) + 1
            setattr(record, self._MARK, False)
            return False
        dropped = self._suppressed.pop(key, 0)
        self._seen[key] = now
        if dropped:
            # 必须先把参数渲染出来再改 msg：以前这里直接拼 record.msg 又把 args 清空，
            # 结果带参数的告警全变成了字面 "后台任务 %s 耗时 %.1f 秒"，
            # 任务名和耗时都被吞掉，等于把要查的现场一起删了。
            try:
                shown = record.getMessage()
            except Exception:  # noqa: BLE001
                shown = str(record.msg)
            record.msg = f"{shown}（同类告警已合并 {dropped} 条）"
            record.args = ()
        setattr(record, self._MARK, True)
        if len(self._seen) > 800:
            cutoff = now - self.window
            self._seen = {k: v for k, v in self._seen.items() if v >= cutoff}
        return True


def setup_logging(data_dir: Path) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    level = logging.DEBUG if str(os.environ.get("QQBOT_DEBUG", "")).lower() in ("1", "true") else logging.INFO
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s | %(message)s", "%H:%M:%S")
    throttle = ThrottleFilter(float(os.environ.get("QQBOT_LOG_WINDOW", "300")))
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root.addHandler(console)

    data_dir.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        data_dir / "bot.log", maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)
    for handler in root.handlers:
        handler.addFilter(throttle)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def build_runtime(cfg: Config, mock: bool) -> tuple[Brain, Store, OneBotClient, Any]:
    persona = load_persona(cfg.persona_path)
    store = Store(cfg.data_dir, str(cfg.get("bot.owner_name", "主人")))
    # 全系统自适应设置层：行为 key 从这一刻起由 state 投影，不再读 config 里的旧数字。
    adaptive.bind(store, cfg)
    # 提示词里的记忆配额以前写死在 memory_bank 的模块常量里，面板上那 6 个键改了白改。
    # 这里接一次，`bot.memory_context` 才算真的生效。
    try:
        from deepseek_qq import memory_bank as _memory_bank

        _memory_bank.configure(cfg)
    except Exception as _exc:  # noqa: BLE001
        logging.getLogger("run").warning("记忆配额配置没接上：%s", _exc)
    # 异常分级（第 1 批）：默认档位从 config 读一次
    try:
        from deepseek_qq import safe_errors as _safe_errors

        _safe_errors.configure(cfg)
    except Exception as _exc:  # noqa: BLE001
        logging.getLogger("run").warning("异常分级没接上：%s", _exc)
    # 好友档案的学习门槛同理（以前一刀切 25 条，597 人里 91% 从没被学过）
    try:
        from deepseek_qq import people as _people

        _people.configure(cfg)
    except Exception as _exc:  # noqa: BLE001
        logging.getLogger("run").warning("好友档案门槛没配上（用默认 25 条）：%s", _exc)
    onebot = OneBotClient(
        api_base=str(cfg.get("onebot.api_base", "http://127.0.0.1:3000")),
        access_token=str(cfg.get("onebot.access_token", "") or ""),
        timeout=int(cfg.get("onebot.timeout", 20)),
    )

    api_key = str(cfg.get("deepseek.api_key", "") or "").strip()
    if mock:
        llm: Any = MockLLM()
        log.warning("使用 Mock 模型（离线自测），不会调用 DeepSeek")
    elif not api_key:
        raise SystemExit(
            "没有配置 DeepSeek API Key。\n"
            "  1) 打开 config.json，填 deepseek.api_key\n"
            "  2) 或设置环境变量 DEEPSEEK_API_KEY\n"
            "  3) 只想离线看看效果：python run.py --mock-llm"
        )
    else:
        # 主模型也从工厂建：上游 = deepseek.*，三处（聊天/规划/B站）同一个来源
        llm = llm_factory.build(
            cfg,
            purpose="chat",
            temperature=float(cfg.get("deepseek.temperature", 1.05)),
        )

    brain = Brain(cfg, persona, store, llm, onebot)
    return brain, store, onebot, llm


def cmd_check(cfg: Config, brain: Brain, onebot: OneBotClient) -> int:
    print("== 配置 ==")
    print(f"配置文件   : {cfg.path}")
    print(f"人格       : {brain.persona.get('name')}  ({cfg.persona_path})")
    print(f"模型       : {cfg.get('deepseek.model')}")
    print(f"你的 QQ    : {brain.owner_qq or '未配置 (bot.owner_qq)'}")
    print(f"控制台     : http://{cfg.get('bot.host')}:{cfg.get('bot.port')}")
    print(f"上报地址   : http://{cfg.get('bot.host')}:{cfg.get('bot.port')}/onebot")

    print("\n== NapCat ==")
    info = onebot.login_info(cache_seconds=0)
    if info.get("reachable"):
        print(f"连接成功   : {info.get('nickname')} ({info.get('user_id')})")
    else:
        print(f"连接失败   : {info.get('error')}")
        print("检查 NapCat 是否启动、HTTP 服务端口是否为 3000。")

    print("\n== DeepSeek ==")
    try:
        started = time.time()
        raw = brain.llm.chat(
            [{"role": "user", "content": "只回复两个字：在线"}], purpose="check", max_tokens=10
        )
        print(f"连接成功   : {raw.strip()[:40]}  ({(time.time() - started) * 1000:.0f} ms)")
    except Exception as exc:  # noqa: BLE001
        print(f"连接失败   : {exc}")

    print("\n== 记忆 ==")
    summary = brain.store.summary()
    print(
        f"心情 {summary['mood'].get('label')} / 事实 {summary['facts']} 条 / "
        f"经历 {summary['episodes']} 段 / 日记 {summary['journal']} 篇 / 置顶 {summary['core']} 条"
    )
    print(f"记忆库 : {brain.store.bank.stats()['dir']}")
    return 0


def cmd_send(brain: Brain, text: str) -> int:
    try:
        result = brain.manual_send(text)
    except OneBotError as exc:
        print(f"发送失败：{exc}")
        return 1
    if not result.get("ok"):
        print(f"发送失败：{result.get('error')}")
        return 1
    print(f"已发送：{result['content']}")
    return 0


def cmd_moment(brain: Brain, content: str | None) -> int:
    result = brain.publish_moment(content)
    if result.get("ok"):
        print(f"已发布（tid={result.get('tid') or '未知'}）：\n{result['content']}")
        return 0
    print(f"发布失败：{result.get('error')}")
    if result.get("hint"):
        print(result["hint"])
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DeepSeek × QQ 独立人格机器人")
    parser.add_argument("--config", default=str(ROOT / "config.json"), help="配置文件路径")
    parser.add_argument("--mock-llm", action="store_true", help="离线自测，不调用 DeepSeek")
    parser.add_argument("--no-scheduler", action="store_true", help="关闭主动消息/说说定时器")
    parser.add_argument("--check", action="store_true", help="体检后退出")
    parser.add_argument("--send", metavar="TEXT", help="给主人发一条消息后退出")
    parser.add_argument("--moment", nargs="?", const="", metavar="TEXT", help="发一条说说后退出")
    parser.add_argument("--port", type=int, default=None, help="覆盖控制台/上报端口")
    parser.add_argument("--host", default=None, help="覆盖监听地址")
    args = parser.parse_args(argv)

    cfg = Config(args.config)
    if args.port:
        cfg.set("bot.port", args.port)
    if args.host:
        cfg.set("bot.host", args.host)
    setup_logging(cfg.data_dir)
    keep_settings = cfg.get("bot.keep_awake", {}) or {}
    if keep_settings.get("enabled", True):
        keep_awake(bool(keep_settings.get("include_display", False)))

    brain, store, onebot, _llm = build_runtime(cfg, args.mock_llm)

    if args.check:
        return cmd_check(cfg, brain, onebot)
    if args.send is not None:
        return cmd_send(brain, args.send)
    if args.moment is not None:
        return cmd_moment(brain, args.moment or None)

    host = str(cfg.get("bot.host", "127.0.0.1"))
    port = int(cfg.get("bot.port", 8765))

    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1.0)
        if probe.connect_ex((host, port)) == 0:
            print(f"{host}:{port} 已经有机器人在跑了，不再启动第二个。")
            return 1

    app = App(cfg, brain, store)
    try:
        server = BotServer((host, port), app)
    except OSError as exc:
        print(f"端口 {host}:{port} 起不来：{exc}\n换个端口：python run.py --port 8766")
        return 1
    try:
        (cfg.data_dir / "bot.pid").write_text(str(os.getpid()), encoding="ascii")
    except OSError:
        pass

    scheduler = None if args.no_scheduler else Scheduler(brain, store, cfg)
    # 让脑子和 /体检 能直接读调度状态（Brain -> Scheduler 本来是单向的）
    brain.scheduler = scheduler
    app.scheduler = scheduler
    if scheduler:
        scheduler.start()

    login = onebot.login_info()
    napcat_state = (
        f"已连接 {login.get('nickname')} ({login.get('user_id')})"
        if login.get("reachable")
        else "未连接（先启动 NapCat 并开启 HTTP 服务）"
    )
    print("=" * 58)
    print(f"  {brain.persona.get('name')} 已上线")
    print(f"  控制台    http://{host}:{port}")
    print(f"  上报地址  http://{host}:{port}/onebot")
    print(f"  NapCat    {napcat_state}")
    print(f"  模型      {getattr(brain.llm, 'name', '?')} / {cfg.get('deepseek.model')}")
    print("=" * 58)

    if not brain.owner_qq:
        log.warning("还没配置 bot.owner_qq，机器人不会主动找你，也不回私聊。")
        log.warning("把 config.json 里的 owner_qq 改成你的 QQ 号，然后重启。")

    if scheduler:
        log.info(
            "主动消息：%s，间隔≥%s 分钟，每天≤%s 条，安静时段 %s",
            "开" if cfg.get("bot.proactive.enabled") else "关",
            cfg.get("bot.proactive.min_gap_minutes"),
            cfg.get("bot.proactive.max_per_day"),
            "-".join(cfg.get("bot.proactive.quiet_hours") or []),
        )
        log.info("说说：%s，每天 %s", "开" if cfg.get("bot.moments.enabled") else "关", cfg.get("bot.moments.daily_at"))

    # 控制台是她的门：serve_forever 一旦抛异常，整个进程就静悄悄地没了
    # （2026-11-06 21:46 就是这么死的：stderr 被丢进 devnull，什么也没留下）。
    # 所以这里不再让它退出——挂了就把原因记下来、3 秒后重新端起来。
    reopened = 0
    while True:
        try:
            server.serve_forever(poll_interval=0.5)
            log.warning("控制台主循环退出了（不是 Ctrl+C），3 秒后重开")
        except KeyboardInterrupt:
            print("\n正在下线……")
            break
        except Exception as exc:  # noqa: BLE001
            reopened += 1
            log.exception("控制台挂了（第 %s 次）：%s —— 3 秒后重开", reopened, exc)
        time.sleep(3)
        try:
            server.server_close()
        except Exception:  # noqa: BLE001
            pass
        try:
            server = BotServer((host, port), app)
            log.warning("控制台重新端起来了（%s:%s）", host, port)
        except Exception as exc:  # noqa: BLE001
            log.exception("控制台重开失败：%s，10 秒后再试", exc)
            time.sleep(7)

    if scheduler:
        scheduler.stop()
    try:
        server.shutdown()
        server.server_close()
    except Exception:  # noqa: BLE001
        pass
    app.shutdown()
    store.save_state()
    return 0


if __name__ == "__main__":
    # 硬崩（段错误 / 栈爆 / 被解释器强杀）时把现场留到 data/crash.log，
    # 否则 pythonw + stderr 丢弃 = 什么线索都没有。
    try:
        import faulthandler

        _crash = (ROOT / "data" / "crash.log").open("a", encoding="utf-8")
        faulthandler.enable(file=_crash)
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
