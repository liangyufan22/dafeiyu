# 桌宠与身体

> 一句话：把大肥鱼放到桌面上当桌宠，让她有身体、会探头、会想你；默认只做安全的陪伴。

## 功能是什么

桌宠与身体扩展让机器人拥有「桌面上的存在」：通过本地桌宠服务展示想法、活动、工作/游戏状态，并可选地做鼠标/键盘互动。`bot.desktop_pet` 负责桌宠连接与展示内容，`bot.body` 负责身体动作与互动权限。示例配置默认关闭/收紧，避免影响你的正常电脑使用。

## 能做什么

- **桌宠展示**：连接桌宠服务（`base_url`、`pet_id`），显示她的想法 `thoughts`、当前活动 `activity`、工作状态 `work_status`。
- **游戏状态**：`game` 可在你游戏时展示对应动作（可选）。
- **身体互动（默认全关）**：`bot.body` 可单独开启鼠标、滚轮、键盘和自动调皮动作；默认 `allow_mouse/scroll/keyboard/auto_mischief/autonomy_enabled` 全部关闭。
- **安全限制**：最大附身秒数、静音时段、允许输入的窗口标题、自动行为频率上限。
- **控制台**：可在桌宠/身体相关面板查看状态（取决于桌宠服务）。

## 怎么用

桌宠需要额外的桌宠服务端（本仓库只带客户端接入代码，不包含桌宠美术素材包）。配置示例：

```jsonc
{
  "bot": {
    "desktop_pet": {
      "enabled": false,
      "base_url": "auto",
      "pet_id": "main",
      "surface": "desktop",
      "thoughts": true,
      "activity": true,
      "work_status": true
    },
    "body": {
      "enabled": true,
      "allow_mouse": false,
      "allow_scroll": false,
      "allow_keyboard": false,
      "auto_mischief": false,
      "autonomy_enabled": false
    }
  }
}
```

1. 先部署兼容的桌宠服务，把 `desktop_pet.base_url` 填好，再设 `enabled: true`。
2. 只想陪伴展示时保持 `body` 的鼠标/键盘/调皮全关。
3. 要开启互动时，逐项打开并先设置 `keyboard_targets` 与 `quiet_hours` 限速。

## 关键配置

| 配置键 | 作用 |
| --- | --- |
| `bot.desktop_pet.enabled` | 桌宠总开关（默认关闭） |
| `bot.desktop_pet.base_url` / `pet_id` | 桌宠服务地址与宠物 ID |
| `bot.desktop_pet.thoughts/activity/work_status` | 展示哪些内容 |
| `bot.body.allow_mouse/scroll/keyboard` | 键鼠互动权限（默认全关） |
| `bot.body.auto_mischief` / `autonomy_enabled` | 自动调皮 / 自主行动（默认关） |

## 相关文件

- `deepseek_qq/pet_body.py`、`pc_*.py`、`ticks/`

## 默认状态与注意

示例配置 `desktop_pet.enabled=false`，`body` 虽然 `enabled=true` 但所有键鼠动作和控制自治均关闭，等价于只读/陪伴。不要在有人使用的电脑上随便开启自动键鼠，避免误操作。
