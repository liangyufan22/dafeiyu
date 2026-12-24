# 群聊系统

> 一句话：在群里不是「有人说话就抢答」，而是会看气氛、分台阶、限频次地接一句话。

## 功能是什么

群聊系统负责机器人在 QQ 群里的全部行为：什么时候被唤醒、什么时候旁听、什么时候插话、一次说几条、多久冷却一次、怎么避免刷屏和认错人。它由触发判断、台阶式发言、频率限制、群白名单/黑名单、拟人延迟和话题去重等模块组成。

## 能做什么

- **触发方式**：被 @、被叫名字（`group_mention_names`，默认含大肥鱼等）或在允许的群聊里按概率回应；支持 `group_reply_all` 与白名单/黑名单。
- **台阶式发言**（`bot.group_turn`）：旁听 → 轻搭腔 → 补一句 → 正式聊；没人接话会退档并冷却，话题更换后重新旁听，避免硬插话。
- **防刷屏**：`group_rate` 限制每小时/每日条数与冷却；群聊默认单次最多 1 条气泡；`group_same_person_turns`、`group_same_person_reset_minutes` 防止抓住一个人刷屏。
- **话题去重与气氛**：话题去重、群聊摘要、群梗、群友档案、冷场判断；不会反复复读同一句。
- **防 @ 错人**：`group_mention.py` 只 @ 本群确实出现过、有把握的人；不会把别群的昵称拿来本群 @，同一个 QQ 只 @ 一次。
- **群聊拟人节奏**：读延迟、慢回复、气泡间隔由 `group_humanize` 单独控制。
- **群管理权限**：与 `group_admin` 配合，群管理命令只允许主人/管理员触发。

## 怎么用

把机器人 QQ 小号拉进群后，@ 它或叫它名字即可。群聊行为可通过 `config.json` 调整：

```jsonc
{
  "bot": {
    "group_whitelist": [],
    "group_blocklist": [],
    "group_rate": {"enabled": true, "max_per_hour": 120, "max_per_day": 360},
    "group_turn": {"enabled": false},
    "group_humanize": {"enabled": true},
    "group_reply_all": true,
    "group_reply_chance": "auto",
    "group_cooldown_minutes": "auto"
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.group_whitelist` / `group_blocklist` | 只允许/禁止哪些群 |
| `bot.group_mention_names` | 叫哪些名字算叫她 |
| `bot.group_reply_all` / `group_reply_chance` | 是否所有群可回复 / 回复概率 |
| `bot.group_turn` | 台阶式发言、冷却、每小时插入上限 |
| `bot.group_rate` | 每小时/每日群消息上限 |
| `bot.group_humanize` | 群聊延迟、慢回复、气泡间隔 |
| `bot.group_mention_gate` | 陌生人/未活跃成员 @ 的额外门槛 |

## 相关文件

- `deepseek_qq/group_turn.py`、`group_judge.py`、`group_mention.py`、`social_read.py`、`eq_strategy.py`
- `deepseek_qq/group_parts/`、`handlers/`

## 默认状态与注意

示例配置中 `group_rate` 与 `group_humanize` 默认开启，`group_turn` 默认关闭（需要可自行打开）。QQ 群聊属于真人社交场景，群规、隐私和频控请自行按群设置；不要用机器人批量营销或骚扰。
