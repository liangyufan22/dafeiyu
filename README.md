# 大肥鱼 · DeepSeek × QQ

一个住在 QQ 里的独立人格聊天机器人：**DeepSeek 当脑子，QQ 当嘴**，有长期记忆、情绪、主动开口、群聊社交、QQ 空间动态和本地控制台。

> 本仓库是整理后的可公开版本：不含作者的真实聊天记录、QQ 号、密钥、个人记忆和运行时数据。仓库自带默认大肥鱼人格 `persona.json`，`config.example.json` / `persona.example.json` 可直接拿来改。

## 功能概览

- **独立人格**：有自己的脾气、审美、底线和情绪，会顶嘴、会敷衍、会记住你随口说过的事。
- **长期记忆**：档案 / 事实 / 经历 / 日记 / 置顶记忆分层存储，聊完自动归档；支持多主人、多好友、多群各自独立记忆空间。
- **主动意识**：不是定时群发。结合空闲时间、关系深度、情绪与「挂念」意图板，决定要不要主动发消息。
- **生活感与后台意识**：有作息、精力、心情、驱力（好奇/表达/休息等）和反思；可以自己查资料、看视频、写日记。
- **群聊与好友社交**：群聊里有台阶式发言判断、防刷屏、话题去重、群规与权限边界；可关闭所有对外主动开口。
- **QQ 空间动态**：每天定时写动态，支持每日条数限制与质量闸门。
- **本地控制台**：单页 Web 面板，可看对话、改人格、翻记忆、试聊、静音、发动态、看状态。
- **可选扩展**：B 站学习/语音、桌面宠物、电脑文件与桌面操作（默认最小权限）、可配置的自我扩展。
- **开源范围**：聚焦机器人本体，未包含作者个人的内容生产/视频发布脚本、真实记忆与运行时数据。

## 目录结构

```
.
├── run.py                     # 启动入口（机器人 + 控制台）
├── start.bat / start.ps1      # Windows 快捷启动
├── deepseek_qq/               # 核心代码包
│   ├── brain*.py              # 主循环 / 回复 / 命令 / 后台任务
│   ├── mind*.py               # 念头、主动消息、反思、动态
│   ├── memory*.py             # 分层记忆与检索
│   ├── life_*.py              # 自主性内核（v5+）：工作区/意图板/反思/身份
│   ├── self_*.py              # 自我模型与自我改造（可选，默认关闭更安全）
│   ├── panels/  handlers/     # 控制台 API 与消息处理器
│   └── ...
├── web/index.html             # 本地控制台前端（无构建依赖）
├── skills/                    # 内置技能声明
├── tests/                     # 回归测试
├── tools/                     # 可选运维 / 审计 / 测试脚本
├── docs/                      # 架构、配置、安全说明、开源版说明书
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

### 可选依赖

核心运行时只需要 Python 标准库；需要截屏/语音/浏览器自动化等能力时再安装：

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

测试使用临时目录，不需要连接真实的 QQ / DeepSeek。部分可选能力（语音、浏览器等）缺少依赖时会跳过。

## 文档

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)：运行流程、模块地图、记忆与自主性内核
- [docs/CONFIGURATION.md](docs/CONFIGURATION.md)：配置项与环境变量说明
- [docs/SECURITY.md](docs/SECURITY.md)：权限边界、隐私策略与安全部署建议
- [docs/开源版说明书.md](docs/开源版说明书.md)：从零开始的大白话使用说明书（安装 / 配置 / 使用 / 改人格 / 记忆 / 排错）

## 致谢与声明

- 本项目以 MIT License 开源，详见 [LICENSE](LICENSE)。
- 人格示例「大肥鱼」为原创角色设定，示例中的姓名、学校、城市、家庭均为虚构占位。
- 第三方组件（NapCatQQ、DeepSeek API 等）遵循各自协议，与本项目无隶属关系。
- 请遵守所在地法律法规与平台服务条款，不要将本项目用于骚扰、诈骗、冒充他人或批量营销。