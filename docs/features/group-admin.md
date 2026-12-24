# 群管理与安全边界

> 一句话：该管的时候能踢人、禁言、发公告、撤回；不该碰的权限和陌生人一律有边界。

## 功能是什么

群管理模块把 QQ 群里的管理动作做成受权限控制的命令，并配合好友请求、群邀请、Bot 识别、黑名单、防 @ 错人等边界机制，确保机器人不会乱用管理权限，也不会被其他机器人/陌生人带偏。

## 能做什么

- **群管理命令**（需要主人/管理员权限且功能开启）：`/踢人 @某人`、`/禁言 @某人 10`、`/解禁 @某人`、`/群公告 内容`、`/撤回`。
- **参数限制**：`bot.group_admin.max_ban_minutes`（示例 4320 分钟 = 3 天）防止过度禁言；群公告有字数上限。
- **自动处理**：`friend_auto_accept`、`group_invite_auto_accept`、`group_join_auto_accept`（示例关闭）分别控制好友请求/群邀请/加群请求。
- **Bot 识别**：`bot.bot_detection` 根据昵称、话术、官方名称和已知 ID 识别其他机器人，可拦截富媒体卡片并通知主人。
- **防 @ 错人**：群里 @ 成员前核对本群昵称与 QQ 的对应关系，认不准就不 @。
- **权限与黑名单**：主人校验、群黑名单、群白名单、陌生人追问预算；不让外人诱导管理动作。

## 怎么用

1. 确认机器人在目标群有管理员权限。
2. 在群里或私聊（按实际命令权限）使用上表命令；不确定时先发 `/权限` 看边界。
3. 想关闭群管理：`bot.group_admin.enabled = false`；不想自动接好友/邀请：关闭 `bot.friend_auto_accept`、`bot.group_invite_auto_accept`。

```jsonc
{
  "bot": {
    "group_admin": {"enabled": true, "max_ban_minutes": 4320, "notice_max_chars": 300},
    "friend_auto_accept": true,
    "group_invite_auto_accept": true,
    "group_join_auto_accept": false,
    "bot_detection": {"enabled": true, "notify_owner": true}
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.group_admin` | 群管理开关、禁言上限、公告字数、缓存时间 |
| `bot.friend_auto_accept` | 自动同意好友请求 |
| `bot.group_invite_auto_accept` / `group_join_auto_accept` | 自动同意群邀请 / 加群请求 |
| `bot.bot_detection` | 识别/拦截其他机器人，通知主人 |
| `bot.group_blocklist` | 群黑名单 |

## 相关文件

- `deepseek_qq/group_admin.py`、`group_mention.py`、`handlers/`
- `deepseek_qq/brain_commands.py`

## 默认状态与注意

群管理默认启用，高风险动作必须由主人/管理员触发。自动同意好友/群邀请默认开启，如果你不希望在公开小号上被陌生人加好友，建议关闭 `friend_auto_accept` 与 `group_invite_auto_accept`。
