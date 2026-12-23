"""第 6 批：`web/` 包 + 路由表。

以前 `server.py` 里 `_extra_get()` 是一条 60 多行的 `if/elif path == "/api/x": self._y(query)` 长链，
新加一个接口要同时改三处（`EXTRA_GET` 元组、`_extra_get` 分支、前端 `api()` 调用），漏一处就 404 且不报错。

现在：**一张表**是唯一真相 —— `ROUTES[path] = Route(method, group, desc, uses_query)`；
`dispatch(handler, path, query)` 负责调用；`match()` 给自检用；
`panel()` 给「接口一览」面板和 `tools/web_audit_routes.py`。

规矩：新接口只在这里加一行，`_extra_get` 不用再动。
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

GROUPS = {
    "core": "核心状态",
    "brain": "大脑与意识",
    "memory": "记忆",
    "media": "感官与媒体",
    "social": "社交与群",
    "money": "钱与健康",
    "ops": "运维与工具",
}


@dataclass(frozen=True)
class Route:
    handler: str          # `Handler` 上的方法名
    group: str = "ops"    # 分组（面板/审计用）
    desc: str = ""        # 一句话说明
    uses_query: bool = True  # 要不要把 query 传进去

    def call(self, handler, query: str) -> None:
        fn = getattr(handler, self.handler)
        if self.uses_query:
            fn(query)
        else:
            fn()


ROUTES: dict[str, Route] = {}


def _add(path: str, handler: str, group: str, desc: str, uses_query: bool = True) -> None:
    ROUTES[path] = Route(handler=handler, group=group, desc=desc, uses_query=uses_query)


# ── 核心状态 ──────────────────────────────────────────────────────────────
_add("/api/routes", "_routes_panel", "core", "接口一览（这张表自己）", False)
_add("/api/version", "_version_panel", "core", "前端指纹（判断该不该刷新）", False)
_add("/api/ping", "_ping_panel", "core", "轻量探活（面板连不上横幅靠它）", False)
_add("/api/status", "_status_panel", "core", "后端总体状态", False)
_add("/api/sticker/file", "_sticker_file", "media", "取一张表情包原图", True)
_add("/api/state", "_state_panel", "core", "state.json 的户口总览", False)
_add("/api/errors", "_errors_panel", "core", "最近在悄悄出错的地方", False)
_add("/api/health", "_health_panel", "core", "上游额度与巡检", False)
_add("/api/health/quality", "_quality_panel", "core", "近 24 小时说话质量卡（说了/没说/漏账）", False)
_add("/api/smoke", "_smoke_panel", "core", "最近一次端到端冒烟结果", False)
_add("/api/act", "_act_panel", "core", "她干过什么 + 动作额度")
_add("/api/project", "_project_panel", "core", "手上这个项目做到哪了", False)
_add("/api/pc/jobs", "_pc_jobs_panel", "core", "电脑自动任务时间线", True)
_add("/api/pc/skills", "_pc_skills_panel", "core", "程序性技能库", False)
_add("/api/pc/eval", "_pc_eval_panel", "core", "端到端门禁评测", True)
_add("/api/tools", "_tools_panel", "core", "真实工具链清单", False)
_add("/api/owners", "_owners_panel", "core", "两位主人的称呼与权重", False)
_add("/api/prompt-blocks", "_prompt_blocks_panel", "core", "提示词 21 块的配额与占用", False)

# ── 大脑与意识 ────────────────────────────────────────────────────────────
_add("/api/traces", "_traces", "brain", "回合回放列表")
_add("/api/trace", "_trace", "brain", "单回合详情")
_add("/api/subsystems", "_subsystems_panel", "brain", "子系统体检")
_add("/api/scheduler", "_scheduler_panel", "brain", "调度任务表", False)
_add("/api/eq", "_eq_panel", "brain", "读空气与策略")
_add("/api/group-turn", "_group_turn_panel", "brain", "群聊台阶")
_add("/api/voice-scene", "_voice_scene", "brain", "什么时候用嘴说", False)
_add("/api/friend-initiative", "_friend_initiative_panel", "brain", "她自己找谁聊")
_add("/api/talk-material", "_talk_material_panel", "brain", "主动开口的由头")

# ── 记忆 ──────────────────────────────────────────────────────────────────
_add("/api/diary", "_diary", "memory", "日记")
_add("/api/ledger", "_ledger", "memory", "约定账本", False)
_add("/api/capabilities", "_capabilities", "memory", "她能做什么", False)
_add("/api/message-search", "_message_search", "memory", "翻聊天记录")
_add("/api/social", "_social_panel", "memory", "共享人物图")
_add("/api/group-trace", "_group_trace", "memory", "她在群里像不像机器")

# ── 感官与媒体 ────────────────────────────────────────────────────────────
_add("/api/video", "_video_panel", "media", "她怎么看视频", False)
_add("/api/bili/notes", "_bili_notes", "media", "B 站笔记")
_add("/api/bili/note", "_bili_note", "media", "单条笔记")
_add("/api/bili/follows", "_bili_follows", "media", "追更的 UP", False)
_add("/api/bili/audio", "_bili_audio", "media", "听的音轨")
_add("/api/draw", "_draw_api", "media", "画画")
_add("/api/drawings", "_drawings", "media", "画过的图")
_add("/api/report-card", "_report_card_api", "media", "周报图")
_add("/api/report-cards", "_report_cards", "media", "周报图历史")
_add("/api/play", "_play_panel", "media", "自己玩的小游戏")

# ── 钱与运维 ──────────────────────────────────────────────────────────────
_add("/api/cost", "_cost_panel", "money", "花了多少、缓存命中")
_add("/api/log", "_log_tail", "ops", "日志尾巴")



# ── 从 server.py 老 if/elif 链搬过来的（2026-11-15，一张表才算唯一真相） ──
_add("/api/memory", "_memory", "memory", "记忆总览", True)
_add("/api/people", "_people", "memory", "认识的人", False)
_add("/api/important-people", "_important_people", "memory", "重要的人", False)
_add("/api/usage", "_usage", "money", "用量", False)
_add("/api/comfort", "_comfort", "core", "哄人记录", False)
_add("/api/systems", "_systems", "core", "子系统清单", False)
_add("/api/curriculum", "_curriculum", "core", "课表", True)
_add("/api/stickers", "_stickers", "media", "表情包", False)
_add("/api/pond", "_pond", "media", "鱼塘", False)
_add("/api/pond/report", "_pond_report", "media", "鱼塘日报", False)
_add("/api/bili-voice", "_bili_voice", "media", "用嘴分享 B 站的内容", False)
_add("/api/linker", "_linker", "core", "记忆连边", False)
_add("/api/bili-feed", "_bili_feed", "media", "B 站推荐流", False)
_add("/api/outbox", "_outbox", "core", "发件队列", False)
_add("/api/diag", "_diag", "core", "自诊断", False)
_add("/api/wiring", "_wiring", "core", "接线检查", False)
_add("/api/growth", "_growth", "money", "成长记录", False)
_add("/api/pond/tools", "_pond_tools", "media", "鱼塘里的工具", False)
_add("/api/memory/bank", "_memory_bank", "memory", "记忆库统计", True)
_add("/api/voice", "_voice", "media", "声音与 TTS", False)
_add("/api/game-mode", "_game_mode", "money", "陪玩模式", False)
_add("/api/pet", "_pet_presence", "core", "桌宠身体", False)
_add("/api/tasks", "_tasks", "core", "后台任务", False)
_add("/api/task", "_task", "core", "单个任务", True)
_add("/api/proxies", "_proxies", "core", "中转与代理", False)
_add("/api/permissions", "_permissions", "core", "权限名单", False)
_add("/api/groups", "_groups", "social", "群列表", False)
_add("/api/self-edit", "_self_edits", "core", "改自己的记录", True)
_add("/api/knowledge", "_knowledge", "core", "常识库", True)
_add("/api/other-chat", "_other_chat", "social", "别人的私聊", False)
_add("/api/friend-plans", "_friend_plans", "social", "约好友的计划", False)
_add("/api/blocked-bots", "_blocked_bots", "social", "屏蔽掉的机器人", False)
_add("/api/attitudes", "_attitudes", "social", "她对人的态度记录", False)
_add("/api/conversations", "_conversations", "social", "对话列表", False)
_add("/api/conversation", "_conversation", "social", "单段对话", True)
_add("/api/group-social", "_group_social", "social", "群里的社交关系", False)
_add("/api/qzone", "_qzone", "social", "她的说说", False)
_add("/api/model", "_model", "core", "对话模型", False)
_add("/api/brain-model", "_brain_model", "brain", "脑子用哪个模型", False)
_add("/api/memory/timeline", "_memory_timeline", "memory", "记忆时间线", True)
_add("/api/memory/hub", "_memory_hub", "memory", "分层记忆", True)
_add("/api/mind", "_mind", "brain", "她心里在想什么", False)
_add("/api/life", "_life", "brain", "自主性内核：事件/工作区/意图/反思", False)
_add("/api/cross-chat", "_cross_chat", "brain", "跨聊天串联：同一话题在私聊/群聊里的回声", False)
_add("/api/self-dev", "_self_dev", "core", "自我开发", False)
_add("/api/code-health", "_code_health", "core", "代码体检", False)
_add("/api/config/schema", "_config_schema", "core", "配置项说明", False)
_add("/api/self-dev/progress", "_self_dev_progress_panel", "core", "自我开发到哪一步", False)
_add("/api/history", "_history", "core", "最近的对话")
_add("/api/memory/search", "_memory_search_panel", "memory", "按关键词翻记忆")
_add("/api/persona", "_persona_panel", "core", "当前人设", False)
_add("/api/skills", "_skills_panel", "core", "她能做什么", False)
_add("/api/token-guard", "_token_guard_panel", "money", "token 闸状态", False)


# 老链里受鉴权保护的那些路径（鉴权不是路由，原样留着）
GET_PATHS = frozenset((
    "/api/ping",
    "/api/status",
    "/api/sticker/file",
    "/api/history",
    "/api/memory",
    "/api/persona",
    "/api/memory/search",
    "/api/people",
    "/api/important-people",
    "/api/usage",
    "/api/comfort",
    "/api/systems",
    "/api/curriculum",
    "/api/token-guard",
    "/api/stickers",
    "/api/pond",
    "/api/pond/report",
    "/api/pond/tools",
    "/api/bili-voice",
    "/api/bili-feed",
    "/api/outbox",
    "/api/diag",
    "/api/wiring",
    "/api/growth",
    "/api/linker",
    "/api/memory/bank",
    "/api/voice",
    "/api/game-mode",
    "/api/tasks",
    "/api/task",
    "/api/proxies",
    "/api/permissions",
    "/api/groups",
    "/api/self-edit",
    "/api/knowledge",
    "/api/skills",
    "/api/other-chat",
    "/api/friend-plans",
    "/api/blocked-bots",
    "/api/attitudes",
    "/api/conversations",
    "/api/conversation",
    "/api/group-social",
    "/api/qzone",
    "/api/model",
    "/api/brain-model",
    "/api/scheduler",
    "/api/memory/timeline",
    "/api/memory/hub",
    "/api/mind",
    "/api/life",
    "/api/self-dev",
    "/api/self-dev/progress",
    "/api/code-health",
    "/api/config/schema",
))


def match(path: str) -> Route | None:
    return ROUTES.get(str(path or "").strip())


def dispatch(handler, path: str, query: str) -> bool:
    """表里有的就调、返回 True；没有返回 False（交给调用方继续判）。"""
    route = match(path)
    if route is None:
        return False
    route.call(handler, query)
    return True


def server_routes() -> list[str]:
    """server.py / web_routes.py 里真用到的全部 /api 路径（含没登记进 ROUTES 的）。

    2026-11-15：从正则改成 AST 取字符串常量。正则会把注释和模块文档里举例的
    `"/api/x"` 也当成真路由，于是体检面板永远在报"有个接口没进表"。
    """
    import ast

    pkg = Path(__file__).resolve().parent
    paths: set[str] = set()
    for name in ("server.py", "web_routes.py"):
        try:
            tree = ast.parse((pkg / name).read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        doc_nodes = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body = getattr(node, "body", None) or []
                if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
                    doc_nodes.add(id(body[0].value))     # 文档字符串不算
        for node in ast.walk(tree):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            if id(node) in doc_nodes:
                continue
            text = node.value
            clean = text.rstrip("/")
            if clean.startswith("/api/") and clean != "/api":   # "/api/xxx"，不是裸前缀
                paths.add(clean)
    return sorted(paths)


def post_inline_paths() -> list[str]:
    """`do_POST` 里还留在 if/elif 链上的路径（2026-11-15 冻结 41 条，见 tools/post_ratchet.py）。"""
    import re as _re

    code = (Path(__file__).resolve().parent / "server.py").read_text(encoding="utf-8", errors="replace")
    body = code[code.index("def do_POST"):]
    return sorted(set(_re.findall(r'path == "(/api/[^"]+)"', body)))


def panel() -> dict:
    rows = [
        {
            "path": path,
            "handler": r.handler,
            "group": r.group,
            "group_label": GROUPS.get(r.group, r.group),
            "desc": r.desc,
            "uses_query": r.uses_query,
            "in_table": True,
        }
        for path, r in sorted(ROUTES.items(), key=lambda kv: (kv[1].group, kv[0]))
    ]
    known = set(ROUTES)
    extra = [x for x in server_routes() if x not in known]
    rows += [
        {
            "path": path,
            "handler": "—",
            "group": "other",
            "group_label": "未登记（server 里直接处理）",
            "desc": "路由表里没有它，直接在 server.py 里判定",
            "uses_query": False,
            "in_table": False,
        }
        for path in extra
    ]
    counts: dict[str, int] = {}
    for r in ROUTES.values():
        counts[r.group] = counts.get(r.group, 0) + 1
    if extra:
        counts["other"] = len(extra)
    groups = [{"group": g, "label": GROUPS.get(g, g) if g != "other" else "未登记", "count": counts.get(g, 0)}
              for g in GROUPS if counts.get(g)]
    if extra:
        groups.append({"group": "other", "label": "未登记", "count": len(extra)})
    inline_post = post_inline_paths()
    return {
        "ok": True,
        "total": len(rows),
        "in_table": len(ROUTES),
        "post_inline": len(inline_post),
        "post_inline_paths": inline_post,
        "groups": groups,
        "routes": rows,
    }

