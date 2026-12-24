# 主动消息与挂念

> 一句话：不是定时群发，而是真的有空、有牵挂、有话说时才来找你；而且默认只找主人。

## 功能是什么

主动消息系统把「主动意识」变成受约束的发送决策：结合空闲时间、关系深度、情绪、挂念意图、当天互动和未回复退避，判断此刻要不要开口。主动消息默认只发给主号，不会主动找陌生好友或群。挂念（意图板）提供「还有什么没问完」的由头，话题素材保证她不是硬找话。

## 能做什么

- **主动开口**：`bot.proactive` 控制是否开启、检查间隔、最小间隔、每日上限、安静时段、未回复退避。
- **只对主人**：`to` 默认 `primary`（只发主号）；设为 `all` 也只覆盖 `bot.owners` 里的主人，不会找外人。
- **挂念驱动**：`/concerns` 查看意图板；她可能追问你之前提过的面试、考试或约定。
- **主动关心/惊喜**：`bot.surprises`、`fairness` 等按配置触发；对外好友主动 `friend_initiative` 和群主动 `group_social` 默认关闭。
- **话题素材**：`talk_material` 从当天真实接触的事里选由头，没素材就不发。
- **安静时段**：默认 `23:30–08:00` 不打扰；主人在线例外可配置。
- **可观测**：控制台「状态 / 调度」页可看上次主动时间、今日次数与挂念列表。

## 怎么用

1. 默认配置下主动消息已开启且只找主号。
2. 查看/控制：私聊 `/proactive`；挂念 `/concerns` 或 `/挂念`；想彻底安静用 `/mute`。
3. 关闭所有主动：`bot.proactive.enabled = false`；关闭 QQ 空间主动发动态：`bot.moments.enabled = false`。
4. 只想她被动回复、绝不主动找人：同时保持 `friend_initiative`、`group_social`、`group_turn`、`other_chat.followup_enabled` 为 `false`。

```jsonc
{
  "bot": {
    "proactive": {
      "enabled": true,
      "to": "primary",
      "max_per_day": "auto",
      "quiet_hours": ["23:30", "08:00"],
      "backoff_after_unanswered": "auto"
    },
    "friend_initiative": {"enabled": false},
    "group_social": {"enabled": false}
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.proactive` | 主动消息总开关、间隔、上限、安静时段、未回复退避 |
| `bot.proactive.to` | `primary` 只发主号；`all` 所有主人 |
| `bot.group_social` / `friend_initiative` | 群/好友对外主动，示例默认关闭 |
| `bot.talk_material` | 主动话题来源与冷却 |
| `bot.mind` | 后台念头间隔与每日上限 |

## 相关文件

- `deepseek_qq/mind.py`、`mind_parts/proactive.py`、`life_agency.py`
- `deepseek_qq/ticks/`

## 默认状态与注意

公开示例默认：`proactive.enabled=true`、`to=primary`、`max_per_day="auto"`、安静时段 `23:30–08:00`；对外主动社交默认关闭。不要把 `to` 改成陌生人 QQ；不要把 `group_social` 当群发工具，平台风控与骚扰风险自负。
