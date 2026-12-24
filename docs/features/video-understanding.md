# 视频理解

> 一句话：收到视频或链接时，她会抽几帧拼图「看一眼」，也能抽取音频听个大概。

## 功能是什么

视频理解模块把 QQ 里收到的视频变成可读的上下文：默认抽 6 帧拼成 3×2 联系表交给视觉模型，必要时抽取前段音频做语音转写/理解，再把要点注入对话。因为视频比图片贵，它有体积、时长和每日次数限制。

## 能做什么

- **抽帧看画面**：默认 `frames: 6`、`cols: 3`，拼成一张图交给视觉模型，说明视频内容、场景、人物动作。
- **音频理解**：`videos.audio` 开启后抽取前 `audio_seconds: 90` 秒音频做转写/摘要；转写垃圾比例过高会跳过。
- **大小限制**：`max_mb: 60`，超过不看；`timeout: 60` 秒超时；`max_side: 900` 控制单帧尺寸。
- **群友视频**：群友发来的视频也会按同样规则看一眼（受每日额度限制，一次最多两条）。
- **B 站视频**：B 站视频另有 `bili_feed.vision` 与 `bili_voice` 处理（见「B 站」文档）。

## 怎么用

在 QQ 里发送视频/引用视频聊天即可自动触发，无需命令。可在 `config.json` 调整：

```jsonc
{
  "bot": {
    "videos": {
      "enabled": true,
      "frames": 6,
      "cols": 3,
      "max_mb": 60,
      "max_side": 900,
      "timeout": 60,
      "audio": true,
      "audio_seconds": 90
    }
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.videos.enabled` | 视频理解总开关 |
| `bot.videos.frames` / `cols` | 抽帧数量与拼图列数 |
| `bot.videos.max_mb` / `timeout` / `max_side` | 大小、超时与分辨率限制 |
| `bot.videos.audio` / `audio_seconds` | 音频转写开关与截取时长 |

## 相关文件

- `deepseek_qq/media_parts/`、`vision*.py`
- `deepseek_qq/voice_*.py`

## 默认状态与注意

示例配置默认开启视频理解与音频前 90 秒。视频理解消耗视觉 token 较多，不建议把帧数开得过大；超过 60MB 或超时的视频会跳过并如实说明。
