<p align="center">
  <img src="docs/assets/banner.jpg" alt="大肥鱼 · DeepSeek × QQ" width="100%">
</p>

<p align="center">
  <a href="https://github.com/liangyufan22/dafeiyu/actions/workflows/tests.yml"><img src="https://github.com/liangyufan22/dafeiyu/actions/workflows/tests.yml/badge.svg?branch=main" alt="tests"></a>
  <img src="https://img.shields.io/badge/python-3.9%2B-blue.svg" alt="python 3.9+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green.svg" alt="MIT License"></a>
  <img src="https://img.shields.io/badge/tests-247%20passed-brightgreen.svg" alt="247 tests">
  <img src="https://img.shields.io/badge/PRs-welcome-ff69b4.svg" alt="PRs welcome">
</p>

# 大肥鱼 · DeepSeek × QQ

> 一个住在 QQ 里的独立人格聊天机器人：**DeepSeek 当脑子，QQ 当嘴**。它有 34 字段人格、情绪与生活状态、分层长期记忆、人物与群档案、自主性内核与挂念、主动消息、QQ 空间动态、群聊接梗与群管理、联网搜索 / 看视频 / 识图 / 画图 / 语音、B 站追更学习、桌宠与电脑操作、MCP、本地控制台和隐私打码；默认人格开箱即用，危险能力默认关闭。

本仓库是整理后的可公开版本：不含作者的真实聊天记录、QQ 号、密钥、个人记忆和运行时数据。仓库自带默认大肥鱼人格 `persona.json`，`config.example.json` / `persona.example.json` 可直接拿来改。

**开箱即用的完整度**：649 个跟踪文件 · 291 个 Python 模块 · 247 个回归测试全绿 · 默认大肥鱼人格（34 个字段）· 14 张能力卡 · 一份 1.8 万字大白话说明书 · 31 篇功能单独介绍 + 14 篇能力卡单独文档。

**每项功能的单独介绍**：[docs/features/](docs/features/README.md)（31 篇功能说明 + 14 张能力卡单独文档，逐项讲清用法、配置、相关文件与注意事项）。

## 界面预览

<table>
<tr>
<td width="50%"><b>控制台 · 概览</b><br><img src="docs/assets/console-overview.png" alt="控制台概览"></td>
<td width="50%"><b>控制台 · 人格</b><br><img src="docs/assets/console-persona.png" alt="控制台人格"></td>
</tr>
</table>

> 上图为本地离线 mock 模式启动后的真实界面截图（不连接 QQ / DeepSeek 也能打开控制台）。

## 功能全览

### 人格与表达

- **34 字段人格卡**：姓名/身份/年龄/性格/口头禅/禁语/说话节奏/示例句/价值观/底线/背景故事/与主人的关系/称呼/默认心情/喜好/家人朋友/预设记忆碎片等；默认「大肥鱼」人格 `persona.json` 开箱即用，控制台可视化修改，`persona.example.json` 可一键重置。
- **像人一样说话**：分段气泡、打字延迟 / 已读延迟、颜文字与表情包、戳一戳回应、QQ 签名；可选去 AI 味、高情商聊天、说人话、台词自然化、交付前自查。
- **状态与情绪**：心情、态度、精力、压力、社交电量、关系深度、作息与睡眠；支持生气、安慰、游戏模式等状态。
- **人格稳定**：身份章节、关系与偏好、说话风格护栏，避免聊久了人格漂移。

### 记忆系统

- **分层长期记忆**：事实 `facts`、经历 `episodes`、知识 `knowledge`、日记 `journal`、置顶 `core`、人物档案 `profile`、群摘要与公共记忆；自动整理、准入、召回、巩固、记忆回放与遗忘。
- **记忆隔离**：主人 / 其他主人 / 好友 / 群友 / 群 / 公共记忆各自独立；支持多主人、多好友、多群各自空间。
- **人物档案与社交图谱**：自动从聊天提炼群友/好友画像、关系、偏好和近期状态，记住谁是谁。
- **手动管理**：`/memory`、`/remember`、`/forget`、`/profile`、`/journal`、`/记忆删` 等命令，以及控制台翻记忆、改档案、看日记。

### 自主性与生活感

- **自主性内核 v5+**：事件流、全局工作区、意图板（挂念 / 想做的事：去重合并、状态流转、冷却、按人隔离）、结构化反思（信念 / 教训 / 未决问题）、稳定身份章节。
- **生活系统**：作息与睡眠、精力 / 压力 / 社交电量自动恢复、驱力（好奇 / 表达 / 休息等）、生活账本、阅读与找书、好奇心、每日回顾 / 周报。
- **主动消息**：结合空闲时间、关系深度、情绪和挂念决定是否开口；支持每日上限、最小间隔、安静时段、未回复退避、补回错过消息；默认只对主人主动，对外主动默认关闭。
- **主动内容**：主动关心、惊喜、分享、主动发 QQ 空间动态、主动找你聊天（均可配置 / 关闭）。

### 聊天、群聊与内容

- **私聊与群聊**：NapCat / OneBot 11 接入；群里 @ 或叫名字触发，支持群白名单、回复概率、冷却、每小时 / 每日限额、防刷屏、台阶式发言、话题去重、群聊接梗。
- **群管理与边界**：踢人、禁言、解禁、群公告、撤回；好友请求 / 群邀请自动处理、Bot 识别与拦截、防 @ 错人、群黑名单、主人权限校验。
- **常用命令**：`/help` `/status` `/whoami` `/memory` `/remember` `/forget` `/profile` `/journal` `/mute` `/unmute` `/proactive` `/moment` `/qzone` `/concerns` `/技能` `/权限` `/体检` `/查` `/画画` `/语音`，以及群管理 `/踢人` `/禁言` `/解禁` `/群公告` `/撤回`。
- **实用工具**：联网搜索、查资料、天气与带伞提醒、计算 / 单位换算 / 节假日 / 汇率、本地知识库、梗百科、读文件、Office 文档（Word / Excel / PPT / PDF）、看视频（抽帧 + 音频理解）、识图 / OCR、画图、表情包。
- **QQ 空间**：定时写动态（默认 21:30）、每日最多 3 条、自动配图 / 看图、质量闸门、相似去重与改写、浏览好友 / 自己的空间动态（按配置开启）、通知主人。
- **语音**：TTS 语音回复、群语音、ASR 听语音、声音克隆 / 唱歌（可选依赖，默认关闭）。
- **B 站**：追更、学习、笔记、鱼塘、视频理解与语音分享（可选，默认关闭）。

### 能力卡（14 张，`skills/`）

- **内置 14 张**：B站追更、写日记、高情商聊天、说人话、梗百科、约定与纪念日、天气带伞提醒、镜头设计、内容规划、提示词打磨、交付前自查、台词自然化、故事骨架、操作电脑。
- **声明式机制**：每张卡一个 `skill.json`，支持关键词触发、场景限定（私聊 / 群聊等）、提示词装配、工具声明、版本、开关与自检；加技能不用改主代码，也可在控制台开关。

### 本地控制台

- **单页 Web 面板**：无构建依赖，口令登录，只监听 `127.0.0.1`；可看状态 / 概览、最近对话、人格编辑、记忆 / 档案 / 日记、社交与群聊、能力卡、试聊、发动态 / 看动态、静音 / 取消、体检 / 错误 / 日志、调度任务、电脑任务时间线、B 站笔记、画画和表情包等产出物。
- **离线预览**：`python run.py --mock-llm --no-scheduler` 不接 QQ / API 也能打开控制台。

### 可选扩展与自动化

- **电脑操作**：`bot.pc` 分 L1–L4 权限，覆盖文件、桌面、Shell、浏览器 CDP；开源默认只开 L1 只读。
- **自我改造**：`self_dev` / `self_edit` / `self_build` / `self_extension` 默认全关；开启后支持备份、改码、测试与重启（高风险）。
- **桌宠 / 身体**：桌面宠物、想法 / 活动展示、键鼠互动；默认关闭，只保留只读 / 陪伴能力。
- **MCP**：外部工具接入（默认关闭，本机路径已清空）。
- **后台自动化**：主动消息、空间动态、记忆整理、反思、日记、健康监控、磁盘保护、临时文件清理、Token 预算与守护、自适应配置、故障安全兜底、调度任务。

### 安全与隐私

- **最小权限默认**：危险能力、自我改造、对外主动社交默认关闭；`proactive.to` 默认 `primary`。
- **隐私保护**：对外发言自动拦截 / 打码真实姓名、手机号、住址等；出口过滤、语音护栏、隐私红队 / 守卫工具。
- **本地数据**：聊天记录、记忆、日志、状态全部在本地 `data/`；`.env` 与 `config.json` 不入库；公开仓库不带真实账号、聊天记录、记忆与密钥。

### 工程化与部署

- **技术栈**：Python 3.9+，核心仅标准库；DeepSeek 或任意 OpenAI 兼容上游，支持备用模型、思考模式与推理强度。
- **质量保障**：291 个 Python 模块、14 张能力卡、247 个回归测试、GitHub Actions CI 全绿；带 `--check` 体检、`--send` / `--moment` 测试入口。
- **开箱即用**：默认人格 `persona.json`、配置模板 `config.example.json`、密钥模板 `.env.example`、大白话说明书、MIT License、Windows / Linux / macOS 可跑。

## 为什么值得看

| 常见 QQ 机器人 | 大肥鱼 |
|---|---|
| 一条提示词 + 调接口 | 完整的分层记忆、自主性内核、反思、目标与生活状态 |
| 固定人设话术 | 34 字段人格卡 + 说话节奏 + 情绪/态度漂移 + 边界与隐私过滤 |
| 只会被动回复 | 有主动消息、QQ 空间、群聊社交、挂念意图板 |
| 黑盒配置 | 本地单页控制台，能看对话、改人格、翻记忆、体检、看状态 |
| 缺少工程化 | 247 个回归测试 + GitHub Actions CI 全绿 + 安全审计/隐私红队工具 |

## 目录结构

```
.
├── run.py                     # 启动入口（机器人 + 控制台）
├── start.bat / start.ps1      # Windows 快捷启动
├── deepseek_qq/               # 核心代码包（291 个 Python 模块）
│   ├── brain*.py              # 主循环 / 回复 / 命令 / 后台任务
│   ├── mind*.py               # 念头、主动消息、反思、动态
│   ├── memory*.py             # 分层记忆与检索
│   ├── life_*.py              # 自主性内核（v5+）：工作区/意图板/反思/身份
│   ├── self_*.py              # 自我模型与自我改造（可选，默认关闭更安全）
│   ├── panels/  handlers/     # 控制台 API 与消息处理器
│   └── ...
├── web/index.html             # 本地控制台前端（单文件，无构建依赖）
├── skills/                    # 内置能力卡（14 张）
├── tests/                     # 247 个回归测试
├── tools/                     # 可选运维 / 审计 / 测试脚本
├── docs/                      # 架构、配置、安全说明、开源版说明书、截图横幅
├── config.example.json        # 配置模板（复制为 config.json）
├── persona.json               # 默认大肥鱼人格（开箱即用）
├── persona.example.json       # 人格模板备份（重置/对比用）
├── .env.example               # 密钥模板（复制为 .env）
└── requirements.txt           # 可选依赖
```

## 快速开始

### 0. 准备

- Windows 10/11 或 Linux / macOS，Python **3.9+**（核心只依赖标准库）
- 一个 **QQ 小号**（第三方协议有风控风险，不要用主号）
- 一个 DeepSeek API Key（或兼容 OpenAI 格式的上游）

### 1. 安装 NapCat（OneBot 11 适配器）

1. 从 [NapCatQQ Releases](https://github.com/NapNeko/NapCatQQ/releases) 下载安装并登录 QQ 小号。
2. 打开 NapCat WebUI（默认 `http://127.0.0.1:6099`）。
3. 在「网络配置」中新建两个配置：
   - **HTTP 服务器**：`127.0.0.1:3000`，Token 自行设置（例如 `change-me-onebot-token`）
   - **HTTP 上报**：`http://127.0.0.1:8765/onebot`，Secret 自行设置，消息格式 `array`

### 2. 配置

```bash
cp .env.example .env
cp config.example.json config.json
# persona.json 已自带默认大肥鱼人格；想重置时再 cp persona.example.json persona.json
```

编辑 `.env`，至少填好：

```dotenv
DEEPSEEK_API_KEY=sk-...
QQBOT_ACCESS_TOKEN=你的 OneBot Token
QQBOT_WEBHOOK_SECRET=你的上报 Secret
QQBOT_OWNER_QQ=你的 QQ 号
QQBOT_OWNER_NAME=她怎么叫你
QQBOT_DASHBOARD_TOKEN=控制台口令
```

`config.json` 里还可以调整：`bot.owners`（多主人）、`bot.owner_profiles`（称呼/权限）、
`bot.privacy.terms`（对外要打码的词）、`bot.proactive`（主动消息）、`bot.moments`（QQ 动态）等。
详见 [docs/CONFIGURATION.md](docs/CONFIGURATION.md)。

> `.env`、`config.json` 已加入 `.gitignore`，**不要提交到仓库**；`persona.json` 自带默认大肥鱼人格，改成个人版本后提交前注意脱敏。

### 3. 启动

```bash
python run.py
# 或 Windows 双击 start.bat
```

检查环境：

```bash
python run.py --check      # 配置 / DeepSeek / OneBot 体检
```

启动后打开 `http://127.0.0.1:8765/`，输入 `QQBOT_DASHBOARD_TOKEN` 即可进入控制台。

没有 API Key / 不想连 QQ 也可以先看界面（离线 mock）：

```bash
python run.py --mock-llm --no-scheduler
```

### 可选依赖

核心运行时只需要 Python 标准库；需要截屏 / Office 文档 / 语音 / 浏览器自动化等能力时再安装：

```bash
pip install -r requirements.txt
```

## 安全与隐私

- **权限最小化**：开源模板默认关闭或收紧危险能力；如需开启自我改代码 / 桌面操作 / 电脑文件访问，请先阅读 [docs/SECURITY.md](docs/SECURITY.md)。
- **数据本地化**：聊天记录、记忆、日志、状态全部在本地 `data/`，仓库不会带上它们。
- **只对主人主动**：`bot.proactive.to` 默认 `primary`；好友/群主动相关开关默认关闭。
- **对外打码**：`bot.privacy` 会阻止机器人把你的真实姓名、手机号、住址等说给外人听。
- **风控提醒**：QQ 机器人属于非官方协议，存在账号受限风险，请使用小号并自行评估。

## 测试

```bash
python tools/run_all_tests.py
```

目前 247 个测试全部通过；GitHub Actions 在 Windows runner 上自动安装 `requirements.txt`、编译检查并跑全量回归。测试使用临时目录，不需要连接真实 QQ / DeepSeek。

## 文档

- [docs/开源版说明书.md](docs/开源版说明书.md)：从零开始的大白话使用说明书（安装 / 配置 / 使用 / 改人格 / 记忆 / 排错）
- [docs/features/](docs/features/README.md)：每项功能一篇单独介绍（31 篇功能说明 + 14 张能力卡单独文档）
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)：运行流程、模块地图、记忆与自主性内核
- [docs/CONFIGURATION.md](docs/CONFIGURATION.md)：配置项与环境变量说明
- [docs/SECURITY.md](docs/SECURITY.md)：权限边界、隐私策略与安全部署建议

## 参与贡献

欢迎 Issue / PR：新人格、新能力卡、记忆策略、群聊规则、文档翻译都可以。
提交前请先跑：

```bash
python -m compileall -q deepseek_qq tests tools
python tools/run_all_tests.py
```

## English TL;DR

**Dafeiyu (大肥鱼)** is a self-hosted, persona-driven QQ chatbot powered by DeepSeek (or any OpenAI-compatible LLM) and OneBot 11 / NapCat. It ships with a rich 34-field persona, layered long-term memory, per-owner / per-person / per-group memory isolation, an autonomous "life kernel" (events, workspace, intent board, reflection, identity), proactive messages, QZone moments (≤3/day), group chat etiquette and moderation, web search / weather / calculator / video / vision / OCR / Office / drawing / stickers / voice, Bilibili learning, desktop pet / computer control / MCP / self-evolution (optional, off by default), a local single-page web console, privacy guards, 14 declarative skill cards, and **247 passing regression tests** on GitHub Actions.

Quick start: copy `.env.example` → `.env`, `config.example.json` → `config.json`, fill in your keys, run `python run.py` (or `python run.py --mock-llm --no-scheduler` to preview the local console offline). Full beginner-friendly guide: [`docs/开源版说明书.md`](docs/开源版说明书.md).

## 致谢与声明

- 本项目以 MIT License 开源，详见 [LICENSE](LICENSE)。
- 人格示例「大肥鱼」为原创角色设定，示例中的姓名、学校、城市、家庭均为虚构占位。
- 第三方组件（NapCatQQ、DeepSeek API 等）遵循各自协议，与本项目无隶属关系。
- 请遵守所在地法律法规与平台服务条款，不要将本项目用于骚扰、诈骗、冒充他人或批量营销。