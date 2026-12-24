# 长期记忆系统

> 一句话：聊过的事会被分层记住，下次聊天前自动想起；每个人、每个群的记忆互不串门。

## 功能是什么

长期记忆系统负责「记住什么、放在哪、什么时候想起来」。它把聊天内容整理成结构化记忆，按作用域隔离存储，并在回复前按话题、关系、时间与重要度召回。开源版第一次启动是空记忆库，不带作者的任何旧记忆。

## 能做什么

- **分层存储**：`facts`（事实）、`episodes`（经历）、`knowledge`（知识）、`journal`（日记）、`core`（置顶重要记忆）、`profile`（人物档案）、`shared`（公共/群摘要）。
- **自动整理**：后台定时把重要内容准入、归档、合并去重并巩固；支持记忆回放与遗忘。
- **按作用域隔离**：主人、其他主人、好友、群友、群、公共记忆各自独立目录，避免把 A 的事说给 B。
- **聊天前召回**：按当前话题相似度、关系、时间衰减和置顶权重拼进提示词。
- **手动管理**：`/memory` 查看/搜索，`/remember xxx` 记住，`/forget xxx` 忘掉，`/profile` 看档案，`/journal` 看日记。
- **控制台查看**：本地控制台的「记忆」「档案」「日记」页面可以翻查和管理。

## 怎么用

正常聊天就会自动积累记忆，无需手动建库。常用命令：

| 命令 | 作用 |
| --- | --- |
| `/memory`、`/记忆` | 看记得什么 / 查记忆 |
| `/remember 明天下午三点面试` | 让她记住一件事 |
| `/forget xxx` | 忘掉一件事 |
| `/profile` | 看人物档案 |
| `/journal` | 看日记 |

## 关键配置

| 配置键 | 默认 | 作用 |
| --- | --- | --- |
| `bot.memory.enabled` | `true` | 记忆主开关 |
| `bot.memory.interval_minutes` | `10` | 后台整理间隔（分钟） |
| `bot.memory.social_context` | `enabled: true` | 社交上下文注入预算 |
| `bot.group_memory.enabled` | `true` | 群记忆/摘要 |
| `bot.group_memory.interval_minutes` | `90` | 群记忆整理间隔 |
| `bot.memory_replay` | 自动 | 记忆回放、间隔与遗忘天数 |
| `bot.memory_context` | 默认 | 各类记忆注入上限与最低匹配分 |

## 数据目录

- `data/memory/`：主人记忆主库
- `data/memory_owners/<QQ>/`：其他主人独立记忆
- `data/memory_people/<QQ>/`：群友/好友档案
- `data/memory_groups/<群号>/`：群档案与摘要
- `data/memory_shared/`：公共记忆

## 相关文件

- `deepseek_qq/memory.py`、`memory_bank.py`、`memory_hub.py`、`memory_parts/`、`memory_admission.py`

## 默认状态与注意

全部数据只在本地 `data/`，公开仓库不带任何记忆文件。备份时直接备份 `data/memory*` 目录即可；不要手改 JSON/JSONL 结构，容易把召回索引弄坏。
