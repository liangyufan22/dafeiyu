# 生活系统

> 一句话：让她有作息、有精力曲线、有自己的小日子，而不是 24 小时待命的客服。

## 功能是什么

生活系统把「生活感」落成可计算的状态与日常：睡眠与恢复、驱力（好奇/表达/休息等）、生活账本、阅读与找书、好奇心、日记、周报和主动话题素材。它让状态跨天连续，不会每次重启都从零开始。

## 能做什么

- **作息与睡眠**：夜间降低活跃度，精力/社交电量/压力按分钟恢复；`/status` 可看当前状态。
- **驱力系统**：好奇、表达、休息等内在驱动随时间变化，驱动阅读、学习、主动开口。
- **生活账本 `life_ledger`**：记下有时效的日常事项与提醒，过期自动归档；支持最大延迟天数和提醒次数。
- **日记 `diary`**：默认每天 22 点写一篇日记，`/journal` 查看，控制台可读。
- **周报/回顾 `report_card`**：本地零 token 生成 7 天聊天回顾图（`/周报图`），可自动按周生成。
- **阅读与探索**：`reading`、`book_hunt`、`curiosity` 控制每日阅读/找书/探索频率。
- **主动话题素材 `talk_material`**：从当天真实接触过的事（记忆、日记、B 站、代码、群聊等）里挑由头，不凭空编话题。
- **补回错过消息 `catch_up`**：离线期间收到的消息可在上線后延迟补回（默认开启）。

## 怎么用

默认自动运行。常用入口：

- 私聊 `/journal` 看日记，`/status` 看精力与当前状态。
- 控制台「概览 / 调度 / 产出物」查看日记、周报、生活账本与当前驱动。
- 想关闭日记：`bot.diary.enabled = false`；想关闭自动周报：`bot.report_card.auto = false`。

```jsonc
{
  "bot": {
    "diary": {"enabled": true, "hour": 22},
    "life_ledger": {"enabled": true, "expire_days": 60},
    "report_card": {"enabled": true, "days": 7, "auto": true},
    "reading": {"max_per_day": "auto"},
    "catch_up": {"enabled": true}
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.diary` | 日记开关、写作时间、注入天数/字数 |
| `bot.life_ledger` | 生活账本时效、提醒上限 |
| `bot.report_card` | 周报口径、自动生成周期 |
| `bot.reading` / `book_hunt` / `curiosity` | 阅读、找书、探索频率 |
| `bot.talk_material` | 主动话题来源与冷却 |
| `bot.catch_up` | 离线消息补回延迟、年龄上限 |

## 相关文件

- `deepseek_qq/diary.py`、`drives.py`、`life_*`、`mind_parts/`
- `deepseek_qq/ticks/`、`deepseek_qq/media_parts/`

## 默认状态与注意

示例配置里日记、生活账本、周报、补回默认开启；阅读/找书等频率多为 `"auto"`，会随状态自适应。公开仓库不包含任何历史日记、周报或生活账本。
