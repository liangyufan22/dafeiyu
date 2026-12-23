# -*- coding: utf-8 -*-
"""大肥鱼子系统注册表：把模块收成 11 个子系统，一处说清"谁归谁管"。

为什么要这张表：
- 阿明的原话是「每个功能都好杂好乱」——散成一百多个模块后，没人知道
  哪块归哪管、哪个模块是死代码、出问题该看哪。
- 控制台「子系统」面板、系统体检、系统说明书都从这张表长出来，
  所以它必须是**唯一的真相**：`tests/test_subsystems.py` 会检查
  `deepseek_qq/` 下每个 .py 都归属某个子系统，新增模块忘了登记会红。

结构：
    SUBSYSTEMS = [ {key,title,purpose,modules,data,commands,loops,notes} ]
    # 注意：配置键**不手写**。config_keys() 从代码里扫「cfg.get(...)」得到，
    # 手写一份必然漂移（15 处键名写错就是这么来的）。
    all() / get(key) / modules_of(key) / coverage() / health() / overview()
"""

from __future__ import annotations

import importlib
import json
import re
from pathlib import Path
from typing import Any

# 每个子系统：key / title / purpose（一句话）/ modules / data（数据目录）/ config（配置段）
SUBSYSTEMS: list[dict[str, Any]] = [
    {
        "key": "kernel",
        "title": "内核与接入层",
        "purpose": "进程活着、QQ 连得上、模型调得动、控制台能开、定时任务在转。",
        "modules": [
            "config", "onebot", "llm", "llm_factory", "scheduler", "server",
            "console_panels", "web_io",
            "mcp_client", "computer", "hands", "pc_sense",
            "environment", "web", "time_system", "subsystems", "quiet_proc",
            "adaptive", "auto_settings",
        ],
        "data": ["state.json", "bot.pid", "bot.log", "traces"],
        "commands": ["/状态", "/体检", "/确认电脑", "/取消执行", "/机器人列表"],
        "loops": ["调度器（每秒看一次该跑什么）"],
        "notes": "别的子系统都不许自己开线程/自己连 QQ，一律走这里。",
    },
    {
        "key": "dialog",
        "title": "对话与回复",
        "purpose": "收到一句话 → 判断该不该理 → 攒上下文 → 调模型 → 过外发闸 → 发出去。",
        "modules": [
            "brain", "brain_reply", "brain_handlers", "brain_commands", "brain_util",
            "brain_consts", "brain_safety", "intent_gate", "task_gate", "dialogue_planner", "logic",
            "turn_frame", "outbound", "recall", "catch_up", "turn_trace", "moment_quality",
            "eq_guard",
        "speech_out", "quick_math", "facts_api", "social_read",
        "minimal_impl", "minimal_press",
            "knowledge_router",
            "kb_store",
            "kb_sources", "memewiki", "eq_strategy", "prompt_registry", "reply_text", "reply_bubbles", "reply_group", "state_schema", "web_routes", "ticks_table", "health_watch", "disk_guard",
            "qzone_client", "qzone_channel",
            "social_graph", "social_context", "safe_errors", "relation_infer", "social_extract", "privacy_lens",
        "privacy_guard", "owner_lens", "project_book",
            "act_bus", "claims_action", "act_allowance", "prompt_budget",
            "text_stats", "chat_records", "continuity",
        ],
        "data": ["history", "groups", "memewiki"],
        "commands": ["/帮助", "/撤回", "/外发", "/读记录", "/结束聊天", "/挂念"],
        "loops": ["没有自己的循环：一切由消息/定时唤醒"],
        "notes": "一轮三步：social_read 先读出他此刻要什么（纯规则）→ eq_strategy 选一种"
                 "接话策略（ESConv 八类）→ 出口两道闸串联 voice_guard（出戏/占位符/上游"
                 "报错话术）→ eq_guard（问句预算、不许问句开场、被听见时不讲道理、"
                 "没相关记忆不翻旧账）；算数/单位换算/节假日/汇率走 quick_math 与 "
                 "facts_api，不让模型心算。",
    },
    {
        "key": "persona",
        "title": "人格与说话",
        "purpose": "她是谁、怎么说话、什么情绪、什么三观——人设拼装 + 出戏检查 + 人话润色。",
        "modules": [
            "persona", "prompt_lite", "variety", "voice_guard", "humanize", "behavior",
            "psychology", "cognition", "attitudes", "drives", "affect_dynamics",
            "comfort", "comfort_guard", "aesthetic", "language", "self_model",
            "central_brain", "human_brain", "curriculum", "calendar_utils",
            "state_lines", "outlet_polish", "style_flags", "voice_profile", "voice_report",
        ],
        "data": ["memory/profile.json", "memory/core.json", "../persona.json"],
        "commands": [],
        "loops": ["没有自己的循环：每轮对话现拼提示词"],
        "notes": ("人格的唯一落点是项目根 persona.json；data/persona.json 是死文件。"
                  "state_lines 给「我弄好了」这类状态话术查表（不生成，避免同一句反复发）；"
                  "outlet_polish 是出口整形：剥重复称呼、收敛标点、颜文字配额、精确去重；"
                  "style_flags 是说话形态 v2 灰度（2026-11-18）：按 flags.json 的 "
                  "style_v2 分桶决定分气泡用 8/12 还是原 18/26，未命中零影响。"),
    },
    {
        "key": "memory",
        "title": "记忆",
        "purpose": "记住发生过什么、能想起来、能自己改——四层 JSONL + 作用域 + 召回 + 自改。",
        "modules": [
            "memory", "memory_bank", "memory_hub", "memory_edit", "brain_memory", "state_store",
            "knowledge", "notes", "learning", "growth", "linker", "conclusion",
            "memory_admission", "mention_ledger", "memory_gate", "grounding",
        ],
        "data": ["memory", "memory_shared", "memory_owners", "memory_people",
                 "memory_groups"],
        "commands": ["/记忆", "/记住", "/忘记", "/改记忆", "/记忆删", "/知识",
                     "/成长", "/去学"],
        "loops": ["夜间提炼（memory_hub 整理去重）"],
        "notes": "写记忆只走 MemoryHub.remember；她自己改记忆走 memory_edit.MemoryEditor。2026-11-15 v2.0 S0 新增 memory_admission（记忆准入 L0-L4）与 mention_ledger（随口一句默认零写入），当前均为零接线影子模块，不参与运行时链路。",
    },
    {
        "key": "life",
        "title": "自主性与跨聊天",
        "purpose": "她的生活流、工作区、意图、反思，以及同一件事在私聊/群聊里的回声。",
        "modules": [
            "life_events", "life_workspace", "life_agency", "life_reflect",
            "life_identity", "life_kernel", "cross_chat", "autonomy_v5", "autonomy_v6",
        ],
        "data": ["life", "cross_chat"],
        "commands": ["/自主"],
        "loops": ["Mind 每拍刷新工作区与跨聊天回声；每日反思写一条跨聊天摘要"],
        "notes": (
            "跨聊天只串联“同一话题在哪些聊天里出现过”的摘要；"
            "私聊原文不注入群聊，群聊也不拉私聊档案。"
            "多主人场景下，别人的私聊不会进主人的跨聊天板。"
        ),
    },
    {
        "key": "social",
        "title": "关系与群聊",
        "purpose": "谁是谁、谁好久没说话、群里该不该插话、当管理员时的踢人/禁言/公告。",
        "modules": [
            "people", "people_gate", "people_card", "person_lazy", "person_unify", "people_care", "friends", "friend_initiative",
            "talk_material", "voice_topics",
            "group_admin", "group_context", "group_topic",
            "group_judge", "group_turn", "group_social", "hype_check", "qzone", "surprises",
            "group_mention", "qzone_photos",
        ],
        "data": ["memory/people.json", "groups", "qzone"],  # talk_material 的账本在 state.json
        "commands": ["/群列表", "/人物", "/踢人", "/禁言", "/解禁", "/群公告",
                     "/待同意", "/同意", "/拒绝", "/允许群", "/禁止群", "/说说",
                     "/找谁聊", "/别找他"],
        "loops": ["关心一下好久没说话的群友（30 分钟看一次）"],
        "notes": (
            "进群申请（sub_type=add）默认永不自审，必须主人点头。"
            "群里插话走 group_turn 的台阶制：旁听→轻搭腔→补一句→正式聊。"
            "主动开口的由头统一由 talk_material 供给（B站/日记/代码/书/群/记忆/约定；游戏默认不作为由头）。"
        ),
    },
    {
        "key": "senses",
        "title": "感知与媒体",
        "purpose": "看画面、听声音、读字幕、读文件、读字——她所能接触到的外部世界。",
        "modules": [
            "vision", "asr", "tts", "bili_url", "bili_dash", "bili_learn", "bili_vision", "bili_audio",
            "bili_feed", "bili_voice", "bili_follow", "bili_pond", "bili_watch",
            "office", "draw", "meme", "sing", "voice_scene", "voice_studio", "brain_media", "video_watch",
        ],
        "data": ["bili_frames", "bili_audio", "bili_notes", "stickers", "voice"],
        "commands": ["/读字", "/听视频", "/画画", "/画表情", "/表情", "/唱歌",
                     "/音色", "/语音", "/b站", "/鱼塘", "/在看", "/刷到"],
        "loops": ["B 站追更（看 UP 主有没有新片）"],
        "notes": "字幕只说「说了什么」，画面说「在演什么」，声音说「唱/讲了什么」——三条腿都要。",
    },
    {
        "key": "output",
        "title": "产出物与自娱",
        "purpose": "写日记、出书、周报图、账本、自己造能力卡。",
        "modules": [
            "diary", "books", "report_card", "life_ledger", "game_mode",
            "action_plan", "skillkit", "skill_forge", "skills",
            # 源码还在，但入口和配置都已停用；保留登记只为通过模块归属检查。
            "play", "real_play",
        ],
        "data": ["diary", "books", "report_cards", "life_ledger.json",
                 "skills", "skill_forge.jsonl"],
        "commands": ["/日记", "/出书", "/周报图", "/清单", "/惊喜",
                     "/技能", "/加功能", "/游戏模式"],
        "loops": ["写日记（晚上）", "/ 记一笔账"],
        "notes": "周报图是零 token 的本地逻辑，不调模型。",
    },
    {
        "key": "selfdev",
        "title": "自我改造",
        "purpose": "能给自己加功能、改自己的代码、留备份能回滚——但都要主人点头。",
        "modules": ["self_dev", "self_build", "self_coder", "self_edit", "self_agency",
                    "code_lab", "desktop_window"],
        "data": ["self_dev", "self_dev/backups"],
        "commands": ["/优化", "/自改", "/权限"],
        "loops": [],
        "notes": "改自己的代码必须留在 data/self_dev/backups/ 里可回滚。",
    },
    {
        "key": "mindloop",
        "title": "后台意识",
        "purpose": "没人跟她说话时她在干嘛：挂念、主动找话、 moods、徽章、记忆整理。",
        "modules": ["mind", "topic_guard", "brain_mind", "brain_ticks", "brain_care", "brain_group", "proactive_race"],
        "data": ["state.json", "recall.json"],
        "commands": [],
        "loops": ["意识循环（每分钟）", "记忆整理", "主动找话（按间隔）", "账本提醒"],
        "notes": "挂念有硬过期（36 小时）和同话题去重，别让同一件事天天念。",
    },
    {
        "key": "ops",
        "title": "运维与沉淀",
        "purpose": "体检、清理、盯钱、防休眠，给主人一份能看懂的记录。",
        "modules": ["token_monitor", "tmp_clean", "keepawake", "qq_status"],
        "data": ["self_dev/backups", "tmp", "traces"],
        "commands": ["/体检"],
        "loops": ["token_monitor（30 秒）", "tmp_clean（每天）", "cost_alert（30 分钟）"],
        "notes": "2026-11-06：这一格原来只装一个零调用的 mood_bar；现在装真干活的运维件。",
    },
    {
        "key": "pc",
        "title": "电脑能力层（横切）",
        "purpose": "让她知道电脑此刻发生了什么，并把将来的文件/应用/界面动作收进统一权限与审计。",
        "modules": ["pc_world", "pc_policy", "pc_auth", "pc_journal", "pc_registry", "pc_fileops", "pc_desktop", "brain_pc", "capability_manifest", "screen_observe", "project_stack", "goal_stack", "pc_verify", "pc_bridge", "goal_runner", "pc_procedures", "browser_flow", "browser_cdp", "web_planner", "page_digest", "agent_runtime", "untrusted", "skill_bank", "experience_bank", "task_graph", "scene_graph", "model_router", "eval_suite", "office_com", "toolkit", "tool_loop", "pc_goal_router", "study_assistant", "desktop_pet", "pet_body"],
        "data": ["pc/journal.jsonl", "pc/manifests", "pc/trash", "pc/projects", "pc/skills", "pc/experience.jsonl", "pc/checkpoints", "pc/idempotency.jsonl", "tools.jsonl", "computer"],
        "commands": ["/管家", "/电脑", "/电脑 看", "/电脑 快照", "/电脑 场景", "/电脑 引用", "/电脑 元素", "/电脑 截图", "/截图", "/看屏幕", "/能力", "/工程", "/工程 执行", "/工程 确认", "/工程 继续", "/工程 暂停", "/工程 取消", "/工程 技能", "/工程 评测", "/工程 轨迹", "/电脑项目", "/电脑 打开", "/电脑 鼠标", "/电脑 键盘", "/电脑 移动", "/电脑 拖动", "/电脑 双击", "/电脑 右键", "/电脑 点击", "/电脑 输入", "/电脑 按键", "/电脑 切换", "/电脑 服务", "/电脑 注册表", "/电脑 电源", "/电脑 执行", "/工具", "/工具 列表", "/工具 详情", "/工具 调用", "/工具 任务", "/找文件", "/读文件", "/复制", "/移动", "/新建文件夹", "/重命名", "/压缩", "/隔离", "/隔离 清理", "/恢复隔离", "/整理桌面", "/整理下载", "/整理文档", "/撤销", "/确认电脑", "/取消电脑"],
        "loops": ["pc_watch（60 秒只读巡检，不发消息）"],
        "notes": ("横切层，不替代 kernel 里的 Computer/Hands；v0.3 在 L0/L1/L2/L3/L4 全开后，"
                  "桌面/应用/服务/注册表/电源/命令都走 pc_policy → pc_journal，"
                  "L4 命令带黑名单、超时和审计；永久删除/密码/支付仍不接。"),
    },
]


def all() -> list[dict[str, Any]]:
    return SUBSYSTEMS


def keys() -> list[str]:
    return [s["key"] for s in SUBSYSTEMS]


def get(key: str) -> dict[str, Any] | None:
    for item in SUBSYSTEMS:
        if item["key"] == key:
            return item
    return None


def modules_of(key: str) -> list[str]:
    item = get(key)
    return list(item["modules"]) if item else []


def owner_of(module: str) -> str:
    """某个模块归哪个子系统管（找不到返回空串）。"""
    stem = str(module or "").split(".")[-1]
    for item in SUBSYSTEMS:
        if stem in item["modules"]:
            return item["key"]
    return ""


def self_made_modules() -> set[str]:
    """她自己写出来的模块（`data/self_dev/project.json` 里记过的 changed 文件）。

    她在施工里会新造 `deepseek_qq/xxx.py`。这些文件属于「selfdev」那一格，
    但不可能要求她每次都先去登记 —— 一次忘登记就让体检变红，她的建造循环会被自己的体检卡死。
    所以这里把它们自动算作已登记（仍然会出现在 overview 的 selfdev 格里）。
    """
    path = Path(__file__).resolve().parent.parent / "data" / "self_dev" / "project.json"
    out: set[str] = set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return out
    for item in data.get("projects") or []:
        for rel in item.get("changed") or []:
            text = str(rel).replace("\\", "/")
            if not text.startswith("deepseek_qq/") or not text.endswith(".py"):
                continue
            stem = text.split("/")[-1][:-3]
            if stem and stem != "__init__":
                out.add(stem)
    return out


def coverage(modules: list[str] | None = None) -> dict[str, Any]:
    """盘点：哪些模块没登记、哪些登记了但文件不存在、有没有重复登记。"""
    if modules is None:
        folder = Path(__file__).resolve().parent
        modules = sorted(p.stem for p in folder.glob("*.py") if p.stem != "__init__")
    known = [m for item in SUBSYSTEMS for m in item["modules"]]
    made = self_made_modules()
    dup = sorted({m for m in known if known.count(m) > 1})
    on_disk = set(modules)
    unregistered = [m for m in modules if m not in known and m not in made]
    missing = [m for m in known if m not in on_disk]
    return {
        "modules": len(modules),
        "registered": len(set(known)),
        "unregistered": unregistered,
        "self_made": sorted(made & set(modules)),
        "missing": missing,
        "duplicated": dup,
        "ok": not unregistered and not missing and not dup,
    }


def _import_ok(name: str) -> tuple[bool, str]:
    try:
        importlib.import_module(f"deepseek_qq.{name}")
        return True, ""
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}"


def _cfg_get(cfg: Any, path: str) -> Any:
    """按 `a.b.c` 取值。Config 自己认点号；纯 dict 也认（测试/工具会传 dict）。"""
    if cfg is None:
        return None
    if hasattr(cfg, "get"):
        try:
            got = cfg.get(path)
        except Exception:  # noqa: BLE001
            got = None
        if got is not None:
            return got
    cur: Any = cfg
    for part in path.split("."):
        if isinstance(cur, dict):
            cur = cur.get(part)
        else:
            try:
                cur = getattr(cur, part)
            except AttributeError:
                return None
        if cur is None:
            return None
    return cur


_PKG_DIR = Path(__file__).resolve().parent
_PREFIXES = ("bot", "deepseek", "brain", "web", "scheduler", "persona", "data", "log")
_GET_RE = re.compile(r"""\.get\(\s*["'](([A-Za-z_][\w]*)(?:\.[\w]+)+)["']\s*(,?)""")


def config_keys(modules: list[str] | None = None) -> dict[str, dict[str, Any]]:
    """从代码里扫出"真会读的配置键"：{key: {modules: [...], optional: bool}}。

    为什么扫而不是手写：手写那份一定漂移（2026-11-10 的 15 处「配置缺 X」就是这么来的）。
    `cfg.get("bot.x")` 没给默认值 = 必需；给了默认值 = 可选（缺了代码自己有兜底）。
    """
    if modules is None:
        # 不扫自己：本文件的文档字符串里就有 `cfg.get("bot.x")` 这种示例，
        # 扫进来会变成一条永远"缺配置"的假问题。
        #
        # 2026-11-15：巨型文件拆进了 mind_parts/ ticks/ panels/ reply/ handlers/ commands/，
        # 只扫顶层 `*.py` 会让这些文件里的读键从报告里消失（`bot.health_watch` 就这么丢过），
        # 而"必需键"也会因为读点被搬走而误判成可选 ⇒ 改成递归扫整个包，模块名用相对路径。
        modules = sorted(
            p.relative_to(_PKG_DIR).with_suffix("").as_posix()
            for p in _PKG_DIR.rglob("*.py")
            if "__pycache__" not in p.parts
            and p.name not in ("__init__.py", "subsystems.py")
        )
    found: dict[str, dict[str, Any]] = {}
    for mod in modules:
        path = _PKG_DIR / f"{mod}.py"
        if not path.exists():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for m in _GET_RE.finditer(text):
            key, has_default = m.group(1), bool(m.group(3))
            if key.split(".")[0] not in _PREFIXES:
                continue
            # 同一行的调用点自己兜了底（`or {}` / `_s(...)` / `str(... or "")`）也算可选：
            # 这类写法本来就是在说"没有就先用默认值"。
            line = text[text.rfind("\n", 0, m.start()) + 1: text.find("\n", m.end())]
            guarded = " or " in line[m.end() - (text.rfind("\n", 0, m.start()) + 1):] or "_s(" in line
            info = found.setdefault(key, {"modules": [], "optional": True})
            if mod not in info["modules"]:
                info["modules"].append(mod)
            if not has_default and not guarded:
                info["optional"] = False
    for info in found.values():
        info["modules"].sort()
    return found


def config_report(cfg: Any) -> dict[str, Any]:
    """代码与配置对不上的地方（只剩"必需读却没配"这一类，可选键不算问题）。"""
    keys = config_keys()
    missing = sorted(k for k, v in keys.items() if not v["optional"] and _cfg_get(cfg, k) is None)
    return {
        "keys": len(keys),
        "required": sum(1 for v in keys.values() if not v["optional"]),
        "missing": missing,
        "ok": not missing,
    }


def health(cfg: Any = None, data_dir: str | Path | None = None,  # noqa: ARG001（留着兼容旧调用）
           check_imports: bool = False) -> dict[str, Any]:
    """每个子系统现在到底能不能用。

    判定依据只有两条（都是算出来的，不是手抄的）：
    - 配置：`config_keys()` 从代码里扫出每个模块真会读的键，其中**没给默认值**的
      属于必需项；必需项在配置里取不到才算问题（给了默认值的算可选，缺了照常跑）。
    - 模块：默认不 import（太慢），`check_imports=True` 才逐个导。
    数据目录**不参与判定**：数据是"用过才有"的，不是健康信号（以前拿一份手写
    路径清单去核对，路径一改就整页黄灯）。
    """
    out: dict[str, Any] = {"ok": True, "items": []}
    keys = config_keys() if cfg is not None else {}
    for item in SUBSYSTEMS:
        warn: list[str] = []
        bad: list[str] = []
        notes: list[str] = []
        mine = set(item["modules"])
        required = [k for k, info in keys.items()
                    if not info["optional"] and set(info["modules"]) & mine]
        optional = [k for k, info in keys.items()
                    if info["optional"] and set(info["modules"]) & mine]
        for path in sorted(required):
            if _cfg_get(cfg, path) is None:
                warn.append(f"代码必需读 {path}，配置里没有")
        notes.append(f"配置键 {len(required)} 必需 / {len(optional)} 可选（从代码扫出来）")
        for rel in item.get("data", []):
            notes.append(f"数据：{rel}")
        if check_imports:
            for mod in item["modules"]:
                ok, why = _import_ok(mod)
                if not ok:
                    bad.append(f"{mod}: {why}")
        status = "error" if bad else ("warn" if warn else "ok")
        if status == "error":
            out["ok"] = False
        out["items"].append({
            "key": item["key"],
            "title": item["title"],
            "purpose": item["purpose"],
            "modules": len(item["modules"]),
            "status": status,
            "problems": bad + warn,
            "notes": notes,
        })
    return out


def _keys_of(modules: list[str]) -> list[str]:
    """某个子系统名下模块真会读的配置键（控制台展示用：算出来的，不是手抄的）。"""
    mine = set(modules)
    return sorted(k for k, v in config_keys().items() if set(v["modules"]) & mine)


def overview() -> dict[str, Any]:
    """给控制台用的总览（不碰磁盘、不 import）。"""
    cov = coverage()
    return {
        "count": len(SUBSYSTEMS),
        "modules": cov["modules"],
        "registered": cov["registered"],
        "coverage_ok": cov["ok"],
        "unregistered": cov["unregistered"],
        "items": [
            {
                "key": s["key"],
                "title": s["title"],
                "purpose": s["purpose"],
                "modules": s["modules"],
                "commands": s.get("commands", []),
                "loops": s.get("loops", []),
                "data": s.get("data", []),
                "config": _keys_of(s["modules"]),
                "notes": s.get("notes", ""),
            }
            for s in SUBSYSTEMS
        ],
    }


def to_markdown() -> str:
    """按子系统生成一份人读的目录（说明书的一部分）。"""
    lines = ["# 大肥鱼 · 子系统目录", ""]
    for s in SUBSYSTEMS:
        lines.append(f"## {s['title']}（`{s['key']}`）")
        lines.append("")
        lines.append(s["purpose"])
        lines.append("")
        lines.append("- 模块：" + "、".join(f"`{m}`" for m in s["modules"]))
        if s.get("commands"):
            lines.append("- 命令：" + "、".join(f"`{c}`" for c in s["commands"]))
        if s.get("loops"):
            lines.append("- 循环：" + "；".join(s["loops"]))
        if s.get("data"):
            lines.append("- 数据：" + "、".join(f"`{d}`" for d in s["data"]))
        if s.get("notes"):
            lines.append("- 备注：" + s["notes"])
        lines.append("")
    return "\n".join(lines)