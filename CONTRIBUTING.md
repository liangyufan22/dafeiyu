# 贡献指南

欢迎提交 issue / PR 一起完善大肥鱼。

## 开发环境

- Python 3.9+（核心只依赖标准库）
- 可选依赖见 `requirements.txt`
- Windows / Linux / macOS 均可运行；部分电脑操作、桌宠相关功能仅面向 Windows。

## 提交前自检

```bash
# 1. 语法与导入自检
python -m compileall -q deepseek_qq tests tools

# 2. 全量回归（不需要真实 QQ / DeepSeek，测试使用临时目录）
python tools/run_all_tests.py
```

## 约定

- **不要提交**：`config.json`、`persona.json`、`.env`、`data/`、`logs/`、`*.bak*`、真实 QQ 号/密钥/聊天记录。
- **新增功能**：
  1. 优先复用 `deepseek_qq/` 内已有模块与接口；
  2. 涉及外部副作用（发消息、写文件、执行命令）的功能必须遵守 `bot.privacy` 与 `bot.pc` 的权限边界；
  3. 新增或修改行为请补对应测试（`tests/test_*.py`），并在 PR 中说明背景、改动点与验证结果。
- **代码风格**：标准库优先；注释说清「为什么」而不是复述「做了什么」；保持中文日志/提示词对用户友好。
- **敏感信息**：示例配置只使用 `10001` / `10002` / 示例姓名等占位值。

## 提交 PR

1. Fork 本仓库并创建分支；
2. 运行上方的自检命令；
3. 在 PR 描述中说明：问题、方案、是否影响配置/隐私/权限、测试结果。