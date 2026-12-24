# 电脑操作（L1–L4 分层权限）

> 一句话：在明确授权下，她能帮你看屏幕、读文件、点按钮、开应用；默认只开最安全的只读层。

## 功能是什么

电脑操作扩展把本地电脑能力拆成 L1–L4 四个权限层：L1 只读/低风险、L2 写文件、L3 桌面操作、L4 系统命令/完全托管。它由 `bot.pc` 统一开关，配合 `PcPolicy`、`PcJournal` 记录每一次动作；配合 `computer-operator` 能力卡与 `/工程 自动` 做多步任务。

## 四级权限

| 层级 | 能做什么 | 示例配置默认 |
| --- | --- | --- |
| L1 | 只读/低风险：看屏幕、列文件、读文本 | **开启** |
| L2 | 写文件、整理文件 | 关闭 |
| L3 | 桌面操作：点击、输入、快捷键、滚动 | 关闭 |
| L4 | Shell/系统命令/高权限写操作 | 关闭 |

## 能做什么

- **屏幕与窗口感知**：`bot.pc_sense`、`pc_sense.py` 读取前台窗口/场景，不盲猜坐标。
- **文件能力**：列表、读取、文件整理计划（需对应层级）。
- **桌面/浏览器**：桌面点击、输入、快捷键；浏览器 CDP/页面操作（`browser_cdp.py`）。
- **多步任务**：`/工程 自动 <目标>` 走观察-决策-执行-验收并落盘；`/工具 任务 <目标>` 自动选工具最多 8 步。
- **安全门**：登录、扫码、验证码、CAPTCHA、MFA、支付、密码框立即停住交给主人；Shell 有黑名单（format、diskpart、rm -rf 等）；默认 `require_owner_auth: true`。

## 怎么用

默认只开 L1，可直接用它看屏幕/读文件。需要更多能力时逐级打开并做好备份：

```jsonc
{
  "bot": {
    "pc": {
      "enabled": true,
      "allow_l1": true,
      "allow_l2": false,
      "allow_l3": false,
      "allow_l4": false,
      "require_owner_auth": true,
      "desktop": {"enabled": false},
      "shell": {"enabled": false}
    },
    "pc_sense": {"enabled": true}
  }
}
```

1. 在聊天里说「帮我看看当前窗口」「列一下这个文件夹」等，先测试 L1。
2. 需要写文件再开 `allow_l2`；需要桌面操作再开 `allow_l3` 和 `desktop.enabled`。
3. 开 L4/`shell.enabled` 前确认你能接受系统命令风险，并保留 `require_owner_auth`。

## 相关文件

- `deepseek_qq/pc_*.py`、`browser_cdp.py`、`pc_world.py`、`agent_runtime.py`
- `skills/computer-operator/`

## 默认状态与注意

示例配置：`allow_l1=true`，L2/L3/L4、桌面、Shell 全关。不要把 `allow_l4` 或 `shell` 开给不信任的人；机器人不会执行支付、读凭据、永久删除等高风险操作，但系统命令本身有风险，责任自负。
