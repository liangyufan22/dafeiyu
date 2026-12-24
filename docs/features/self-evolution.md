# 自我改造（高风险，默认关闭）

> 一句话：她可以读自己的代码、改人格、写扩展、跑测试甚至请求重启；默认全部锁死，只给准备好备份的人用。

## 功能是什么

自我改造包含四块：`self_dev`（自主改码/改人格并跑测试）、`self_edit`（后台自编辑）、`self_build`（构建新能力/工具）、`self_extension`（扩展自己）。它建立在自我模型、项目手册、备份与测试之上，是高危能力，示例配置默认全部关闭。

## 能做什么

- **自我模型与项目手册**：`self_model.py`、`project_book.py` 维护对自身代码结构与约束的认识。
- **改码/改人格**：`self_dev` 可读写项目文件、修改代码/人格、运行测试，支持备份保留、步数上限、时间预算、进度检查与自动重启（需自行提供重启机制）。
- **后台自编辑**：`self_edit` 按间隔/每日上限在空闲时修改配置或文案；`auto_apply` 默认 false。
- **扩展能力**：`self_extension` 在 `skills/` 下新增/修改能力卡；`self_build` 构建新工具/功能。
- **安全默认**：`allow_code`、`allow_persona`、`unrestricted`、`auto_restart` 全部 false；`full_access` 不随便开。

## 怎么用（仅在理解风险后）

1. 做好 Git 版本管理与完整备份，确保能回滚。
2. 先只开最小项，例如 `self_dev.enabled=true` 但保持 `allow_code=false` 观察行为。
3. 确认需要后逐项打开 `allow_code` / `allow_persona`，保持 `unrestricted=false`，设置 `max_steps`、`budget_seconds`、`keep_backups`。
4. 开源包不含 `launcher.py` 与自动重启放哨脚本，`auto_restart` 需要你自己补重启链路。

```jsonc
{
  "bot": {
    "self_dev": {
      "enabled": false,
      "allow_code": false,
      "allow_persona": false,
      "unrestricted": false,
      "auto_restart": false,
      "max_steps": 20,
      "budget_seconds": 300,
      "keep_backups": 40
    },
    "self_edit": {"enabled": false, "auto_apply": false},
    "self_extension": {"enabled": false},
    "self_build": {"enabled": false}
  }
}
```

## 相关文件

- `deepseek_qq/self_dev.py`、`self_coder.py`、`self_build.py`、`self_model.py`、`project_book.py`
- `docs/SECURITY.md`

## 默认状态与注意

**默认全部关闭。** 开启后她可能改动自己的代码、人格与配置，错误修改可能导致机器人无法启动或数据丢失。请只在可回滚的副本上尝试，并保留人工审核。
