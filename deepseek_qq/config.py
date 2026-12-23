"""配置加载：config.json + 环境变量 + .env。"""

from __future__ import annotations

import copy
import json
import logging
import os
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

DEFAULTS: dict[str, Any] = {
    "brain": {
        # 上游（api_key / base_url / model）统一由 deepseek.* 决定，这里不再存，
        # 否则每次配置合并又会把 "deepseek-chat" 这类默认值写回去（踩过）
        "enabled": True,
        "follows_primary": True,
    },
    "deepseek": {
        "api_key": "",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "temperature": 1.05,
        "max_tokens": 500,
        "timeout": 90,
    },
    "onebot": {
        "api_base": "http://127.0.0.1:3000",
        "access_token": "",
        "webhook_secret": "",
        "self_id": 0,
        "timeout": 20,
    },
    "bot": {
        "host": "127.0.0.1",
        "port": 8765,
        "owner_qq": 0,
        "owner_name": "主人",
        "dashboard_token": "",
        "persona_file": "persona.json",
        "data_dir": "data",
        "history_limit": 12,
        "allow_other_private": True,
        "group_whitelist": [],
        "proactive": {
            "enabled": True,
            "check_interval_minutes": 30,
            "min_gap_minutes": "auto",
            "min_idle_minutes": "auto",
            "max_per_day": "auto",
            "quiet_hours": ["01:00", "08:00"],
            "backoff_after_unanswered": "auto",
        },
        "other_chat": {
            "enabled": True,
            "reply_chance": "auto",
            "per_person_daily": "auto",
            "global_daily": "auto",
            "min_gap_minutes": "auto",
            "followup_enabled": True,
            "followup_after_minutes": "auto",
            "followup_chance": "auto",
            "followup_per_person_daily": "auto",
            "followup_global_daily": "auto",
            "quiet_hours": ["01:00", "08:00"],
        },
        "friend_daily": {
            "enabled": True,
            "daily_limit": "auto",
            "window_start": "09:00",
            "window_end": "22:00",
        },
        "friend_chat": {
            "enabled": True,
        },
        "pc": {
            "enabled": True,
            "allow_l1": True,
            "allow_l2": False,
            "allow_l3": False,
            "allow_l4": False,
            "require_owner_auth": False,
            "desktop": {"enabled": False, "screenshot": True, "auto_confirm": False,
                        "max_type_chars": 2000, "clipboard_context": False},
            "shell": {"enabled": False, "timeout_seconds": 60, "max_output_chars": 4000,
                      "blocked": ["format", "diskpart", "bcdedit", "cipher /w",
                                  "vssadmin delete", "del /s", "rmdir /s",
                                  "remove-item -recurse", "rm -rf /"]},
        },
        "sleep": {
            "enabled": True,
            "auto_energy": "auto",
            "auto_social": "auto",
            "auto_stress": "auto",
            "nag_count": "auto",
            "nag_window_minutes": "auto",
            "duration_hours": "auto",
            "recover_energy_per_minute": "auto",
            "recover_social_per_minute": "auto",
            "recover_stress_per_minute": "auto",
        },
        "memory": {
            "enabled": True,
            "interval_minutes": 10,
            "large_group_limit": "auto",
            "important_qqs": [],
            "important_min_messages": "auto",
        },
        "group_memory": {
            "enabled": True,
            "interval_minutes": 90,
            "max_groups_per_tick": "auto",
            "min_rows": "auto",
            "daily_hour": 3,
        },
        "social_learning": {
            "enabled": True,
            "interval_hours": "auto",
            "max_per_day": "auto",
        },
        "token_budget": {
            "daily_total": 600000,
            "max_prompt_chars": 12000,
        },
        "token_guard": {
            "enabled": True,
            "window_minutes": 10,
            "max_total_per_call": 30000,
            "max_tokens_per_window": 250000,
            "max_tokens_per_minute": 30000,
            "max_calls_per_window": 120,
            "max_same_purpose_per_window": 100,
            "max_prompt_chars": 40000,
            "daily_hard_multiplier": 4,
            "cooldown_minutes": 10,
        },
        "logic": {
            "enabled": True,
        },
        "catch_up": {
            "enabled": True,
            "delay_seconds": "auto",
            "max_age_hours": 18,
            "max_private": 3,
            "max_group": 1,
        },
        "comfort": {
            "enabled": True,
            "sticker_chance": "auto",
            "followup_minutes": "auto",
            "max_followups": "auto",
            "unlimited_tokens": True,
            "max_bubbles": "auto",
            "kaomoji_chance": "auto",
        },
        "rage": {
            "enabled": True,
            "duration_minutes": "auto",
            "trigger": "开启狂暴模式",
            "max_replies": "auto",
            "max_messages": "auto",
        },
        "keep_awake": {
            "enabled": True,
            "include_display": False,
        },
        "time_system": {
            "enabled": True,
        },
        "reply_mode": "natural",
        "reply_max_chars": 140,
        "group_reply_max_chars": 100,
        "bubbles": {
            "enabled": True,
            "max_chunks": 3,
            "min_chars": 25,
        },
        "burst": {
            "enabled": True,
            "wait_seconds": 2.2,
            "max_messages": 8,
        },
        "capability_guard": {
            "enabled": True,
        },
        "signature": {
            "enabled": True,
            "interval_hours": "auto",
            "chance": "auto",
        },
        "poke": {
            "enabled": True,
            "reply_chance": "auto",
            "poke_back_chance": "auto",
            "cooldown_seconds": "auto",
        },
        "bot_detection": {
            "enabled": True,
            "notify_owner": True,
            "block_rich_cards": False,
            "text_score_threshold": 6,
            "official_names": ["Q群管家", "QQ群管家", "群管家"],
            "ignore_private_bots": True,
            "known_ids": [],
        },
        "moments": {
            "enabled": True,
            "daily_at": "21:30",
            "min_gap_hours": "auto",
            "ugc_right": 1,
            "notify_owner": True,
            "image_path": "",
            "auto_chance": "auto",
            "max_per_day": "auto",
            "random_check_minutes": "auto",
        },
        "stickers": {
            "enabled": True,
            "dir": "data/stickers",
            "chance": "auto",
            "auto_collect": True,
            "collect_chance": "auto",
        },
        "vision": {
            "enabled": True,
            "max_side": 1024,
        },
        "qzone": {
            "enabled": True,
            "interval_hours": "auto",
            "max_posts": "auto",
            "recognize_images": True,
            "max_images_per_post": "auto",
        },
        "voice": {
            "enabled": True,
            "model_dir": "data/models/vosk-cn",
            "reply_with_voice": False,
            "group_voice_reply": False,
            "tts": {
                "enabled": False,
                "engine": "piper",
                "voice": "zh-CN-XiaoxiaoNeural",
                "rate": "-5%",
                "pitch": "+3Hz",
                "volume": "-5%",
                "max_chars": 80,
                "piper_model": "data/models/piper/zh_CN-huayan-medium.onnx",
                "piper_config": "data/models/piper/zh_CN-huayan-medium.onnx.json",
                "piper_length_scale": "1.05",
                "piper_sentence_silence": "0.25",
            },
        },
        "group_reply_all": True,
        "group_reply_chance": "auto",
        "group_cooldown_minutes": "auto",
        "group_large_threshold": "auto",
        "group_same_person_turns": "auto",
        "group_same_person_reset_minutes": "auto",
        "group_mention_gate": {
            "enabled": True,
            "free_member_limit": "auto",
            "base_chance": "auto",
        },
        "group_rate": {
            "enabled": True,
            "max_per_hour": 8,
            "max_per_day": 40,
        },
        "group_mention_names": ["大肥鱼", "肥鱼"],
        "group_engaged_minutes": "auto",
        "group_engaged_reply_chance": "auto",
        "group_humanize": {
            "enabled": True,
            "read_delay_seconds": "auto",
            "chars_per_second": "auto",
            "max_delay_seconds": 25.0,
            "slow_reply_chance": "auto",
            "slow_reply_seconds": [30, 45],
        },
        "group_blocklist": [],
        "people_learning": True,
        "people_learn_per_day": "auto",
        "self_edit": {
            "enabled": True,
            "auto_apply": True,
            "interval_hours": "auto",
            "max_per_day": "auto",
            "min_idle_minutes": "auto",
            "max_edits": 2,
        },
        "self_extension": {
            "enabled": True,
            "interval_hours": "auto",
            "max_per_day": "auto",
            "chance": "auto",
            "quiet_hours": ["01:00", "08:00"],
        },
        "group_social": {
            "enabled": True,
            "max_per_day": "auto",
            "min_gap_minutes": "auto",
            "chance": "auto",
            "active_minutes": "auto",
            "quiet_hours": ["01:00", "08:00"],
        },
        "surprises": {
            "enabled": True,
            "max_per_day": "auto",
            "min_gap_hours": "auto",
            "min_idle_minutes": "auto",
            "chance": "auto",
            "quiet_hours": ["01:00", "08:00"],
        },
        "friend_auto_accept": True,
        "request_notice_cooldown_minutes": 30,
        "group_invite_auto_accept": True,
        # 别人申请加入她在管的群：默认永不自动，等她问过阿明。
        # 开了也只是"没广告味的那些"自动，带广告词的照样要人点头。
        "group_join_auto_accept": False,
        # 出口闸：她说出去的话最后过一遍（不改脏话、不删颜文字/动作）
        "voice_guard": {
            "enabled": True,
            "max_kaomoji": 2,
            "max_actions": 1,
            "max_chars": 220,
            "log": True,
        },
        # "对了，我想起来…"的额度：一天最多几次、间隔几小时、同一件几天内不重复
        "memory_replay": {"per_day": "auto", "gap_hours": "auto", "forget_days": "auto"},
            "files": {
                "read": True,        # 群友发来的 docx/xlsx/pdf 她要不要读
                "max_chars": 4000,   # 一次念多少字（再多就截断，省上下文）
            },
        "books": {
            # 出书：把日记排成 docx。不调模型，省钱
            "enabled": True,
            "max_days": 60,
        },
        # 2026-12-09 主人明确要求删掉自动玩游戏：默认关闭，不再自己开一局。
        "play": {"enabled": False, "per_day": "auto", "keep": 400, "max_turns": 1200},
        # 桌面实体：把她自己的念头/动作/游戏实时投到 dsh-pet 的透明桌面窗口。
        # 接口地址默认自动发现（DSH 桌面应用每次启动端口不同），不用手写端口。
        "desktop_pet": {
            "enabled": True,
            "base_url": "auto",
            "pet_id": "main",
            "surface": "desktop",
            "timeout": 2.0,
            "token": "auto",
            "thoughts": True,
            "activity": True,
            "game": False,
            "work_status": True,
            "say_gap_sec": 20.0,
            "game_anim_gap_sec": 9.0,
            "game_status_gap_sec": 5.0,
            "thought_anim": True,
        },
        # 身体层：只负责“什么时候可以动、动完怎么告诉她”；真实键鼠仍走
        # PcDesktop -> PcPolicy -> PcJournal，不绕过权限。
        "body": {
            "enabled": True,
            "allow_mouse": False,
            "allow_scroll": False,
            "allow_keyboard": False,
            "auto_mischief": False,
            "idle_minutes": 10,
            "mischief_every_min": 30,
            "max_per_hour": 2,
            "max_possess_seconds": 5.0,
            "max_mischief_seconds": 3.0,
            "quiet_hours": [0, 7],
            "keyboard_targets": ["记事本", "Notepad", "写字板", "WordPad"],
            "typing_max_chars": 20,
            "default_typing": "摸鱼一下~",
            "sensitive_titles": [],
            # 自主决定：不是定时乱动，而是按“人走没走 + 情绪/精力 + 当前窗口”
            # 选一个最合适的动作；决策写 data/body_decisions.jsonl。
            "autonomy_enabled": False,
            "autonomy_every_min": 8,
            "autonomy_max_per_hour": 3,
            "autonomy_active_grace_min": 3,
            "autonomy_look_gap_min": 20,
            "autonomy_rest_energy": 0.3,
        },
        "tmp_cleanup": {"enabled": True, "days": 2, "max_files": 400},
        "group_admin": {
            # 群管理：只认阿明，动作记进 data/group_admin.jsonl
            "enabled": True,
            "max_ban_minutes": 4320,
            "notice_max_chars": 300,
            "greet": True,
            "greet_per_group_per_day": "auto",
            "cache_seconds": 300,
        },
        "recall": {
            # 说错话能当场改口：45 秒内按 message_id 撤回，每小时最多 3 次
            "enabled": True,
            "window": 45.0,
            "max_per_hour": "auto",
            "keep": 12,
            "log": True,
        },
        "people_care": {
            # 群友小档案主动关心：谁很久没来了，问一句
            "enabled": True,
            "absent_days": "auto",
            "per_day": "auto",
            "gap_hours": "auto",
            "min_seen": "auto",
        },

        # 提示词拼装：把 40 多个小块并成十来个大块，并给总长设个闸（防重新长胖）
        "prompt": {"merge": True, "max_chars": 8200, "memory_max": 2000, "dedupe": True},
        "autonomy": {
            "enabled": True,
            "can_message_anyone": True,
            "can_write_files": True,
            "can_run_system_commands": False,
        },
        "reflection_every": "auto",
        "reflect_idle_minutes": "auto",
        "memory_consolidate_after": "auto",
        "humanize": {
            "enabled": True,
            "typing_indicator": True,
            "read_delay_seconds": "auto",
            "chars_per_second": "auto",
            "min_delay_seconds": "auto",
            "max_delay_seconds": 22.0,
            "slow_reply_chance": "auto",
            "slow_reply_seconds": [30, 90],
            "multi_bubble": True,
            "multi_bubble_chance": "auto",
            "bubble_gap_seconds": [0.6, 1.8],
            "kaomoji_chance": "auto",
        },
        "web": {
            "enabled": True,
            "max_results": 5,
            "fetch_chars": 2500,
        },
        "aesthetic": {
            "enabled": True,
            "min_score": "auto",
        },
        "profile": {
            "auto_avatar": False,
            "avatar_dir": "data/avatars",
            "avatar_change_hours": "auto",
            "avatar_chance": "auto",
        },
        "learning": {
            "enabled": True,
        },
    },
}

# 环境变量 -> 配置路径
ENV_MAP = {
    "DEEPSEEK_API_KEY": "deepseek.api_key",
    "DEEPSEEK_BASE_URL": "deepseek.base_url",
    "DEEPSEEK_MODEL": "deepseek.model",
    "QQBOT_API_BASE": "onebot.api_base",
    "QQBOT_ACCESS_TOKEN": "onebot.access_token",
    "QQBOT_WEBHOOK_SECRET": "onebot.webhook_secret",
    "QQBOT_SELF_ID": "onebot.self_id",
    "QQBOT_OWNER_QQ": "bot.owner_qq",
    "QQBOT_OWNER_NAME": "bot.owner_name",
    "QQBOT_HOST": "bot.host",
    "QQBOT_PORT": "bot.port",
    "QQBOT_DASHBOARD_TOKEN": "bot.dashboard_token",
}


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_dotenv(root: Path) -> None:
    """极简 .env 读取：KEY=VALUE，已存在的环境变量优先。"""
    env_file = root / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def raw_config(path: str | Path | None = None) -> dict[str, Any]:
    """读一份"合并了 .env 的普通 dict"，给一次性工具/审计脚本用。

    2026-11-17：密钥已经从 `config.json` 抽到 `.env`。工具里直接
    `json.loads(config.json.read_text())` 会拿到空 api_key 然后报"上游没配置"，
    但这些工具又不需要 `Config` 的点号 get 和自动存盘。用这个门面最省事：
    跟 `Config` 走同一套加载/合并逻辑，拿到的还是熟悉的多层 dict。
    """
    if path is None:
        path = Path(__file__).resolve().parent.parent / "config.json"
    return Config(path).data


def panel_headers(path: str | Path | None = None) -> dict[str, str]:
    """命令行工具访问本地控制台时该带的头（设了口令才带）。

    2026-11-17：`dashboard_token` 一旦设上，`/api/*` 的 GET 和 POST 都要口令。
    散落在 tools/ 里的十来个巡检脚本不该各自去读 .env，统一从这里拿。
    """
    try:
        token = str(raw_config(path).get("bot", {}).get("dashboard_token") or "")
    except Exception:  # noqa: BLE001
        token = ""
    return {"X-Dashboard-Token": token} if token else {}


class Config:
    def __init__(self, path: str | Path):
        self.path = Path(path).expanduser().resolve()
        self.root = self.path.parent
        load_dotenv(self.root)
        raw = {}
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
            except json.JSONDecodeError as exc:
                raise SystemExit(f"config 解析失败：{self.path} -> {exc}") from exc
        else:
            log.warning("配置文件不存在，使用默认值：%s", self.path)
        self.data = deep_merge(DEFAULTS, raw)
        self._apply_env()

    def _apply_env(self) -> None:
        for env_key, dotted in ENV_MAP.items():
            value = os.environ.get(env_key)
            if value is None or value == "":
                continue
            current = self.get(dotted)
            if isinstance(current, int):
                try:
                    value = int(value)
                except ValueError:
                    continue
            self.set(dotted, value)

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        found = True
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                node = None
                found = False
                break
            node = node[part]
        if not found:
            node = default
        # 行为键运行时一律走自适应投影；只有 bind 过、且 adaptive 开着才生效。
        try:
            from . import adaptive

            if adaptive.bound() and adaptive.enabled():
                from .auto_settings import AUTO_KEYS

                if dotted in AUTO_KEYS or any(k.startswith(dotted + ".") for k in AUTO_KEYS):
                    return adaptive.resolve(dotted, node, default)
        except Exception as exc:  # noqa: BLE001
            # 投影失败绝不能把 `"auto"` 或旧数字原样漏给行为层——那正是
            # 22:40 那次 `float('auto')` 的来源。失败就按 do_nothing 处理，
            # 同时把异常打到日志里，逼着人修投影，而不是静默带病跑。
            log.error("自适应投影失败 %s：%s", dotted, exc, exc_info=True)
            try:
                from . import adaptive as _adaptive

                return _adaptive.failure_value(dotted)
            except Exception:  # noqa: BLE001
                return 0 if "." in dotted else {}
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    @property
    def data_dir(self) -> Path:
        path = Path(self.get("bot.data_dir", "data"))
        if not path.is_absolute():
            path = self.root / path
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def persona_path(self) -> Path:
        path = Path(self.get("bot.persona_file", "persona.json"))
        if not path.is_absolute():
            path = self.root / path
        return path

    def save(self) -> None:
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)
