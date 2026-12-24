# B 站追更、学习与鱼塘

> 一句话：会追 UP 主更新、看视频做笔记、把好内容记进鱼塘，还会用自己的话讲给你听。

## 功能是什么

B 站扩展把「看视频学习」做成完整工作流：追更 UP 主、按兴趣学习、生成笔记/鱼塘、理解视频画面与语音、并在主人允许时分享。它属于可选扩展，示例配置里各子开关默认关闭；需要登录态/外部工具，可能存在平台风控，请用小号并自行评估。

## 能做什么

- **B 站追更 `bili_follow`**：记住哪些 UP 主在等更新，定时检查更新并按上限提醒。
- **B 站学习 `bili_learn`**：按好奇/驱力挑选内容学习、沉淀笔记与想法；`full_access` 示例为 `false`，默认只读且不放开全部权限。
- **鱼塘 `bili_pond`**：把看到的好内容整理成鱼塘笔记，支持同步与导出。
- **视频理解 `bili_feed.vision`**：抽帧拼图看画面；**音频理解 `bili_feed.audio`**：抽音频做摘要。
- **语音分享 `bili_voice`**：把笔记/分享压成短语音（需语音能力）。
- **能力卡 `bili-follow`**：在聊天里提到追更/UP 主/更新了时触发对应提示词。

## 怎么用

> 默认关闭。确认需要后逐项开启，先配置 `owner_uid` 等内容：

```jsonc
{
  "bot": {
    "bili_learn": {"enabled": false, "owner_uid": 0, "full_access": false},
    "bili_follow": {"enabled": false},
    "bili_pond": {"enabled": false, "dir": "data/bili-duty"},
    "bili_feed": {"enabled": false, "vision": {"enabled": true}, "audio": {"enabled": true}},
    "bili_voice": {"enabled": false}
  }
}
```

1. 把对应子功能 `enabled` 改为 `true`，填好需要的 UID/工具/登录态。
2. 在控制台「B 站笔记 / 鱼塘」产出物页查看结果。
3. 不想被平台风控牵连时保持关闭；不要把 `full_access` 随便设为 `true`。

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.bili_follow` | 追更开关、间隔、每次/每日上限 |
| `bot.bili_learn` | 学习开关、每日次数、分享、`full_access`、`avoid_topics` |
| `bot.bili_pond` | 鱼塘目录、同步/导出间隔 |
| `bot.bili_feed.vision/audio` | 视频画面/音频理解 |
| `bot.bili_voice` | 语音分享与字数上限 |

## 相关文件

- `deepseek_qq/bili_*.py`、`ticks/`
- `skills/bili-follow/`

## 默认状态与注意

示例配置中 `bili_learn`、`bili_follow`、`bili_pond`、`bili_feed`、`bili_voice` 均默认关闭。B 站页面/接口可能变化并触发风控；本项目不提供绕过登录或版权限制的能力，学习内容请尊重原作者版权。
