# QQ 空间动态

> 一句话：会自己写说说、配图、检查质量后再发，每天最多 3 条，不刷屏也不发流水账。

## 功能是什么

QQ 空间模块负责机器人自己的空间动态：按时生成内容、看图配图、相似去重、质量闸门、失败改写、定时发布，以及按配置浏览自己的/好友的空间。它和日记、记忆、学习内容打通，所以动态不是空话，而是她当天真正经历和想过的事。

## 能做什么

- **定时写作**：默认每天 `21:30` 尝试写动态，`bot.moments.daily_at` 可改。
- **每日上限**：示例通过 `bot.adaptive.overrides["bot.moments.max_per_day"] = 3` 固定每天最多 3 条。
- **质量闸门**：生成后过审、查重、检查长度与相似度；不满意会改写，最多 `max_rewrites` 次，仍不过就不发。
- **自动配图**：`auto_photo` 可给动态配图；支持识别图片内容（`recognize_images`）。
- **动态浏览**：`bot.qzone` 可读自己的空间和好友动态（`read_own`、`read_friends`），把看到的内容汇入记忆；需要有效登录态/适配器能力。
- **通知主人**：`notify_owner` 默认开启，发布结果会告知主人。
- **手动触发**：QQ 命令 `/moment`、`/说说` 发一条动态；`/qzone`、`/空间` 查状态/操作；启动参数 `python run.py --moment` 用于测试。

## 怎么用

1. 保持 `bot.moments.enabled = true`，按需调整时间与上限。
2. 在 QQ 私聊发送 `/moment` 手动发一条，或等每天 21:30 自动发。
3. 不想让她发动态：`bot.moments.enabled = false`；只想看不想发可关闭自动配图与随机检查。

```jsonc
{
  "bot": {
    "moments": {
      "enabled": true,
      "daily_at": "21:30",
      "auto_photo": true,
      "dedupe_similarity": "auto",
      "max_rewrites": "auto",
      "notify_owner": true
    },
    "qzone": {"enabled": true, "recognize_images": true, "read_friends": "auto"},
    "adaptive": {"overrides": {"bot.moments.max_per_day": 3}}
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.moments.enabled` | 动态总开关 |
| `bot.moments.daily_at` | 每天开始写动态的时间 |
| `bot.moments.max_per_day` | 每日条数上限（可用 overrides 固定为 3） |
| `bot.moments.auto_photo` / `qzone.recognize_images` | 自动配图与看图 |
| `bot.moments.dedupe_similarity` / `max_rewrites` | 去重阈值与最大改写次数 |
| `bot.qzone.read_own` / `read_friends` / `pages` | 浏览空间范围与页数 |

## 相关文件

- `deepseek_qq/mind_parts/moments.py`
- `deepseek_qq/qzone*.py`、`media_parts/`
- `deepseek_qq/ticks/`

## 默认状态与注意

示例配置默认开启定时动态、自动配图和主人通知；`max_per_day` 用自适应 overrides 固定为 3。带图发布依赖 NapCat/空间登录态，失败会退回纯文字或跳过，不会伪造发布成功；账号风控请自行评估。
