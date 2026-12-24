# 搜索与知识查询

> 一句话：会联网查资料，也有本地知识库、梗百科和算数/换算/节假日/汇率小工具，不靠瞎编。

## 功能是什么

搜索与知识模块把「查得到」和「算得准」分开处理：时效性/外部问题走联网搜索，本地常识库与梗百科走检索，算术、单位换算、日期节假日、汇率走本地规则工具。它让机器人回答事实类问题时有依据，也降低无意义的大模型幻觉。

## 能做什么

- **联网搜索**：`bot.web` 控制搜索开关、最大结果数与抓取字数；`/查 xxx`、`/搜 xxx` 可主动触发；时效性问题自动优先联网。
- **本地知识库**：`bot.knowledge.enabled`，A 常驻底线/换算、B 本地 FTS5 常识库（命中分不够不注入）、C 本地工具。
- **梗百科**：`memewiki` 能力卡 + 本地梗库，识别网络热梗、梗图和表情包出处；`meme_enabled` 可关。
- **计算与换算**：`bot.facts.calc`（算术）、`convert`（单位换算）、`holiday`（日期/节假日）、`fx`（汇率）。
- **天气**：结合天气快照回答天气问题，配合「天气带伞提醒」能力卡给带伞建议；可选配置 `QQBOT_WEATHER_LAT` / `QQBOT_WEATHER_LON`。
- **知识查询**：`/查`、`/搜`、`/工具 列表` 可查看实际可用工具与知识入口。

## 怎么用

默认开启。可在配置里关掉某一类：

```jsonc
{
  "bot": {
    "web": {"enabled": true, "max_results": 5, "fetch_chars": 2500},
    "knowledge": {"enabled": true, "time_sensitive_uses_web": true, "meme_enabled": true},
    "facts": {"calc": true, "convert": true, "holiday": true, "fx": true}
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.web.enabled` | 联网搜索总开关 |
| `bot.web.max_results` / `fetch_chars` | 搜索结果数与正文抓取上限 |
| `bot.knowledge.*` | 常识库档位、注入门槛、梗百科 |
| `bot.facts.calc/convert/holiday/fx` | 四类事实工具独立开关 |

## 相关文件

- `deepseek_qq/knowledge*.py`、`facts*.py`、`web*.py`、`media_parts/`
- `skills/memewiki/`、`skills/weather-umbrella-reminder/`

## 默认状态与注意

示例默认开启联网搜索、知识库、梗百科与四类事实工具。天气/汇率依赖网络与数据源可用性，查不到时会如实说明；不要让机器人用搜索去抓取隐私或绕过登录/付费墙。
