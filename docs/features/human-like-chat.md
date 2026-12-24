# 拟人化表达

> 一句话：让回复不像机器吐字，而像真人在 QQ 上思考、停顿、分几条消息发出来。

## 功能是什么

拟人化表达负责「怎么说」。它把一条模型回复拆成多个短气泡，在发送前模拟已读延迟、打字延迟、长思考、偶发慢回复，并按概率加颜文字；同时支持戳一戳回应、QQ 签名和群聊节奏控制。目标不是拖时间，而是消除「秒回一大段」的机器人感。

## 能做什么

- **分段气泡**：长回复按逗号/句号拆成多条，单条目标字数可配；群聊默认只发 1 条，避免刷屏。
- **打字与已读延迟**：按字数、速度、慢回复概率和硬上限等待；支持长思考倍率。
- **颜文字与语气**：按概率附加颜文字，配合人格里的说话示例和口头禅。
- **戳一戳**：被戳后按概率回复或戳回去，带冷却时间。
- **QQ 签名**：可选定时/概率更新个性签名。
- **群聊拟人节奏**：群里单独一套延迟、慢回复气泡间隔和最大等待时间。
- **连发合并**：短时间连续来消息时按 burst 规则合并处理，避免一句话回一遍。
- **输出护栏**：`bot.voice_guard` 限制颜文字数量、动作描写和总长度，防止「AI 味」过重。

## 怎么用

不需要手动调用。配置在 `config.json` 的 `bot.humanize`、`bot.bubbles`、`bot.burst`、`bot.poke`、`bot.signature` 中，可按需关闭或调快：

```jsonc
{
  "bot": {
    "humanize": {"enabled": true, "typing_indicator": true, "multi_bubble": true},
    "bubbles": {"enabled": true, "max_chunks": 4, "max_bubble_chars": 26},
    "poke": {"enabled": true},
    "signature": {"enabled": false}
  }
}
```

## 关键配置

| 配置键 | 默认倾向 | 作用 |
| --- | --- | --- |
| `bot.humanize.enabled` | `true` | 总开关：延迟、气泡、颜文字 |
| `bot.humanize.typing_indicator` | `true` | 显示「正在输入」 |
| `bot.humanize.max_delay_seconds` | `3.5` | 单次普通延迟硬上限 |
| `bot.humanize.multi_bubble` | `true` | 长回复拆多条 |
| `bot.bubbles.max_bubble_chars` | `26` | 单条气泡目标字数 |
| `bot.group_humanize` | `enabled: true` | 群聊独立的延迟与气泡规则 |
| `bot.poke` | `enabled: true` | 戳一戳回应/回戳概率与冷却 |
| `bot.signature.enabled` | `false` | 是否自动改 QQ 签名 |
| `bot.burst` | `enabled: true` | 连发消息合并窗口 |

## 相关文件

- `deepseek_qq/humanize.py`、`voice_guard.py`、`brain_reply.py`、`media_parts/`
- `deepseek_qq/group_humanize.py`（群聊节奏）

## 默认状态与注意

默认开启普通拟人延迟和分段；如果觉得回复太慢，先把 `bot.humanize.max_delay_seconds` 调小，或关闭 `bot.humanize.enabled`。群聊里单次最多 1 条是防刷屏设计，不是 bug。
