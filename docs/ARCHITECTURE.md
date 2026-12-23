# 架构说明

## 总览

```
QQ 客户端 ⇄ NapCat（OneBot 11） ⇄ deepseek_qq（人格 / 记忆 / 自主性 / 回复）
                                              ⇄ DeepSeek API（或兼容上游）
                                              ⇄ 本地控制台（web/index.html + 8765 API）
                                              ⇄ 本地 data/（状态、记忆、日志）
```

系统核心是 `run.py` 拉起的 `BotServer`，由 `scheduler` 驱动若干 tick，处理来自 NapCat 的 HTTP 上报（`/onebot`）与本地控制台请求（`/api/*`）。

## 启动链路

1. `run.py` 读取 `config.json`（并用 `.env` 注入密钥）→ 构建 `Config`。
2. `load_persona` 载入 `persona.json`；`Store` 载入 `data/state.json` 及各类 JSONL 记忆/历史。
3. `Brain` 组装子系统（对话、记忆、人格、社交、感知、自我改造、后台意识、运维、电脑能力）。
4. `Server` 启动 HTTP 服务：OneBot 上报入口 + 控制台静态页 + `/api/*` 接口。
5. `Scheduler` 启动周期任务：主动消息、空间动态、记忆整理、反思、B 站学习、身体状态等。

## 核心子系统

| 子系统 | 主要模块 | 职责 |
| --- | --- | --- |
| 内核与接入 | `run.py` `server.py` `onebot.py` `brain.py` `brain_commands.py` | 配置加载、HTTP / OneBot 收发、主循环与命令分发 |
| 对话与回复 | `brain_reply.py` `reply/` `human_brain.py` `dialogue_planner.py` `continuity.py` | 意图判断、上下文拼装、语气与长度控制、分段发送 |
| 人格与说话 | `persona.py` `attitudes.py` `voice_guard.py` `behavior.py` `language.py` | 人格卡、称呼、情绪、说话风格与出口过滤 |
| 记忆 | `memory.py` `memory_bank.py` `memory_hub.py` `memory_parts/` `memory_admission.py` | 分层存储（事实/经历/日记/知识/置顶）、召回、准入与整理 |
| 自主性内核 | `life_kernel.py` `life_agency.py` `life_workspace.py` `life_events.py` `life_reflect.py` `life_identity.py` `self_agency.py` | 事件流、全局工作区、意图板（挂念）、反思与身份章节 |
| 后台意识 | `mind.py` `mind_parts/proactive.py` `mind_parts/reflect.py` `mind_parts/moments.py` `scheduler.py` | 念头生成、主动开口、QQ 空间、反思调度 |
| 关系与群聊 | `social_graph.py` `people.py` `group_turn.py` `group_judge.py` `group_admin.py` `handlers/` | 人物档案、群聊发言台阶、群管理、好友请求 |
| 感知与媒体 | `environment.py` `pc_sense.py` `media_parts/` `voice_*.py` `bili_*.py` | 环境/天气、截图与媒体、语音、B 站学习 |
| 产出物 | `diary.py` `draw.py` `pet_body.py` | 日记、画画、桌宠身体（可选） |
| 自我改造 | `self_dev.py` `self_coder.py` `self_build.py` `self_model.py` `project_book.py` | 自我模型、备份、改码、测试与重启（高风险，可关闭） |
| 电脑能力 | `pc_*.py` `browser_cdp.py` `pc_world.py` | 文件、桌面、浏览器操作（分层授权，默认最小权限） |
| 运维 | `health_watch.py` `disk_guard.py` `tmp_clean.py` `adaptive.py` `subsystems.py` | 健康监控、磁盘保护、配置自适应、子系统体检 |

## 自主性内核（v5+）简述

- **事件流**（`life_events.py`）：每轮消息、主动动作、工具结果、反思都记为事件。
- **工作区**（`life_workspace.py`）：把当前最重要的感知/情绪/目标压缩成少数槽位，喂给提示词。
- **意图板**（`life_agency.py`）：记录「挂念 / 接下来想做的事」；支持去重合并、状态流转（proposed → active → waiting → done/dropped/expired）、冷却与按人隔离。
- **反思**（`life_reflect.py`）：把经历沉淀成信念、教训、未决问题。
- **身份**（`life_identity.py`）：稳定身份章节 + 关系/偏好，避免人格漂移。
- `self_agency.py` 是旧接口的兼容适配层，读写统一落在 `LifeAgency` 的意图板上。

## 数据目录

运行时数据默认在 `data/`（已在 `.gitignore` 中）：

| 路径 | 内容 |
| --- | --- |
| `data/state.json` | 即时状态（情绪、精力、关系、任务、配置覆盖等） |
| `data/memory/` | 主人记忆主库（facts / episodes / knowledge / journal / core / profile） |
| `data/memory_shared/` | 公共记忆（群聊摘要、跨作用域事实） |
| `data/memory_owners/<qq>/` | 其他主人各自独立的记忆库 |
| `data/memory_people/<qq>/` | 群友/好友个人档案 |
| `data/memory_groups/<gid>/` | 群档案与群摘要 |
| `data/history/` | 私聊/群聊历史流水 |
| `data/traces/` | 回合追踪（调试用） |
| `data/logs/` / `logs/` | 运行日志 |

## 扩展建议

- **新增触发行为**：在 `ticks/` 或 `mind_parts/` 增加模块，并在 `ticks_table.py` / `scheduler.py` 注册。
- **新增命令**：在 `brain_commands.py` 的 `COMMANDS` 与处理函数中添加。
- **新增控制台接口**：在 `server.py` / `web_routes.py` 注册路由，并在 `web/index.html` 添加视图。
- **新增记忆类型**：在 `memory_parts/` 定义并接入 `memory_hub.py` 的读取/召回路径。