# 表情包系统

> 一句话：会看气氛发表情包，也会悄悄收藏群里好玩的表情，慢慢形成自己的表情库。

## 功能是什么

表情包模块管理机器人的本地表情库：支持按概率在回复/安慰时发表情、在群聊中收集别人发的表情包、按偏好（默认偏好鲸鱼娘）挑选，并允许信任本地表情包目录。它让文字回复更有 QQ 聊天味，而不是干巴巴的一行字。

## 能做什么

- **自动发表情**：`bot.stickers.enabled`、`chance`、`group_chance` 控制私聊/群聊发表情概率。
- **自动收藏**：`auto_collect` 与 `collect_chance` 控制从聊天中收藏表情包到 `data/stickers/`。
- **本地表情库**：`dir` 指定目录；`trust_local_packs` 可信任本地表情包包。
- **鲸鱼娘偏好**：`prefer_whale: true` 优先挑选鲸鱼娘相关表情。
- **安慰模式配合**：`bot.comfort.sticker_chance` 在安慰时提高发表情概率。
- **控制台查看**：控制台产出物/表情包页可看已收集的内容。

## 怎么用

默认开启，无需命令。想只用自己准备的表情包：

1. 把图片放进 `data/stickers/`（可按包组织）。
2. 关闭自动收藏：`bot.stickers.auto_collect = false`。
3. 调整或关闭：`bot.stickers.enabled = false`。

```jsonc
{
  "bot": {
    "stickers": {
      "enabled": true,
      "dir": "data/stickers",
      "auto_collect": true,
      "prefer_whale": true,
      "trust_local_packs": true
    },
    "comfort": {"sticker_chance": "auto"}
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.stickers.enabled` | 表情包总开关 |
| `bot.stickers.dir` | 本地表情包目录 |
| `bot.stickers.chance` / `group_chance` | 私聊 / 群聊发表情概率 |
| `bot.stickers.auto_collect` / `collect_chance` | 自动收藏开关与概率 |
| `bot.stickers.prefer_whale` | 是否偏好鲸鱼娘表情 |

## 相关文件

- `deepseek_qq/media_parts/`（表情包收集/发送）
- `data/stickers/`（运行时目录，不入库）

## 默认状态与注意

示例配置默认开启发表情与自动收藏。收藏的表情来自公开群聊，可能包含他人创作内容；对外发布或商用前请确认版权。仓库不附带表情包素材包。
