# 安全与隐私

> 一句话：默认最小权限、危险能力全关、密钥只放 `.env`、对外发言隐私打码、数据只留在本地。

## 功能是什么

安全与隐私是贯穿全项目的约束层：权限默认值、隐私出口过滤、群聊边界、Bot 识别、防 @ 错人、密钥管理、本地数据隔离、错误兜底与安全审计工具。目标不是「功能越多越好」，而是让默认配置足够安全，让用户自己决定开多少权限。

## 能做什么

- **默认安全边界**：电脑能力默认只开 L1；自我改造/自我扩展/构建默认关闭；对外好友/群主动社交默认关闭；`proactive.to` 默认 `primary`；Shell/桌面操作默认关闭。
- **隐私打码 `privacy`**：`terms` 中的姓名/昵称/QQ 等词在对外发言时替换或拦截；`secret_action: refuse` 拒答、`owner_action: deflect` 拐话题；手机号、邮箱、身份证号、带主人的长数字由规则兜底。
- **出口复核**：`privacy.guard` 做纯规则复核（最小长度、数字命中），`privacy_redteam` 定期红队自检。
- **语音护栏 `voice_guard`**：限制颜文字、动作描写和总长度，避免过度扮演。
- **群聊边界**：防刷屏、群频率限制、群白名单/黑名单、防 @ 错人、群管理权限校验、Bot 识别与卡片拦截。
- **数据本地化**：聊天记录、记忆、日志、状态全在本地 `data/`；`.env`、`config.json` 已 `.gitignore`；公开仓库不含真实账号、记忆、日志与密钥。
- **安全审计工具**：`tools/privacy_redteam.py` 等可离线跑隐私红队；`python tools/run_all_tests.py` 跑全量回归。

## 怎么用

1. 复制 `.env.example` 为 `.env`，只在那里填 API Key、OneBot Token、控制台口令；不要把 `.env`/`config.json` 提交。
2. 在 `config.json` 把 `bot.privacy.terms` 改成你的真实姓名、常用昵称、QQ 号等敏感词（示例是占位词）。
3. 不要直接暴露 8765 端口；远程访问加反向代理 + HTTPS + 强口令。
4. 详细部署建议见 [`docs/SECURITY.md`](../SECURITY.md)。

```jsonc
{
  "bot": {
    "privacy": {
      "enabled": true,
      "terms": ["你的真实姓名", "你的昵称", "你的QQ号"],
      "secret_action": "refuse",
      "owner_action": "deflect"
    },
    "pc": {"allow_l1": true, "allow_l2": false, "allow_l3": false, "allow_l4": false},
    "self_dev": {"enabled": false}
  }
}
```

## 相关文件

- `deepseek_qq/privacy*.py`、`voice_guard.py`
- `docs/SECURITY.md`、`.env.example`、`config.example.json`
- `tools/privacy_redteam.py`

## 默认状态与注意

默认配置已尽量收紧，但「开源版不含真实数据」不等于「运行后不会产生隐私数据」——运行后 `data/` 会有你们的聊天与记忆，备份和分享前请自行脱敏。使用 QQ 非官方协议存在账号风控风险，请务必用小号。
