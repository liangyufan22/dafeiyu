# 安全与隐私

## 默认安全边界

本仓库的示例配置按「最小可用权限」设置，尤其注意：

- **密钥只放 `.env`**：`config.json` 里的 `api_key` / `access_token` / `webhook_secret` / `dashboard_token` 留空即可；`.env` 已加入 `.gitignore`。
- **控制台口令**：`bot.dashboard_token` 建议设置；不设置时 `/api/*` 不校验口令，仅适合完全可信的本机环境。
- **QQ 账号**：使用小号；NapCat / QQ 第三方协议存在风控与封号风险。
- **主动开口范围**：默认只对主人（`proactive.to=primary`）；好友/群主动、追发、搭话等开关默认关闭。
- **自我改造**：`bot.self_dev` 与 `bot.self_edit` 默认关闭。不要把 `unrestricted`、`auto_restart`、`allow_code` 在公网或共享环境打开。
- **电脑操作**：`bot.pc` 默认只开 L1（低风险/只读），L2/L3/L4 默认关闭；L4 可执行 shell 与桌面操作，风险极高，必须显式开启并配合 `require_owner_auth`。

## 隐私保护机制

1. **对外打码**：`brain_safety._private_terms()` + `privacy_lens.py` 在出口检查手机号、邮箱、身份证、全名和 `bot.privacy.terms` 中的自定义词。
2. **群聊/外人隔离**：群聊、好友记忆与主人私聊记忆按作用域隔离；非主人视角不会注入主人私事。
3. **数据本地存储**：聊天记录、记忆、状态都只保存在本机 `data/`，不会上传到除你配置的 LLM 上游之外的第三方。
4. **隐私红队**：`tools/privacy_audit.py`、`tools/privacy_redteam.py` 可用于检查打码规则。

## 部署建议

- 控制台只监听 `127.0.0.1`（默认）。需要远程访问时请用反向代理 + HTTPS + 强口令，不要直接暴露 8765 端口。
- 不要把 `data/`、`logs/`、`*.bak*`、`.env`、`config.json` 提交到 Git；`persona.json` 默认自带大肥鱼人格，改成个人版本后提交前先脱敏。
- 开源仓库建议使用全新 Git 历史，不要把带真实密钥/聊天记录的历史仓库直接公开；若曾误提交，请立即轮换所有密钥。
- NapCat Token / Webhook Secret / 控制台口令使用独立强随机值，不要复用。
- 电脑能力（`bot.pc`）和企业内网/个人主力机环境建议保持 L4 关闭，并只开放项目白名单目录。

## 报告安全问题

如果发现可能导致密钥泄露、跨用户记忆串读、越权操作或绕过隐私过滤的问题，请不要直接公开 issue 细节，先通过仓库维护者联系方式私下告知，并在修复后再公开。