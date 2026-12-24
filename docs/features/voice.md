# 语音系统

> 一句话：能听语音、能回语音，也能在合适的时候开口说话、唱歌（可选扩展）。

## 功能是什么

语音系统包含三块：ASR（把收到的语音转成文字）、TTS（把回复合成语音发出去）、以及可选的唱歌/声音克隆。语音是可选扩展，默认配置提供开关但仓库不带模型权重；缺模型或依赖时会自动降级为文字，不会卡住聊天。

## 能做什么

- **听语音（ASR）**：`bot.voice.model_dir` 指定本地 Vosk 中文模型目录（如 `data/models/vosk-cn`），收到语音消息时转写后进入正常对话。
- **语音回复（TTS）**：`reply_with_voice`、`group_voice_reply` 控制私聊/群聊是否用语音回；支持 Edge TTS、Piper、CosyVoice 等后端（按本机安装情况）。
- **语音氛围**：`presence` 控制简短语音存在感；`scene` 按情绪/时段/场景决定何时开口，带安静时段与每日上限。
- **声音克隆 / 唱歌**：`bot.sing` 可接 MiniMax 音乐模型（需填 `minimax_api_key`、`group_id`）；`voice.clone` 支持 CosyVoice 等本地克隆后端。
- **命令与状态**：`/语音` 查看语音状态/开关；控制台可看语音配置状态。

## 怎么用

1. 安装语音相关依赖（部分在 `requirements.txt` 中），下载对应 ASR/TTS 模型到 `bot.voice.model_dir` / `tts` 配置路径。
2. 打开 `bot.voice.enabled`，按需开启 `reply_with_voice`、`group_voice_reply`。
3. 发一条语音消息测试转写；私聊发 `/语音` 查看状态。
4. 没有模型/依赖时保持关闭或让它降级为文字。

```jsonc
{
  "bot": {
    "voice": {
      "enabled": true,
      "model_dir": "data/models/vosk-cn",
      "reply_with_voice": true,
      "group_voice_reply": true,
      "tts": {"enabled": true, "engine": "cosy", "voice": "zh-CN-XiaoxiaoNeural"},
      "scene": {"enabled": true, "allow_group": false}
    },
    "sing": {"enabled": false, "minimax_api_key": ""}
  }
}
```

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.voice.enabled` | 语音总开关 |
| `bot.voice.model_dir` | ASR 模型目录 |
| `bot.voice.reply_with_voice` / `group_voice_reply` | 私聊/群聊语音回复 |
| `bot.voice.tts` | TTS 引擎、音色、语速、最大字数 |
| `bot.voice.scene` | 何时用嘴说话、安静时段、群聊开关 |
| `bot.voice.clone` / `bot.sing` | 声音克隆 / 唱歌（可选） |

## 相关文件

- `deepseek_qq/voice_*.py`、`tts*.py`、`asr*.py`
- `requirements.txt`（可选语音依赖）
- `data/models/`、`data/voice/`（运行时目录，不入库）

## 默认状态与注意

示例配置 `voice.enabled=true`，但仓库不附带模型权重；没有模型时会降级或跳过。`scene.allow_group` 默认 `false`，群里不随便发语音；克隆他人声音或唱歌请确保有授权，不要模仿他人身份。
