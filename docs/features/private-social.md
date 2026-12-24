# 私聊与好友社交

> 一句话：对主人和好友是两套不同的社交尺度；对外主动默认收紧，只保留有边界的回应。

## 功能是什么

私聊与好友社交模块负责非群聊场景的边界：主人私聊、其他好友私聊、好友日常/主动搭话、连续消息跟进和未回复退避。它和主人权限、隐私打码、关系权重配合，确保对外社交「能聊但不越界」。

## 能做什么

- **主人私聊**：完整人格、长期记忆、专属主动消息、全部主人命令。
- **好友私聊**：`bot.other_chat` 控制是否回复、回复概率、每人每日/全局每日上限、最小间隔、安静时段；对陌生人默认保守。
- **好友跟进**：`other_chat.followup_enabled` 默认关闭；关闭后只做被动回应，不连续追问。
- **好友日常主动**：`bot.friend_daily`、`bot.friend_initiative` 示例默认关闭，开启后也有每日上限、间隔、未回复上限和安静时段。
- **多主人隔离**：`bot.owners` + `bot.owner_profiles` 让每个主人有自己的称呼、权重和独立记忆。
- **静音**：`/mute`、`/unmute` 可临时关闭主动打扰。

## 怎么用

示例配置对好友私聊是「可回复但不主动」：`other_chat.enabled=true`，`friend_daily.enabled=false`，`friend_initiative.enabled=false`。想更封闭可直接关闭：

```jsonc
{
  "bot": {
    "other_chat": {"enabled": false, "followup_enabled": false},
    "friend_daily": {"enabled": false},
    "friend_initiative": {"enabled": false},
    "allow_other_private": true
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.allow_other_private` | 是否允许其他人私聊 |
| `bot.other_chat` | 好友私聊回复概率、每日限额、间隔、安静时段、跟进 |
| `bot.friend_daily` / `friend_initiative` | 好友日常主动/主动搭话（默认关闭） |
| `bot.owners` / `owner_profiles` | 主人名单与独立称呼/权限 |

## 相关文件

- `deepseek_qq/handlers/`、`mind_parts/proactive.py`、`people.py`
- `deepseek_qq/privacy*.py`

## 默认状态与注意

本项目定位是「住进你 QQ 的机器人」，不是陌生人陪聊服务。对外好友主动社交示例默认关闭；不要用机器人骚扰陌生人、批量加好友或绕过平台限制。
