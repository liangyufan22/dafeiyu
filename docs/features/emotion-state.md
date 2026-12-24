# 情绪与状态系统

> 一句话：她不是永远秒回同一个语气，而是会累、会烦、会开心、会想安静一会儿。

## 功能是什么

情绪与状态系统维护机器人当前的「生活状态」：心情、态度、精力、压力、社交电量、关系深度，以及睡眠、生气、安慰、游戏模式等状态机。状态会影响回复长度、主动消息意愿、语气和作息；状态也会随聊天、时间与事件变化，而不是写死的常量。

## 能做什么

- **基础状态**：心情 / 态度 / 精力 / 压力 / 社交电量 / 关系深度 / 任务与当前状态，持久化在本地 `data/state.json`。
- **作息与睡眠**：`bot.sleep` 可在精力或社交电量过低时进入睡眠，自动恢复；被强提醒/聊天可触发醒来，夜里有免打扰窗口。
- **安慰模式**：检测到主人情绪低落时触发，增加连续关怀气泡、表情包与后续跟进；`comfort.enabled` 默认开启。
- **生气 / 狂暴模式**：由主人说触发词（示例 `开启狂暴模式`）进入限时状态，带回复次数/消息上限；`rage` 可关。
- **游戏模式**：根据窗口标题/进程关键词自动进入或退出（`game_mode`），期间降低打扰优先级、暂停部分后台噪声任务。
- **状态查询**：`/status` 看当前状态；控制台「概览」页看精力/压力/社交电量等。

## 怎么用

状态是自动运行的，也可以这样互动：

1. 私聊 `/status` 查看当前精力、心情和模式。
2. 情绪低落时正常聊天，安慰模式会自动跟进；不想被连续关心可调低 `bot.comfort.max_followups`。
3. 想关闭某个状态机：把 `bot.sleep.enabled`、`bot.rage.enabled`、`bot.comfort.enabled` 或 `bot.game_mode.enabled` 设为 `false`。

```jsonc
{
  "bot": {
    "sleep": {"enabled": true, "chat_trigger": true},
    "rage": {"enabled": true, "trigger": "开启狂暴模式"},
    "comfort": {"enabled": true, "unlimited_tokens": true},
    "game_mode": {"enabled": true, "auto_detect": true, "max_hours": 6}
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.sleep` | 自动睡眠/恢复、聊天唤醒、夜间免打扰 |
| `bot.comfort` | 安慰模式：表情包概率、跟进间隔、最大跟次数、气泡数 |
| `bot.rage` | 狂暴模式：触发词、持续时长、最大回复数 |
| `bot.game_mode` | 游戏模式：自动检测、关键词、最长时长、暂停鱼塘 |
| `bot.adaptive` | 部分数值运行时自适应，可用 `overrides` 固定 |

## 相关文件

- `deepseek_qq/attitudes.py`、`behavior.py`、`brain_reply.py`
- `deepseek_qq/ticks/`、`deepseek_qq/drives.py`
- `data/state.json`（运行时生成，不入库）

## 默认状态与注意

示例配置默认开启睡眠、安慰、生气与游戏模式检测，但多数阈值是 `"auto"`，由 `deepseek_qq/adaptive.py` 根据当前状态计算；不确定时先保持默认，不要一次改太多。
